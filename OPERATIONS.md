# Stage 3 operations

## Production environment

Set these environment variables before deployment:

- `DEBUG=False`
- a strong random `SECRET_KEY`
- exact `ALLOWED_HOSTS`
- `INSTAGRAM_APP_ID`
- `INSTAGRAM_APP_SECRET`
- `INSTAGRAM_REDIRECT_URI=https://YOUR_DOMAIN/instagram/callback/`
- `INSTAGRAM_WEBHOOK_VERIFY_TOKEN=<random secret used only for webhook verification>`
- `INSTAGRAM_CACHE_ROOT` on private, non-public storage
- `INSTAGRAM_SYNC_INTERVAL_SECONDS` (default 300)
- `INSTAGRAM_SYNC_LEASE_SECONDS` (default 900)
- `DATA_DELETION_RECORD_TTL_SECONDS` (default 30 days)

Never put `.env` in Git or serve `runtime_cache` through Django static files.

## Meta callbacks

Configure these URLs in the Instagram Business Login settings:

- OAuth redirect: `https://YOUR_DOMAIN/instagram/callback/`
- Webhook callback: `https://YOUR_DOMAIN/instagram/webhook/`
- Deauthorize callback: `https://YOUR_DOMAIN/instagram/deauthorize/`
- Data deletion request URL: `https://YOUR_DOMAIN/instagram/data-deletion/`

Use the same random value from `INSTAGRAM_WEBHOOK_VERIFY_TOKEN` when Meta verifies the webhook.

## Scheduled jobs

Run the sync command every few minutes:

```powershell
python manage.py sync_instagram_accounts
```

Run cache/deletion cleanup at least hourly:

```powershell
python manage.py cleanup_instagram_cache
```

A webhook marks an account as `sync_requested_at`; the next scheduled sync consumes that request. This keeps the webhook fast and avoids doing long API work in the webhook request itself.

## Manual troubleshooting

Check whether a connection is active:

```powershell
python manage.py shell
```

Then inspect `InstagramConnection` in Django admin.

If a sync fails due to API throttling or a transient Meta error, the API client automatically retries GET requests for 429/5xx responses with exponential backoff and honors `Retry-After` when supplied.

### First real-account test checklist

1. Configure the Meta app ID/secret and the exact OAuth redirect URI in `.env`.
2. Confirm `instagram_business_basic` and `instagram_business_manage_insights` are present in `INSTAGRAM_SCOPES`.
3. Run `python manage.py check`.
4. Run `python manage.py instagram_health_check`.
5. Log into the site and open **Setup / Diagnostics**.
6. Use **Connect Instagram** and authorize a Professional (Business or Creator) account that is permitted to test the Meta app.
7. Return to **Setup / Diagnostics** and run `python manage.py instagram_health_check --live`.
8. Inspect the real-account metric compatibility report before treating any prototype metric as guaranteed.
9. Run one manual sync and inspect the private `runtime_cache/instagram/<user-id>/` directory.
10. After validation, configure scheduled sync/cleanup and production HTTPS callback URLs.


## Local HTTPS development server

For the Meta Instagram OAuth callback, keep the local callback on HTTPS:

`https://127.0.0.1:8000/instagram/callback/`

Start the development server with:

`python manage.py runserver_https`

The command creates a local certificate under `devcerts/` on first start.


## Updating the project without losing local accounts

- Keep the existing `db.sqlite3` file in the project root when replacing application code. Django stores local usernames and password hashes in this database.
- Do not copy a fresh/empty database over it, and do not extract each release into a brand-new project folder unless you also copy your existing `db.sqlite3` into that folder.
- Keep `.env`, `runtime_cache`, and `venv` as well. The release ZIP intentionally does not contain a user database or secrets.
- Login accepts the saved username without case sensitivity; it also accepts an email address only when exactly one local account has that email. The password must still match the saved account.


## Updating the project without losing local accounts

- Keep the existing `db.sqlite3` file in the project root when replacing application code. Django stores local usernames and password hashes in this database.
- Do not copy a fresh/empty database over it, and do not extract each release into a brand-new project folder unless you also copy your existing `db.sqlite3` into that folder.
- Keep `.env`, `runtime_cache`, and `venv` as well. The release ZIP intentionally does not contain a user database or secrets.
- Login accepts the saved username without case sensitivity; it also accepts an email address only when exactly one local account has that email. The password must still match the saved account.
