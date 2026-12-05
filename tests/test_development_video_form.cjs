const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const { test } = require('node:test');

const source = fs.readFileSync(path.join(__dirname, '../google_form/DevelopmentVideoLesson.gs'), 'utf8');

function fixture() {
  const properties = new Map(Object.entries({
    VIDEO_DEV_FORM_ID: 'dev-copy',
    VIDEO_DEV_CRM_ENDPOINT: 'https://wsbco-crm-golf-dev.onrender.com/golf/video-form',
    VIDEO_DEV_WEBHOOK_KEY: 'test'.repeat(8),
    VIDEO_DEV_STUDENT_EMAIL: 'student@example.com',
  }));
  const requests = [];
  const triggers = [];
  const fields = [];
  const queued = [];
  const mail = [];
  let failMail = false;
  let status = 201;

  function add(type, title) {
    const item = {
      getType: () => type, getTitle: () => title,
      asTextItem: () => item, asCheckboxItem: () => item,
      setTitle(value) { title = value; return item; },
      setRequired(value) { item.required = value; return item; },
      setValidation(value) { item.validation = value; return item; },
      setHelpText(value) { item.help = value; return item; },
      setChoiceValues(value) { item.choices = Array.from(value); return item; },
    };
    fields.push(item);
    return item;
  }
  const email = add('TEXT', 'Email address (optional)');
  add('LIST', 'Lesson type');
  const form = {
    getId: () => 'dev-copy', getItems: () => [...fields],
    addTextItem: () => add('TEXT'), addCheckboxItem: () => add('CHECKBOX'),
    setCollectEmail(value) { form.collectEmail = value; },
    getResponses: () => queued,
  };
  const context = vm.createContext({
    PropertiesService: { getScriptProperties: () => ({
      getProperty: k => properties.get(k),
      setProperty: (k, v) => properties.set(k, v),
    }) },
    FormApp: {
      ItemType: { TEXT: 'TEXT', CHECKBOX: 'CHECKBOX' },
      getActiveForm: () => form,
      createTextValidation: () => ({ requireTextIsEmail: () => ({ build: () => 'email' }) }),
    },
    ScriptApp: {
      getProjectTriggers: () => triggers.map(name => ({ getHandlerFunction: () => name })),
      newTrigger(name) {
        const builder = { create: () => triggers.push(name) };
        for (const method of ['forForm', 'onFormSubmit', 'timeBased', 'everyMinutes']) {
          builder[method] = () => builder;
        }
        return builder;
      },
    },
    MailApp: { getRemainingDailyQuota: () => 1, sendEmail(message) {
      mail.push(message);
      if (failMail) throw new Error('Mail delivery uncertain');
    } },
    LockService: { getScriptLock: () => ({ tryLock: () => true, releaseLock() {} }) },
    UrlFetchApp: { fetch(url, options) {
      requests.push({ url, options });
      return { getResponseCode: () => status,
        getContentText: () => JSON.stringify({ crm_contact_id: 1, crm_lesson_id: 'lesson-1',
          invitation_url: 'https://golf-coach-pr31-r2-dev.onrender.com/learn/upload#token=' + 'a'.repeat(64) }) };
    } },
  });
  vm.runInContext(source, context);

  function response(overrides = {}, timestamp = new Date()) {
    const answers = {
      'Your name': 'Test Golfer',
      'Lesson type': 'Free video golf lesson',
      'Lesson consent': ['I agree'],
      'Email address': 'Student@example.com',
      ...overrides,
    };
    return {
      getId: () => 'response-1', getTimestamp: () => timestamp,
      getItemResponses: () => Object.entries(answers).map(([title, value]) => ({
        getItem: () => ({ getTitle: () => title }), getResponse: () => value,
      })),
    };
  }
  return { context, properties, form, email, fields, triggers, requests, queued, response,
    mail, failMail: () => { failMail = true; }, setStatus: value => { status = value; } };
}

test('copied form gets required email and lesson-only consent with idempotent setup', () => {
  const f = fixture();
  f.context.setupDevelopmentVideoLesson();
  f.context.setupDevelopmentVideoLesson();
  assert.equal(f.email.getTitle(), 'Email address');
  assert.equal(f.email.required, true);
  assert.equal(f.email.validation, 'email');
  assert.equal(f.fields.length, 3);
  assert.equal(f.fields[2].required, true);
  assert.deepEqual(f.fields[2].choices, ['I agree']);
  assert.equal(f.form.collectEmail, false);
  assert.deepEqual(f.triggers, ['onDevelopmentVideoLessonSubmit', 'retryDevelopmentVideoLessons']);
});

test('public form and production CRM are rejected before setup', () => {
  const f = fixture();
  const publicId = '1cx-a4BpzNNYhpGQMA2TNIaL1NKygHST51UiY9RfAAkw';
  f.form.getId = () => publicId;
  f.properties.set('VIDEO_DEV_FORM_ID', publicId);
  assert.throws(() => f.context.setupDevelopmentVideoLesson(), /development form copy/);
  f.form.getId = () => 'dev-copy';
  f.properties.set('VIDEO_DEV_FORM_ID', 'dev-copy');
  f.properties.set('VIDEO_DEV_CRM_ENDPOINT', 'https://wsbco-crm.onrender.com/golf/video-form');
  assert.throws(() => f.context.setupDevelopmentVideoLesson(), /development CRM endpoint/);
  assert.equal(f.fields.length, 2);
  assert.equal(f.triggers.length, 0);
});

test('eligible submission retries with the same CRM ID and stops after receipt', () => {
  const f = fixture();
  f.context.setupDevelopmentVideoLesson();
  for (const response of [
    f.response({ 'Email address': 'unapproved@example.com' }),
    f.response({ 'Lesson consent': ['No'] }),
    f.response({ 'Lesson type': 'Individual lesson' }),
    f.response({}, new Date(0)),
  ]) f.context.onDevelopmentVideoLessonSubmit({ response });
  assert.equal(f.requests.length, 0);

  const response = f.response();
  f.queued.push(response);
  f.setStatus(503);
  assert.throws(() => f.context.onDevelopmentVideoLessonSubmit({ response }), /HTTP 503/);
  f.setStatus(201);
  f.context.retryDevelopmentVideoLessons();
  f.context.retryDevelopmentVideoLessons();
  assert.equal(f.requests.length, 2);
  const { url, options } = f.requests[1];
  assert.equal(url, f.properties.get('VIDEO_DEV_CRM_ENDPOINT'));
  assert.equal(options.followRedirects, false);
  assert.deepEqual(JSON.parse(options.payload), {
    response_id: 'google-form:dev-copy:response-1',
    answers: {
      'Your name': 'Test Golfer', 'Lesson type': 'Free video golf lesson',
      'Lesson consent': 'I agree', 'Email address': 'Student@example.com',
    },
  });
  assert.equal(options.payload, f.requests[0].options.payload);
});

test('Google sends one Cloudflare invitation and holds uncertain mail for review', () => {
  for (const uncertain of [false, true]) {
    const f = fixture();
    f.properties.set('VIDEO_DEV_CRM_ENDPOINT', 'https://wsbco-golf-intake-dev.test.workers.dev/golf/video-form');
    f.context.setupDevelopmentVideoLesson();
    const event = { response: f.response() };
    if (uncertain) {
      f.failMail();
      assert.throws(() => f.context.onDevelopmentVideoLessonSubmit(event), /delivery uncertain/);
      assert.throws(() => f.context.onDevelopmentVideoLessonSubmit(event), /Check Gmail/);
    } else {
      f.context.onDevelopmentVideoLessonSubmit(event);
      f.context.onDevelopmentVideoLessonSubmit(event);
    }
    assert.equal(f.mail.length, 1);
    assert.equal(f.requests.length, 1);
    assert.equal(f.mail[0].to, 'student@example.com');
    assert.match(f.mail[0].body, /#token=/);
  }
});
