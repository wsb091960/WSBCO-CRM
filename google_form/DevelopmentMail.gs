// Separate owner-installed trigger. Never publish as a web app.
function deliverDevelopmentMail() {
  const props = PropertiesService.getScriptProperties();
  if (props.getProperty('INTAKE_MAIL_PULL') !== '1') return;
  const key = props.getProperty('INTAKE_MAIL_PULL_KEY');
  const owner = Session.getEffectiveUser().getEmail();
  if (!key || key.length < 32 || !owner || owner !== props.getProperty('VIDEO_DEV_MAIL_OWNER'))
    throw Error('Check development mail configuration');
  const lock = LockService.getScriptLock();
  if (!lock.tryLock(1000)) return;
  try {
    const post = (action, data) => {
      const result = UrlFetchApp.fetch('https://wsbco-crm-golf-dev.onrender.com/golf/dev-mail/' + action,
        {method:'post', headers:{'X-Dev-Mail-Key':key}, contentType:'application/json',
         payload:JSON.stringify(data), followRedirects:false, muteHttpExceptions:true});
      if (result.getResponseCode() !== 200) throw Error('Development mail request failed');
      return JSON.parse(result.getContentText());
    };
    if (MailApp.getRemainingDailyQuota() < 1) return;
    const job = post('claim', {});
    if (!job.id) return;
    const allowed = ['VIDEO_DEV_STUDENT_EMAIL','VIDEO_DEV_COACH_EMAIL'].map(k=>props.getProperty(k));
    let outcome = 'review';
    if (allowed.includes(job.to) && /^[^\s,;<>@]+@[^\s,;<>@]+$/.test(job.to)) {
      try {
        MailApp.sendEmail(job.to, job.subject, job.body);
        outcome = 'sent';
      } catch (_) { /* Ambiguous acceptance must never cause a resend. */ }
    }
    post('ack', {id:job.id, outcome});
  } finally { lock.releaseLock(); }
}
