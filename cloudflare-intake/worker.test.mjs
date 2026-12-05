import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { DatabaseSync } from 'node:sqlite';
import { test } from 'node:test';
import worker, { sendPending } from './worker.mjs';

test('private form stores one registration and delivers one invitation across retries', async () => {
  const database = new DatabaseSync(':memory:');
  database.exec(readFileSync(new URL('./schema.sql', import.meta.url), 'utf8'));
  const mail = [];
  const env = {
    DEV_FORM_ID: 'test-form',
    TEST_CONTACT_ID: '900001',
    TEST_STUDENT_EMAIL: 'student@example.com',
    MAIL_FROM: 'coach@example.com',
    FORM_WEBHOOK_KEY: 'f'.repeat(32),
    COACH_SYNC_KEY: 'c'.repeat(32),
    EMAIL: { async send(message) { mail.push(message); } },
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
  const submit = (changes = {}, key = env.FORM_WEBHOOK_KEY, id = 'test-form') =>
    worker.fetch(new Request('https://example.test/golf/video-form', {
      method: 'POST', headers: { 'X-Golf-Form-Key': key },
      body: JSON.stringify({ response_id: 'google-form:' + id + ':123', answers: { ...answers, ...changes } }),
    }), env);
  assert.equal((await submit({}, '')).status, 403);
  assert.equal((await submit({}, env.FORM_WEBHOOK_KEY, 'public')).status, 422);
  assert.equal((await submit({ 'Lesson consent': '' })).status, 422);
  assert.equal((await submit({ 'Email address': 'other@example.com' })).status, 422);
  const replies = await Promise.all([submit(), submit(), submit()]);
  assert.ok(replies.every(response => response.status === 201));
  const receipts = await Promise.all(replies.map(response => response.json()));
  assert.equal(new Set(receipts.map(row => row.crm_lesson_id)).size, 1);
  assert.equal(receipts.filter(row => !row.already_saved).length, 1);
  assert.equal((await submit({ 'Your name': 'Changed Golfer' })).status, 409);
  await sendPending(env, async () => new Response(null, { status: 503 }));
  const callback = async (url, options) => {
    assert.equal(new URL(url).hostname, 'golf-coach-pr31-r2-dev.onrender.com');
    assert.equal(JSON.parse(options.body).lesson_id, receipts[0].crm_lesson_id);
    return Response.json({
      url: 'https://golf-coach-pr31-r2-dev.onrender.com/learn/upload#token=synthetic',
      expires_at: Date.now() / 1000 + 60,
    });
  };
  await Promise.all([sendPending(env, callback), sendPending(env, callback)]);
  assert.equal(mail.length, 1);
  assert.equal(mail[0].to, answers['Email address']);
  assert.match(mail[0].text, /#token=synthetic/);
  const record = database.prepare('SELECT * FROM registrations').get();
  assert.equal(record.state, 'sent');
  assert.equal(record.attempts, 2);
  assert.doesNotMatch(JSON.stringify(record), /#token=/);
});
