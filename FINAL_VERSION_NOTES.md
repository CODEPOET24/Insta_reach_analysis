# Creator Copilot final update

## Included
- Instagram Reel embed player is rendered from the canonical permalink instead of attempting to play an expiring CDN `media_url` in an HTML video element. The original Instagram link remains available as a fallback.
- Sync requests the optional `media_audio_type` field and stores `MUSIC` or `ORIGINAL_SOUND` when Meta returns it. If Meta rejects that optional field, the sync retries without it so normal syncing is not blocked.
- Reel insights now also request `reels_skip_rate`. When Meta returns it, the page shows the first-three-second skip rate and the complementary three-second hold estimate. This is an opening-hook signal, not a full retention curve or a replay timestamp.
- Login resolves usernames case-insensitively and accepts a unique email address as an alternative identifier. The saved password is still verified normally.
- Existing analytics calculations, Instagram OAuth configuration, cache behavior, and account model are otherwise preserved.

## Platform limits
- The current app uses Instagram Login. Meta's Audio API for searching/retrieving music catalog assets is documented for Facebook Login, not Instagram Login. This update can show audio type when returned, but cannot promise song title/artist or trending-audio catalog results without changing the login integration and permissions.
- Instagram's current connected response does not provide a general second-by-second retention curve or exact most-replayed timestamp for this integration. `reels_skip_rate`, when available, is the closest useful first-three-second signal.
- Instagram embeds depend on the Reel being publicly embeddable and reachable by the browser. If Meta blocks the embed, use the visible original-Reel link.
- Meta may omit `reels_skip_rate` for some accounts/posts or deny the metric based on eligibility/access. The sync treats it as optional and continues if unavailable.

## Upgrade safety
Keep the existing `db.sqlite3`, `.env`, `runtime_cache`, and `venv` when updating. The ZIP intentionally excludes local account databases, secrets, and runtime cache. See `OPERATIONS.md`.

# v8.2.4 — Music & Audio Intelligence (AI Growth Coach)

## What changed
- Added Music & Audio Intelligence inside the existing AI Growth Coach page. The main dashboard navigation and page remain unchanged.
- Added a JARVIS recommendation form in Growth Coach that sends the Reel topic and desired mood to the existing `/copilot/chat/` endpoint and current Groq model.
- Extended the existing private analytics brief with aggregate performance comparisons for Instagram's `MUSIC` and `ORIGINAL_SOUND` audio classifications, when present in synced CSV data.
- Added cautious JARVIS instructions for audio suggestions: do not invent live trend status, song identities, or exact track timestamps; distinguish creative hook/editing ideas from verified source timestamps.
- Added a clear rate-limit message for music requests rather than returning an unrelated account-wide fallback briefing.

## Important limitations
- Instagram Login does not provide a complete live trending-audio catalogue or reliable track-level performance attribution in this integration.
- Audio classification comparisons are descriptive associations only. They do not prove music caused reach or engagement changes.
- Track availability, current trend status, and any exact hook timestamps must be verified from a reliable audio source and in Instagram before publishing.
- Suggestions use the existing JARVIS/Groq setup. No Gemini provider or new AI service was added.

## Preserved
- Existing dashboard sections and navigation.
- Existing Instagram connection, sync, private cache, and analytics flows.
- Existing JARVIS page, orb, voice, and conversational endpoint.
- No `.env`, database, runtime cache, or virtual environment is included or modified.

# v8.2.5 — Playable audio library in Growth Coach

## What changed
- Replaced text-only audio concepts with actual playable audio tracks.
- Added an authenticated audio search endpoint that queries the Internet Archive catalogue using the Reel topic and mood.
- Automatically detects a mood from the topic when automatic mode is selected; manual mood selection remains available.
- Displays audio players, short hook audition buttons, creator/source details, and licence information.
- Filters to Public Domain / CC0 and Creative Commons Attribution / Attribution-ShareAlike tracks with clear licence metadata.
- Retains the synced Music vs Original Sound performance comparison.

## Important limitations
- These are open-licensed audio catalogue tracks, not verified Instagram trending audio.
- Availability depends on catalogue metadata; some searches may return no eligible tracks.
- Users must check source and licence details before publishing; attribution is required for CC BY and CC BY-SA.
- Hook buttons play short portions of the actual file; they are not evidence of a trending timestamp or a performance boost.
- This audio discovery endpoint does not call Groq to generate more text ideas.

## Validation
- Python syntax compilation passed for the new service, view and URL configuration.
- Growth Coach audio JavaScript syntax check passed.
- Mocked catalogue tests passed for automatic mood detection, duration parsing, licence filtering and playable URL construction.
- ZIP integrity passed; dashboard template confirmed unchanged.
- Django runtime, browser playback and live Internet Archive requests were not tested in this environment.
