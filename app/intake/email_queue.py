"""Development outbox: no credentials or invitation URLs persisted in queue."""
import json, uuid
from sqlalchemy import Column, String, Integer, Float, UniqueConstraint, select, update
from sqlalchemy.dialects.sqlite import insert
from .registration_contract import Registration, approved_student_filter
ORIGIN = 'https://golf-coach-pr31-r2-dev.onrender.com'
from .reminders import eligible

class AwaitingReceipt(Exception):
    """A pull transport must acknowledge delivery separately."""

class NotAccepted(Exception):
    """Transport guarantees message was not accepted; safe to retry."""

def models(Base):
    class EmailJob(Base):
        __tablename__='golf_email_outbox'
        id=Column(String(36),primary_key=True)
        lesson_id=Column(String(36),nullable=False)
        kind=Column(String(20),nullable=False)
        state=Column(String(20),nullable=False,default='pending')
        attempts=Column(Integer,nullable=False,default=0)
        due=Column(Float,nullable=False,default=0)
        __table_args__=(UniqueConstraint('lesson_id','kind'),)
    return EmailJob

def enqueue(db, Job, lesson_id):
    # Atomic idempotent insert, including repeated calls before commit with autoflush off.
    for kind in ('student','coach'):
        db.execute(insert(Job).values(id=str(uuid.uuid4()), lesson_id=lesson_id,
            kind=kind, state='pending', attempts=0, due=0)
            .on_conflict_do_nothing(index_elements=['lesson_id','kind']))

def process(db, Job, Lesson, provision, send, coach_email, now, status_for=None, test_student=None):
    """Claim one job durably. Interrupted/ambiguous sends stay held, never auto-replayed."""
    if not coach_email or '\n' in coach_email or '\r' in coach_email: raise ValueError('Coach email required')
    query=select(Job).where(Job.state=='pending',Job.due<=now)
    if test_student is not None:
        query=query.join(Lesson,Lesson.id==Job.lesson_id).where(approved_student_filter(Lesson,test_student))
    job=db.scalar(query.order_by(Job.due,Job.id).limit(1))
    if job is None: return None
    jid=job.id
    changed=db.execute(update(Job).where(Job.id==jid,Job.state=='pending',Job.due<=now).values(state='sending',attempts=Job.attempts+1)).rowcount
    db.commit()
    if not changed: return None
    job=db.get(Job,jid)
    try:
        lesson=db.get(Lesson,job.lesson_id)
        if not lesson: raise ValueError('Missing lesson')
        p=Registration.model_validate_json(lesson.registration)
        if job.kind=='student':
            invitation=provision(lesson.id,'registration')
            url=invitation['url']
            if not url.startswith(ORIGIN+'/learn/upload#token=') or invitation['expires_at']<=now: raise ValueError('Invalid invitation')
            recipient=p.email; subject='Your free video golf lesson'
            body=(f'Hello {p.first_name},\n\nYour {p.lesson_type} registration is confirmed.\n'
                  'Record two face-on and two down-the-line clips, 5–15 seconds each. Use 1080p, preferably 120 fps (60 or 240 fps also accepted), MP4 or MOV, maximum 500 MB each and 2 GB total. Keep original files.\n\n'
                  f'Open your private upload link: {url}\nThis invitation expires seven days after issue. Keep the link private.\n')
        elif job.kind=='reminder':
            if status_for is None: raise ValueError('Coach status required')
            status=status_for(lesson.id)
            if lesson.status!='registered' or not eligible(status,now):
                job.state='suppressed'; db.commit(); return 'suppressed'
            recipient=p.email; subject='Reminder: your free video golf lesson'
            body=(f'Hello {p.first_name},\n\nWe are still waiting for your golf swing videos. '
                  'Please submit two face-on and two down-the-line clips. '
                  'If you already opened your upload invitation, return to the same browser and upload page. '
                  'Contact your coach if you need a replacement link.\n')
            if status.access=='unused':
                invitation=provision(lesson.id,'registration')
                url=invitation['url']
                if not url.startswith(ORIGIN+'/learn/upload#token=') or invitation['expires_at']<=now: raise ValueError('Invalid invitation')
                body+=f'Your existing private upload link: {url}\n'
        elif job.kind=='uploaded':
            recipient=coach_email; subject='Swing videos ready for review'
            body=f'{p.first_name} {p.last_name} submitted four videos. CRM contact {lesson.lead_id}, lesson {lesson.id}.'
        elif job.kind=='coach':
            recipient=coach_email; subject='New video golf lesson registration'
            body=f'{p.first_name} {p.last_name} registered for {p.lesson_type}.\nCRM contact: {lesson.lead_id}\nLesson: {lesson.id}'
        else: raise ValueError('Unknown job kind')
    except Exception:
        job.state='review'; db.commit(); return 'review'
    try:
        send(recipient,subject,body,jid)
    except AwaitingReceipt:
        job.state='awaiting_ack'
    except NotAccepted:
        job.state='pending' if job.attempts<5 else 'review'; job.due=now+60*2**job.attempts
    except Exception:
        job.state='review'
    else: job.state='sent'
    state=job.state; db.commit(); return state
