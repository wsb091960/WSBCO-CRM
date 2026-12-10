import pytest
from app.intake.mail_signing import signature, verify
K='k'*32
T='1234567890'
N='a'*32
B=b'{"outcome":"sent"}'
S=signature(K,'ack',T,N,B)

def test_valid():
    assert verify(K,'ack',T,N,B,S,now=int(T))

@pytest.mark.parametrize('key,action,timestamp,nonce,body,supplied,now',[
 ('x'*32,'ack',T,N,B,S,int(T)),
 (K,'claim',T,N,B,S,int(T)),
 (K,'ack',T,N,b'{}',S,int(T)),
 (K,'ack',T,'b'*32,B,S,int(T)),
 (K,'ack',T,N,B,S,int(T)+121),
 (K,'ack',T,N,B,S,int(T)-121),
 (K,'ack','bad',N,B,S,int(T)),
 (K,'ack',T,'bad',B,S,int(T)),
 (K,'ack',T,N,B,None,int(T)),
 ('short','ack',T,N,B,S,int(T)),
 (K,'ack',T,N,B,'0'*64,int(T)),
])
def test_reject(key,action,timestamp,nonce,body,supplied,now):
    assert not verify(key,action,timestamp,nonce,body,supplied,now)

from sqlalchemy import create_engine
from sqlalchemy.orm import declarative_base, Session
from app.intake.mail_signing import nonce_model, consume_nonce


def test_nonce_persisted_across_connections(tmp_path):
    engine=create_engine('sqlite:///'+str(tmp_path/'nonce.db'))
    Base=declarative_base(); Nonce=nonce_model(Base); Base.metadata.create_all(engine)
    with Session(engine) as db:
        assert consume_nonce(db,Nonce,N,T,int(T))
    with Session(engine) as db:
        assert not consume_nonce(db,Nonce,N,T,int(T)+120)
        assert consume_nonce(db,Nonce,'b'*32,str(int(T)+122),int(T)+122)
        assert db.get(Nonce,N) is None
    engine.dispose()


def test_concurrent_nonce(tmp_path):
    from concurrent.futures import ThreadPoolExecutor
    engine=create_engine('sqlite:///'+str(tmp_path/'race.db'))
    Base=declarative_base(); Nonce=nonce_model(Base); Base.metadata.create_all(engine)
    def run(_):
        with Session(engine) as db:
            return consume_nonce(db,Nonce,N,T,int(T))
    with ThreadPoolExecutor(max_workers=4) as pool:
        assert sum(pool.map(run,range(8))) == 1
    engine.dispose()


def test_signed_gate(tmp_path, monkeypatch):
    import json, time, uuid
    from fastapi import FastAPI, Depends
    from fastapi.testclient import TestClient
    from app.intake.mail_signing import build_signed_gate
    engine=create_engine('sqlite:///'+str(tmp_path/'gate.db'),connect_args={'check_same_thread':False})
    Base=declarative_base()
    def get_db():
        with Session(engine) as db:
            yield db
    gate=build_signed_gate(Base,get_db); Base.metadata.create_all(engine)
    for k,v in dict(RENDER_SERVICE_NAME='wsbco-crm-golf-dev',GOLF_INTAKE_DEV='1',
                    INTAKE_TEST_DELIVERY='0',INTAKE_MAIL_PULL='1',INTAKE_MAIL_PULL_KEY=K,
                    GOLF_INTAKE_SYNC_KEY='x'*32,INTAKE_TEST_STUDENT='student@example.com',
                    INTAKE_TEST_COACH='coach@example.com').items():
        monkeypatch.setenv(k,v)
    app=FastAPI(); calls=[]
    @app.post('/golf/dev-mail/claim', dependencies=[Depends(gate)])
    def claim():
        calls.append('claim'); return {}
    @app.post('/golf/dev-mail/ack', dependencies=[Depends(gate)])
    def ack(payload:dict):
        calls.append(payload); return {'ok':True}
    def headers(action,body):
        t=str(int(time.time())); n=uuid.uuid4().hex
        return {'X-Dev-Mail-Timestamp':t,'X-Dev-Mail-Nonce':n,
                'X-Dev-Mail-Signature':signature(K,action,t,n,body),'Content-Type':'application/json'}
    client=TestClient(app); base='/golf/dev-mail/'
    h=headers('claim',b'{}')
    assert client.post(base+'claim',content=b'{}',headers=h).status_code==200
    assert client.post(base+'claim',content=b'{}',headers=h).status_code==409
    assert client.post(base+'claim',content=b'{}',headers={'X-Dev-Mail-Key':K}).status_code==403
    assert client.post(base+'ack',content=b'{}',headers=headers('claim',b'{}')).status_code==403
    assert client.post(base+'ack',content=b'{"x":1}',headers=headers('ack',b'{}')).status_code==403
    assert client.post(base+'ack',content=b'{}',headers=headers('ack',b'{}')).status_code==200
    monkeypatch.setenv('INTAKE_TEST_DELIVERY','1')
    assert client.post(base+'claim',content=b'{}',headers=headers('claim',b'{}')).status_code==404
    monkeypatch.setenv('INTAKE_TEST_DELIVERY','0'); monkeypatch.setenv('RENDER_SERVICE_NAME','WSBCO-CRM')
    assert client.post(base+'claim',content=b'{}',headers=headers('claim',b'{}')).status_code==404
    assert calls==['claim',{}]
    engine.dispose()
