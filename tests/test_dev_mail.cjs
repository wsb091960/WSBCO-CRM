const test=require('node:test'),assert=require('node:assert/strict'),vm=require('node:vm'),crypto=require('node:crypto');
const src=require('fs').readFileSync(__dirname+'/../google_form/DevelopmentMail.gs','utf8');
function harness(mode){
 const props={INTAKE_MAIL_PULL:mode==='disabled'?'0':'1',INTAKE_MAIL_PULL_KEY:'x'.repeat(40),
 VIDEO_DEV_MAIL_OWNER:'owner@example.com',VIDEO_DEV_STUDENT_EMAIL:'test@example.com',VIDEO_DEV_COACH_EMAIL:'coach@example.com'};
 let claims=0,sends=0,acks=0,ack; const nonces=new Set();
 const context={PropertiesService:{getScriptProperties:()=>({getProperty:k=>props[k],setProperty:(k,v)=>{props[k]=v},deleteProperty:k=>{delete props[k]}})},
 Session:{getEffectiveUser:()=>({getEmail:()=>mode==='wrong owner'?'other@example.com':props.VIDEO_DEV_MAIL_OWNER})},
 LockService:{getScriptLock:()=>({tryLock:()=>mode!=='locked',releaseLock:()=>{}})},
 Utilities:{getUuid:()=>crypto.randomUUID(),Charset:{UTF_8:'UTF-8'},computeHmacSha256Signature:(s,k)=>[...crypto.createHmac('sha256',k).update(s).digest()].map(b=>b>127?b-256:b)},
 MailApp:{getRemainingDailyQuota:()=>mode==='quota'?0:1,sendEmail:()=>{sends++;if(mode==='uncertain')throw Error()}},
 UrlFetchApp:{fetch:(url,o)=>{
   assert.equal(o.followRedirects,false); assert.equal(o.headers['X-Dev-Mail-Key'],undefined);
   const path=new URL(url).pathname; const h=o.headers;
   const n=h['X-Dev-Mail-Nonce']; assert.match(n,/^[a-f0-9]{32}$/); assert(!nonces.has(n));nonces.add(n);
   const canonical=['v1','POST',path,h['X-Dev-Mail-Timestamp'],n,o.payload].join('\n');
   assert.equal(h['X-Dev-Mail-Signature'],crypto.createHmac('sha256',props.INTAKE_MAIL_PULL_KEY).update(canonical).digest('hex'));
   let status=200,reply;
   if(path.endsWith('/ack')){acks++;ack=JSON.parse(o.payload).outcome;reply={ok:true};if(mode==='lost ack'&&acks===1)status=503;}
   else {claims++;reply={id:'test',to:mode==='wrong recipient'?'other@example.com':props.VIDEO_DEV_STUDENT_EMAIL,subject:'test',body:'test'};if(mode==='lost claim')status=503;}
   return {getResponseCode:()=>status,getContentText:()=>JSON.stringify(reply)};
 }}};
 return {run:()=>vm.runInNewContext(src+'\ndeliverDevelopmentMail()',context),stats:()=>({claims,sends,acks,ack}),props};
}
for(const mode of ['send','wrong recipient','uncertain','wrong owner','disabled','quota','locked','lost claim','lost ack']){
 test(mode,()=>{
 const h=harness(mode);
 if(['wrong owner','lost claim','lost ack'].includes(mode))assert.throws(h.run);else h.run();
 if(mode==='lost ack'){
   assert(h.props.VIDEO_DEV_MAIL_PENDING_RECEIPT);h.run();
   assert.deepEqual(h.stats(),{claims:1,sends:1,acks:2,ack:'sent'});
   assert.equal(h.props.VIDEO_DEV_MAIL_PENDING_RECEIPT,undefined);return;
 }
 const s=h.stats(); assert.equal(s.sends,['send','uncertain'].includes(mode)?1:0);
 if(['wrong owner','disabled','quota','locked'].includes(mode)){assert.equal(s.claims,0);assert.equal(s.acks,0);}
 else if(mode==='lost claim'){assert.equal(s.claims,1);assert.equal(s.acks,0);}
 else {assert.equal(s.acks,1);assert.equal(s.ack,mode==='send'?'sent':'review');}
 });
}
