# v8.2.1 JARVIS rate-limit resilience

- If Groq returns HTTP 429, JARVIS now generates a concise spoken fallback from the user's latest synced Instagram metrics.
- The fallback covers account reach and engagement, strongest Reel metrics that are present, watch time and skip rate when available, and up to three existing evidence-based actions.
- No second provider request is sent after a 429.
- Normal requests still use Groq. This change does not bypass Groq quotas; it keeps JARVIS useful while the provider is rate-limited.
- Existing pages, routes, authentication, database, cache, and Instagram connection code are unchanged.
