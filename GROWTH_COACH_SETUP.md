# AI Instagram Growth Coach

The Growth Coach is an isolated module at `/growth-coach/`. It reads only the authenticated user's fresh `runtime_cache/instagram/<user_id>/instagram_data.csv` cache. It does not use the seeded demo CSV and does not change the existing analytics pipeline.

## Use

1. Connect Instagram and run **Sync Instagram Data** from the existing dashboard.
2. Open **AI Growth Coach** from the dashboard header.
3. Review the data-driven diagnosis and suggested experiments.
4. For a generated AI strategy, configure `GROQ_API_KEY` in the local `.env` file and click **Generate AI coaching**.

`GROQ_API_KEY` is optional. Without it, the coach still provides evidence-based recommendations and does not make an external AI request. `GROQ_MODEL` defaults to `openai/gpt-oss-120b`.

When AI coaching is requested, summarized post metrics and the highest-reach post caption are sent to Groq. The Instagram access token is never sent. Do not include sensitive personal information in captions if you do not want it processed by the configured AI provider.

The coach labels small samples as preliminary and does not infer follower growth when Meta does not return that metric.
