"""Fault injection against the real queue with disposable persistent SQLite."""
import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session, declarative_base
from app.intake import email_queue as q
from app.intake.lesson_registration import models
from app.intake.registration_contract import Registration


@pytest.fixture
def store(tmp_path):
    path=tmp_path/'queue.sqlite'
    engine=create_engine('sqlite:///'+str(path))
    Base=declarative_base(); Job=q.models(Base); Lesson=models(Base)
    Base.metadata.create_all(engine)
    p=Registration(submission_id='s',first_name='Test',last_name='Golfer',email='student@example.com',lesson_type='Free video golf lesson',lesson_consent=True,consent_version='v1')
    with Session(engine) as db:
        db.add(Lesson(id='lesson',submission_id='s',lead_id=1,fingerprint='f',registration=p.model_dump_json()))
        db.commit()
    yield engine,Job,Lesson,path
    engine.dispose()


def test_repeat_enqueue_in_same_transaction(store):
    engine,Job,_,_=store
    with Session(engine,autoflush=False) as db:
        q.enqueue(db,Job,'lesson'); q.enqueue(db,Job,'lesson'); db.commit()
        assert db.query(Job).count()==2


def test_concurrent_enqueue(store):
    from concurrent.futures import ThreadPoolExecutor
    engine,Job,_,_=store
    def run(_):
        with Session(engine,autoflush=False) as db:
            q.enqueue(db,Job,'lesson'); db.commit()
    with ThreadPoolExecutor(max_workers=4) as pool:
        list(pool.map(run,range(8)))
    with Session(engine) as db:
        assert db.query(Job).count()==2


def test_rollback(store):
    engine,Job,_,_=store
    with Session(engine) as db:
        q.enqueue(db,Job,'lesson'); db.rollback()
        assert db.query(Job).count()==0


def provision(*_):
    return dict(url=q.ORIGIN+'/learn/upload#token=synthetic',expires_at=999999)


@pytest.mark.parametrize('failure,state',[(SystemExit,'sending'),(q.AwaitingReceipt,'awaiting_ack'),(TimeoutError,'review')])
def test_interruption_survives_reopen(store,failure,state):
    engine,Job,Lesson,path=store
    with Session(engine) as db:
        q.enqueue(db,Job,'lesson'); db.commit()
    called=[]
    def send(*args):
        called.append(args[3]); raise failure()
    with Session(engine) as db:
        if failure is SystemExit:
            with pytest.raises(SystemExit): q.process(db,Job,Lesson,provision,send,'coach@example.com',1)
        else:
            assert q.process(db,Job,Lesson,provision,send,'coach@example.com',1)==state
    engine.dispose(); reopened=create_engine('sqlite:///'+str(path))
    with Session(reopened) as db:
        assert db.get(Job,called[0]).state==state
        assert q.process(db,Job,Lesson,provision,lambda *a:called.append(a[3]),'coach@example.com',2)=='sent'
        assert q.process(db,Job,Lesson,provision,lambda *a:called.append(a[3]),'coach@example.com',9999) is None
        assert len(called)==len(set(called))==2
    reopened.dispose()


def test_definite_rejection_backoff_and_cap(store):
    engine,Job,Lesson,_=store
    with Session(engine) as db:
        q.enqueue(db,Job,'lesson'); db.commit()
        job=db.query(Job).filter_by(kind='coach').one(); job.state='sent'; db.commit()
        now=1
        def reject(*_): raise q.NotAccepted()
        for attempt in range(1,6):
            assert q.process(db,Job,Lesson,provision,reject,'coach@example.com',now)==('pending' if attempt<5 else 'review')
            job=db.query(Job).filter_by(kind='student').one(); assert job.attempts==attempt
            assert q.process(db,Job,Lesson,provision,reject,'coach@example.com',now) is None
            now=job.due
        assert q.process(db,Job,Lesson,provision,reject,'coach@example.com',now+1000) is None
