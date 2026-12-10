"""Three-day reminder policy; authoritative Coach status supplied by adapter."""
from dataclasses import dataclass
from datetime import timezone
import uuid
from sqlalchemy import select
from sqlalchemy.dialects.sqlite import insert
from .registration_contract import approved_student_filter

DAY=86400
SLOTS=frozenset(('FO1','FO2','DTL1','DTL2'))
@dataclass(frozen=True)
class UploadStatus:
    verified: frozenset
    submitted: bool
    expires_at: float
    access: str  # unused, redeemed, revoked, expired


def eligible(status, now):
    if not isinstance(status,UploadStatus) or not status.verified <= SLOTS:
        raise ValueError('Invalid Coach status')
    return (not status.submitted and status.verified != SLOTS and
            status.expires_at > now and status.access in ('unused','redeemed'))

def schedule(db, Job, Lesson, status_for, now, test_student=None):
    """SQLite prototype: unique constraint makes repeated scheduling safe."""
    count=0
    query=select(Lesson).join(Job,Job.lesson_id==Lesson.id).where(
        Job.kind=='student',Job.state=='sent',Lesson.status=='registered')
    if test_student is not None:
        query=query.where(approved_student_filter(Lesson,test_student))
    rows=db.execute(query).scalars().all()
    for lesson in rows:
        created=lesson.created_at
        if created.tzinfo is None: created=created.replace(tzinfo=timezone.utc)
        if now < created.timestamp()+3*DAY: continue
        try: ok=eligible(status_for(lesson.id),now)
        except Exception: continue  # fail closed; next scheduled scan retries
        if not ok: continue
        count+=db.execute(insert(Job).values(id=str(uuid.uuid4()),lesson_id=lesson.id,
            kind='reminder',state='pending',attempts=0,due=now).on_conflict_do_nothing(
            index_elements=['lesson_id','kind'])).rowcount
    db.commit()
    return count
