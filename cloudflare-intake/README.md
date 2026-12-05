# GOLF-CRM-01F-05B Cloudflare development intake

This adapter receives the private development Google Form, saves synthetic registrations in D1, and queues one confirmation per response. The existing Golf Coach development service provisions the one-use upload invitation and handles the four private videos. D1 does not create a record in WSBCO CRM. This adapter tests student confirmation and upload. CRM record creation, reminders and coach notifications remain separate acceptance checks.

1. Create a dedicated D1 database named `wsbco-golf-intake-dev`. Set its ID in `wrangler.toml` and apply `schema.sql` to that database with Wrangler.
2. Configure `DEV_FORM_ID`, `TEST_STUDENT_EMAIL`, `TEST_CONTACT_ID` and `MAIL_FROM` on the Worker. Use a reserved synthetic contact ID in the Coach development database, a verified Cloudflare destination and an enabled sender. Set `FORM_WEBHOOK_KEY` and `COACH_SYNC_KEY` as Worker secrets. The latter matches Coach's development intake key. Keep the test student email and synthetic contact ID paired across test runs.
3. Deploy with Wrangler. Bind the existing `google_form/DevelopmentVideoLesson.gs` to the private form copy. Use the deployed development `workers.dev` URL with path `/golf/video-form`. Set the copy ID, approved test email and matching webhook key in Apps Script. Run `setupDevelopmentVideoLesson`.
4. Submit one synthetic registration. Verify one D1 receipt, then open the delivered confirmation and upload four synthetic videos. Check the coach queue and private video playback. The scheduled handler processes one queued confirmation every five minutes. Inspect `review` or interrupted `sending` rows against Email Sending activity before considering a manual retry.

Run `node --test cloudflare-intake/worker.test.mjs tests/test_development_video_form.cjs` from the repository root. The Worker test uses SQLite and captures outbound delivery in memory.
