"""Run with PYTHONPATH=. python tests/intake_acceptance.py /path/to/Golf-Coach"""
import os, sys, tempfile, subprocess, json, time, secrets
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from fastapi import FastAPI
from fastapi.testclient import TestClient

def main(coach):
    with tempfile.TemporaryDirectory() as tmp:
        os.environ.update(CRM_DATA_DIR=tmp,GOLF_INTAKE_DEV="1",GOLF_FORM_WEBHOOK_KEY=secrets.token_hex(32))
        from app.intake import campaign as c
        from app.database import engine, SessionLocal
        from app.auth import OwnerAuthMiddleware
        from app.intake.worker import Worker, deliver
        from unittest.mock import patch
        from threading import Event
        from app.intake.email_queue import NotAccepted
        from app.intake.reminders import DAY
        c.Base.metadata.create_all(engine)
        app=FastAPI()
        app.add_middleware(OwnerAuthMiddleware)
        app.include_router(c.router)
        client=TestClient(app)
        data={"Your name":"Test Golfer","Phone number":"5415550144","Email address (optional)":"USER@example.com","Lesson type":"Free video golf lesson"}
        for invalid in (data,dict(data,**{"Lesson consent":"I agree","Email address (optional)":""})):
            try:c.map_response("reject",invalid)
            except ValueError:pass
            else:raise AssertionError("Missing consent/email accepted")
        data["Lesson consent"]="I agree"
        payload=c.map_response("synthetic-1",data).model_dump()
        path="/golf/registrations"
        assert client.post(path,json=payload).status_code==403
        def form(answers):
            return client.post("/golf/video-form",json={"response_id":"synthetic-1","answers":answers},headers={"X-Golf-Form-Key":os.environ["GOLF_FORM_WEBHOOK_KEY"]})
        assert form(dict(data,**{"Lesson consent":""})).status_code==422
        assert form(dict(data,**{"Lesson type":"In-person private lesson"})).status_code==422
        required = dict(data)
        required["Email address"] = required.pop("Email address (optional)")
        assert form(dict(required, **{"Email address":""})).status_code==422
        assert form(dict(required, **{"Email address (optional)":"other@example.com"})).status_code==422
        assert form(dict(required, **{"Lesson consent":"No"})).status_code==422
        def post(p):
            return client.post(path,json=p,headers={"X-Golf-Form-Key":os.environ["GOLF_FORM_WEBHOOK_KEY"]})
        assert post(dict(payload,lesson_consent=1)).status_code==422
        with ThreadPoolExecutor(4) as pool:
            replies=list(pool.map(form,[required]*4))
        assert all(r.status_code==201 for r in replies)
        assert sum(not r.json()["already_saved"] for r in replies)==1
        assert form(data).json()["already_saved"]
        assert post(dict(payload,first_name="Changed")).status_code==409
        with SessionLocal() as db:
            assert db.query(c.Lead).count()==db.query(c.GolfProfile).count()==db.query(c.Lesson).count()==1
            assert db.query(c.Job).count()==2
        engine.dispose()
        now=time.time()
        with subprocess.Popen([sys.executable,"-m","scripts.intake_acceptance","--bridge"],cwd=coach,
                stdin=subprocess.PIPE,stdout=subprocess.PIPE,text=True) as child:
            def call(action,data):
                print(json.dumps([action,data]),file=child.stdin,flush=True)
                return json.loads(child.stdout.readline())
            mail=[]
            def send(*msg):mail.append(msg)
            def retry(*msg):raise NotAccepted()
            def tick(at,delivery=send):return c.tick(delivery,"coach@example.com",at,call)
            try:
                assert tick(now,retry)=="pending"
                engine.dispose()
                assert tick(now)=="sent" and tick(now) is None
                assert tick(now+121)=="sent" and len(mail)==2
                assert tick(now+DAY*3-2) is None
                done=Event()
                def scheduled():
                    assert tick(now+DAY*3+2)=="sent"
                    done.set()
                worker=Worker(scheduled)
                worker.thread.start()
                assert done.wait(10)
                worker.close()
                assert tick(now+DAY*3+3) is None
                student=next(m for m in mail if m[1]=="Your free video golf lesson")
                assert student[0]=="user@example.com" and "face-on" in student[2] and "500 MB" in student[2]
                with patch.dict(os.environ,INTAKE_TEST_STUDENT="user@example.com",INTAKE_TEST_COACH="coach@example.com",INTAKE_SMTP_USER="test@example.com",INTAKE_SMTP_PASSWORD="test",INTAKE_SMTP_HOST="smtp.example.com"), patch("smtplib.SMTP_SSL") as smtp:
                    deliver(*student)
                    msg=smtp.return_value.__enter__.return_value.send_message.call_args.args[0]
                    assert msg["To"]==student[0] and msg.get_content().strip()==student[2].strip()
                link=student[2].split("link: ")[1].splitlines()[0]
                assert link in mail[-1][2] and link.startswith(c.ORIGIN+"/learn/upload#token=")
                assert call("submit",{"url":link})["ok"]
                assert tick(now+DAY*3+5)=="sent" and tick(now+DAY*4) is None
                assert len(mail)==4 and len({m[3] for m in mail})==4
                assert mail[-1][1]=="Swing videos ready for review"
                assert all("#token=" not in m[2] for m in mail if m[0]=="coach@example.com")
                with SessionLocal() as db:
                    assert db.query(c.Job).filter_by(state="sent").count()==4
                    assert db.query(c.Lesson).one().status=="submitted"
                with ThreadPoolExecutor(4) as pool:
                    new=list(pool.map(post,[dict(payload,submission_id=str(i),email="another@example.com") for i in range(4)]))
                assert len({r.json()["crm_contact_id"] for r in new})==1
                assert len({r.json()["crm_lesson_id"] for r in new})==4
                print("PASS CRM to Coach: authentication, real models, concurrency, queue reopen, retry, day 3, single delivery capture, submission and notification")
            finally:
                child.stdin.close()
                assert child.wait(timeout=15)==0
if __name__=="__main__":main(Path(sys.argv[1]).resolve())
