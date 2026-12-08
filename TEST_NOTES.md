# JARVIS voice quality and reliability update

This update is based on v8.1.9 and changes only the JARVIS backend response formatting, rate-limit handling, and Creator Copilot voice interaction script.

## Changes
- JARVIS is prompted to return concise, spoken English (normally 90–150 words, maximum 180) without Markdown, tables, headings, hashtags, IDs, URLs, or decorative symbols.
- Backend and browser-side speech cleanup remove common Markdown/table formatting, hashtags, long numeric IDs, URLs, and slash-separated phrasing before display and speech.
- The browser requests microphone permission immediately from the orb click, before waiting for the AI response.
- Chrome speech-recognition `network` errors are identified as recognition-service connectivity problems and are not retried in an endless loop. Permission-denied errors have a separate message.
- Duplicate AI requests are blocked while one is already running, and conversation history sent to Groq is reduced.
- Groq requests use a smaller output budget. A short `Retry-After` cooldown can be retried once; continuing HTTP 429 responses receive a clear retryable rate-limit response and a 60-second retry hint.

## Verification
- Python source compilation: passed.
- Creator Copilot JavaScript syntax (`node --check`): passed.
- ZIP integrity: passed.
- This environment cannot validate the user's private Groq key/quota, run their Django instance with their local database/cache, or exercise Chrome's microphone and speech-recognition service. Those require a local browser test.
