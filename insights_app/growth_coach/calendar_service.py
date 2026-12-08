"""Weekly Instagram Creator Calendar service with automatic day-status progression.

Generates one distinct Instagram content type per day (varied Reel styles,
Carousels, and Single Posts) with short, actionable prep ideas tailored to
the creator's synced Instagram insights (best hours, top formats, hashtags,
and top Reels). Automatically updates statuses as days advance:
- Past days (< today): Posted
- Today (== today): Pending (or Posted once synced / marked posted)
- Future days (> today): Upcoming
"""
from datetime import date, datetime, timedelta
import json
from pathlib import Path
import re
from zoneinfo import ZoneInfo

from django.conf import settings
from django.utils import timezone

from .llm_client import call_free_llm

DAILY_BLUEPRINT = [
    {
        "weekday": 0,
        "format_group": "reel",
        "format_label": "Hook Reel",
        "visual_badge": "7–15s · Fast Hook",
        "default_time": "06:00 PM",
        "variants": [
            ("3-Second Problem Hook", "Open with a bold 1-line mistake in {topic} and show the quick fix in 2 cuts."),
            ("Unpopular Opinion Reel", "Share one surprising truth about {topic} over b-roll with bold on-screen text."),
            ("Stop-Scrolling Transformation", "Show the 'after' result in second 1, then rewind quickly to how you did it."),
        ],
    },
    {
        "weekday": 1,
        "format_group": "carousel",
        "format_label": "Saveable Carousel",
        "visual_badge": "5 Slides · Save CTA",
        "default_time": "11:30 AM",
        "variants": [
            ("5-Step Checklist to Save", "Slide 1: clear promise on {topic}. Slides 2–4: 1 action each. Slide 5: Save reminder."),
            ("Beginner vs Pro Breakdown", "Compare 4 common {topic} habits side-by-side so followers bookmark for later."),
            ("Mini Toolkit Guide", "Share 4 tools, steps, or habits you actually use for {topic} in clean swipe cards."),
        ],
    },
    {
        "weekday": 2,
        "format_group": "reel",
        "format_label": "BTS / Story Reel",
        "visual_badge": "15–25s · Storytelling",
        "default_time": "06:30 PM",
        "variants": [
            ("Behind the Scenes Process", "Film 4 short clips of your real {topic} workflow and narrate what goes wrong and right."),
            ("Day-in-the-Life Snapshot", "Stitch 3–5 candid vertical clips showing how you prep {topic} today."),
            ("How This Really Happened", "Tell a quick 20s story behind a recent win or lesson in {topic}."),
        ],
    },
    {
        "weekday": 3,
        "format_group": "post",
        "format_label": "Value Post",
        "visual_badge": "Single Post · Visual Tip",
        "default_time": "12:30 PM",
        "variants": [
            ("One-Glance Cheat Sheet", "Design one crisp graphic summarizing a rule or framework in {topic}."),
            ("Shareable Quote / Takeaway", "Post a clean visual statement about {topic} that sparks comments in your niche."),
            ("Before / After Snapshot", "Share one clear still comparison with a short 2-line story in the caption."),
        ],
    },
    {
        "weekday": 4,
        "format_group": "reel",
        "format_label": "Tutorial / Demo Reel",
        "visual_badge": "15–30s · Step-by-Step",
        "default_time": "05:30 PM",
        "variants": [
            ("Quick 3-Step How-To", "Demonstrate one practical {topic} skill step-by-step with clear captions."),
            ("60-Second Fix / Hack", "Pick one question followers ask about {topic} and demo the answer cleanly."),
            ("Side-by-Side Comparison", "Test two ways to approach {topic} on camera and show which gets better results."),
        ],
    },
    {
        "weekday": 5,
        "format_group": "carousel",
        "format_label": "Interactive Carousel",
        "visual_badge": "4–6 Slides · Q&A / Myth",
        "default_time": "01:00 PM",
        "variants": [
            ("Myth vs Reality Slides", "Bust 3 common {topic} myths and ask followers which one surprised them most."),
            ("Weekend Q&A Carousel", "Answer your top 4 audience questions on {topic}, one slide per answer."),
            ("Pick Your Favorite Poll", "Show 3 options or styles in {topic} and ask followers to vote 1, 2, or 3 below."),
        ],
    },
    {
        "weekday": 6,
        "format_group": "reel",
        "format_label": "Recap / Vibe Reel",
        "visual_badge": "10–20s · Aesthetic / Recap",
        "default_time": "07:00 PM",
        "variants": [
            ("Weekly Highlights Montage", "Cut your 5 best moments from the week to a calm or upbeat audio track."),
            ("Sunday Reset & Next Week", "Film a calm aesthetic montage of prepping for next week's {topic} goals."),
            ("Lessons From This Week", "Pair cozy b-roll with 3 quick lessons you learned while creating {topic}."),
        ],
    },
]

FORMAT_GROUPS = {
    "Hook Reel": "reel",
    "BTS / Story Reel": "reel",
    "Tutorial / Demo Reel": "reel",
    "Recap / Vibe Reel": "reel",
    "Reel": "reel",
    "Saveable Carousel": "carousel",
    "Interactive Carousel": "carousel",
    "Carousel": "carousel",
    "Value Post": "post",
    "Single Post": "post",
    "Post": "post",
}


def get_local_today():
    tz_name = getattr(settings, "INSTAGRAM_ANALYTICS_TIME_ZONE", "Asia/Kolkata")
    try:
        tz = ZoneInfo(tz_name)
    except Exception:
        tz = ZoneInfo("Asia/Kolkata")
    return timezone.localtime(timezone.now(), tz).date()


def _calendar_store_path(user_id):
    root = Path(getattr(settings, "INSTAGRAM_CACHE_ROOT", settings.BASE_DIR / "runtime_cache"))
    folder = root / "creator_calendar"
    folder.mkdir(parents=True, exist_ok=True)
    return folder / f"{int(user_id)}.json"


def _load_user_store(user_id):
    path = _calendar_store_path(user_id)
    if not path.exists():
        return {"days": {}, "week_variants": {}}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            return {"days": {}, "week_variants": {}}
        data.setdefault("days", {})
        data.setdefault("week_variants", {})
        return data
    except (OSError, json.JSONDecodeError, ValueError):
        return {"days": {}, "week_variants": {}}


def _save_user_store(user_id, store):
    path = _calendar_store_path(user_id)
    path.write_text(json.dumps(store, indent=2, ensure_ascii=False), encoding="utf-8")


def _format_hour_range_label(label):
    match = re.match(r"^\s*(\d{1,2}):(\d{2})", str(label or ""))
    if not match:
        return ""
    hour = int(match.group(1)) % 24
    minute = int(match.group(2)) % 60
    suffix = "AM" if hour < 12 else "PM"
    h12 = hour % 12 or 12
    return f"{h12:02d}:{minute:02d} {suffix}"


def _extract_creator_context(brief):
    if not isinstance(brief, dict):
        return {
            "topic": "your niche",
            "best_times": [],
            "top_format": "",
            "best_day": "",
            "synced_by_date": {},
        }

    hashtags = [
        str(item.get("tag", "")).lstrip("#").strip()
        for item in (brief.get("hashtags") or [])
        if str(item.get("tag", "")).lstrip("#").strip()
    ]
    topic_parts = [h for h in hashtags[:2] if len(h) >= 3]
    if not topic_parts:
        top_caption = str((brief.get("top_reel") or brief.get("top_post") or {}).get("caption") or "")
        words = [
            w for w in re.findall(r"[a-zA-Z]{4,}", top_caption)
            if w.lower() not in {"this", "that", "with", "from", "your", "have", "about", "reel", "post", "more", "what", "when"}
        ]
        topic_parts = words[:2]
    topic = " & ".join(topic_parts) if topic_parts else "your niche"

    best_times = []
    for item in (brief.get("best_hours") or [])[:3]:
        formatted = _format_hour_range_label(item.get("label"))
        if formatted and formatted not in best_times:
            best_times.append(formatted)

    formats = brief.get("formats") or []
    top_format = str(formats[0].get("name") or "") if formats else ""
    days = brief.get("best_days") or []
    best_day = str(days[0].get("label") or "") if days else ""

    synced_by_date = {}
    for post in (brief.get("posts") or []):
        raw_date = str(post.get("date") or "")[:10]
        if not re.match(r"^\d{4}-\d{2}-\d{2}$", raw_date):
            continue
        existing = synced_by_date.get(raw_date)
        reach = int(post.get("reach") or 0)
        mt_upper = str(post.get("media_type") or "POST").upper()
        if "REEL" in mt_upper:
            actual_group, actual_label = "reel", "Reel"
        elif "CAROUSEL" in mt_upper:
            actual_group, actual_label = "carousel", "Carousel"
        elif "IMAGE" in mt_upper or "PHOTO" in mt_upper or "FEED" in mt_upper:
            actual_group, actual_label = "post", "Single Post"
        else:
            actual_group, actual_label = "post", "Post"

        if existing is None or reach >= existing.get("reach", 0):
            synced_by_date[raw_date] = {
                "reach": reach,
                "media_type": mt_upper,
                "format_group": actual_group,
                "actual_label": actual_label,
                "caption": re.sub(r"\s+", " ", str(post.get("caption") or "")).strip()[:75],
                "permalink": str(post.get("permalink") or ""),
            }

    return {
        "topic": topic,
        "best_times": best_times,
        "top_format": top_format,
        "best_day": best_day,
        "synced_by_date": synced_by_date,
    }


def _resolve_week_start(today, week_offset=0, week_start_str=None):
    if week_start_str:
        try:
            parsed = datetime.strptime(str(week_start_str)[:10], "%Y-%m-%d").date()
            return parsed - timedelta(days=parsed.weekday())
        except ValueError:
            pass
    current_monday = today - timedelta(days=today.weekday())
    return current_monday + timedelta(days=int(week_offset or 0) * 7)


def _auto_status_for_date(day_date, today, synced_post=None):
    if synced_post:
        return "posted"
    if day_date < today:
        return "posted"
    if day_date == today:
        return "pending"
    return "upcoming"


def build_weekly_calendar(user_id, brief=None, *, week_offset=0, week_start_str=None, today_override=None):
    """Build the 7-day Monday-Sunday Instagram Creator Calendar with live statuses."""
    today = today_override or get_local_today()
    week_start = _resolve_week_start(today, week_offset=week_offset, week_start_str=week_start_str)
    week_end = week_start + timedelta(days=6)
    week_key = week_start.isoformat()

    store = _load_user_store(user_id)
    day_overrides = store.get("days") or {}
    variant_seed = int((store.get("week_variants") or {}).get(week_key, 0))
    # Subtle deterministic variation across different calendar weeks
    week_number_seed = week_start.isocalendar().week

    ctx = _extract_creator_context(brief)
    best_times = ctx["best_times"]
    synced_by_date = ctx["synced_by_date"]
    topic = ctx["topic"]

    days = []
    posted_count = 0
    pending_count = 0
    upcoming_count = 0
    today_card = None

    for idx in range(7):
        day_date = week_start + timedelta(days=idx)
        iso = day_date.isoformat()
        blueprint = DAILY_BLUEPRINT[idx]
        variants = blueprint["variants"]
        variant_idx = (variant_seed + week_number_seed + idx) % len(variants)
        default_title, default_idea_tpl = variants[variant_idx]
        default_idea = default_idea_tpl.format(topic=topic)

        default_time = (
            best_times[idx % len(best_times)]
            if best_times and idx in (0, 2, 4, 6)
            else blueprint["default_time"]
        )

        override = day_overrides.get(iso) or {}
        synced_post = synced_by_date.get(iso)

        format_label = str(override.get("format_label") or blueprint["format_label"])[:40]
        format_group = FORMAT_GROUPS.get(format_label, blueprint["format_group"])
        title = str(override.get("title") or default_title)[:80]
        idea = str(override.get("idea") or default_idea)[:180]
        post_time = str(override.get("post_time") or default_time)[:20]

        manual_status = str(override.get("status") or "").lower()
        if manual_status in {"posted", "pending", "upcoming"}:
            status = manual_status
        else:
            status = _auto_status_for_date(day_date, today, synced_post=synced_post)

        if status == "posted":
            posted_count += 1
        elif status == "pending":
            pending_count += 1
        else:
            upcoming_count += 1

        synced_post_info = None
        posted_different = False
        if synced_post:
            synced_post_info = dict(synced_post)
            posted_different = synced_post_info.get("format_group") != format_group
            synced_post_info["matches_suggestion"] = not posted_different

        card = {
            "date": iso,
            "day_short": day_date.strftime("%a"),
            "day_num": day_date.day,
            "day_label": f"{day_date.strftime('%a')} {day_date.day}",
            "is_today": day_date == today,
            "is_past": day_date < today,
            "is_future": day_date > today,
            "format_group": format_group,
            "format_label": format_label,
            "visual_badge": blueprint["visual_badge"],
            "post_time": post_time,
            "title": title,
            "idea": idea,
            "status": status,
            "status_label": status.capitalize(),
            "is_custom": bool(override),
            "synced_post": synced_post_info,
            "posted_different": posted_different,
        }
        days.append(card)
        if day_date == today:
            today_card = card

    if week_start.month == week_end.month:
        range_label = f"{week_start.strftime('%b')} {week_start.day} – {week_end.day}, {week_end.year}"
    else:
        range_label = f"{week_start.strftime('%b')} {week_start.day} – {week_end.strftime('%b')} {week_end.day}, {week_end.year}"

    return {
        "week_start": week_key,
        "week_end": week_end.isoformat(),
        "prev_week_start": (week_start - timedelta(days=7)).isoformat(),
        "next_week_start": (week_start + timedelta(days=7)).isoformat(),
        "today_iso": today.isoformat(),
        "range_label": range_label,
        "days": days,
        "summary": {
            "posted": posted_count,
            "pending": pending_count,
            "upcoming": upcoming_count,
            "total": 7,
            "best_window": best_times[0] if best_times else "06:00 PM",
            "top_format": ctx["top_format"] or "REELS",
            "best_day": ctx["best_day"] or "Sunday",
            "niche_topic": topic,
            "today_focus": today_card["format_label"] if today_card else "Off-week view",
            "today_status": today_card["status_label"] if today_card else "",
            "today_title": today_card["title"] if today_card else "",
            "today_idea": today_card["idea"] if today_card else "",
        },
    }


def update_calendar_day(user_id, date_str, *, status=None, title=None, idea=None, format_label=None, post_time=None, clear_override=False):
    """Persist a creator's status toggle or custom day plan."""
    try:
        datetime.strptime(str(date_str)[:10], "%Y-%m-%d")
    except ValueError as exc:
        raise ValueError("Invalid calendar date format.") from exc

    iso = str(date_str)[:10]
    store = _load_user_store(user_id)
    days_map = store.setdefault("days", {})

    if clear_override:
        days_map.pop(iso, None)
        _save_user_store(user_id, store)
        return

    entry = dict(days_map.get(iso) or {})
    if status is not None:
        norm_status = str(status).strip().lower()
        if norm_status not in {"posted", "pending", "upcoming", "auto"}:
            raise ValueError("Status must be posted, pending, upcoming, or auto.")
        if norm_status == "auto":
            entry.pop("status", None)
        else:
            entry["status"] = norm_status
    if title is not None:
        cleaned_title = re.sub(r"\s+", " ", str(title)).strip()[:80]
        if cleaned_title:
            entry["title"] = cleaned_title
    if idea is not None:
        cleaned_idea = re.sub(r"\s+", " ", str(idea)).strip()[:180]
        if cleaned_idea:
            entry["idea"] = cleaned_idea
    if format_label is not None:
        cleaned_fmt = str(format_label).strip()[:40]
        if cleaned_fmt in FORMAT_GROUPS:
            entry["format_label"] = cleaned_fmt
    if post_time is not None:
        cleaned_time = re.sub(r"\s+", " ", str(post_time)).strip()[:20]
        if cleaned_time:
            entry["post_time"] = cleaned_time

    if entry:
        days_map[iso] = entry
    else:
        days_map.pop(iso, None)
    _save_user_store(user_id, store)


def refresh_week_ideas(user_id, brief=None, *, week_start_str=None, use_ai=True, today_override=None):
    """Generate fresh short content ideas for pending/upcoming days in the selected week."""
    today = today_override or get_local_today()
    week_start = _resolve_week_start(today, week_start_str=week_start_str)
    week_key = week_start.isoformat()
    store = _load_user_store(user_id)

    # Always advance the deterministic variant seed so non-AI refresh also gives new angles
    variants_map = store.setdefault("week_variants", {})
    variants_map[week_key] = int(variants_map.get(week_key, 0)) + 1
    days_map = store.setdefault("days", {})

    ctx = _extract_creator_context(brief)
    ai_used = False

    if use_ai:
        target_days = []
        for idx in range(7):
            day_date = week_start + timedelta(days=idx)
            if day_date >= today:
                target_days.append({
                    "date": day_date.isoformat(),
                    "day": day_date.strftime("%A"),
                    "format": DAILY_BLUEPRINT[idx]["format_label"],
                })
        if target_days:
            prompt = (
                f"Create short Instagram content ideas for a creator in niche '{ctx['topic']}' "
                f"(strongest format: {ctx['top_format'] or 'Reels'}). "
                "Return ONLY valid JSON array with one object per requested day: "
                "[{\"date\":\"YYYY-MM-DD\",\"title\":\"3-6 word title\",\"idea\":\"1 short actionable prep sentence under 100 chars\"}]. "
                f"Days to plan:\n{json.dumps(target_days)}"
            )
            raw_text, _meta = call_free_llm(
                [
                    {"role": "system", "content": "Return strictly a JSON array with concise Instagram content ideas."},
                    {"role": "user", "content": prompt},
                ],
                temperature=0.65,
                max_tokens=550,
                timeout=(6, 18),
            )
            if raw_text:
                match = re.search(r"\[.*\]", raw_text, flags=re.S)
                if match:
                    try:
                        parsed = json.loads(match.group(0))
                        if isinstance(parsed, list):
                            valid_dates = {item["date"] for item in target_days}
                            for item in parsed:
                                if not isinstance(item, dict):
                                    continue
                                d_str = str(item.get("date") or "")[:10]
                                if d_str not in valid_dates:
                                    continue
                                title = re.sub(r"\s+", " ", str(item.get("title") or "")).strip()[:80]
                                idea = re.sub(r"\s+", " ", str(item.get("idea") or "")).strip()[:180]
                                if title and idea:
                                    entry = dict(days_map.get(d_str) or {})
                                    entry["title"] = title
                                    entry["idea"] = idea
                                    days_map[d_str] = entry
                                    ai_used = True
                    except (json.JSONDecodeError, TypeError, ValueError):
                        pass

    if not ai_used:
        # Clear only title/idea overrides on future/today days so the incremented variant_seed shows fresh templates
        for idx in range(7):
            day_date = week_start + timedelta(days=idx)
            if day_date >= today:
                iso = day_date.isoformat()
                if iso in days_map:
                    days_map[iso].pop("title", None)
                    days_map[iso].pop("idea", None)
                    if not days_map[iso]:
                        days_map.pop(iso, None)

    _save_user_store(user_id, store)
    calendar = build_weekly_calendar(user_id, brief=brief, week_start_str=week_key, today_override=today)
    calendar["ai_refreshed"] = ai_used
    return calendar
