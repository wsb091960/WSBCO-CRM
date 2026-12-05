const coachOrigin = 'https://golf-coach-pr31-r2-dev.onrender.com';
const lessonType = 'Free video golf lesson';

const json = (body, status) => Response.json(body, {
  status, headers: { 'Cache-Control': 'no-store' },
});

async function digest(value) {
  return new Uint8Array(await crypto.subtle.digest('SHA-256', new TextEncoder().encode(value)));
}

async function authorized(request, env) {
  const key = request.headers.get('X-Golf-Form-Key') || '';
  if (!env.FORM_WEBHOOK_KEY || env.FORM_WEBHOOK_KEY.length < 32 || key.length > 256) return false;
  const [expected, provided] = await Promise.all([digest(env.FORM_WEBHOOK_KEY), digest(key)]);
  let difference = 0;
  for (let index = 0; index < expected.length; index++) difference |= expected[index] ^ provided[index];
  return difference === 0;
}

async function register(request, env) {
  if (!await authorized(request, env)) return json({ error: 'Unauthorized' }, 403);
  const contactId = Number(env.TEST_CONTACT_ID);
  if (!/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(env.TEST_STUDENT_EMAIL || '') ||
      !/^[A-Za-z0-9_-]+$/.test(env.DEV_FORM_ID || '') ||
      !Number.isSafeInteger(contactId) || contactId < 1) {
    return json({ error: 'Development configuration incomplete' }, 503);
  }
  let event;
  try {
    const raw = await request.text();
    if (raw.length > 8192) return json({ error: 'Submission too large' }, 413);
    event = JSON.parse(raw);
  } catch {
    return json({ error: 'Invalid submission' }, 400);
  }
  const prefix = 'google-form:' + env.DEV_FORM_ID + ':';
  const responseId = event?.response_id;
  const answers = event?.answers;
  const name = typeof answers?.['Your name'] === 'string' ? answers['Your name'].trim() : '';
  const parts = name.match(/^(\S+)\s+(.+)$/u);
  const address = answers?.['Email address'];
  if (typeof responseId !== 'string' || !responseId.startsWith(prefix) ||
      !/^[A-Za-z0-9_-]{1,120}$/.test(responseId.slice(prefix.length)) ||
      answers?.['Lesson type'] !== lessonType || answers?.['Lesson consent'] !== 'I agree' ||
      typeof address !== 'string' || !parts || name.length > 100 ||
      address.trim().toLowerCase() !== env.TEST_STUDENT_EMAIL.toLowerCase()) {
    return json({ error: 'Development form, test email and explicit lesson consent required' }, 422);
  }
  const [, first, last] = parts;
  const email = address.trim().toLowerCase();
  const fingerprint = Array.from(await digest(JSON.stringify([first, last, email, contactId])))
    .map(byte => byte.toString(16).padStart(2, '0')).join('');
  const result = await env.DB.prepare(`
    INSERT INTO registrations (response_id, lesson_id, fingerprint, first_name, last_name, email, contact_id)
    VALUES (?, ?, ?, ?, ?, ?, ?) ON CONFLICT(response_id) DO NOTHING
  `).bind(responseId, crypto.randomUUID(), fingerprint, first, last, email, contactId).run();
  const row = await env.DB.prepare(
    'SELECT lesson_id, fingerprint, contact_id FROM registrations WHERE response_id = ?',
  ).bind(responseId).first();
  if (row.fingerprint !== fingerprint) return json({ error: 'Submission ID already used' }, 409);
  return json({
    crm_contact_id: row.contact_id,
    crm_lesson_id: row.lesson_id,
    already_saved: result.meta.changes === 0,
  }, 201);
}

export async function sendPending(env, fetchCoach = fetch) {
  if (!env.MAIL_FROM || !env.COACH_SYNC_KEY || env.COACH_SYNC_KEY.length < 32) return;
  const row = await env.DB.prepare(`
    UPDATE registrations SET state = 'sending', attempts = attempts + 1
    WHERE response_id = (
      SELECT response_id FROM registrations WHERE state = 'pending' ORDER BY created_at LIMIT 1
    ) AND state = 'pending' RETURNING *
  `).first();
  if (!row) return;
  let state = 'review';
  let sending = false;
  try {
    if (row.email !== env.TEST_STUDENT_EMAIL?.toLowerCase() ||
        row.contact_id !== Number(env.TEST_CONTACT_ID)) throw new Error('Test configuration changed');
    const response = await fetchCoach(coachOrigin + '/integrations/crm/lessons', {
      method: 'POST', redirect: 'error', signal: AbortSignal.timeout(15000),
      headers: { 'Content-Type': 'application/json', 'X-Intake-Key': env.COACH_SYNC_KEY },
      body: JSON.stringify({
        lesson_id: row.lesson_id, crm_contact_id: row.contact_id,
        first_name: row.first_name, last_name: row.last_name, email: row.email,
        lesson_type: lessonType,
      }),
    });
    if (!response.ok) {
      if (response.status >= 500 && row.attempts < 5) state = 'pending';
    } else {
      const { url, expires_at: expires } = await response.json();
      if (!Number.isFinite(expires) || expires <= Date.now() / 1000 ||
          !url?.startsWith(coachOrigin + '/learn/upload#token=') ||
          !/^[A-Za-z0-9_-]+$/.test(url.split('#token=')[1])) throw new Error('Invalid invitation');
      sending = true;
      await env.EMAIL.send({
        from: env.MAIL_FROM, to: row.email, subject: 'Your free video golf lesson',
        text: 'Your free video golf lesson is confirmed. Record two face-on and two down-the-line ' +
          'clips, 5–15 seconds each. Use MP4 or MOV, up to 500 MB each.\n\n' +
          'Open your private upload link: ' + url + '\n\nKeep this link private.',
      });
      state = 'sent';
    }
  } catch {
    if (!sending && row.attempts < 5) state = 'pending';
  }
  // Hold uncertain sends for review so a retry cannot send a second invitation.
  await env.DB.prepare('UPDATE registrations SET state = ? WHERE response_id = ?')
    .bind(state, row.response_id).run();
}

export default {
  async fetch(request, env) {
    const path = new URL(request.url).pathname;
    if (path === '/health' && request.method === 'GET') return json({ status: 'ok' }, 200);
    if (path !== '/golf/video-form' || request.method !== 'POST') return json({ error: 'Not found' }, 404);
    try {
      return await register(request, env);
    } catch {
      return json({ error: 'Registration unavailable' }, 503);
    }
  },
  scheduled(_event, env, context) {
    context.waitUntil(sendPending(env));
  },
};
