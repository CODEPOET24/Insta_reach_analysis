"""Account-aware conversational Creator Copilot with multi-model fallback and local resilience."""
import hashlib
import json
import re
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from django.core.cache import cache

from .llm_client import call_free_llm


def _clean_spoken_answer(answer):
    """Remove formatting that browser speech synthesis would read aloud."""
    answer = re.sub(r"```.*?```", " ", str(answer or ""), flags=re.S)
    answer = re.sub(r"(?m)^\s*\|?\s*:?-{2,}.*$", " ", answer)
    answer = re.sub(r"\|", " ", answer)
    answer = re.sub(r"(?m)^\s{0,3}#{1,6}\s*", "", answer)
    answer = re.sub(r"\*\*(.*?)\*\*|__(.*?)__", lambda m: m.group(1) or m.group(2), answer)
    answer = re.sub(r"(?<!\w)[*_`~]+|[*_`~]+(?!\w)", "", answer)
    answer = re.sub(r"(?m)^\s*[-•]+\s*", "", answer)
    answer = re.sub(r"(?m)^\s*\d+[.)]\s*", "", answer)
    answer = re.sub(r"https?://\S+", "", answer)
    answer = re.sub(r"(?<!\w)#[A-Za-z0-9_]+", "", answer)
    answer = re.sub(r"\b\d{12,}\b", "", answer)
    answer = re.sub(r"\s*/\s*", " and ", answer)
    answer = re.sub(r"[|<>\[\]{}]", " ", answer)
    return re.sub(r"\s+", " ", answer).strip()


def _trim_words(text, max_words=170):
    words = str(text or "").split()
    if len(words) > max_words:
        return " ".join(words[:max_words]).rstrip(" ,;:") + "."
    return " ".join(words)


def _compact_caption(text, limit=90):
    cleaned = re.sub(r"#\w+", "", str(text or ""))
    cleaned = re.sub(r"\s+", " ", cleaned).strip(" .,-")
    return cleaned[:limit]


def _compact_context(brief):
    """Build a token-efficient snapshot of brief (strips long URLs and duplicate fields)."""
    top_post = brief.get("top_post") or {}
    compact_top_post = {
        "type": top_post.get("media_type"),
        "reach": top_post.get("reach"),
        "likes": top_post.get("likes"),
        "comments": top_post.get("comments"),
        "shares": top_post.get("shares"),
        "saves": top_post.get("saves"),
        "date": top_post.get("timestamp"),
        "caption": _compact_caption(top_post.get("caption"), 95),
    } if top_post else None

    top_reel = brief.get("top_reel") or {}
    compact_top_reel = {
        "reach": top_reel.get("reach"),
        "likes": top_reel.get("likes"),
        "comments": top_reel.get("comments"),
        "shares": top_reel.get("shares"),
        "saves": top_reel.get("saves"),
        "reach_x": top_reel.get("reach_multiple"),
        "avg_watch": top_reel.get("avg_watch_time_display"),
        "total_watch": top_reel.get("total_watch_time_display"),
        "skip_pct": top_reel.get("skip_rate_pct"),
        "hold_pct": top_reel.get("three_second_hold_pct"),
        "audio": top_reel.get("audio_type"),
        "date": top_reel.get("timestamp"),
        "caption": _compact_caption(top_reel.get("caption"), 95),
    } if top_reel else None

    compact_reels = [
        {
            "date": r.get("timestamp"),
            "reach": r.get("reach"),
            "likes": r.get("likes"),
            "shares": r.get("shares"),
            "saves": r.get("saves"),
            "avg_watch": r.get("avg_watch_time_display"),
            "skip_pct": r.get("skip_rate_pct"),
            "caption": _compact_caption(r.get("caption"), 65),
        }
        for r in (brief.get("reels") or [])[:3]
    ]

    sorted_posts = sorted(
        (brief.get("posts") or []),
        key=lambda p: str(p.get("date") or ""),
        reverse=True,
    )
    compact_recent = [
        {
            "date": p.get("date"),
            "type": p.get("media_type"),
            "reach": p.get("reach"),
            "views": p.get("views"),
            "likes": p.get("likes"),
            "comments": p.get("comments"),
            "shares": p.get("shares"),
            "saves": p.get("saves"),
            "caption": _compact_caption(p.get("caption"), 65),
        }
        for p in sorted_posts[:5]
    ]

    return {
        "posts": brief.get("sample_size"),
        "total_reach": brief.get("total_reach"),
        "avg_reach": brief.get("avg_reach"),
        "avg_eng": brief.get("avg_engagement"),
        "eng_rate": brief.get("engagement_rate"),
        "recent_posts": compact_recent,
        "top_post": compact_top_post,
        "top_reel": compact_top_reel,
        "reels": compact_reels,
        "audio_perf": brief.get("audio_performance", []),
        "formats": (brief.get("formats") or [])[:4],
        "best_days": (brief.get("best_days") or [])[:3],
        "best_hours": (brief.get("best_hours") or [])[:3],
        "hashtags": (brief.get("hashtags") or [])[:6],
        "actions": (brief.get("actions") or [])[:3],
        "account_metrics": brief.get("account_metrics", {}),
    }


def _friendly_post_type_label(raw_type):
    t = str(raw_type or "").upper()
    if "REEL" in t:
        return "Reel"
    if "CAROUSEL" in t:
        return "Carousel"
    if "IMAGE" in t or "PHOTO" in t:
        return "image post"
    if "VIDEO" in t:
        return "video post"
    return "post"


def _smart_local_copilot_answer(question, brief):
    """Question-aware spoken fallback using the user's synced Instagram analytics."""
    q = str(question or "").lower()

    def val(item, key, default=None):
        res = item.get(key) if isinstance(item, dict) else None
        return default if res is None or res == "" else res

    avg_reach = val(brief, "avg_reach")
    sample = val(brief, "sample_size", 0)
    reel = brief.get("top_reel") or brief.get("top_post") or {}

    # 1. Music / Audio questions
    if re.search(r"\b(music|audio|song|track|sound|beat)\b", q):
        audio_perf = brief.get("audio_performance") or []
        parts = []
        if audio_perf:
            for item in audio_perf[:2]:
                label = "original sound" if item.get("audio_type") == "ORIGINAL_SOUND" else "music"
                parts.append(
                    f"Posts with {label} averaged {item.get('avg_reach', 0)} reach across {item.get('posts', 0)} posts."
                )
            parts.append("Remember this is an observed association, since topic and hook also matter.")
        else:
            parts.append("Your synced posts did not include separate music versus original sound totals.")
        parts.append(
            "For actual playable songs matched to your Reel, upload your video or describe your Reel in the Music and Audio Intelligence studio right below, or check the Trending Audios tab."
        )
        return _clean_spoken_answer(_trim_words(" ".join(parts)))

    # 2. Best day / time / schedule questions
    if re.search(r"\b(time|hour|when|day|days|schedule|morning|evening|night|post time)\b", q):
        days = brief.get("best_days") or []
        hours = brief.get("best_hours") or []
        parts = []
        if days:
            top_day = days[0]
            parts.append(
                f"Based on your synced posts, {top_day['label']} had the highest average reach at {top_day['avg_reach']} across {top_day['posts']} posts."
            )
            if len(days) > 1:
                parts.append(f"{days[1]['label']} followed with {days[1]['avg_reach']} average reach.")
        if hours:
            top_hr = hours[0]
            parts.append(
                f"Your strongest observed window was {top_hr['label']} with {top_hr['avg_reach']} average reach across {top_hr['posts']} posts."
            )
        if not parts:
            parts.append("There are not enough timestamped posts yet to identify a reliable posting day or hour.")
        else:
            parts.append("Treat these as test windows rather than guarantees, especially if sample counts are small.")
        return _clean_spoken_answer(_trim_words(" ".join(parts)))

    # 3. Hashtag questions
    if re.search(r"\b(hashtag|hashtags|tags)\b", q):
        tags = brief.get("hashtags") or []
        if not tags:
            return "No recurring hashtags were found in your latest synced captions. Try testing three to five relevant niche hashtags and check reach after your next sync."
        top_three = ", ".join(
            f"{t['tag'].lstrip('#')} averaging {t['avg_reach']} reach across {t['posts']} posts"
            for t in tags[:3]
        )
        return _clean_spoken_answer(_trim_words(
            f"Your most used hashtags in this sync were {top_three}. Use these as topic signals alongside a strong opening hook rather than relying on tags alone."
        ))

    # 4. Format questions (Reels vs Carousel vs Image)
    if re.search(r"\b(format|formats|reel vs|carousel|photo|image|type)\b", q):
        formats = brief.get("formats") or []
        if not formats:
            return "Format breakdown is not available in this sync."
        summary = ". ".join(
            f"{f['name']} averaged {f['avg_reach']} reach and {f['avg_engagement']} interactions across {f['posts']} posts"
            for f in formats[:3]
        )
        return _clean_spoken_answer(_trim_words(
            f"Looking at your content formats: {summary}. Repeat your strongest format once this week with a fresh hook."
        ))

    # 5. Top Reel / Watch time / Skip rate / Retention questions
    if re.search(r"\b(top reel|best reel|watch time|skip rate|retention|hook|views|viral|best post)\b", q) and "briefing" not in q:
        if not reel:
            return "No top Reel metrics were found in your latest sync."
        caption = _compact_caption(val(reel, "caption", ""), 60)
        label = f"Your strongest Reel{', ' + caption if caption else ''}"
        parts = [
            f"{label} reached {val(reel, 'reach', 0)} accounts with {val(reel, 'likes', 0)} likes, {val(reel, 'comments', 0)} comments, {val(reel, 'shares', 0)} shares, and {val(reel, 'saves', 0)} saves."
        ]
        if avg_reach:
            mult = val(reel, "reach_multiple")
            if mult:
                parts.append(f"That is {mult} times your average post reach of {avg_reach}.")
        if val(reel, "avg_watch_time_display"):
            parts.append(f"Average watch time was {reel['avg_watch_time_display']} per play.")
        if val(reel, "total_watch_time_display"):
            parts.append(f"Total watch time was {reel['total_watch_time_display']}.")
        if val(reel, "skip_rate_pct") is not None:
            parts.append(f"Three-second skip rate was {reel['skip_rate_pct']} percent, meaning about {val(reel, 'three_second_hold_pct', '')} percent stayed past three seconds.")
        else:
            parts.append("Three-second skip rate was not returned by Instagram for this Reel.")
        return _clean_spoken_answer(_trim_words(" ".join(parts)))

    # 6. Strategy / Action plan / Grow / Improve questions
    if re.search(r"\b(action|next|improve|grow|growth|strategy|recommend|advice|what should i)\b", q) and "briefing" not in q:
        actions = [str(item).strip() for item in (brief.get("actions") or []) if str(item).strip()]
        if actions:
            return _clean_spoken_answer(_trim_words(
                f"Across your {sample} synced posts, your average reach is {avg_reach}. Here are your top next moves: " + " ".join(actions[:3])
            ))

    # 7. Default: Complete concise spoken briefing from synced metrics
    total_reach = val(brief, "total_reach")
    avg_engagement = val(brief, "avg_engagement")
    engagement_rate = val(brief, "engagement_rate")
    parts = []
    if total_reach is not None:
        parts.append(f"Across {sample} synced posts, total reach was {total_reach}.")
    if avg_reach is not None:
        parts.append(f"Average reach per post was {avg_reach}.")
    if avg_engagement is not None:
        parts.append(f"Average interactions per post were {avg_engagement}.")
    if engagement_rate:
        parts.append(f"Your engagement rate was {str(engagement_rate).split('(')[0].strip()}.")

    if reel:
        caption = _compact_caption(val(reel, "caption", ""), 60)
        label = f"Your strongest Reel{', ' + caption if caption else ''}"
        metrics = []
        for key, spoken in (
            ("reach", "reach"), ("views", "views"), ("likes", "likes"),
            ("comments", "comments"), ("shares", "shares"), ("saves", "saves"),
            ("engagement", "total interactions"),
        ):
            metric = val(reel, key)
            if metric is not None:
                metrics.append(f"{spoken} {metric}")
        if metrics:
            parts.append(label + " had " + ", ".join(metrics) + ".")
        if val(reel, "avg_watch_time_display"):
            parts.append(f"Average watch time was {reel['avg_watch_time_display']}.")
        if val(reel, "total_watch_time_display"):
            parts.append(f"Total watch time was {reel['total_watch_time_display']}.")
        skip = val(reel, "skip_rate_pct")
        if skip is not None:
            parts.append(f"Skip rate was {skip} percent.")
            hold = val(reel, "three_second_hold_pct")
            if hold is not None:
                parts.append(f"Three-second hold was {hold} percent.")
        elif not any(val(reel, k) is not None for k in ("views", "avg_watch_time_display", "total_watch_time_display", "skip_rate_pct")):
            parts.append("Some Reel attention metrics are unavailable in the current sync.")

    actions = [str(item).strip() for item in (brief.get("actions") or []) if str(item).strip()]
    if actions:
        parts.append("Your next steps are: " + " ".join(actions[:3]))
    return _clean_spoken_answer(_trim_words(" ".join(parts)))


# Backward-compatible alias in case anything imports the old name
def _local_rate_limit_fallback(question, brief):
    return _smart_local_copilot_answer(question, brief)


def _requested_post_date(question):
    """Resolve an explicit calendar date or 'yesterday' in the app reporting timezone."""
    try:
        from django.conf import settings
        tz_name = getattr(settings, "INSTAGRAM_ANALYTICS_TIME_ZONE", "Asia/Kolkata")
    except Exception:
        tz_name = "Asia/Kolkata"
    try:
        today = datetime.now(ZoneInfo(tz_name)).date()
    except Exception:
        today = datetime.now(ZoneInfo("Asia/Kolkata")).date()
    text = str(question or "").lower()
    if re.search(r"\byesterday\b", text):
        return today - timedelta(days=1)
    month_map = {
        name.lower(): number for number, name in enumerate(
            ("", "January", "February", "March", "April", "May", "June",
             "July", "August", "September", "October", "November", "December")
        ) if name
    }
    month_map.update({name[:3].lower(): number for name, number in list(month_map.items())})
    iso_match = re.search(r"\b(20\d{2})[-/](\d{1,2})[-/](\d{1,2})\b", text)
    if iso_match:
        try:
            return datetime(int(iso_match.group(1)), int(iso_match.group(2)), int(iso_match.group(3))).date()
        except ValueError:
            return None
    month_pattern = "|".join(sorted(month_map, key=len, reverse=True))
    match = re.search(rf"\b(\d{{1,2}})(?:st|nd|rd|th)?\s+({month_pattern})(?:\s+(20\d{{2}}))?\b", text)
    if not match:
        match = re.search(rf"\b({month_pattern})\s+(\d{{1,2}})(?:st|nd|rd|th)?(?:,?\s+(20\d{{2}}))?\b", text)
        if match:
            month, day, year = match.group(1), match.group(2), match.group(3)
        else:
            return None
    else:
        day, month, year = match.group(1), match.group(2), match.group(3)
    try:
        return datetime(int(year or today.year), month_map[month[:3].lower()] if month[:3].lower() in month_map else month_map[month.lower()], int(day)).date()
    except (ValueError, KeyError):
        return None


def _spoken_post_date_answer(question, brief):
    """Answer date-specific post questions directly from all locally synced post rows."""
    q_text = str(question or "")
    if not re.search(r"\b(reel|reels|post|posts|video|carousel|carousels|carasoule|photo|image|album|posted|upload(?:ed)?)\b", q_text, re.I):
        return None
    target_date = _requested_post_date(question)
    if target_date is None:
        return None
    posts = brief.get("posts") or []
    date_matches = []
    for post in posts:
        raw_date = str(post.get("date") or "")
        try:
            post_date = datetime.strptime(raw_date[:10], "%Y-%m-%d").date()
        except ValueError:
            continue
        if post_date == target_date:
            date_matches.append(post)

    q_lower = q_text.lower()
    if "reel" in q_lower and not re.search(r"\b(post|carousel|carasoule)\b", q_lower):
        filtered = [p for p in date_matches if "REEL" in str(p.get("media_type", "")).upper()]
        matches = filtered or date_matches
    elif re.search(r"\b(carousel|carousels|carasoule)\b", q_lower):
        filtered = [p for p in date_matches if "CAROUSEL" in str(p.get("media_type", "")).upper()]
        matches = filtered or date_matches
    else:
        matches = date_matches

    if not matches:
        return (
            f"I couldn't find a post from {target_date.strftime('%B')} {target_date.day} "
            "in your latest synced Instagram data. Your post may not have been included "
            "in the last sync or Meta's API has not exposed it yet. Run Sync Instagram Data from your dashboard, then ask me again."
        )
    post = max(matches, key=lambda item: (item.get("reach") or 0, item.get("total_interactions") or 0))
    kind_label = _friendly_post_type_label(post.get("media_type"))
    is_reel = "REEL" in str(post.get("media_type", "")).upper()
    caption = _compact_caption(post.get("caption") or "", 65)
    label = f"Your {kind_label} from {target_date.strftime('%B')} {target_date.day}"
    if caption:
        label += f", with the caption {caption}"
    parts = [label + f", reached {post.get('reach', 0)} accounts."]
    if post.get("views") is not None:
        parts.append(f"It received {post['views']} views.")
    parts.append(
        f"It got {post.get('likes', 0)} likes, {post.get('comments', 0)} comments, "
        f"{post.get('shares', 0)} shares and {post.get('saves', 0)} saves."
    )
    parts.append(f"That is {post.get('total_interactions', 0)} total interactions.")
    if is_reel:
        if post.get("avg_watch_time_ms") is not None:
            parts.append(f"Average watch time was {post['avg_watch_time_ms'] / 1000:.1f} seconds.")
        else:
            parts.append("Average watch time is not available in this sync.")
        if post.get("total_watch_time_ms") is not None:
            seconds = post["total_watch_time_ms"] / 1000
            minutes, remainder = divmod(seconds, 60)
            minute_label = "minute" if int(minutes) == 1 else "minutes"
            second_label = "second" if round(remainder) == 1 else "seconds"
            parts.append(f"Total watch time was {int(minutes)} {minute_label} and {remainder:.0f} {second_label}.")
        if post.get("skip_rate_pct") is not None:
            parts.append(f"Skip rate was {post['skip_rate_pct']} percent.")
        else:
            parts.append("Skip rate is not available in this sync.")
    average = brief.get("avg_reach")
    if average:
        difference = (post.get("reach", 0) / float(average) - 1) * 100
        if difference >= 0:
            parts.append(f"That is {difference:.0f} percent above your average post reach of {average}.")
        else:
            parts.append(f"That is {abs(difference):.0f} percent below your average post reach of {average}.")
    if is_reel:
        parts.append("Next, test a stronger opening in the first seconds, give viewers a clear reason to save or share, and compare results after the next sync.")
    else:
        parts.append("Next, compare saves and shares with your account average and build a follow-up post on the same topic.")
    return _clean_spoken_answer(_trim_words(" ".join(parts)))


def _spoken_recent_reel_answer(question, brief):
    """Give a concise spoken brief of the most recent post, carousel, or Reel in synced data."""
    q = str(question or "").lower()
    if re.search(r"\b(complete|full|whole|entire|overall)\b.*\b(account|stats|analysis|brief|briefing)\b", q):
        return None
    asks_recent_post = bool(re.search(
        r"\b(recent post|latest post|last post|newest post|recent carousel|latest carousel|last carousel|recent analysis|latest analysis|recent content)\b",
        q,
    ))
    asks_recent_reel = bool(re.search(r"\b(recent reel|latest reel|last reel|newest reel|quick brief)\b", q))
    if not (asks_recent_post or asks_recent_reel):
        return None

    posts = sorted(
        (brief.get("posts") or []),
        key=lambda item: str(item.get("date") or ""),
        reverse=True,
    )
    newest_overall = posts[0] if posts else None

    if asks_recent_post:
        if re.search(r"\b(carousel|carousels|carasoule)\b", q):
            carousels = [p for p in posts if "CAROUSEL" in str(p.get("media_type", "")).upper()]
            recent = carousels[0] if carousels else newest_overall
        else:
            recent = newest_overall or brief.get("top_post") or brief.get("top_reel")
        if not recent:
            return "No recent posts were found in your latest Instagram sync. Run Sync Instagram Data from your dashboard first."
    else:
        reel_posts = [p for p in posts if "REEL" in str(p.get("media_type", "")).upper()]
        recent = reel_posts[0] if reel_posts else (brief.get("top_reel") or newest_overall)
        if not recent:
            return "No recent Reel was found in your latest Instagram sync. Run a sync from your dashboard, or ask me for a complete account analysis."

    kind_label = _friendly_post_type_label(recent.get("media_type"))
    is_reel = "REEL" in str(recent.get("media_type", "")).upper()
    caption = _compact_caption(recent.get("caption") or "", 60)
    raw_date = str(recent.get("date") or recent.get("timestamp") or "")[:10]
    date_part = f" from {raw_date}" if raw_date else ""
    label = f"Your most recent {kind_label}{date_part}"
    if caption:
        label += f", about {caption}"

    parts = [f"{label}, reached {recent.get('reach', 0)} accounts."]
    if recent.get("views") is not None:
        parts.append(f"It has {recent['views']} views.")
    parts.append(
        f"It received {recent.get('likes', 0)} likes, {recent.get('comments', 0)} comments, "
        f"{recent.get('shares', 0)} shares, and {recent.get('saves', 0)} saves."
    )

    if is_reel:
        avg_watch = recent.get("avg_watch_time_display")
        if avg_watch:
            parts.append(f"Average watch time was {avg_watch}.")
        elif recent.get("avg_watch_time_ms") is not None:
            parts.append(f"Average watch time was {recent['avg_watch_time_ms'] / 1000:.1f} seconds.")
        if recent.get("skip_rate_pct") is not None:
            parts.append(f"Three-second skip rate was {recent['skip_rate_pct']} percent.")
        else:
            parts.append("Skip rate is not available in this sync.")

    average = brief.get("avg_reach")
    if average:
        diff = (float(recent.get("reach", 0)) / float(average) - 1) * 100
        if diff >= 0:
            parts.append(f"That is {diff:.0f} percent above your average reach of {average}.")
        else:
            parts.append(f"That is {abs(diff):.0f} percent below your average reach of {average}.")

    if (
        not asks_recent_post
        and newest_overall
        and newest_overall is not recent
        and str(newest_overall.get("date") or "") > str(recent.get("date") or "")
    ):
        newer_kind = _friendly_post_type_label(newest_overall.get("media_type"))
        newer_date = str(newest_overall.get("date") or "")[:10]
        parts.append(
            f"Also, your newest post overall is a {newer_kind} from {newer_date} with {newest_overall.get('reach', 0)} reach; ask for your recent post analysis for full details."
        )
    else:
        parts.append("You can ask me for a complete account analysis anytime.")
    return _clean_spoken_answer(_trim_words(" ".join(parts)))


SYSTEM_INSTRUCTIONS = (
    "You are Owl, a warm spoken Instagram growth assistant. Reply in plain conversational English "
    "in 80 to 150 words. Use short sentences. Never use Markdown, lists, headings, symbols, emojis, URLs, "
    "hashtags, post IDs, or slashes. Speak metric numbers naturally. Use only the provided account context; "
    "never invent metrics, demographics, trends, song names, or causal proof. For music questions, refer to "
    "MUSIC vs ORIGINAL_SOUND counts if present and guide the creator to test playable tracks in the studio below. "
    "Steer off-topic questions politely back to Instagram growth."
)


def answer_creator_question(question, brief, history=None):
    date_answer = _spoken_post_date_answer(question, brief)
    if date_answer:
        return date_answer, ""

    recent_reel_answer = _spoken_recent_reel_answer(question, brief)
    if recent_reel_answer:
        return recent_reel_answer, ""

    safe_history = []
    for item in (history or [])[-4:]:
        if not isinstance(item, dict) or item.get("role") not in {"user", "assistant"}:
            continue
        content = str(item.get("content", ""))[:360].strip()
        if content:
            safe_history.append({"role": item["role"], "content": content})

    compact_ctx = _compact_context(brief)
    ctx_json = json.dumps(compact_ctx, ensure_ascii=False, separators=(",", ":"))
    is_initial_briefing = (not safe_history) and ("conversational briefing" in str(question).lower())
    brief_cache_key = ""
    if is_initial_briefing:
        digest = hashlib.sha256(ctx_json.encode("utf-8")).hexdigest()[:16]
        brief_cache_key = f"owl_briefing_v1_{digest}"
        cached_briefing = cache.get(brief_cache_key)
        if cached_briefing:
            return cached_briefing, ""

    messages = [
        {"role": "system", "content": SYSTEM_INSTRUCTIONS},
        {"role": "system", "content": "INSTAGRAM CONTEXT:\n" + ctx_json},
        *safe_history,
        {"role": "user", "content": question[:600]},
    ]

    raw_answer, _meta = call_free_llm(messages, temperature=0.3, max_tokens=260, timeout=(6, 22))
    if raw_answer:
        cleaned = _clean_spoken_answer(raw_answer)
        if cleaned:
            if brief_cache_key:
                cache.set(brief_cache_key, cleaned, 60 * 10)
            return cleaned, ""

    # All configured free AI models are rate-limited, offline, or unconfigured:
    # seamlessly serve a question-aware spoken answer from synced analytics so Owl keeps talking.
    return _smart_local_copilot_answer(question, brief), ""
