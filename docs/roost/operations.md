# Roost operations

Use Gitea `dev` for a fresh development deployment. Review changes to `main` before release.
Derek approves careful production releases. The old Oracle deployment instructions are historical.

## Cutover

Keep the old updater and app from writing during the final transfer. Import the entire quiesced
`/data` as UID and GID 10001, including `clarke.sqlite3`, any WAL and SHM files, `secret.key`
and `encryption.key`. Retain a separate verified backup. Never commit or log any of these files.
Keep the uploads tree with the database. Restore the original session key because it also authenticates
customer lookups. The legacy SESSION_SECRET and ENCRYPTION_KEY settings must agree with their respective
files if supplied. Use the imported files on Roost. Carry over INITIAL_ADMIN_EMAIL, NOTIFICATION_EMAILS,
DEMO_ALLOWED_EMAILS and DEMO_ALLOWED_PHONES privately. INITIAL_ADMIN_EMAIL and OPERATOR_EMAIL must agree.

Preserve production DEMO_MODE, OPERATOR_EMAIL, GOOGLE_CLIENT_ID and the GOOGLE_CLIENT_SECRET secret.
Use APP_URL by default. Set PUBLIC_ORIGIN to the existing canonical HTTPS origin when it differs.
Claim both `clarke-s-express-shoe-repair.xsolutionsmd.com` and `clarkes.xsolutionsmd.com` and preserve the Host header.
Check writes from each host. Staff navigation must land on the canonical host before Google sign-in.
Register the exact canonical `/oauth/callback`. Confirm the front proxy normalizes the client address
and the Roost edge appends the front proxy to X-Forwarded-For. Only expose web through that chain.
Verify `/health`, `/version.json` against GIT_SHA, demo policy, noindex and provider access before handoff.

## Lifecycle

Invoke each command as `python -m clarke.roost COMMAND` from the app directory.

- `migrate` creates missing schema and seeds fresh data. Web startup verifies existing state.
- `after_copy` runs offline on the sandbox copy before migration. It removes Google credentials,
  sign-in state, active invitations, cached mail bodies and production link access. It rotates the
  session key, disables sending, cancels queued mail and flags in-flight work as uncertain.
- `after_restore` flags outstanding deliveries as uncertain. Check these before any resend.
- `delivery` runs as one foreground service after activation. SIGTERM lets active work finish.
  Google and Gmail operations require APP_ENV=production. Dev and sandbox force demo mode and
  cannot use Google staff sign-in. Copied business records remain sensitive.

Copy also removes revocation payloads, rotates lookup references, invalidates drafts and purges cached
responses. The worker processes images and handles retention in every environment. After restore, review
held revocations before releasing individual records by clearing their held outcome. Expired revocations
stay expired. Check Gmail Sent before explicitly retrying uncertain mail in the staff workspace.
