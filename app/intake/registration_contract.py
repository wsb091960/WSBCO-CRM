from typing import Literal
from pydantic import BaseModel, Field, field_validator
import re

class Registration(BaseModel):
    submission_id:str=Field(min_length=1,max_length=200)
    first_name:str=Field(min_length=1,max_length=80)
    last_name:str=Field(min_length=1,max_length=80)
    email:str=Field(min_length=3,max_length=255)
    phone:str=Field(default='',max_length=32)
    lesson_type:Literal['Free video golf lesson','Full swing analysis','Driver and tee shots','Iron play','Chipping and pitching','Putting','Golf swing fundamentals']
    handedness:Literal['Right','Left','Unknown']='Unknown'
    experience:str=Field(default='',max_length=100)
    swing_problem:str=Field(default='',max_length=2000)
    improvement_goal:str=Field(default='',max_length=2000)
    lesson_consent:Literal[True]
    marketing_consent:bool=False
    consent_version:str=Field(min_length=1,max_length=40)
    @field_validator('lesson_consent', mode='before')
    @classmethod
    def explicit_consent(cls, value):
        if value is not True:
            raise ValueError('Explicit lesson consent is required')
        return value

    @field_validator('email')
    @classmethod
    def email_check(cls,v):
        v=v.strip().lower()
        from email_validator import validate_email
        validate_email(v, check_deliverability=False, test_environment=True)
        return v
    @field_validator('phone')
    @classmethod
    def phone_check(cls,v):
        if v and not 10<=len(re.sub(r'\D','',v))<=15: raise ValueError('Invalid phone')
        return v
    @field_validator('first_name','last_name','submission_id','consent_version')
    @classmethod
    def nonblank(cls,v):
        if not v.strip(): raise ValueError('Required')
        return v.strip()


def approved_student_filter(Lesson, email):
    """SQL expression: ignore malformed or non-approved registration records."""
    from sqlalchemy import case, func
    return case((func.json_valid(Lesson.registration),
                 func.json_extract(Lesson.registration, "$.email")), else_=None) == email
