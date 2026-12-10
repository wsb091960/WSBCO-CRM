// Separate owner-installed trigger. Never publish as a web app.
function deliverDevelopmentMail() {
  const props = PropertiesService.getScriptProperties();
  if (props.getProperty('INTAKE_MAIL_PULL') !== '1') return;
  const key = props.getProperty('INTAKE_MAIL_PULL_KEY');
  const owner = Session.getEffectiveUser().getEmail();
  if (!key || key.trim().length < 32 || !owner || owner !== props.getProperty('VIDEO_DEV_MAIL_OWNER'))
    throw Error('Check development mail configuration');
  const lock = LockService.getScriptLock();
  if (!lock.tryLock(1000)) return;
  try {
    const receiptKey = 'VIDEO_DEV_MAIL_PENDING_RECEIPT';
    const post = (action, data) => {
      const path = '/golf/dev-mail/' + action;
      const body = JSON.stringify(data);
      const timestamp = String(Math.floor(Date.now()/1000));
      const nonce = Utilities.getUuid().replace(/-/g,'').toLowerCase();
      const canonical = ['v1','POST',path,timestamp,nonce,body].join('\n');
      const signature = Utilities.computeHmacSha256Signature(canonical, key, Utilities.Charset.UTF_8)
        .map(b => ((b+256)%256).toString(16).padStart(2,'0')).join('');
      const result = UrlFetchApp.fetch('https://wsbco-crm-golf-dev.onrender.com' + path,
        {method:'post', headers:{'X-Dev-Mail-Timestamp':timestamp,'X-Dev-Mail-Nonce':nonce,
          'X-Dev-Mail-Signature':signature}, contentType:'application/json',
         payload:body, followRedirects:false, muteHttpExceptions:true});
      if (result.getResponseCode() !== 200) throw Error('Development mail request failed');
      return JSON.parse(result.getContentText());
    };
    const acknowledge = () => {
      const pending = props.getProperty(receiptKey);
      if (!pending) return false;
      const receipt = JSON.parse(pending);
      if (!receipt.id || !['sent','review'].includes(receipt.outcome))
        throw Error('Invalid stored mail receipt');
      if (post('ack', receipt).ok !== true) throw Error('Development mail receipt not confirmed');
      props.deleteProperty(receiptKey);
      return true;
    };
    // Retry only an acknowledgment, never a send or an uncertain claim.
    if (acknowledge()) return;
    if (MailApp.getRemainingDailyQuota() < 1) return;
    const job = post('claim', {});
    if (!job.id) return;
    const allowed = ['VIDEO_DEV_STUDENT_EMAIL','VIDEO_DEV_COACH_EMAIL'].map(k=>props.getProperty(k));
    const receipt = {id:job.id, outcome:'review'};
    // Persist the safe fallback before MailApp: a crash must not cause a repeat send.
    props.setProperty(receiptKey, JSON.stringify(receipt));
    if (allowed.includes(job.to) && /^[^\s,;<>@]+@[^\s,;<>@]+$/.test(job.to)) {
      try {
        MailApp.sendEmail(job.to, job.subject, job.body);
        receipt.outcome = 'sent';
      } catch (_) { /* Ambiguous acceptance must never cause a resend. */ }
      props.setProperty(receiptKey, JSON.stringify(receipt));
    }
    acknowledge();
  } finally { lock.releaseLock(); }
}
