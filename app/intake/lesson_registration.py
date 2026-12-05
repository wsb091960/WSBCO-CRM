"""Additive registration service; caller supplies existing CRM models and session."""
import hashlib, uuid, json
from sqlalchemy import Column, String, Integer, Text, DateTime, select, func
from sqlalchemy.exc import IntegrityError
from datetime import datetime, timezone
from fastapi import HTTPException

def models(Base):
    class LessonRequest(Base):
        __tablename__ = 'golf_lesson_requests'
        id = Column(String(36), primary_key=True)
        submission_id = Column(String(200), unique=True, nullable=False)
        lead_id = Column(Integer, nullable=False, index=True)
        fingerprint = Column(String(64), nullable=False)
        registration = Column(Text, nullable=False)
        status = Column(String(40), nullable=False, default='registered')
        created_at = Column(DateTime, nullable=False, default=lambda: datetime.now(timezone.utc))
    return LessonRequest

def register(db, p, Lead, GolfProfile, Receipt, LessonRequest, enqueue=None):
    data = p.model_dump(mode='json')
    encoded = json.dumps(data, sort_keys=True, separators=(',', ':'))
    fingerprint = hashlib.sha256(encoded.encode()).hexdigest()
    def existing():
        row = db.scalar(select(LessonRequest).where(LessonRequest.submission_id == p.submission_id))
        if row:
            if row.fingerprint != fingerprint: raise HTTPException(409, 'Conflicting registration retry')
            return {'crm_contact_id':row.lead_id,'crm_lesson_id':row.id,'already_saved':True}
    try:
        if db.get_bind().dialect.name == 'sqlite' and not db.connection().connection.driver_connection.in_transaction:
            db.connection().exec_driver_sql('BEGIN IMMEDIATE')
        prior = existing()
        if prior: return prior
        if db.get(Receipt,p.submission_id): raise HTTPException(409,'Existing inquiry requires review')
        matches = db.execute(select(Lead).join(GolfProfile,GolfProfile.lead_id==Lead.id).where(func.lower(Lead.email)==p.email)).scalars().all()
        if len(matches)>1: raise HTTPException(409,'Ambiguous golfer identity')
        if matches:
            lead=matches[0]
            if (lead.first_name.casefold(),lead.last_name.casefold()) != (p.first_name.casefold(),p.last_name.casefold()): raise HTTPException(409,'Golfer identity requires review')
        else:
            lead=Lead(first_name=p.first_name,last_name=p.last_name,email=p.email,phone=p.phone,lead_source='Reedsport Golf lesson form',status='New',notes='Video lesson registration')
            db.add(lead); db.flush()
            db.add(GolfProfile(lead_id=lead.id,program=p.lesson_type,goal=p.improvement_goal))
        lesson=LessonRequest(id=str(uuid.uuid4()),submission_id=p.submission_id,lead_id=lead.id,fingerprint=fingerprint,registration=encoded,status='registered')
        db.add(lesson); db.add(Receipt(submission_id=p.submission_id,lead_id=lead.id))
        result={'crm_contact_id':lead.id,'crm_lesson_id':lesson.id,'already_saved':False}
        if enqueue: enqueue(db, lesson.id)
        db.commit(); return result
    except IntegrityError:
        db.rollback()
        prior=existing()
        if prior: return prior
        raise
    except Exception:
        db.rollback(); raise
