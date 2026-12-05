"""Register the private development campaign with the existing CRM tables."""
from fastapi import APIRouter, Depends, Header, HTTPException
from .registration_contract import Registration
from .lesson_registration import models as lesson_models, register
from .email_queue import models as job_models, enqueue

def build(Base, Lead, GolfProfile, Receipt, get_db, require_key):
    Lesson, Job = lesson_models(Base), job_models(Base)
    router = APIRouter(prefix='/golf')
    @router.post('/registrations', status_code=201)
    def registration(payload: Registration, x_golf_form_key: str | None = Header(default=None), db=Depends(get_db)):
        require_key(x_golf_form_key, 'GOLF_FORM_WEBHOOK_KEY')
        return register(db,payload,Lead,GolfProfile,Receipt,Lesson,lambda d,l:enqueue(d,Job,l))
    return router, Lesson, Job
