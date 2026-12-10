"""Development campaign. The existing general inquiry relay remains unchanged."""
import json
import os
import time
import uuid
from urllib.request import Request, build_opener, HTTPRedirectHandler
from sqlalchemy import select
from sqlalchemy.dialects.sqlite import insert
from app.golf_integration import Base, Lead, GolfProfile, GolfInquiryReceipt, get_db, require_key
from app.database import SessionLocal
from .crm_adapter import build
from .registration_contract import Registration, approved_student_filter
from .email_queue import process, ORIGIN
from .reminders import UploadStatus, schedule

router, Lesson, Job = build(Base, Lead, GolfProfile, GolfInquiryReceipt, get_db, require_key)


def map_response(response_id, answers):
    if answers.get("Lesson type") != "Free video golf lesson":
        raise ValueError("Use existing inquiry workflow")
    email = answers.get("Email address", "").strip()
    legacy_email = answers.get("Email address (optional)", "").strip()
    if email and legacy_email and email.casefold() != legacy_email.casefold():
        raise ValueError("Conflicting email fields")
    if not (email or legacy_email):
        raise ValueError("Registration email required")
    parts = answers["Your name"].strip().split(maxsplit=1)
    if len(parts) != 2 or answers.get("Lesson consent") != "I agree":
        raise ValueError("Name or explicit lesson consent missing")
    return Registration(submission_id=response_id, first_name=parts[0], last_name=parts[1],
        phone=answers.get("Phone number", ""), email=email or legacy_email,
        lesson_type="Free video golf lesson", experience=answers.get("Golf experience", ""),
        improvement_goal=answers.get("What would you like help with?", ""),
        lesson_consent=True, consent_version="video-v1", marketing_consent=False)


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def coach_request(action, payload):
    key = os.environ["GOLF_INTAKE_SYNC_KEY"]
    if len(key) < 32 or action not in ("lessons", "lesson-status"):
        raise ValueError("Invalid intake configuration")
    request = Request(ORIGIN + "/integrations/crm/" + action,
        data=json.dumps(payload).encode(), headers={"X-Intake-Key": key, "Content-Type": "application/json"})
    with build_opener(NoRedirect).open(request, timeout=25) as reply:
        return json.load(reply)


def tick(send, coach_email, now=None, call=coach_request):
    """One worker pass. Inject the transport so acceptance cannot deliver real mail."""
    now = time.time() if now is None else now
    test_student = os.environ["INTAKE_TEST_STUDENT"] if os.getenv("INTAKE_MAIL_PULL") == "1" else None
    with SessionLocal() as db:
        def provision(lesson_id, request_id):
            lesson = db.get(Lesson, lesson_id)
            p = Registration.model_validate_json(lesson.registration)
            if os.getenv("INTAKE_MAIL_PULL") == "1" and p.email != os.getenv("INTAKE_TEST_STUDENT"):
                raise ValueError("Unexpected test student")
            return call("lessons", dict(lesson_id=lesson_id, crm_contact_id=lesson.lead_id,
                first_name=p.first_name, last_name=p.last_name, email=p.email, phone=p.phone,
                primary_goal=p.improvement_goal, lesson_type=p.lesson_type, handedness=p.handedness))
        def status(lesson_id):
            data = call("lesson-status", {"lesson_id": lesson_id})
            return UploadStatus(frozenset(data["verified"]), data["submitted"], data["expires_at"], data["access"])
        schedule(db, Job, Lesson, status, now, test_student=test_student)
        submitted_query = select(Lesson).join(Job, Job.lesson_id == Lesson.id).where(
                Lesson.status == "registered", Job.kind == "student", Job.state == "sent")
        if test_student is not None:
            submitted_query = submitted_query.where(approved_student_filter(Lesson, test_student))
        for lesson in db.scalars(submitted_query):
            try:
                completed = status(lesson.id)
            except Exception:
                continue
            if completed.submitted:
                db.execute(insert(Job).values(id=str(uuid.uuid4()), lesson_id=lesson.id, kind="uploaded",
                    state="pending", attempts=0, due=now).on_conflict_do_nothing(index_elements=["lesson_id","kind"]))
                lesson.status = "submitted"
        db.commit()
        return process(db, Job, Lesson, provision, send, coach_email, now, status, test_student=test_student)

from fastapi import Depends, Header, HTTPException
from pydantic import BaseModel, Field
from .lesson_registration import register
from .email_queue import enqueue


class FormEvent(BaseModel):
    response_id: str = Field(min_length=1, max_length=200)
    answers: dict[str, str]


@router.post("/video-form", status_code=201)
def video_form(event: FormEvent, x_golf_form_key: str | None = Header(default=None), db=Depends(get_db)):
    require_key(x_golf_form_key, "GOLF_FORM_WEBHOOK_KEY")
    try:
        payload = map_response(event.response_id, event.answers)
    except (ValueError, KeyError):
        raise HTTPException(422, "Review lesson selection, name, email and lesson consent") from None
    return register(db, payload, Lead, GolfProfile, GolfInquiryReceipt, Lesson,
                    lambda session, lesson_id: enqueue(session, Job, lesson_id))


# Explicit opt-in only. No public web app or stored message bodies.
from fastapi.responses import JSONResponse
from sqlalchemy import update
from .email_queue import AwaitingReceipt


from .mail_signing import build_signed_gate

mail_gate = build_signed_gate(Base, get_db)


@router.post("/dev-mail/claim", dependencies=[Depends(mail_gate)])
def claim_mail():
    message = {}
    def capture(recipient, subject, body, jid):
        if recipient not in (os.environ["INTAKE_TEST_STUDENT"], os.environ["INTAKE_TEST_COACH"]):
            raise ValueError("Unexpected test recipient")
        message.update(to=recipient, subject=subject, body=body, id=jid)
        raise AwaitingReceipt()
    state = tick(capture, os.environ["INTAKE_TEST_COACH"])
    return JSONResponse(message if state == "awaiting_ack" else {},
                        headers={"Cache-Control": "no-store"})


class Receipt(BaseModel):
    id: uuid.UUID
    outcome: str = Field(pattern="^(sent|review)$")


@router.post("/dev-mail/ack", dependencies=[Depends(mail_gate)])
def ack_mail(receipt: Receipt, db=Depends(get_db)):
    jid = str(receipt.id)
    allowed = select(Lesson.id).where(approved_student_filter(Lesson, os.environ["INTAKE_TEST_STUDENT"]))
    scope = Job.lesson_id.in_(allowed)
    changed = db.execute(update(Job).where(Job.id == jid, Job.state == "awaiting_ack", scope)
                         .values(state=receipt.outcome)).rowcount
    db.commit()
    if not changed and db.scalar(select(Job.state).where(Job.id == jid, scope)) != receipt.outcome:
        raise HTTPException(409)
    return {"ok": True}
