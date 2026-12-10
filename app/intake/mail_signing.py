"""HMAC request verification for the existing development mail pull endpoints."""
import hashlib
import hmac
import re
import time


def signature(key, action, timestamp, nonce, body):
    if len(key.strip()) < 32 or action not in ('claim', 'ack'):
        raise ValueError('Invalid signing configuration')
    if not re.fullmatch(r'[0-9]{1,12}', timestamp) or not re.fullmatch(r'[a-f0-9]{32}', nonce):
        raise ValueError('Invalid signing metadata')
    payload = f'v1\nPOST\n/golf/dev-mail/{action}\n{timestamp}\n{nonce}\n'.encode() + body
    return hmac.new(key.encode(), payload, hashlib.sha256).hexdigest()


def verify(key, action, timestamp, nonce, body, supplied, now=None):
    """Verify authenticity and freshness; caller must atomically consume nonce."""
    try:
        expected = signature(key, action, timestamp, nonce, body)
        now = time.time() if now is None else now
        return abs(now - int(timestamp)) <= 120 and hmac.compare_digest(expected, supplied)
    except (ValueError, TypeError, AttributeError):
        return False


from sqlalchemy import Column, String, Integer, delete
from sqlalchemy.dialects.sqlite import insert


def nonce_model(Base):
    class MailNonce(Base):
        __tablename__ = 'golf_dev_mail_nonce'
        nonce = Column(String(32), primary_key=True)
        expires = Column(Integer, nullable=False, index=True)
    return MailNonce


def consume_nonce(db, Nonce, nonce, timestamp, now):
    """Persist before claim/ack; duplicate nonce cannot cause another release."""
    db.execute(delete(Nonce).where(Nonce.expires < int(now)))
    result = db.execute(insert(Nonce).values(nonce=nonce, expires=int(timestamp)+121)
                        .on_conflict_do_nothing(index_elements=['nonce']))
    accepted = result.rowcount == 1
    db.commit()
    return accepted


import os
from fastapi import Depends, HTTPException, Request


def build_signed_gate(Base, get_db):
    """Register additive nonce table and return dependency for claim and ack."""
    Nonce = nonce_model(Base)

    async def gate(request: Request, db=Depends(get_db)):
        key = os.getenv('INTAKE_MAIL_PULL_KEY', '')
        if (os.getenv('RENDER_SERVICE_NAME') != 'wsbco-crm-golf-dev'
                or os.getenv('GOLF_INTAKE_DEV') != '1'
                or os.getenv('INTAKE_TEST_DELIVERY') != '0'
                or os.getenv('INTAKE_MAIL_PULL') != '1'
                or len(key.strip()) < 32
                or not os.getenv('GOLF_INTAKE_SYNC_KEY')
                or not os.getenv('INTAKE_TEST_STUDENT')
                or not os.getenv('INTAKE_TEST_COACH')):
            raise HTTPException(404)
        timestamp = request.headers.get('X-Dev-Mail-Timestamp', '')
        nonce = request.headers.get('X-Dev-Mail-Nonce', '')
        supplied = request.headers.get('X-Dev-Mail-Signature', '')
        action = request.url.path.rsplit('/', 1)[-1]
        if request.method != 'POST' or request.url.path != '/golf/dev-mail/' + action:
            raise HTTPException(403)
        body = await request.body()
        now = time.time()
        if len(body) > 4096 or not verify(key, action, timestamp, nonce, body, supplied, now):
            raise HTTPException(403)
        if not consume_nonce(db, Nonce, nonce, timestamp, now):
            raise HTTPException(409, 'Duplicate mail request')

    return gate
