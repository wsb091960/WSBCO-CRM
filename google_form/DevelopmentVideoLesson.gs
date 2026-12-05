/**
 * @OnlyCurrentDoc
 * Bind this script to a private development copy of the Reedsport form.
 * Set VIDEO_DEV_FORM_ID, VIDEO_DEV_CRM_ENDPOINT, VIDEO_DEV_WEBHOOK_KEY,
 * and VIDEO_DEV_STUDENT_EMAIL in Script Properties before running setup.
 */
const VIDEO_PUBLIC_FORM_ID = '1cx-a4BpzNNYhpGQMA2TNIaL1NKygHST51UiY9RfAAkw';
const VIDEO_LESSON_TYPE = 'Free video golf lesson';

function videoDevConfiguration_() {
  const props = PropertiesService.getScriptProperties();
  const form = FormApp.getActiveForm();
  const endpoint = props.getProperty('VIDEO_DEV_CRM_ENDPOINT') || '';
  const key = props.getProperty('VIDEO_DEV_WEBHOOK_KEY') || '';
  const email = (props.getProperty('VIDEO_DEV_STUDENT_EMAIL') || '').trim().toLowerCase();
  if (!form || form.getId() === VIDEO_PUBLIC_FORM_ID ||
      form.getId() !== props.getProperty('VIDEO_DEV_FORM_ID')) {
    throw new Error('This script requires the configured development form copy.');
  }
  const renderDev = /^https:\/\/wsbco-crm-golf-dev(?:-[a-z0-9]+)?\.onrender\.com\/golf\/video-form$/.test(endpoint);
  const cloudflareDev = /^https:\/\/wsbco-golf-intake-dev\.[a-z0-9-]+\.workers\.dev\/golf\/video-form$/.test(endpoint);
  if ((!renderDev && !cloudflareDev) ||
      key.length < 32 || !/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(email)) {
    throw new Error('Configure the development CRM endpoint, webhook key and test mailbox.');
  }
  return { form, endpoint, key, email, props, cloudflareDev };
}

function setupDevelopmentVideoLesson() {
  const config = videoDevConfiguration_();
  const { form, props } = config;
  const items = form.getItems();
  const named = (...titles) => items.filter(item => titles.includes(item.getTitle()));
  const email = named('Email address', 'Email address (optional)');
  const consent = named('Lesson consent');
  const lessonType = named('Lesson type');
  if (email.length > 1 || consent.length > 1 || lessonType.length !== 1 ||
      (email.length && email[0].getType() !== FormApp.ItemType.TEXT) ||
      (consent.length && consent[0].getType() !== FormApp.ItemType.CHECKBOX)) {
    throw new Error('Review the copied form for duplicate or incompatible questions.');
  }
  const emailItem = email.length ? email[0].asTextItem() : form.addTextItem();
  emailItem.setTitle('Email address').setRequired(true)
    .setValidation(FormApp.createTextValidation().requireTextIsEmail().build());
  const consentItem = consent.length ? consent[0].asCheckboxItem() : form.addCheckboxItem();
  consentItem.setTitle('Lesson consent')
    .setHelpText('I agree to be contacted about this video lesson and to have the swing videos I submit reviewed by the coach.')
    .setChoiceValues(['I agree']).setRequired(true);
  form.setCollectEmail(false);
  if (!props.getProperty('VIDEO_DEV_SYNC_START')) {
    props.setProperty('VIDEO_DEV_SYNC_START', new Date().toISOString());
  }
  if (config.cloudflareDev) MailApp.getRemainingDailyQuota();
  const triggers = ScriptApp.getProjectTriggers();
  if (!triggers.some(trigger => trigger.getHandlerFunction() === 'onDevelopmentVideoLessonSubmit')) {
    ScriptApp.newTrigger('onDevelopmentVideoLessonSubmit').forForm(form).onFormSubmit().create();
  }
  if (!triggers.some(trigger => trigger.getHandlerFunction() === 'retryDevelopmentVideoLessons')) {
    ScriptApp.newTrigger('retryDevelopmentVideoLessons').timeBased().everyMinutes(5).create();
  }
}

function onDevelopmentVideoLessonSubmit(event) {
  if (!event || !event.response) throw new Error('Use the installed form submission trigger.');
  relayDevelopmentVideoLesson_(videoDevConfiguration_(), event.response);
}

function retryDevelopmentVideoLessons() {
  const config = videoDevConfiguration_();
  const start = config.props.getProperty('VIDEO_DEV_SYNC_START');
  if (!start) throw new Error('Run development form setup first.');
  let failed = 0;
  for (const response of config.form.getResponses(new Date(start))) {
    try {
      relayDevelopmentVideoLesson_(config, response);
    } catch (error) {
      failed++;
    }
  }
  if (failed) throw new Error(failed + ' development video registrations pending retry.');
}

function relayDevelopmentVideoLesson_(config, response) {
  const start = config.props.getProperty('VIDEO_DEV_SYNC_START');
  if (!start || response.getTimestamp() < new Date(start)) return;
  const answers = {};
  for (const item of response.getItemResponses()) {
    const title = item.getItem().getTitle();
    if (Object.prototype.hasOwnProperty.call(answers, title)) {
      throw new Error('Duplicate question title in development form response.');
    }
    answers[title] = String(item.getResponse() || '').trim();
  }
  if (answers['Lesson type'] !== VIDEO_LESSON_TYPE ||
      (answers['Email address'] || '').toLowerCase() !== config.email ||
      answers['Lesson consent'] !== 'I agree') return;

  const id = response.getId();
  const receipt = 'VIDEO_DEV_RECEIPT_' + id;
  const lock = LockService.getScriptLock();
  if (!lock.tryLock(20000)) throw new Error('Development form relay is busy.');
  try {
    const status = config.props.getProperty(receipt);
    if (status === 'sending') throw new Error('Check Gmail delivery before retrying this confirmation.');
    if (status) return;
    const result = UrlFetchApp.fetch(config.endpoint, {
      method: 'post',
      contentType: 'application/json',
      headers: {'X-Golf-Form-Key': config.key},
      payload: JSON.stringify({response_id: 'google-form:' + config.form.getId() + ':' + id, answers}),
      muteHttpExceptions: true,
      followRedirects: false
    });
    if (result.getResponseCode() !== 201) {
      throw new Error('Development CRM returned HTTP ' + result.getResponseCode());
    }
    const saved = JSON.parse(result.getContentText());
    if (!Number.isInteger(saved.crm_contact_id) || saved.crm_contact_id < 1 || !saved.crm_lesson_id) {
      throw new Error('Development CRM did not confirm the registration.');
    }
    if (config.cloudflareDev) {
      const link = saved.invitation_url;
      if (typeof link !== 'string' ||
          !/^https:\/\/golf-coach-pr31-r2-dev\.onrender\.com\/learn\/upload#token=[a-f0-9]{64}$/.test(link)) {
        throw new Error('Invalid development invitation.');
      }
      if (MailApp.getRemainingDailyQuota() < 1) throw new Error('Google Mail quota is exhausted.');
      config.props.setProperty(receipt, 'sending');
      MailApp.sendEmail({
        to: config.email,
        subject: 'Your free video golf lesson',
        body: 'Your free video golf lesson is confirmed. Record two face-on and two down-the-line ' +
          'clips, 5–15 seconds each. Use MP4 or MOV, up to 500 MB each.\n\n' +
          'Open your private upload link: ' + link + '\n\nKeep this link private.'
      });
    }
    config.props.setProperty(receipt, 'saved');
  } finally {
    lock.releaseLock();
  }
}
