from datetime import date
import json
import os
from pathlib import Path
import tempfile
from unittest.mock import MagicMock, patch

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from django.urls import reverse

from .growth_coach.audio_recommender import build_reel_profile, recommend_reel_audio
from .growth_coach.audio_sources import _is_clean_music_track, fetch_trending_audios
from .growth_coach.calendar_service import build_weekly_calendar, refresh_week_ideas, update_calendar_day
from .growth_coach.chat import _compact_context, answer_creator_question
from .growth_coach.llm_client import call_free_llm
from .growth_coach.service import build_growth_brief
from .services.instagram import build_authorization_url


def _sample_candidate_pool():
    return [
        {
            "id": "dz_101",
            "title": "Neon Drift Phonk",
            "artist": "DJ Pulse",
            "creator": "DJ Pulse",
            "audio_url": "https://cdn.example.com/neon_drift.mp3",
            "source_url": "https://www.deezer.com/track/101",
            "artwork_url": "https://cdn.example.com/art1.jpg",
            "duration_seconds": 30,
            "bpm": 136.0,
            "genre": "Electronic",
            "mood_tags": ["workout", "high energy", "phonk"],
            "popularity_score": 0.92,
            "chart_rank": 2,
            "is_trending": True,
            "source_name": "Deezer Top Chart",
            "preview_label": "30s MP3 preview",
            "license": "30s promotional preview",
            "license_url": "https://www.deezer.com/track/101",
            "attribution_required": False,
            "attribution": "Neon Drift Phonk — DJ Pulse",
        },
        {
            "id": "it_202",
            "title": "Golden Hour Breeze",
            "artist": "Mira Acoustic",
            "creator": "Mira Acoustic",
            "audio_url": "https://cdn.example.com/golden_hour.m4a",
            "source_url": "https://music.apple.com/track/202",
            "artwork_url": "https://cdn.example.com/art2.jpg",
            "duration_seconds": 30,
            "bpm": None,
            "genre": "Acoustic",
            "mood_tags": ["calm", "sunset", "aesthetic", "lofi"],
            "popularity_score": 0.78,
            "chart_rank": 7,
            "is_trending": True,
            "source_name": "Apple Top (India)",
            "preview_label": "30s AAC preview",
            "license": "30s promotional preview",
            "license_url": "https://music.apple.com/track/202",
            "attribution_required": False,
            "attribution": "Golden Hour Breeze — Mira Acoustic",
        },
        {
            "id": "au_303",
            "title": "Midnight Gym Anthem",
            "artist": "Kairo Beats",
            "creator": "Kairo Beats",
            "audio_url": "https://api.audius.co/v1/tracks/303/stream",
            "source_url": "https://audius.co/kairo/midnight-gym",
            "artwork_url": "https://cdn.example.com/art3.jpg",
            "duration_seconds": 145,
            "bpm": None,
            "genre": "Hip-Hop/Rap",
            "mood_tags": ["motivational", "gym", "workout", "energetic"],
            "popularity_score": 0.85,
            "chart_rank": 4,
            "is_trending": True,
            "source_name": "Audius Trending",
            "preview_label": "Full track stream",
            "license": "Audius free creator stream",
            "license_url": "https://audius.co/kairo/midnight-gym",
            "attribution_required": True,
            "attribution": "Midnight Gym Anthem — Kairo Beats",
        },
        {
            "id": "dz_404",
            "title": "City Lights Groove",
            "artist": "Vibe Collective",
            "creator": "Vibe Collective",
            "audio_url": "https://cdn.example.com/city_lights.mp3",
            "source_url": "https://www.deezer.com/track/404",
            "artwork_url": "",
            "duration_seconds": 30,
            "bpm": 122.0,
            "genre": "Dance",
            "mood_tags": ["upbeat", "pop", "dance"],
            "popularity_score": 0.81,
            "chart_rank": 5,
            "is_trending": True,
            "source_name": "Deezer Top Chart",
            "preview_label": "30s MP3 preview",
            "license": "30s promotional preview",
            "license_url": "https://www.deezer.com/track/404",
            "attribution_required": False,
            "attribution": "City Lights Groove — Vibe Collective",
        },
        # Duplicate title+artist from another source to test deduplication
        {
            "id": "it_999",
            "title": "Neon Drift Phonk",
            "artist": "DJ Pulse",
            "creator": "DJ Pulse",
            "audio_url": "https://cdn.example.com/neon_drift_dup.m4a",
            "source_url": "https://music.apple.com/track/999",
            "artwork_url": "",
            "duration_seconds": 30,
            "bpm": None,
            "genre": "Electronic",
            "mood_tags": ["electronic"],
            "popularity_score": 0.70,
            "chart_rank": None,
            "is_trending": False,
            "source_name": "Apple Music Search",
            "preview_label": "30s AAC preview",
            "license": "30s promotional preview",
            "license_url": "https://music.apple.com/track/999",
            "attribution_required": False,
            "attribution": "Neon Drift Phonk — DJ Pulse",
        },
    ]


class AudioRecommendationModelTests(TestCase):
    def setUp(self):
        cache.clear()

    def test_profile_infers_high_energy_from_uploaded_fast_video_without_description(self):
        profile = build_reel_profile(
            description="",
            mood="auto",
            video_features={
                "duration_seconds": 11.2,
                "motion_energy": 0.82,
                "cut_rate": 4.8,
                "brightness": 0.32,
                "warmth": 0.40,
                "aspect_ratio": "9:16 vertical",
                "filename": "gym_pr_edit.mp4",
            },
            region="in",
        )
        self.assertTrue(profile["has_video_analysis"])
        self.assertEqual(profile["detected_mood"], "motivational")
        self.assertGreaterEqual(profile["target_bpm"], 122.0)
        self.assertGreaterEqual(profile["target_energy"], 0.74)
        self.assertIn("high motion", profile["visual_tags"])
        self.assertIn("fast cuts", profile["visual_tags"])

    def test_profile_infers_calm_aesthetic_from_slow_warm_video(self):
        profile = build_reel_profile(
            description="",
            mood="auto",
            video_features={
                "duration_seconds": 18.0,
                "motion_energy": 0.16,
                "cut_rate": 0.7,
                "brightness": 0.64,
                "warmth": 0.68,
            },
            region="in",
        )
        self.assertEqual(profile["detected_mood"], "calm and aesthetic")
        self.assertLessEqual(profile["target_bpm"], 102.0)

    @patch("insights_app.growth_coach.audio_recommender._gather_candidates")
    def test_recommender_returns_4_deduplicated_playable_tracks_ranked_for_reel(self, mock_gather):
        mock_gather.return_value = _sample_candidate_pool()

        result = recommend_reel_audio(
            description="intense gym workout transformation",
            mood="auto",
            video_features={
                "duration_seconds": 14.0,
                "motion_energy": 0.78,
                "cut_rate": 4.2,
                "brightness": 0.42,
            },
            region="in",
            limit=4,
        )
        tracks = result["tracks"]
        self.assertEqual(len(tracks), 4)
        for track in tracks:
            self.assertTrue(track["audio_url"].startswith("http"))
            self.assertIn("match_score", track)
            self.assertIn("match_reasons", track)

        # Deduplicated: "Neon Drift Phonk" appears once and keeps the Deezer version with BPM
        titles = [t["title"] for t in tracks]
        self.assertEqual(titles.count("Neon Drift Phonk"), 1)
        # Fast-cut high-energy workout Reel should rank energetic/motivational tracks at the top over Golden Hour Breeze
        self.assertNotEqual(tracks[0]["title"], "Golden Hour Breeze")

    @patch("insights_app.growth_coach.audio_recommender._gather_candidates")
    def test_calm_aesthetic_reel_rejects_off_vibe_phonk_chart_hit_at_top(self, mock_gather):
        calm_extra = {
            "id": "au_505",
            "title": "Soft Morning Lofi",
            "artist": "Lofi Horizon",
            "creator": "Lofi Horizon",
            "audio_url": "https://api.audius.co/v1/tracks/505/stream",
            "source_url": "https://audius.co/lofi/soft-morning",
            "artwork_url": "",
            "duration_seconds": 120,
            "bpm": 84.0,
            "genre": "Ambient",
            "mood_tags": ["chill", "lofi", "calm", "aesthetic"],
            "popularity_score": 0.48,
            "chart_rank": None,
            "is_trending": False,
            "source_name": "Audius",
            "preview_label": "Full track stream",
            "license": "Audius free creator stream",
            "license_url": "https://audius.co/lofi/soft-morning",
            "attribution_required": True,
            "attribution": "Soft Morning Lofi — Lofi Horizon",
            "_query_hint": "lofi chill beats",
            "_from_targeted_query": True,
        }
        mock_gather.return_value = _sample_candidate_pool() + [calm_extra]

        result = recommend_reel_audio(
            description="morning coffee sunset aesthetic",
            mood="calm and aesthetic",
            video_features={"duration_seconds": 16.0, "motion_energy": 0.18, "cut_rate": 0.8, "brightness": 0.65, "warmth": 0.68},
            region="us",
            limit=3,
        )
        tracks = result["tracks"]
        self.assertEqual(len(tracks), 3)
        self.assertIn(tracks[0]["title"], {"Soft Morning Lofi", "Golden Hour Breeze"})
        self.assertNotEqual(tracks[0]["title"], "Neon Drift Phonk")

    def test_musical_query_builder_avoids_literal_non_music_prose_and_keeps_music_intent(self):
        non_music_profile = build_reel_profile(
            description="skincare routine morning glow",
            mood="auto",
            region="us",
        )
        self.assertEqual(non_music_profile["detected_mood"], "calm and aesthetic")
        self.assertFalse(any("skincare" in q for q in non_music_profile["search_queries"]))

        music_profile = build_reel_profile(
            description="night car edit phonk drift",
            mood="auto",
            region="us",
        )
        self.assertTrue(any("phonk" in q for q in music_profile["search_queries"]))

    def test_clean_music_filter_rejects_karaoke_podcasts_and_noise(self):
        self.assertFalse(_is_clean_music_track("Blinding Lights (Karaoke Version)", "Studio Hits", "Pop", 180))
        self.assertFalse(_is_clean_music_track("10 Hour White Noise Sleep Sounds", "Calm Sleep", "Ambient", 300))
        self.assertFalse(_is_clean_music_track("Tech Talk", "Creator", "Podcasts", 200))
        self.assertTrue(_is_clean_music_track("Midnight City", "M83", "Electronic", 243))

    @patch("insights_app.growth_coach.audio_recommender._gather_candidates")
    def test_recommender_requires_video_or_description(self, mock_gather):
        result = recommend_reel_audio(description="", mood="auto", video_features=None)
        self.assertEqual(result["tracks"], [])
        self.assertIn("Upload a Reel video", result["message"])
        mock_gather.assert_not_called()

    @patch("insights_app.growth_coach.audio_sources.fetch_audius_trending")
    @patch("insights_app.growth_coach.audio_sources.fetch_deezer_chart")
    @patch("insights_app.growth_coach.audio_sources.fetch_apple_chart")
    def test_trending_audios_interleaves_and_boosts_cross_chart_hits(self, mock_apple, mock_deezer, mock_audius):
        pool = _sample_candidate_pool()
        mock_apple.return_value = [pool[1], pool[4]]  # includes Neon Drift Phonk on Apple too
        mock_deezer.return_value = [pool[0], pool[3]]
        mock_audius.return_value = [pool[2]]

        res = fetch_trending_audios(region="in", category="all", limit=10)
        self.assertEqual(res["region"], "in")
        self.assertEqual(res["region_label"], "India")
        self.assertEqual(len(res["tracks"]), 4)  # Neon Drift Phonk deduplicated across Apple & Deezer
        for track in res["tracks"]:
            self.assertTrue(track["audio_url"])

    def test_instagram_login_keeps_facebook_login_disabled(self):
        with self.settings(
            INSTAGRAM_APP_ID="123456",
            INSTAGRAM_REDIRECT_URI="https://127.0.0.1:8000/instagram/callback/",
        ):
            url = build_authorization_url("state-xyz")
        self.assertIn("enable_fb_login=0", url)


class GrowthCoachAudioEndpointTests(TestCase):
    def setUp(self):
        cache.clear()
        User = get_user_model()
        self.user = User.objects.create_user(username="creator1", password="StrongPassword123!")

    def test_audio_endpoints_require_login(self):
        resp = self.client.post(
            reverse("growth_coach_audio_recommend"),
            data=json.dumps({"description": "sunset beach"}),
            content_type="application/json",
        )
        self.assertEqual(resp.status_code, 302)
        resp2 = self.client.get(reverse("growth_coach_audio_trending"))
        self.assertEqual(resp2.status_code, 302)

    @patch("insights_app.growth_coach.audio_recommender._gather_candidates")
    def test_recommend_endpoint_json_and_multipart_video_upload(self, mock_gather):
        mock_gather.return_value = _sample_candidate_pool()
        self.client.force_login(self.user)

        # 1. JSON with uploaded video signals only (no text description)
        resp = self.client.post(
            reverse("growth_coach_audio_recommend"),
            data=json.dumps({
                "description": "",
                "mood": "auto",
                "region": "in",
                "video_features": {
                    "duration_seconds": 12.5,
                    "motion_energy": 0.72,
                    "cut_rate": 3.8,
                    "brightness": 0.48,
                },
            }),
            content_type="application/json",
        )
        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        self.assertEqual(len(data["tracks"]), 4)
        self.assertTrue(data["profile"]["has_video_analysis"])

        # 2. Multipart video upload directly
        fake_reel = SimpleUploadedFile("travel_mountain_vlog.mp4", b"ftypmp42...", content_type="video/mp4")
        resp_mp = self.client.post(
            reverse("growth_coach_audio_recommend"),
            data={"video": fake_reel, "region": "us"},
        )
        self.assertEqual(resp_mp.status_code, 200)
        self.assertGreaterEqual(len(resp_mp.json()["tracks"]), 3)

        # 3. Empty request rejected cleanly
        resp_empty = self.client.post(
            reverse("growth_coach_audio_recommend"),
            data=json.dumps({"description": "", "mood": "auto"}),
            content_type="application/json",
        )
        self.assertEqual(resp_empty.status_code, 400)

    @patch("insights_app.growth_coach.audio_sources.fetch_audius_trending")
    @patch("insights_app.growth_coach.audio_sources.fetch_deezer_chart")
    @patch("insights_app.growth_coach.audio_sources.fetch_apple_chart")
    def test_trending_endpoint_get_and_post(self, mock_apple, mock_deezer, mock_audius):
        pool = _sample_candidate_pool()
        mock_apple.return_value = [pool[1]]
        mock_deezer.return_value = [pool[0], pool[3]]
        mock_audius.return_value = [pool[2]]
        self.client.force_login(self.user)

        resp_get = self.client.get(reverse("growth_coach_audio_trending"), {"region": "in", "category": "all"})
        self.assertEqual(resp_get.status_code, 200)
        self.assertEqual(len(resp_get.json()["tracks"]), 4)

        resp_post = self.client.post(
            reverse("growth_coach_audio_trending"),
            data=json.dumps({"region": "us", "category": "electronic", "limit": 8}),
            content_type="application/json",
        )
        self.assertEqual(resp_post.status_code, 200)
        self.assertGreaterEqual(len(resp_post.json()["tracks"]), 1)

    def test_growth_coach_page_renders_audio_studio_even_without_instagram_sync(self):
        self.client.force_login(self.user)
        resp = self.client.get(reverse("growth_coach"))
        self.assertEqual(resp.status_code, 200)
        html = resp.content.decode("utf-8")
        self.assertIn("Match Audio to My Reel", html)
        self.assertIn("Public Chart &amp; Creator Tracks", html)
        self.assertIn("reelVideoInput", html)
        self.assertIn("/growth-coach/audio/recommend/", html)
        self.assertIn("/growth-coach/audio/trending/", html)


def _sample_brief():
    return {
        "sample_size": 12,
        "total_reach": 14400,
        "avg_reach": 1200.0,
        "avg_engagement": 140.0,
        "engagement_rate": "11.67% (total post interactions divided by total reach).",
        "top_post": {
            "media_type": "REELS",
            "reach": 3400,
            "likes": 310,
            "comments": 24,
            "shares": 45,
            "saves": 62,
            "timestamp": "2026-12-01 18:30",
            "permalink": "https://www.instagram.com/reel/ABC123/",
            "embed_url": "https://www.instagram.com/reel/ABC123/embed/",
            "media_url": "https://scontent.cdninstagram.com/" + ("x" * 400),
            "caption": "Morning coffee routine #aesthetic #coffee",
        },
        "top_reel": {
            "reach": 3400,
            "likes": 310,
            "comments": 24,
            "shares": 45,
            "saves": 62,
            "reach_multiple": 2.83,
            "avg_watch_time_display": "11.40 sec",
            "total_watch_time_display": "5 min 20.0 sec",
            "skip_rate_pct": 28.5,
            "three_second_hold_pct": 71.5,
            "audio_type": "MUSIC",
            "timestamp": "2026-12-01 18:30",
            "permalink": "https://www.instagram.com/reel/ABC123/",
            "embed_url": "https://www.instagram.com/reel/ABC123/embed/",
            "media_url": "https://scontent.cdninstagram.com/" + ("y" * 400),
            "caption": "Morning coffee routine #aesthetic #coffee",
        },
        "reels": [
            {
                "timestamp": "2026-12-01 18:30",
                "reach": 3400,
                "likes": 310,
                "shares": 45,
                "saves": 62,
                "avg_watch_time_display": "11.40 sec",
                "skip_rate_pct": 28.5,
                "permalink": "https://www.instagram.com/reel/ABC123/",
                "media_url": "https://scontent.cdninstagram.com/" + ("z" * 400),
                "caption": "Morning coffee routine",
            }
        ],
        "audio_performance": [
            {"audio_type": "MUSIC", "posts": 7, "avg_reach": 1500.0, "avg_interactions": 180.0},
            {"audio_type": "ORIGINAL_SOUND", "posts": 5, "avg_reach": 850.0, "avg_interactions": 90.0},
        ],
        "formats": [{"name": "REELS", "posts": 8, "avg_reach": 1450.0, "avg_engagement": 165.0}],
        "best_days": [{"label": "Sunday", "posts": 4, "avg_reach": 1820.0}],
        "best_hours": [{"label": "18:00–19:00", "posts": 5, "avg_reach": 1750.0}],
        "hashtags": [{"tag": "#aesthetic", "posts": 6, "avg_reach": 1600.0}],
        "actions": ["Repeat your strongest Reel hook structure this week."],
        "account_metrics": {"reach": 14400},
    }


class JarvisRateLimitFallbackTests(TestCase):
    def setUp(self):
        cache.clear()

    def test_compact_context_strips_long_urls_to_save_tokens(self):
        compact = _compact_context(_sample_brief())
        serialized = json.dumps(compact)
        self.assertNotIn("cdninstagram.com", serialized)
        self.assertNotIn("embed_url", serialized)
        self.assertNotIn("permalink", serialized)
        self.assertEqual(compact["top_reel"]["reach"], 3400)

    @patch("insights_app.growth_coach.llm_client.requests.post")
    def test_groq_429_automatically_falls_back_to_next_model_and_caches_cooldown(self, mock_post):
        rate_limited_resp = MagicMock(status_code=429, headers={"retry-after": "60"})
        ok_resp = MagicMock(status_code=200, ok=True)
        ok_resp.json.return_value = {
            "choices": [{"message": {"content": "Your reach averaged 1200 per post with strong watch time."}}]
        }
        mock_post.side_effect = [rate_limited_resp, ok_resp]

        with patch.dict(os.environ, {"GROQ_API_KEY": "gsk_test_123", "GROQ_MODEL": "openai/gpt-oss-120b"}, clear=False):
            text, meta = call_free_llm([{"role": "user", "content": "How did my account do?"}])
            self.assertIn("1200", text)
            self.assertEqual(meta["provider"], "groq")
            self.assertEqual(meta["model"], "openai/gpt-oss-20b")

            # Next call should skip the cooled-down primary model immediately without hitting 429 again
            mock_post.reset_mock()
            mock_post.side_effect = [ok_resp]
            text2, meta2 = call_free_llm([{"role": "user", "content": "What next?"}])
            self.assertTrue(text2)
            self.assertEqual(meta2["model"], "openai/gpt-oss-20b")
            self.assertEqual(mock_post.call_count, 1)

    @patch("insights_app.growth_coach.llm_client.requests.post")
    def test_answer_creator_question_uses_smart_local_fallback_when_all_models_throttled(self, mock_post):
        mock_post.return_value = MagicMock(status_code=429, headers={"retry-after": "60"})
        brief = _sample_brief()

        with patch.dict(os.environ, {"GROQ_API_KEY": "gsk_test_123"}, clear=False):
            day_answer, err1 = answer_creator_question("What is the best day and time to post?", brief)
            self.assertEqual(err1, "")
            self.assertIn("Sunday", day_answer)
            self.assertIn("18:00", day_answer)

            music_answer, err2 = answer_creator_question("Should I use music or original audio?", brief)
            self.assertEqual(err2, "")
            self.assertIn("1500", music_answer)

            tag_answer, err3 = answer_creator_question("Which hashtags work best for me?", brief)
            self.assertEqual(err3, "")
            self.assertIn("aesthetic", tag_answer)

    @patch("insights_app.growth_coach.chat.call_free_llm")
    def test_initial_briefing_is_cached_across_repeat_calls(self, mock_llm):
        mock_llm.return_value = ("Your total reach was 14400 across 12 posts.", {"provider": "groq", "model": "openai/gpt-oss-120b"})
        brief = _sample_brief()
        q = "Give me a spoken, conversational briefing of my latest Instagram account performance."

        ans1, _ = answer_creator_question(q, brief, history=[])
        ans2, _ = answer_creator_question(q, brief, history=[])
        self.assertEqual(ans1, ans2)
        self.assertEqual(mock_llm.call_count, 1)


class CreatorCalendarTests(TestCase):
    def setUp(self):
        cache.clear()
        self.temp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp_dir.cleanup)
        User = get_user_model()
        self.user = User.objects.create_user(username="calcreator", password="StrongPassword123!")

    def test_weekly_calendar_auto_statuses_and_instagram_daily_mix(self):
        # Wednesday Dec 2, 2026 inside Mon Nov 30 .. Sun Dec 6 week
        fake_today = date(2026, 12, 2)
        with override_settings(INSTAGRAM_CACHE_ROOT=Path(self.temp_dir.name)):
            cal = build_weekly_calendar(self.user.id, brief=_sample_brief(), today_override=fake_today)

        self.assertEqual(len(cal["days"]), 7)
        self.assertEqual(cal["summary"]["posted"], 2)    # Mon Nov 30, Tue Dec 1
        self.assertEqual(cal["summary"]["pending"], 1)   # Wed Dec 2 (today)
        self.assertEqual(cal["summary"]["upcoming"], 4)  # Thu..Sun

        statuses = [d["status"] for d in cal["days"]]
        self.assertEqual(statuses, ["posted", "posted", "pending", "upcoming", "upcoming", "upcoming", "upcoming"])

        groups = {d["format_group"] for d in cal["days"]}
        self.assertEqual(groups, {"reel", "carousel", "post"})

    def test_synced_post_on_today_marks_today_posted(self):
        fake_today = date(2026, 12, 2)
        brief = _sample_brief()
        brief["posts"] = [{"date": "2026-12-02 18:15", "reach": 2150, "media_type": "REELS", "caption": "Today shoot"}]

        with override_settings(INSTAGRAM_CACHE_ROOT=Path(self.temp_dir.name)):
            cal = build_weekly_calendar(self.user.id, brief=brief, today_override=fake_today)

        today_day = [d for d in cal["days"] if d["is_today"]][0]
        self.assertEqual(today_day["status"], "posted")
        self.assertIsNotNone(today_day["synced_post"])
        self.assertEqual(today_day["synced_post"]["reach"], 2150)

    def test_calendar_endpoints_update_and_refresh(self):
        self.client.force_login(self.user)
        with override_settings(INSTAGRAM_CACHE_ROOT=Path(self.temp_dir.name)):
            page = self.client.get(reverse("growth_coach"))
            self.assertEqual(page.status_code, 200)
            self.assertIn("Creator Content Calendar", page.content.decode("utf-8"))

            week_resp = self.client.get(reverse("growth_coach_calendar_week"), {"week_offset": 0})
            self.assertEqual(week_resp.status_code, 200)
            week_data = week_resp.json()
            target_date = week_data["days"][3]["date"]

            upd_resp = self.client.post(
                reverse("growth_coach_calendar_update"),
                data=json.dumps({
                    "date": target_date,
                    "week_start": week_data["week_start"],
                    "title": "Custom Reel Shoot",
                    "idea": "Film a 10s morning routine transition.",
                    "status": "posted",
                }),
                content_type="application/json",
            )
            self.assertEqual(upd_resp.status_code, 200)
            updated_day = [d for d in upd_resp.json()["days"] if d["date"] == target_date][0]
            self.assertEqual(updated_day["title"], "Custom Reel Shoot")
            self.assertEqual(updated_day["status"], "posted")

            with patch("insights_app.growth_coach.calendar_service.call_free_llm", return_value=(None, {"configured": False})):
                ref_resp = self.client.post(
                    reverse("growth_coach_calendar_refresh"),
                    data=json.dumps({"week_start": week_data["week_start"], "use_ai": True}),
                    content_type="application/json",
                )
            self.assertEqual(ref_resp.status_code, 200)
            self.assertEqual(len(ref_resp.json()["days"]), 7)


class CalmCreatorRedesignAndOwlTests(TestCase):
    def setUp(self):
        cache.clear()
        self.temp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp_dir.cleanup)
        User = get_user_model()
        self.user = User.objects.create_user(username="owlcreator", password="StrongPassword123!")

    def test_authenticated_pages_send_no_store_headers_and_logout_blocks_back_cache(self):
        self.client.force_login(self.user)
        with override_settings(INSTAGRAM_CACHE_ROOT=Path(self.temp_dir.name)):
            for url_name in ("dashboard", "growth_coach", "instagram_setup"):
                resp = self.client.get(reverse(url_name))
                self.assertEqual(resp.status_code, 200)
                cc = resp.headers.get("Cache-Control", "").lower()
                self.assertIn("no-store", cc)
                self.assertIn("no-cache", cc)
                self.assertEqual(resp.headers.get("Pragma"), "no-cache")
                html = resp.content.decode("utf-8")
                self.assertRegex(html, r"calm_creator(\.[a-f0-9]+)?\.css")
                self.assertIn("event.persisted", html)

            logout_resp = self.client.post(reverse("logout"))
            self.assertEqual(logout_resp.status_code, 302)
            self.assertIn("/login/", logout_resp.headers.get("Location", ""))
            self.assertIn("no-store", logout_resp.headers.get("Cache-Control", "").lower())

            after_dash = self.client.get(reverse("dashboard"))
            self.assertEqual(after_dash.status_code, 302)
            self.assertIn("/login/", after_dash.headers.get("Location", ""))

    def test_public_pages_render_calm_creator_theme(self):
        for url_name in ("login", "signup", "privacy_policy"):
            resp = self.client.get(reverse(url_name))
            self.assertEqual(resp.status_code, 200)
            self.assertRegex(resp.content.decode("utf-8"), r"calm_creator(\.[a-f0-9]+)?\.css")

    def test_growth_coach_uses_owl_mascot_and_removes_unnecessary_ai_remarks(self):
        self.client.force_login(self.user)
        with override_settings(INSTAGRAM_CACHE_ROOT=Path(self.temp_dir.name)):
            resp = self.client.get(reverse("growth_coach"))
            self.assertEqual(resp.status_code, 200)
            html = resp.content.decode("utf-8")
            self.assertIn("owlMascotBtn", html)
            self.assertIn("owl-svg", html)
            self.assertNotIn("JARVIS", html)
            self.assertNotIn("Groq-powered", html)
            self.assertNotIn("Your Instagram access token is not sent to Groq", html)

    def test_owl_recent_reel_brief_and_complete_account_analysis(self):
        brief = _sample_brief()
        brief["posts"] = [
            {"date": "2026-12-01 10:00", "media_type": "REELS", "reach": 900, "likes": 40, "comments": 3, "shares": 2, "saves": 5, "caption": "Older reel"},
            {"date": "2026-12-06 18:30", "media_type": "REELS", "reach": 2650, "likes": 195, "comments": 14, "shares": 28, "saves": 33, "caption": "Latest evening reel"},
        ]

        recent_ans, err = answer_creator_question("Give me a quick brief of my most recent Reel you posted.", brief)
        self.assertEqual(err, "")
        self.assertIn("2650", recent_ans)
        self.assertIn("Latest evening reel", recent_ans)
        self.assertIn("complete account analysis", recent_ans.lower())

        with patch("insights_app.growth_coach.chat.call_free_llm", return_value=(None, {"configured": False})):
            full_ans, err2 = answer_creator_question("Give me a complete account analysis", brief)
        self.assertEqual(err2, "")
        self.assertIn("14400", full_ans)
        self.assertIn("1200", full_ans)

    def test_recent_carousel_analysis_and_calendar_posted_different_auto_update(self):
        csv_path = Path(self.temp_dir.name) / "instagram_data.csv"
        csv_path.write_text(
            "Post ID,Date,Media Type,Media Product Type,Caption,Hashtags,Permalink,Media URL,Audio Type,Likes,Comments,Shares,Saves,Views,Reach,Impressions,Total Interactions\n"
            "p1,2026-12-03T12:00:00+0000,VIDEO,REELS,Workout reel,#gym,https://instagram.com/reel/r1/,,MUSIC,100,5,8,10,500,450,450,123\n"
            "p2,2026-12-06T12:30:00+0000,CAROUSEL_ALBUM,FEED,5 Sunday tips carousel,#tips,https://instagram.com/p/c1/,,,240,18,12,45,0,1820,1820,315\n",
            encoding="utf-8",
        )
        brief = build_growth_brief(csv_path)
        self.assertEqual(brief["recent_post"]["media_type"], "CAROUSEL_ALBUM")
        self.assertEqual(brief["recent_post"]["reach"], 1820)

        compact = _compact_context(brief)
        self.assertEqual(compact["recent_posts"][0]["type"], "CAROUSEL_ALBUM")
        self.assertEqual(compact["recent_posts"][0]["reach"], 1820)

        # Asking Owl for recent post analysis or Dec 6 carousel returns the carousel stats
        recent_post_ans, err1 = answer_creator_question("Give me recent post analysis", brief)
        self.assertEqual(err1, "")
        self.assertIn("Carousel", recent_post_ans)
        self.assertIn("1820", recent_post_ans)

        dec6_ans, err2 = answer_creator_question("How did my carousel on Dec 6 perform?", brief)
        self.assertEqual(err2, "")
        self.assertIn("Carousel", dec6_ans)
        self.assertIn("1820", dec6_ans)

        # Asking for recent Reel brief also notifies about the newer Dec 6 Carousel
        reel_ans, err3 = answer_creator_question("Give me a quick brief of my most recent Reel you posted.", brief)
        self.assertEqual(err3, "")
        self.assertIn("450", reel_ans)
        self.assertIn("Carousel", reel_ans)

        # Calendar on Sunday Dec 6 suggested a Reel, but user posted a Carousel -> keeps suggestion AND marks Posted instead
        with override_settings(INSTAGRAM_CACHE_ROOT=Path(self.temp_dir.name)):
            cal = build_weekly_calendar(self.user.id, brief=brief, today_override=date(2026, 12, 6))
        sunday = cal["days"][6]
        self.assertEqual(sunday["format_label"], "Recap / Vibe Reel")  # kept suggestion
        self.assertEqual(sunday["status"], "posted")
        self.assertTrue(sunday["posted_different"])
        self.assertEqual(sunday["synced_post"]["actual_label"], "Carousel")
        self.assertEqual(sunday["synced_post"]["reach"], 1820)

    def test_standout_five_cards_and_deep_reel_star_performer_and_selector(self):
        csv_dir = Path(self.temp_dir.name) / "instagram" / str(self.user.id)
        csv_dir.mkdir(parents=True, exist_ok=True)
        csv_path = csv_dir / "instagram_data.csv"
        csv_path.write_text(
            "Post ID,Date,Media Type,Media Product Type,Caption,Hashtags,Permalink,Media URL,Audio Type,Likes,Comments,Shares,Saves,Views,Reach,Impressions,Total Interactions,Reel Avg Watch Time,Reel Total Watch Time,Reel Skip Rate\n"
            "r_june9,2026-06-09T12:00:00+0000,VIDEO,REELS,June 9 chill walk,#walk,https://instagram.com/reel/june9/,,MUSIC,10,0,0,1,400,500,400,11,4200,1680000,52.0\n"
            "r_viral,2026-06-12T18:00:00+0000,VIDEO,REELS,55 shares tutorial hook,#tutorial,https://instagram.com/reel/viral55/,,ORIGINAL_SOUND,15,1,55,4,449,390,449,75,11200,5028800,18.5\n"
            "c_likes,2026-06-14T15:00:00+0000,CAROUSEL_ALBUM,FEED,Design breakdown slides,#design,https://instagram.com/p/car1/,,,210,8,6,22,0,460,460,246,,,\n"
            "p_cmnt,2026-06-16T11:00:00+0000,IMAGE,FEED,Ask me anything post,#ama,https://instagram.com/p/img1/,,,48,24,3,7,0,380,380,82,,,\n",
            encoding="utf-8",
        )

        brief = build_growth_brief(csv_path)

        # Star performer uses multi-signal scoring, so 449 views + 55 shares + 4 saves beats June 9 500-reach / 0-shares Reel
        self.assertIsNotNone(brief["top_reel"])
        self.assertEqual(brief["top_reel"]["id"], "r_viral")
        self.assertTrue(brief["top_reel"]["is_star"])
        self.assertIn("shares", brief["top_reel"]["star_justification"].lower())
        self.assertEqual(brief["default_deep_item"]["id"], "r_viral")

        # Deep items include all 4 posts across Reels, Carousels, and Single Posts with top_reel first
        self.assertEqual(len(brief["deep_items"]), 4)
        self.assertEqual(brief["deep_items"][0]["id"], "r_viral")
        deep_ids = {item["id"] for item in brief["deep_items"]}
        self.assertEqual(deep_ids, {"r_june9", "r_viral", "c_likes", "p_cmnt"})

        # Standout Content returns all 5 requested cards with previews and exact winners
        cards = {card["key"]: card for card in brief["standout_cards"]}
        self.assertEqual(
            [card["key"] for card in brief["standout_cards"]],
            ["most_liked", "most_viewed", "most_shared", "most_commented", "most_replayed"],
        )
        self.assertEqual(cards["most_liked"]["permalink"], "https://instagram.com/p/car1/")
        self.assertEqual(cards["most_liked"]["primary_value"], 210)
        self.assertEqual(cards["most_viewed"]["permalink"], "https://instagram.com/reel/viral55/")
        self.assertEqual(cards["most_viewed"]["primary_value"], 449)
        self.assertEqual(cards["most_shared"]["permalink"], "https://instagram.com/reel/viral55/")
        self.assertEqual(cards["most_shared"]["primary_value"], 55)
        self.assertEqual(cards["most_commented"]["permalink"], "https://instagram.com/p/img1/")
        self.assertEqual(cards["most_commented"]["primary_value"], 24)
        self.assertEqual(cards["most_replayed"]["permalink"], "https://instagram.com/reel/viral55/")
        self.assertTrue(cards["most_replayed"]["available"])
        self.assertEqual(cards["most_liked"]["embed_url"], "https://www.instagram.com/p/car1/embed/")

        # Render full Growth Coach page with active connection + fresh cache
        from .models import InstagramConnection
        from .services.cache import schedule_cache_expiry

        InstagramConnection.objects.create(
            user=self.user,
            instagram_user_id="ig_999",
            instagram_username="owlcreator",
            access_token_encrypted="tok",
            is_active=True,
        )
        self.client.force_login(self.user)
        with patch("insights_app.services.cache.CACHE_ROOT", Path(self.temp_dir.name)):
            with override_settings(INSTAGRAM_CACHE_ROOT=Path(self.temp_dir.name)):
                schedule_cache_expiry(self.user.id, ttl_seconds=3600, files=["instagram_data.csv"])
                resp = self.client.get(reverse("growth_coach"))

        self.assertEqual(resp.status_code, 200)
        html = resp.content.decode("utf-8")
        for title in (
            "Most Liked Content",
            "Most Viewed Content",
            "Most Shared Content",
            "Most Commented Content",
            "Most Replayed Content",
        ):
            self.assertIn(title, html)
        self.assertIn("deepContentSelect", html)
        self.assertIn("deepContentSeed", html)
        self.assertIn("55 shares tutorial hook", html)
        self.assertIn("Design breakdown slides", html)

