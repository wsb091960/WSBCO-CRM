import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { DatabaseSync } from 'node:sqlite';
import { test } from 'node:test';
import { handleRequest } from './worker.mjs';

test('private form stores one registration and uses the same lesson ID across retries', async () => {
  const database = new DatabaseSync(':memory:');
  database.exec(readFileSync(new URL('./schema.sql', import.meta.url), 'utf8'));
  const calls = [];
  const token = 'a'.repeat(64);
  const env = {
    DEV_FORM_ID: 'test-form',
    TEST_CONTACT_ID: '900001',
    TEST_STUDENT_EMAIL: 'student@example.com',
    FORM_WEBHOOK_KEY: 'f'.repeat(32),
    COACH_SYNC_KEY: 'c'.repeat(32),
    DB: {
      prepare(sql) {
        const statement = database.prepare(sql);
        const bind = (...parameters) => ({
          async run() { return { meta: statement.run(...parameters) }; },
          async first() { return statement.get(...parameters); },
        });
        return { bind, ...bind() };
      },
    },
  };
  const answers = {
    'Your name': 'Test Golfer',
    'Email address': 'student@example.com',
    'Lesson type': 'Free video golf lesson',
    'Lesson consent': 'I agree',
  };
  let fail = true;
  const coach = async (url, options) => {
    assert.equal(new URL(url).hostname, 'golf-coach-pr31-r2-dev.onrender.com');
    calls.push(JSON.parse(options.body).lesson_id);
    if (fail) return new Response(null, { status: 503 });
    return Response.json({
      url: 'https://golf-coach-pr31-r2-dev.onrender.com/learn/upload#token=' + token,
      expires_at: Date.now() / 1000 + 60,
    });
  };
  const submit = (changes = {}, key = env.FORM_WEBHOOK_KEY, id = 'test-form') =>
    handleRequest(new Request('https://example.test/golf/video-form', {
      method: 'POST', headers: { 'X-Golf-Form-Key': key },
      body: JSON.stringify({ response_id: 'google-form:' + id + ':123', answers: { ...answers, ...changes } }),
    }), env, coach);
  assert.equal((await submit({}, '')).status, 403);
  assert.equal((await submit({}, env.FORM_WEBHOOK_KEY, 'public')).status, 422);
  assert.equal((await submit({ 'Lesson consent': '' })).status, 422);
  assert.equal((await submit({ 'Email address': 'other@example.com' })).status, 422);
  assert.equal((await submit()).status, 503);
  fail = false;
  const replies = await Promise.all([submit(), submit(), submit()]);
  assert.ok(replies.every(response => response.status === 201));
  const receipts = await Promise.all(replies.map(response => response.json()));
  assert.equal(new Set(receipts.map(row => row.crm_lesson_id)).size, 1);
  assert.ok(receipts.every(row => row.already_saved));
  assert.equal((await submit({ 'Your name': 'Changed Golfer' })).status, 409);
  assert.equal(new Set(calls).size, 1);
  assert.ok(receipts.every(row => row.invitation_url.endsWith('#token=' + token)));
  const record = database.prepare('SELECT * FROM registrations').get();
  assert.equal(record.lesson_id, receipts[0].crm_lesson_id);
  assert.doesNotMatch(JSON.stringify(record), /#token=/);
});
