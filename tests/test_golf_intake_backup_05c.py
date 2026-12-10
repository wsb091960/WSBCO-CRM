"""Backup gate for additive signed-mail schema; disposable databases only."""
import sqlite3
import pytest
from sqlalchemy import create_engine
from app.services.golf_intake_backup import backup_before_golf_intake


@pytest.mark.parametrize('service,enabled,receipt,nonce,expected', [
    ('wsbco-crm-golf-dev','1',True,False,True),
    ('wsbco-crm-golf-dev','1',True,True,False),
    ('WSBCO-CRM','1',True,False,False),
    ('wsbco-crm-golf-dev','0',True,False,False),
    ('WSBCO-CRM','0',False,False,True),
])
def test_backup_before_schema(tmp_path, monkeypatch, service, enabled, receipt, nonce, expected):
    monkeypatch.setenv('RENDER_SERVICE_NAME',service)
    monkeypatch.setenv('GOLF_INTAKE_DEV',enabled)
    path=tmp_path/'crm.db'
    with sqlite3.connect(path) as db:
        db.execute('CREATE TABLE existing_data (value TEXT)')
        db.execute("INSERT INTO existing_data VALUES ('preserved')")
        if receipt: db.execute('CREATE TABLE golf_inquiry_receipts (id INTEGER)')
        if nonce: db.execute('CREATE TABLE golf_dev_mail_nonce (nonce TEXT)')
    engine=create_engine('sqlite:///'+str(path))
    backup_before_golf_intake(engine)
    files=list((tmp_path/'backups').glob('*.db'))
    assert bool(files)==expected
    if expected:
        assert len(files)==1
        with sqlite3.connect(files[0]) as db:
            assert db.execute('PRAGMA integrity_check').fetchone()==('ok',)
            assert db.execute('SELECT value FROM existing_data').fetchone()==('preserved',)
        with sqlite3.connect(path) as db:
            assert db.execute('SELECT value FROM existing_data').fetchone()==('preserved',)
    engine.dispose()
