"""Cross-app test using isolated host fixtures, real CRM and Coach intake routes."""
import io
import time
from urllib.parse import urlsplit
from test_coach_isolated import portal
from test_mail_campaign_isolated import campaign


def test_signed_registration_through_completion(portal, campaign, monkeypatch):
    f, g = campaign, portal
    g.now[0] = time.time()
    monkeypatch.setenv('GOLF_INTAKE_SYNC_KEY',g.auth['X-Intake-Key'])
    calls=[]
    class InProcessOpener:
        def open(self, request, timeout):
            url=urlsplit(request.full_url)
            assert url.scheme=='https' and url.netloc==urlsplit(f.c.ORIGIN).netloc
            assert timeout==25 and request.get_method()=='POST'
            calls.append(url.path)
            response=g.c.post(url.path,content=request.data,headers=dict(request.header_items()))
            response.raise_for_status()
            return io.BytesIO(response.content)
    def opener(handler):
        assert handler is f.c.NoRedirect
        return InProcessOpener()
    monkeypatch.setattr(f.c,'build_opener',opener)
    clock=[g.now[0]]
    monkeypatch.setattr(f.c,'tick',lambda send,coach: f.original_tick(send,coach,now=clock[0],call=f.c.coach_request))
    registration=f.register(); assert f.register()['already_saved']
    lesson_id=registration['crm_lesson_id']; contact_id=registration['crm_contact_id']
    def claim():
        reply=f.post('claim'); assert reply.status_code==200; return reply.json()
    def ack(job):
        payload={'id':job['id'],'outcome':'sent'}
        assert f.post('ack',payload).status_code==200
        assert f.post('ack',payload).status_code==200
    jobs=[claim(),claim()]; assert {j['to'] for j in jobs}=={'user@example.com','coach@example.com'}
    for j in jobs: ack(j)
    assert claim()=={}
    student=next(j for j in jobs if j['to']=='user@example.com')
    assert all('#token=' not in j['body'] for j in jobs if j['to']=='coach@example.com')
    link=student['body'].split('link: ')[1].splitlines()[0]
    assert link.startswith(f.c.ORIGIN+'/learn/upload#token=')
    status=lambda:g.status({'lesson_id':lesson_id}).json()
    assert status()['stage']=='awaiting_video'
    with g.SessionLocal() as db:
        assert db.query(g.Student).count()==db.query(g.CoachingSession).count()==1
        assert db.get(g.CRMStudentLink,contact_id).student_id==db.query(g.Student).one().id
    # Time-based reminder should contain the existing invitation, not create a second grant.
    from app.intake.reminders import DAY
    clock[0]+=3*DAY+10; g.now[0]=clock[0]
    reminder=claim(); assert reminder['to']=='user@example.com' and link in reminder['body']; ack(reminder)
    assert claim()=={}
    assert g.redeem({'url':link}).status_code==200
    assert g.redeem({'url':link}).status_code==410
    assert g.c.post('/learn/submit').status_code==409
    for slot in sorted(g.p.SLOTS): assert g.put(slot).status_code==200
    assert g.put().json()['duplicate'] is True
    assert g.c.post('/learn/submit').status_code==200
    assert status()['stage']=='video_received'
    with g.SessionLocal() as db:
        vids=db.query(g.SessionVideo).all(); assert len(vids)==4
        assert all(v.student_id==db.query(g.Student).one().id and v.session_id==status()['session_id'] for v in vids)
        assert db.query(g.SwingAnalysis).count()==4
    notice=claim(); assert notice['to']=='coach@example.com' and notice['subject']=='Swing videos ready for review'; ack(notice)
    assert claim()=={}
    path='/coach/intake/'+lesson_id+'/'
    assert g.c.post(path+'under_review').status_code in (401,403)
    h={'x-test-owner':'yes'}
    assert g.c.post(path+'completed',headers=h).status_code==409
    assert g.c.post(path+'under_review',headers=h).status_code==303
    assert status()['stage']=='under_review'
    assert g.c.post(path+'completed',headers=h).status_code==303
    assert status()['stage']=='completed'
    assert claim()=={}
    with f.Session() as db:
        assert db.get(f.c.Lesson,lesson_id).status=='submitted'
        assert db.query(f.c.Job).filter_by(state='sent').count()==4
        assert db.query(f.c.Job).count()==4
    assert '/integrations/crm/lessons' in calls and '/integrations/crm/lesson-status' in calls
