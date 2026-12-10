const test=require('node:test'),assert=require('node:assert/strict'),vm=require('node:vm');
const src=require('fs').readFileSync('google_form/DevelopmentMail.gs','utf8');
for(const mode of ['send','wrong recipient','uncertain','wrong owner','disabled','quota']){
 test(mode,()=>{
 const props={INTAKE_MAIL_PULL:mode==='disabled'?'0':'1',INTAKE_MAIL_PULL_KEY:'x'.repeat(40),
 VIDEO_DEV_MAIL_OWNER:'owner@example.com',VIDEO_DEV_STUDENT_EMAIL:'test@example.com',VIDEO_DEV_COACH_EMAIL:'coach@example.com'};
 let calls=0,sends=0,ack;
 const context={PropertiesService:{getScriptProperties:()=>({getProperty:k=>props[k]})},
 Session:{getEffectiveUser:()=>({getEmail:()=>mode==='wrong owner'?'other@example.com':props.VIDEO_DEV_MAIL_OWNER})},
 LockService:{getScriptLock:()=>({tryLock:()=>true,releaseLock:()=>{}})},
 MailApp:{getRemainingDailyQuota:()=>mode==='quota'?0:1,sendEmail:()=>{sends++;if(mode==='uncertain')throw Error()}},
 UrlFetchApp:{fetch:(url,o)=>{calls++;assert.equal(o.followRedirects,false);
 if(url.endsWith('/ack'))ack=JSON.parse(o.payload).outcome;
 return {getResponseCode:()=>200,getContentText:()=>JSON.stringify({id:'test',to:mode==='wrong recipient'?'other@example.com':props.VIDEO_DEV_STUDENT_EMAIL})}}}};
 const run=()=>vm.runInNewContext(src+'\ndeliverDevelopmentMail()',context);
 if(mode==='wrong owner')assert.throws(run,/configuration/);else run();
 assert.equal(sends,['send','uncertain'].includes(mode)?1:0);
 if(['wrong owner','disabled','quota'].includes(mode))assert.equal(calls,0);
 else assert.equal(ack,mode==='send'?'sent':'review');
 });
}
