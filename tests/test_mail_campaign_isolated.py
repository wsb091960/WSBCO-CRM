"""Real campaign and queue; isolated host tables and simulated Coach/MailApp."""
import importlib
import json
import secrets
import sys
import time
import types
import uuid
from concurrent.futures import ThreadPoolExecutor
import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
from sqlalchemy import Column, Integer, String, create_engine
from sqlalchemy.orm import DeclarativeBase, sessionmaker
from app.intake.mail_signing import signature


@pytest.fixture
def campaign(tmp_path, monkeypatch):
    class Base(DeclarativeBase): pass
    class Lead(Base):
        __tablename__='leads'
        id=Column(Integer,primary_key=True)
        first_name=Column(String); last_name=Column(String); email=Column(String); phone=Column(String)
        lead_source=Column(String); status=Column(String); notes=Column(String)
    class GolfProfile(Base):
        __tablename__='golf_profiles'
        id=Column(Integer,primary_key=True); lead_id=Column(Integer,unique=True); program=Column(String); goal=Column(String)
    class GolfInquiryReceipt(Base):
        __tablename__='golf_inquiry_receipts'
        submission_id=Column(String,primary_key=True); lead_id=Column(Integer)
    engine=create_engine('sqlite:///'+str(tmp_path/'crm.db'),connect_args={'check_same_thread':False})
    SessionLocal=sessionmaker(bind=engine,autoflush=False)
    def get_db():
        with SessionLocal() as db: yield db
    key=secrets.token_hex(32); form_key=secrets.token_hex(32)
    config=dict(RENDER_SERVICE_NAME='wsbco-crm-golf-dev',GOLF_INTAKE_DEV='1',
                INTAKE_TEST_DELIVERY='0',INTAKE_MAIL_PULL='1',INTAKE_MAIL_PULL_KEY=key,
                GOLF_INTAKE_SYNC_KEY='x'*32,INTAKE_TEST_STUDENT='user@example.com',
                INTAKE_TEST_COACH='coach@example.com',GOLF_FORM_WEBHOOK_KEY=form_key)
    for k,v in config.items(): monkeypatch.setenv(k,v)
    def require_key(value,expected_env):
        if expected_env!='GOLF_FORM_WEBHOOK_KEY' or not value or not secrets.compare_digest(value,form_key):
            raise HTTPException(403)
    host=types.ModuleType('app.golf_integration')
    for name,value in dict(Base=Base,Lead=Lead,GolfProfile=GolfProfile,GolfInquiryReceipt=GolfInquiryReceipt,
                           get_db=get_db,require_key=require_key).items(): setattr(host,name,value)
    database=types.ModuleType('app.database'); database.SessionLocal=SessionLocal
    monkeypatch.setitem(sys.modules,'app.golf_integration',host)
    monkeypatch.setitem(sys.modules,'app.database',database)
    # A fresh isolated import against the fixture metadata, never a live CRM database.
    monkeypatch.delitem(sys.modules,'app.intake.campaign',raising=False)
    c=importlib.import_module('app.intake.campaign'); Base.metadata.create_all(engine)
    app=FastAPI(); app.include_router(c.router)
    calls=[]
    def fake(action,payload):
        calls.append((action,payload))
        if action=='lessons':
            assert payload['email']=='user@example.com'
            return {'url':c.ORIGIN+'/learn/upload#token=synthetic','expires_at':time.time()+3600}
        return {'verified':[],'submitted':False,'expires_at':time.time()+3600,'access':'unused'}
    original=c.tick
    monkeypatch.setattr(c,'tick',lambda send,coach: original(send,coach,call=fake))
    client=TestClient(app)
    def register(email='user@example.com',submission='test'):
        answers={'Your name':'Test Golfer','Phone number':'5415550144','Email address':email,
                 'Lesson type':'Free video golf lesson','Lesson consent':'I agree'}
        res=client.post('/golf/video-form',json={'response_id':submission,'answers':answers},
                        headers={'X-Golf-Form-Key':form_key})
        assert res.status_code==201,res.text
        return res.json()
    def signed(action,payload=None):
        body=json.dumps(payload or {},separators=(',',':')).encode(); t=str(int(time.time())); n=uuid.uuid4().hex
        return body,{'Content-Type':'application/json','X-Dev-Mail-Timestamp':t,'X-Dev-Mail-Nonce':n,
                     'X-Dev-Mail-Signature':signature(key,action,t,n,body)}
    def post(action,payload=None):
        body,h=signed(action,payload)
        return client.post('/golf/dev-mail/'+action,content=body,headers=h)
    yield types.SimpleNamespace(c=c,client=client,register=register,post=post,signed=signed,calls=calls,Session=SessionLocal,original_tick=original)
    sys.modules.pop('app.intake.campaign',None)
    engine.dispose()


def test_persistent_claim_ack_and_recipient_scope(campaign):
    f=campaign; approved=f.register(); other=f.register('other@example.com','other')
    # Neither duplicate registration nor replay of a signed claim creates a new job.
    assert f.register()['already_saved']
    body,h=f.signed('claim'); path='/golf/dev-mail/claim'
    first=f.client.post(path,content=body,headers=h); assert first.status_code==200
    assert first.headers['cache-control']=='no-store'
    assert f.client.post(path,content=body,headers=h).status_code==409
    second=f.post('claim'); assert second.status_code==200
    jobs=[first.json(),second.json()]; assert {j['to'] for j in jobs}=={'user@example.com','coach@example.com'}
    assert len({j['id'] for j in jobs})==2
    assert f.post('claim').json()=={}
    with f.Session() as db:
        rows=db.query(f.c.Job).all(); assert len(rows)==4
        assert all(j.state=='awaiting_ack' for j in rows if j.lesson_id==approved['crm_lesson_id'])
        assert all(j.state=='pending' and j.attempts==0 for j in rows if j.lesson_id==other['crm_lesson_id'])
        # Even a held job from a non-approved registration may not be acknowledged.
        unrelated=next(j for j in rows if j.lesson_id==other['crm_lesson_id']); unrelated.state='awaiting_ack'; jid=unrelated.id; db.commit()
    assert f.post('ack',{'id':jid,'outcome':'sent'}).status_code==409
    for job in jobs:
        payload={'id':job['id'],'outcome':'sent'}
        assert f.post('ack',payload).status_code==200
        assert f.post('ack',payload).status_code==200
        assert f.post('ack',dict(payload,outcome='review')).status_code==409
    assert f.post('claim').json()=={}
    with f.Session() as db:
        assert all(j.state=='sent' and j.attempts==1 for j in db.query(f.c.Job).filter_by(lesson_id=approved['crm_lesson_id']))
        assert db.get(f.c.Job,jid).state=='awaiting_ack'
    assert all(p.get('lesson_id')!=other['crm_lesson_id'] for _,p in f.calls)


def test_lost_claim_or_uncertain_delivery_never_released_again(campaign):
    f=campaign; f.register(); first=f.post('claim').json(); second=f.post('claim').json()
    assert first['id']!=second['id']; assert f.post('claim').json()=={}
    assert f.post('ack',{'id':first['id'],'outcome':'review'}).status_code==200
    assert f.post('claim').json()=={}
    with f.Session() as db:
        assert db.get(f.c.Job,first['id']).state=='review'
        assert db.get(f.c.Job,second['id']).state=='awaiting_ack'


def test_concurrent_signed_claims_do_not_release_job_twice(campaign):
    f=campaign; f.register()
    with ThreadPoolExecutor(max_workers=4) as pool:
        replies=list(pool.map(lambda _:f.post('claim'),range(4)))
    assert all(r.status_code==200 for r in replies)
    ids=[r.json()['id'] for r in replies if r.json()]
    assert len(ids)==len(set(ids))
    while True:
        job=f.post('claim').json()
        if not job: break
        ids.append(job['id'])
    assert len(ids)==len(set(ids))==2


def test_nonapproved_prior_sent_lesson_not_scanned(campaign):
    from datetime import datetime, timezone, timedelta
    f=campaign; other=f.register('other@example.com','other')
    with f.Session() as db:
        lesson=db.get(f.c.Lesson,other['crm_lesson_id'])
        lesson.created_at=datetime.now(timezone.utc)-timedelta(days=4)
        for j in db.query(f.c.Job).filter_by(lesson_id=lesson.id):
            if j.kind=='student': j.state='sent'
        db.commit()
    assert f.post('claim').json()=={}
    assert f.calls==[]
    with f.Session() as db:
        assert db.query(f.c.Job).filter_by(lesson_id=other['crm_lesson_id']).count()==2
