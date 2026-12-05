"""Development worker. Deliver only to explicitly configured test mailboxes."""
from email.message import EmailMessage
import os
import smtplib
import ssl
from threading import Event, Thread
from .campaign import tick
from .email_queue import NotAccepted


def deliver(recipient, subject, body, job_id):
    if recipient not in (os.environ["INTAKE_TEST_STUDENT"], os.environ["INTAKE_TEST_COACH"]):
        raise ValueError("Not a test mailbox")
    message = EmailMessage()
    message["To"] = recipient
    message["From"] = os.environ["INTAKE_SMTP_USER"]
    message["Subject"] = subject
    message["Message-ID"] = f"<{job_id}@golf-coach-pr31-r2-dev.onrender.com>"
    message.set_content(body)
    try:
        with smtplib.SMTP_SSL(os.environ["INTAKE_SMTP_HOST"], 465,
                              context=ssl.create_default_context(), timeout=20) as smtp:
            smtp.login(os.environ["INTAKE_SMTP_USER"], os.environ["INTAKE_SMTP_PASSWORD"])
            smtp.send_message(message)
    except (smtplib.SMTPRecipientsRefused, smtplib.SMTPDataError, smtplib.SMTPSenderRefused) as error:
        raise NotAccepted() from error


class Worker:
    def __init__(self, task):
        self.stop = Event()
        self.task = task
        self.thread = Thread(target=self.run, daemon=True)

    def run(self):
        while not self.stop.is_set():
            try:
                result = self.task()
            except Exception:
                import logging
                logging.getLogger(__name__).warning("Development intake scan unavailable")
                result = None
            self.stop.wait(1 if result else 60)

    def close(self):
        self.stop.set()
        self.thread.join(timeout=30)


def configure(app):
    if os.getenv("INTAKE_TEST_DELIVERY") != "1":
        return
    for key in ("INTAKE_TEST_STUDENT", "INTAKE_TEST_COACH", "INTAKE_SMTP_USER",
                "INTAKE_SMTP_PASSWORD", "INTAKE_SMTP_HOST", "GOLF_INTAKE_SYNC_KEY"):
        if not os.getenv(key):
            raise RuntimeError("Incomplete test delivery settings")
    worker = Worker(lambda: tick(deliver, os.environ["INTAKE_TEST_COACH"]))
    app.router.add_event_handler("startup", worker.thread.start)
    app.router.add_event_handler("shutdown", worker.close)
