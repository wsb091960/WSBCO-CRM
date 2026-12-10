"""Run standalone with PYTHONPATH=. and no live credentials."""
import json, os, secrets, tempfile, time, uuid
from unittest.mock import patch
from fastapi import FastAPI
from fastapi.testclient import TestClient

with tempfile.TemporaryDirectory() as tmp:
    key = secrets.token_hex(32)
    os.environ.update(CRM_DATA_DIR=tmp, GOLF_INTAKE_DEV="1", GOLF_FORM_WEBHOOK_KEY=secrets.token_hex(32),
        RENDER_SERVICE_NAME="wsbco-crm-golf-dev", INTAKE_TEST_DELIVERY="0", INTAKE_MAIL_PULL_KEY=key,
        GOLF_INTAKE_SYNC_KEY=secrets.token_hex(32), INTAKE_TEST_STUDENT="user@example.com",
        INTAKE_TEST_COACH="coach@example.com")
    from app.intake import campaign as c
    from app.intake.mail_signing import signature
    from app.database import engine
    from app.auth import OwnerAuthMiddleware
    c.Base.metadata.create_all(engine)
    app=FastAPI()
    app.add_middleware(OwnerAuthMiddleware)
    app.include_router(c.router)
    client=TestClient(app)
    claim="/golf/dev-mail/claim"
    ack="/golf/dev-mail/ack"
    def signed(path, payload=None):
        body=json.dumps(payload or {},separators=(",", ":")).encode()
        t=str(int(time.time())); nonce=uuid.uuid4().hex
        return body,{"Content-Type":"application/json", "X-Dev-Mail-Timestamp":t,
                     "X-Dev-Mail-Nonce":nonce, "X-Dev-Mail-Signature":signature(key,path.rsplit("/",1)[-1],t,nonce,body)}
    def post(path,payload=None):
        body,h=signed(path,payload)
        return client.post(path,content=body,headers=h)
    os.environ["INTAKE_MAIL_PULL"]="0"
    assert post(claim).status_code==404
    os.environ["INTAKE_MAIL_PULL"]="1"
    assert client.post(claim).status_code==403
    assert client.post(claim,headers={"X-Dev-Mail-Key":"wrong"}).status_code==403
    answers={"Your name":"Test Golfer","Phone number":"5415550144","Email address":"user@example.com",
        "Lesson type":"Free video golf lesson","Lesson consent":"I agree"}
    assert client.post("/golf/video-form", json={"response_id":"synthetic","answers":answers},
        headers={"X-Golf-Form-Key":os.environ["GOLF_FORM_WEBHOOK_KEY"]}).status_code==201
    original=c.tick
    def fake(action, payload):
        return {"url":c.ORIGIN+"/learn/upload#token=synthetic","expires_at":time.time()+3600}
    with patch.object(c,"tick",lambda send, coach: original(send,coach,call=fake)):
        body,h=signed(claim)
        first=client.post(claim,content=body,headers=h)
        assert first.status_code==200 and first.headers["cache-control"]=="no-store"
        assert client.post(claim,content=body,headers=h).status_code==409
        jobs=[first.json()]
        for _ in range(1):
            reply=post(claim)
            assert reply.headers["cache-control"]=="no-store"
            jobs.append(reply.json())
        assert {j["to"] for j in jobs}=={"user@example.com","coach@example.com"}
        assert post(claim).json()=={}
        for job in jobs:
            payload={"id":job["id"],"outcome":"sent"}
            assert client.post(ack,json=payload).status_code==403
            for _ in range(2):
                assert post(ack,payload).status_code==200
            assert post(ack,dict(payload,outcome="review")).status_code==409
    print("PASS development mail pickup")
