# Build stage 2 — Real Instagram data pipeline

The existing seeded prototype dashboard has been kept intact as the fallback/demo mode, while the project now supports a real Instagram professional-account path.

## Implemented

- Official Instagram Login / OAuth flow with CSRF `state` validation.
- Encrypted storage of the Instagram OAuth access token; Instagram passwords are never collected.
- Automatic initial sync after successful OAuth.
- Long-lived-token refresh before expiry (configurable threshold).
- Real media pagination through the Instagram API.
- Real media insights and account-level daily insights with bulk requests plus per-metric fallback when a metric is unavailable.
- Normalized real-media CSV cache per Django user.
- Dynamic analytics generated from the real cached account data.
- Dynamic interaction, reach, engagement, hashtag, caption, media-type, timing, correlation, profile-activity and follower-change charts.
- Personalized XGBoost reach model when there are at least 20 varied posts; otherwise the dashboard explains why the model is unavailable.
- Authenticated private image endpoint for generated analytics charts; runtime cache is not public static data.
- Live dashboard automatically switches from the seeded CSV to the real cached dataset when a fresh cache exists.
- Manual **Sync Instagram Data** action.
- `sync_instagram_accounts` management command for scheduled refreshes.
- `cleanup_instagram_cache` management command for TTL cleanup.
- Normal website logout still only ends the Django session; it does not revoke Instagram authorization.
- Logout shortens the cache lifetime while preserving the Instagram connection for a later login.

## User setup still required

- Create/configure the Meta developer app.
- Add the exact OAuth redirect URI.
- Put the Meta App ID/Secret into `.env`.
- Ensure the Instagram account is a supported professional account.
- Test the requested permissions/metrics with a real Meta test account.

## Important metric behavior

The old prototype CSV contains historical fields such as `Impressions`, `From Home`, `From Hashtags`, `From Explore`, and `From Other`. The live integration does not pretend that those prototype columns are identical to today's API fields. The normalized live schema prefers current reach/views/interactions metrics, keeps an `Impressions` compatibility alias when useful, and records unsupported metric requests as sync warnings.

## Next stage

The remaining production work is mainly operational: Meta App Review/production access, deauthorization/data-deletion callbacks, scheduled task deployment, rate-limit/backoff handling, stronger production secret management, and any additional dashboard metrics that the selected Meta API version exposes for the connected account/media types.

## Stage 4 — Meta setup diagnostics and real-account readiness

Added:

- Setup/Diagnostics UI with configuration validation.
- Generated OAuth, webhook, deauthorize and data-deletion callback URLs.
- Live profile probe without exposing credentials.
- Per-sync metric compatibility report (`sync_diagnostics.json`).
- Management command: `instagram_health_check` and `--live`.
- Dashboard link to Setup / Diagnostics.

The seeded demo mode remains unchanged when no Instagram account is connected.
