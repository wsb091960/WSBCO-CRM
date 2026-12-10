# GOLF-CRM-01F-05B development acceptance

The corrected Reedsport flyer QR codes were verified against the existing public form during the previous acceptance run. Keep that form and its current CRM relay in service. Use a private copy for the live development test.

1. Run CRM's `dev/golf-intake-05a07` branch on an isolated development service named `wsbco-crm-golf-dev` (or `wsbco-crm-golf-dev-<suffix>`). Start a single process and point `CRM_DATA_DIR` at a dedicated persistent data path. Use `GOLF_INTAKE_DEV=1` and a fresh `GOLF_FORM_WEBHOOK_KEY`. Configure `GOLF_INTAKE_SYNC_KEY` to match the existing Golf Coach development service through private environment settings.
2. Configure the existing test-only worker with `INTAKE_TEST_DELIVERY=1`, `INTAKE_TEST_STUDENT`, `INTAKE_TEST_COACH`, `INTAKE_SMTP_HOST`, `INTAKE_SMTP_USER` and `INTAKE_SMTP_PASSWORD`. Use approved test mailboxes and verify that the runtime can reach the SMTP host on port 465.
3. Copy the existing Google Form with access restricted to the testers. Bind `DevelopmentVideoLesson.gs` to the copy as its relay. In Script Properties set `VIDEO_DEV_FORM_ID` to the copy's editor ID, `VIDEO_DEV_CRM_ENDPOINT` to the development service's HTTPS `/golf/video-form` URL, `VIDEO_DEV_WEBHOOK_KEY` to the development webhook key and `VIDEO_DEV_STUDENT_EMAIL` to the configured student test mailbox. Run `setupDevelopmentVideoLesson` as the copy owner. Verify that the lesson type includes the exact choice `Free video golf lesson`.
4. Open the development respondent URL. Confirm the form requires a valid email and lesson consent. Submit one synthetic golfer. Verify one CRM contact, profile and lesson are saved. Re-run the relay and confirm the same registration receipt prevents another delivery.
5. Open the approved student inbox and confirm receipt. On a phone, open the personalized link, submit the four synthetic clips and verify private playback and fullscreen. In the owner queue, advance the lesson through Under Review and Completed. Verify the coach notice in its approved inbox. Record only non-secret test results. Keep personalized links, message bodies and credentials out of acceptance logs.

Run the relay contract tests with `node --test tests/test_development_video_form.cjs`. Run the CRM-to-Coach integration with `PYTHONPATH=. python tests/intake_acceptance.py /path/to/Golf-Coach`. These checks exercise the relay payload, application routes and captured delivery locally. Live acceptance requires the Google trigger and inbox evidence in steps 4 and 5.

## Optional 05C development mail pickup

This alternative needs separate live acceptance. Keep SMTP delivery off (INTAKE_TEST_DELIVERY=0). Before activation verify the queue contains only approved synthetic registrations. Configure a distinct random INTAKE_MAIL_PULL_KEY of at least 32 characters in CRM and the restricted development form script. Keep INTAKE_MAIL_PULL disabled on both sides until approved. Use the existing CRM test aliases and Coach sync key.

Add DevelopmentMail.gs to the restricted copy only. Set VIDEO_DEV_MAIL_OWNER to the sending Google account and VIDEO_DEV_COACH_EMAIL and VIDEO_DEV_STUDENT_EMAIL to the two allowlisted aliases. Review the send-mail permission as owner. Enable INTAKE_MAIL_PULL=1 on both sides and run deliverDevelopmentMail manually once per queued message during acceptance. Verify inbox receipt separately. Only after acceptance consider a single owner time trigger. Never expose the script as a web app.

Disable pickup on both sides to stop. Inspect awaiting_ack, sending and review jobs against the inbox before any manual recovery. A sent state indicates provider acceptance only. Never log message bodies or private links.
