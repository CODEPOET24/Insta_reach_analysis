import json
import os
import re
from collections import Counter

import pandas as pd
import requests


NUMERIC_COLUMNS = ("Reach", "Views", "Likes", "Comments", "Shares", "Saves", "Total Interactions")


def _number(value):
    try:
        if pd.isna(value):
            return 0.0
        return float(value)
    except (TypeError, ValueError):
        return 0.0


def _safe_text(value, limit=180):
    try:
        if pd.isna(value):
            value = ""
    except (TypeError, ValueError):
        pass
    value = re.sub(r"\\s+", " ", str(value or "")).strip()
    return value[:limit]


def _optional_number(value):
    try:
        if pd.isna(value) or value == "":
            return None
        return float(value)
    except (TypeError, ValueError):
        return None


def _display_number(value):
    if value is None:
        return None
    rounded = round(float(value), 1)
    return int(rounded) if rounded.is_integer() else rounded


def _format_duration_ms(value):
    """Format Meta video watch-time values as readable durations (source values are ms)."""
    if value is None:
        return None
    seconds = max(0, float(value)) / 1000.0
    if seconds < 60:
        return f"{seconds:.2f} sec"
    minutes, remainder = divmod(seconds, 60)
    return f"{int(minutes)} min {remainder:04.1f} sec"


def _instagram_embed_url(permalink):
    """Build Instagram's public embed URL from a canonical media permalink."""
    permalink = _safe_text(permalink, 500)
    match = re.match(r"^https?://(?:www\.)?instagram\.com/(reel|reels|p)/([^/?#]+)/?", permalink, re.I)
    if not match:
        return ""
    media_path, shortcode = match.groups()
    embed_path = "reel" if media_path.lower() in {"reel", "reels"} else "p"
    return f"https://www.instagram.com/{embed_path}/{shortcode}/embed/"


def _friendly_media_label(product_type, media_type):
    pt = str(product_type or "").upper()
    mt = str(media_type or "").upper()
    if pt == "REELS" or "REEL" in mt:
        return "Reel"
    if "CAROUSEL" in mt:
        return "Carousel"
    if "VIDEO" in mt:
        return "Video"
    if "IMAGE" in mt or "PHOTO" in mt:
        return "Image Post"
    return "Post"


def _build_standout_card(row, *, key, title, primary_value, primary_label, secondary_text, available=True, note=""):
    product_type = _safe_text(row.get("Media Product Type", ""), 60).upper()
    raw_media_type = _safe_text(row.get("Media Type", ""), 60).upper()
    permalink = _safe_text(row.get("Permalink", ""), 500)
    return {
        "key": key,
        "title": title,
        "friendly_type": _friendly_media_label(product_type, raw_media_type),
        "primary_value": primary_value,
        "primary_label": primary_label,
        "secondary_text": secondary_text,
        "caption": _safe_text(row.get("Caption", ""), 140),
        "timestamp": _safe_text(row.get("Date", ""), 40),
        "permalink": permalink,
        "embed_url": _instagram_embed_url(permalink),
        "available": available,
        "note": note,
    }


def build_growth_brief(csv_path, analytics_payload=None, account_csv_path=None):
    """Create evidence-grounded coaching insights from the user's private live cache."""
    df = pd.read_csv(csv_path)
    if df.empty:
        raise ValueError("Your Instagram sync contains no posts yet.")

    for col in NUMERIC_COLUMNS:
        if col not in df:
            df[col] = 0
        df[col] = pd.to_numeric(df[col], errors="coerce").fillna(0)

    reach_col = "Reach" if df["Reach"].sum() > 0 else ("Views" if df["Views"].sum() > 0 else None)
    if reach_col is None:
        reach_col = "Reach"
    df["_coach_reach"] = df[reach_col]
    df["_coach_engagement"] = df[["Likes", "Comments", "Shares", "Saves"]].sum(axis=1)
    df["_coach_dist"] = df[["Reach", "Views"]].max(axis=1)
    df["_coach_weighted_eng"] = (
        df["Likes"] * 1.0
        + df["Comments"] * 1.6
        + df["Saves"] * 2.5
        + df["Shares"] * 3.0
    )
    post_count = int(len(df))
    avg_reach = float(df["_coach_reach"].mean())
    avg_engagement = float(df["_coach_engagement"].mean())
    avg_weighted_eng = float(df["_coach_weighted_eng"].mean())
    engagement_rate = (df["_coach_engagement"].sum() / df["_coach_reach"].sum() * 100) if df["_coach_reach"].sum() else None

    top_idx = df["_coach_reach"].idxmax()
    top_post = df.loc[top_idx]
    top_post_info = {
        "reach": int(_number(top_post["_coach_reach"])),
        "likes": int(_number(top_post["Likes"])),
        "comments": int(_number(top_post["Comments"])),
        "shares": int(_number(top_post["Shares"])),
        "saves": int(_number(top_post["Saves"])),
        "caption": _safe_text(top_post.get("Caption", ""), 220),
        "permalink": _safe_text(top_post.get("Permalink", ""), 500),
        "embed_url": _instagram_embed_url(top_post.get("Permalink", "")),
        "media_url": _safe_text(top_post.get("Media URL", ""), 1000),
        "timestamp": _safe_text(top_post.get("Date", ""), 80),
        "media_type": _safe_text(top_post.get("Media Product Type") or top_post.get("Media Type") or "Unknown", 60),
    }

    # Build the 5 Standout Content cards (Most Liked, Viewed, Shared, Commented, Replayed)
    has_views_col = float(df["Views"].sum()) > 0
    most_liked_row = df.sort_values(["Likes", "_coach_dist", "_coach_engagement"], ascending=False).iloc[0]
    most_viewed_row = df.sort_values(["Views" if has_views_col else "_coach_reach", "_coach_engagement"], ascending=False).iloc[0]
    most_shared_row = df.sort_values(["Shares", "_coach_engagement", "_coach_dist"], ascending=False).iloc[0]
    most_commented_row = df.sort_values(["Comments", "_coach_engagement", "_coach_dist"], ascending=False).iloc[0]

    # Most Replayed: rank by Reel Total Watch Time (includes replays) and/or repeat views (Views - Reach)
    replay_candidates = []
    for idx, row in df.iterrows():
        total_watch_ms = _optional_number(row.get("Reel Total Watch Time")) or 0.0
        views_val = _number(row.get("Views"))
        reach_val = _number(row.get("Reach"))
        repeat_views = max(0.0, views_val - reach_val) if (views_val > 0 and reach_val > 0) else 0.0
        replay_candidates.append((total_watch_ms, repeat_views, views_val, idx))
    replay_candidates.sort(key=lambda item: (item[0] > 0, item[0], item[1], item[2]), reverse=True)
    best_replay_watch, best_repeat_views, best_replay_views, best_replay_idx = replay_candidates[0]
    most_replayed_row = df.loc[best_replay_idx]

    if best_replay_watch > 0:
        replay_val = _format_duration_ms(best_replay_watch)
        replay_lbl = "Total watch time (includes replays)"
        replay_sec = f"{int(best_replay_views)} views" + (f" · +{int(best_repeat_views)} repeat plays" if best_repeat_views > 0 else "")
        replay_available = True
        replay_note = ""
    elif best_repeat_views > 0:
        replay_val = f"+{int(best_repeat_views)}"
        replay_lbl = "Repeat plays (Views minus Reach)"
        replay_sec = f"{int(best_replay_views)} views vs {int(_number(most_replayed_row.get('Reach')))} reach"
        replay_available = True
        replay_note = ""
    elif best_replay_views > 0:
        replay_val = f"{int(best_replay_views)}"
        replay_lbl = "Total plays / views"
        replay_sec = f"{int(_number(most_replayed_row.get('Shares')))} shares · {int(_number(most_replayed_row.get('Saves')))} saves"
        replay_available = True
        replay_note = "Total watch-time replay metric was unavailable from Meta; ranked by total plays."
    else:
        replay_val = "—"
        replay_lbl = "Replay data unavailable"
        replay_sec = "Meta did not return watch-time or view counts in this sync"
        replay_available = False
        replay_note = "Replay and total watch-time metrics were not returned by Meta."

    standout_cards = [
        _build_standout_card(
            most_liked_row,
            key="most_liked",
            title="Most Liked Content",
            primary_value=int(_number(most_liked_row["Likes"])),
            primary_label="Likes",
            secondary_text=f"{int(_number(most_liked_row['_coach_dist']))} reach/views · {int(_number(most_liked_row['Comments']))} comments",
        ),
        _build_standout_card(
            most_viewed_row,
            key="most_viewed",
            title="Most Viewed Content",
            primary_value=int(_number(most_viewed_row["Views"] if has_views_col else most_viewed_row["_coach_reach"])),
            primary_label="Views" if has_views_col else "Reach (views unavailable)",
            secondary_text=f"{int(_number(most_viewed_row['Likes']))} likes · {int(_number(most_viewed_row['Shares']))} shares",
        ),
        _build_standout_card(
            most_shared_row,
            key="most_shared",
            title="Most Shared Content",
            primary_value=int(_number(most_shared_row["Shares"])),
            primary_label="Shares",
            secondary_text=f"{int(_number(most_shared_row['_coach_dist']))} reach/views · {int(_number(most_shared_row['Saves']))} saves",
        ),
        _build_standout_card(
            most_commented_row,
            key="most_commented",
            title="Most Commented Content",
            primary_value=int(_number(most_commented_row["Comments"])),
            primary_label="Comments",
            secondary_text=f"{int(_number(most_commented_row['Likes']))} likes · {int(_number(most_commented_row['_coach_dist']))} reach/views",
        ),
        _build_standout_card(
            most_replayed_row,
            key="most_replayed",
            title="Most Replayed Content",
            primary_value=replay_val,
            primary_label=replay_lbl,
            secondary_text=replay_sec,
            available=replay_available,
            note=replay_note,
        ),
    ]

    try:
        from django.conf import settings
        reporting_tz = getattr(settings, "INSTAGRAM_ANALYTICS_TIME_ZONE", "Asia/Kolkata")
    except Exception:
        reporting_tz = "Asia/Kolkata"
    parsed_all_dates = pd.to_datetime(df.get("Date", pd.Series([""] * len(df), index=df.index)), errors="coerce", utc=True)

    # Build normalized Deep Intelligence items across ALL synced content (Reels + Posts + Carousels)
    raw_items = []
    max_dist = max(float(df["_coach_dist"].max()), 1.0)
    max_weighted = max(float(df["_coach_weighted_eng"].max()), 1.0)
    eng_rates = [
        (float(r["_coach_engagement"]) / max(float(r["_coach_dist"]), 1.0) * 100.0)
        for _, r in df.iterrows()
    ]
    max_eng_rate = max(eng_rates) if eng_rates else 1.0
    watch_values = [
        w for w in (_optional_number(r.get("Reel Avg Watch Time")) for _, r in df.iterrows())
        if w is not None and w > 0
    ]
    max_watch_ms = max(watch_values) if watch_values else 0.0

    for row_index, row in df.iterrows():
        parsed_date = parsed_all_dates.loc[row_index] if row_index in parsed_all_dates.index else pd.NaT
        if pd.isna(parsed_date):
            local_date_text = _safe_text(row.get("Date", ""), 80)
        else:
            local_date_text = parsed_date.tz_convert(reporting_tz).strftime("%Y-%m-%d %H:%M")

        product_type = _safe_text(row.get("Media Product Type", ""), 60).upper()
        raw_media_type = _safe_text(row.get("Media Type", ""), 60).upper()
        is_reel_item = (product_type == "REELS") or ("REEL" in raw_media_type)
        if product_type == "REELS":
            post_type = "REELS"
        elif raw_media_type and raw_media_type != "UNKNOWN":
            post_type = raw_media_type
        else:
            post_type = product_type or "UNKNOWN"
        friendly_type = _friendly_media_label(product_type, raw_media_type)

        avg_watch = _optional_number(row.get("Reel Avg Watch Time"))
        total_watch = _optional_number(row.get("Reel Total Watch Time"))
        item_reach = _number(row.get("Reach")) or _number(row.get("Views"))
        item_views = _optional_number(row.get("Views"))
        item_dist = max(item_reach, float(item_views or 0.0))
        likes_val = int(_number(row.get("Likes")))
        comments_val = int(_number(row.get("Comments")))
        shares_val = int(_number(row.get("Shares")))
        saves_val = int(_number(row.get("Saves")))
        item_engagement = likes_val + comments_val + shares_val + saves_val
        weighted_eng = likes_val * 1.0 + comments_val * 1.6 + saves_val * 2.5 + shares_val * 3.0
        reach_multiple = (item_reach / avg_reach) if avg_reach > 0 else None
        eng_multiple = (item_engagement / avg_engagement) if avg_engagement > 0 else None
        item_eng_rate = round((item_engagement / max(item_dist, 1.0)) * 100.0, 2) if item_dist > 0 else 0.0

        skip_rate = _optional_number(row.get("Reel Skip Rate"))
        if skip_rate is not None:
            skip_pct = skip_rate * 100 if 0 <= skip_rate <= 1 else skip_rate
            skip_pct_val = round(max(0, min(100, skip_pct)), 1)
            hold_pct_val = round(100 - skip_pct_val, 1)
        else:
            skip_pct_val = None
            hold_pct_val = None

        dist_norm = item_dist / max_dist
        viral_norm = weighted_eng / max_weighted
        eng_norm = min(1.0, item_eng_rate / max(max_eng_rate, 1.0))

        attention_parts = []
        if avg_watch is not None and max_watch_ms > 0:
            attention_parts.append(avg_watch / max_watch_ms)
        if hold_pct_val is not None:
            attention_parts.append(hold_pct_val / 100.0)
        if attention_parts:
            att_norm = sum(attention_parts) / len(attention_parts)
            perf_score = round((0.30 * dist_norm + 0.35 * viral_norm + 0.20 * eng_norm + 0.15 * att_norm) * 100.0, 1)
        else:
            perf_score = round((0.35 * dist_norm + 0.42 * viral_norm + 0.23 * eng_norm) * 100.0, 1)

        signals = []
        signals.append(f"Performance score: {perf_score:.0f}/100 (combines reach/views, weighted shares/saves/likes/comments, and engagement rate).")
        if reach_multiple is not None:
            signals.append(f"Distribution: {int(item_dist)} reach/views ({reach_multiple:.2f}× your account average reach).")
        if eng_multiple is not None:
            signals.append(f"Engagement depth: {item_engagement} total interactions ({eng_multiple:.2f}× avg · {item_eng_rate:.1f}% interaction rate).")
        if shares_val >= 3 or saves_val >= 3:
            signals.append(f"High-intent actions: {shares_val} shares and {saves_val} saves (weighted strongly in performance scoring).")
        avg_watch_disp = _format_duration_ms(avg_watch)
        total_watch_disp = _format_duration_ms(total_watch)
        if avg_watch_disp is not None:
            signals.append(f"Average watch time: {avg_watch_disp} per play.")
        if total_watch_disp is not None:
            signals.append(f"Total watch time: {total_watch_disp} (including replays).")
        if skip_pct_val is not None:
            signals.append(f"3-second opening: {hold_pct_val}% stayed past 3s ({skip_pct_val}% skipped).")

        raw_items.append({
            "id": _safe_text(row.get("Post ID", ""), 100),
            "is_reel": is_reel_item,
            "media_type": post_type,
            "friendly_type": friendly_type,
            "caption": _safe_text(row.get("Caption", ""), 220),
            "permalink": _safe_text(row.get("Permalink", ""), 500),
            "embed_url": _instagram_embed_url(row.get("Permalink", "")),
            "media_url": _safe_text(row.get("Media URL", ""), 1000),
            "audio_type": _safe_text(row.get("Audio Type", ""), 40).upper(),
            "skip_rate": skip_rate,
            "skip_rate_pct": skip_pct_val,
            "three_second_hold_pct": hold_pct_val,
            "timestamp": local_date_text,
            "date": local_date_text,
            "reach": int(item_reach),
            "views": int(item_views) if item_views is not None else None,
            "likes": likes_val,
            "comments": comments_val,
            "shares": shares_val,
            "saves": saves_val,
            "engagement": item_engagement,
            "total_interactions": item_engagement,
            "engagement_rate_pct": item_eng_rate,
            "weighted_engagement": round(weighted_eng, 1),
            "performance_score": perf_score,
            "avg_watch_time": _display_number(avg_watch),
            "total_watch_time": _display_number(total_watch),
            "avg_watch_time_ms": avg_watch,
            "total_watch_time_ms": total_watch,
            "avg_watch_time_display": avg_watch_disp,
            "total_watch_time_display": total_watch_disp,
            "reach_multiple": round(reach_multiple, 2) if reach_multiple is not None else None,
            "engagement_multiple": round(eng_multiple, 2) if eng_multiple is not None else None,
            "attention_signals": signals,
            "is_star": False,
            "performance_label": f"{friendly_type} analysis",
            "star_justification": "",
        })

    reels = [item for item in raw_items if item["is_reel"]]
    reels.sort(key=lambda item: (item["performance_score"], item["weighted_engagement"], item["reach"]), reverse=True)
    top_reel = reels[0] if reels else None
    if top_reel:
        qualifies_star = bool(
            top_reel["performance_score"] >= 55.0
            and (
                (top_reel["reach_multiple"] is not None and top_reel["reach_multiple"] >= 1.2)
                or (top_reel["engagement_multiple"] is not None and top_reel["engagement_multiple"] >= 1.35)
                or (avg_weighted_eng > 0 and top_reel["weighted_engagement"] >= 1.4 * avg_weighted_eng)
                or top_reel["shares"] >= 5
            )
        )
        top_reel["is_star"] = qualifies_star
        top_reel["performance_label"] = "Star performer" if qualifies_star else "Top Reel in this sync"
        why_parts = [f"Score {top_reel['performance_score']:.0f}/100"]
        if top_reel["shares"]:
            why_parts.append(f"{top_reel['shares']} shares")
        if top_reel["saves"]:
            why_parts.append(f"{top_reel['saves']} saves")
        if top_reel["views"]:
            why_parts.append(f"{top_reel['views']} views")
        elif top_reel["reach"]:
            why_parts.append(f"{top_reel['reach']} reach")
        if top_reel["reach_multiple"]:
            why_parts.append(f"{top_reel['reach_multiple']}× avg reach")
        if top_reel["engagement_multiple"]:
            why_parts.append(f"{top_reel['engagement_multiple']}× avg interactions")
        top_reel["star_justification"] = "Identified via multi-signal score: " + ", ".join(why_parts) + "."
        top_reel["attention_signals"] = [top_reel["star_justification"]] + top_reel["attention_signals"]

    # Build full dropdown list for Deep Intelligence (Star Performer / Top Reel first, then rest of Reels, then other content)
    non_reels = [item for item in raw_items if not item["is_reel"]]
    non_reels.sort(key=lambda item: (item["performance_score"], item["weighted_engagement"], item["reach"]), reverse=True)
    deep_items = []
    for item in (reels + non_reels):
        caption_snip = _safe_text(item["caption"], 42) or "No caption"
        prefix = "★ Star Performer · " if item["is_star"] else ""
        views_txt = f"{item['views']} views" if item["views"] else f"{item['reach']} reach"
        item_copy = dict(item)
        item_copy["select_label"] = f"{prefix}{item['friendly_type']} · {item['timestamp'][:10]} · {caption_snip} ({views_txt}, {item['shares']} shares)"
        if not item_copy["star_justification"]:
            item_copy["star_justification"] = (
                f"Composite score {item_copy['performance_score']:.0f}/100 "
                f"({item_copy['likes']} likes, {item_copy['comments']} comments, {item_copy['shares']} shares, {item_copy['saves']} saves)."
            )
        deep_items.append(item_copy)

    format_rows = []
    type_col = "Media Product Type" if "Media Product Type" in df else "Media Type"
    if type_col in df:
        for name, group in df.groupby(type_col):
            if not str(name).strip():
                continue
            format_rows.append({
                "name": _safe_text(name, 60),
                "posts": int(len(group)),
                "avg_reach": round(float(group["_coach_reach"].mean()), 1),
                "avg_engagement": round(float(group["_coach_engagement"].mean()), 1),
            })
    format_rows.sort(key=lambda x: (x["avg_reach"], x["posts"]), reverse=True)

    # Instagram currently exposes audio classification, not a complete track catalogue.
    # Compare MUSIC vs ORIGINAL_SOUND only when the source field is populated.
    audio_performance = []
    if "Audio Type" in df.columns:
        audio_df = df.copy()
        audio_df["_audio_type"] = audio_df["Audio Type"].fillna("").astype(str).str.strip().str.upper()
        audio_df = audio_df[audio_df["_audio_type"].isin(["MUSIC", "ORIGINAL_SOUND"])]
        for audio_name, group in audio_df.groupby("_audio_type"):
            row = {
                "audio_type": audio_name,
                "posts": int(len(group)),
                "avg_reach": round(float(group["_coach_reach"].mean()), 1),
                "avg_interactions": round(float(group["_coach_engagement"].mean()), 1),
            }
            if "Reel Avg Watch Time" in group.columns:
                watch = pd.to_numeric(group["Reel Avg Watch Time"], errors="coerce").dropna()
                if not watch.empty:
                    row["avg_watch_time_ms"] = round(float(watch.mean()), 1)
            if "Reel Skip Rate" in group.columns:
                skip = pd.to_numeric(group["Reel Skip Rate"], errors="coerce").dropna()
                if not skip.empty:
                    skip_pct = skip.where(skip > 1, skip * 100).clip(0, 100)
                    row["avg_skip_rate_pct"] = round(float(skip_pct.mean()), 1)
            audio_performance.append(row)
        audio_performance.sort(key=lambda item: item["avg_reach"], reverse=True)

    parsed_dates = pd.to_datetime(df.get("Date", pd.Series([], dtype=str)), errors="coerce", utc=True)
    if len(parsed_dates):
        # The timestamps are converted to the account reporting timezone by the analytics pipeline.
        try:
            from django.conf import settings
            tz = getattr(settings, "INSTAGRAM_ANALYTICS_TIME_ZONE", "Asia/Kolkata")
        except Exception:
            tz = "Asia/Kolkata"
        local_dates = parsed_dates.dt.tz_convert(tz)
        dated = df.copy()
        dated["_day"] = local_dates.dt.day_name()
        dated["_hour"] = local_dates.dt.hour
        dated["_date_valid"] = local_dates.notna()
        dated = dated[dated["_date_valid"]]
    else:
        dated = pd.DataFrame()

    best_days, best_hours = [], []
    if not dated.empty:
        for label, group in dated.groupby("_day"):
            best_days.append({"label": label, "posts": int(len(group)), "avg_reach": round(float(group["_coach_reach"].mean()), 1)})
        for hour, group in dated.groupby("_hour"):
            best_hours.append({"label": f"{int(hour):02d}:00–{(int(hour)+1)%24:02d}:00", "posts": int(len(group)), "avg_reach": round(float(group["_coach_reach"].mean()), 1)})
        best_days.sort(key=lambda x: (x["avg_reach"], x["posts"]), reverse=True)
        best_hours.sort(key=lambda x: (x["avg_reach"], x["posts"]), reverse=True)

    hashtag_counts = Counter()
    hashtag_reach = {}
    for _, row in df.iterrows():
        tags = set(re.findall(r"#\w+", str(row.get("Hashtags", "") or row.get("Caption", ""))))
        for tag in tags:
            key = tag.lower()
            hashtag_counts[key] += 1
            hashtag_reach.setdefault(key, []).append(_number(row["_coach_reach"]))
    top_hashtags = [
        {"tag": tag, "posts": count, "avg_reach": round(sum(hashtag_reach[tag]) / len(hashtag_reach[tag]), 1)}
        for tag, count in hashtag_counts.most_common(8)
    ]

    actions = []
    if post_count < 5:
        actions.append("Publish consistently for another 2–3 weeks before treating any format or timing pattern as reliable; this sample is still small.")
    else:
        actions.append("Repeat the structure of your highest-reach post once this week, but change the topic and opening hook so the new post is original.")
    if format_rows and format_rows[0]["posts"] >= 2:
        actions.append(f"Test one more {format_rows[0]['name']} post: it currently leads your observed formats on average reach ({format_rows[0]['avg_reach']:,.0f}), based on {format_rows[0]['posts']} posts.")
    elif format_rows:
        actions.append(f"Run a second {format_rows[0]['name']} post as a controlled test; the current format leader has only {format_rows[0]['posts']} post, so the result is preliminary.")
    if best_days and best_days[0]["posts"] >= 2:
        actions.append(f"Schedule a test on {best_days[0]['label']}, your strongest observed day ({best_days[0]['avg_reach']:,.0f} average reach across {best_days[0]['posts']} posts).")
    elif best_hours and best_hours[0]["posts"] >= 2:
        actions.append(f"Test the {best_hours[0]['label']} window; it currently has the strongest observed average reach.")
    else:
        actions.append("Keep posting times varied and record more timestamped posts; there is not enough repeated evidence to claim a best day or hour.")
    if df["Saves"].sum() + df["Shares"].sum() == 0:
        actions.append("Add a clear save/share reason to your next caption (for example, a checklist, tutorial, or useful reference) and measure whether saves or shares appear after the next sync.")
    else:
        actions.append("Design the next post around usefulness or shareability, then compare saves and shares with your account's current per-post averages.")
    if engagement_rate is None:
        engagement_label = "Unavailable because reach is zero or missing in the synced posts."
    else:
        engagement_label = f"{engagement_rate:.2f}% (total post interactions divided by total {reach_col.lower()})."
    account_metrics = {}
    follower_activity_available = False
    if account_csv_path and os.path.exists(account_csv_path):
        try:
            account_df = pd.read_csv(account_csv_path)
            if {"Metric", "Value"}.issubset(account_df.columns):
                account_df["Value"] = pd.to_numeric(account_df["Value"], errors="coerce")
                for metric_name, group in account_df.groupby(account_df["Metric"].astype(str).str.lower()):
                    valid_values = group["Value"].dropna()
                    if not valid_values.empty:
                        account_metrics[metric_name] = int(valid_values.sum())
                follower_activity_available = "follows_and_unfollows" in account_metrics
        except (OSError, ValueError, pd.errors.ParserError):
            account_metrics = {}

    # Keep a compact, date-indexable record for every synced post. This lets
    # JARVIS answer questions about a specific posting date instead of only
    # seeing the highest-reach Reel and a small top-Reels shortlist.
    posts = []
    try:
        from django.conf import settings
        reporting_tz = getattr(settings, "INSTAGRAM_ANALYTICS_TIME_ZONE", "Asia/Kolkata")
    except Exception:
        reporting_tz = "Asia/Kolkata"
    parsed_post_dates = pd.to_datetime(df.get("Date", pd.Series([""] * len(df), index=df.index)), errors="coerce", utc=True)
    for row_index, row in df.iterrows():
        parsed_date = parsed_post_dates.loc[row_index] if row_index in parsed_post_dates.index else pd.NaT
        if pd.isna(parsed_date):
            local_date_text = _safe_text(row.get("Date", ""), 80)
        else:
            local_date_text = parsed_date.tz_convert(reporting_tz).strftime("%Y-%m-%d %H:%M")
        product_type = _safe_text(row.get("Media Product Type", ""), 60).upper()
        raw_media_type = _safe_text(row.get("Media Type", ""), 60).upper()
        if product_type == "REELS":
            post_type = "REELS"
        elif raw_media_type and raw_media_type != "UNKNOWN":
            post_type = raw_media_type
        else:
            post_type = product_type or "UNKNOWN"
        skip_value = _optional_number(row.get("Reel Skip Rate"))
        skip_pct_value = None
        if skip_value is not None:
            skip_pct_value = skip_value * 100 if 0 <= skip_value <= 1 else skip_value
            skip_pct_value = round(max(0, min(100, skip_pct_value)), 1)
        posts.append({
            "id": _safe_text(row.get("Post ID", ""), 100),
            "date": local_date_text,
            "media_type": post_type,
            "caption": _safe_text(row.get("Caption", ""), 180),
            "permalink": _safe_text(row.get("Permalink", ""), 500),
            "reach": int(_number(row.get("Reach"))),
            "views": int(_number(row.get("Views"))) if _optional_number(row.get("Views")) is not None else None,
            "likes": int(_number(row.get("Likes"))),
            "comments": int(_number(row.get("Comments"))),
            "shares": int(_number(row.get("Shares"))),
            "saves": int(_number(row.get("Saves"))),
            "total_interactions": int(sum(_number(row.get(col)) for col in ("Likes", "Comments", "Shares", "Saves"))),
            "avg_watch_time_ms": _optional_number(row.get("Reel Avg Watch Time")),
            "total_watch_time_ms": _optional_number(row.get("Reel Total Watch Time")),
            "skip_rate_pct": skip_pct_value,
        })

    posts.sort(key=lambda item: str(item.get("date") or ""), reverse=True)

    brief = {
        "sample_size": post_count,
        "posts": posts,
        "recent_post": posts[0] if posts else None,
        "reach_label": reach_col,
        "total_reach": int(df["_coach_reach"].sum()),
        "avg_reach": round(avg_reach, 1),
        "avg_engagement": round(avg_engagement, 1),
        "engagement_rate": engagement_label,
        "top_post": top_post_info,
        "standout_cards": standout_cards,
        "deep_items": deep_items,
        "default_deep_item": deep_items[0] if deep_items else None,
        "reels": reels[:10],
        "top_reel": top_reel,
        "reel_count": len(reels),
        "formats": format_rows[:5],
        "audio_performance": audio_performance,
        "best_days": best_days[:3],
        "best_hours": best_hours[:3],
        "hashtags": top_hashtags,
        "account_metrics": account_metrics,
        "follower_activity_available": follower_activity_available,
        "actions": actions,
        "data_note": "Recommendations are based only on posts present in your latest private Instagram sync. Small samples are labelled as preliminary; no missing metrics are treated as zero growth.",
    }
    return brief


def generate_ai_coaching(brief):
    """Use free multi-model Groq/fallback chain when configured; otherwise display rules-based plan."""
    from .chat import _compact_context
    from .llm_client import call_free_llm

    compact = _compact_context(brief)
    prompt = (
        "You are an Instagram growth strategist. Use only the supplied account data. "
        "Never invent metrics, follower changes, audience demographics, trends, or causes. "
        "Treat watch-time values as milliseconds and convert them for display only. "
        "Use the Reels skip-rate metric only when returned; do not present it as a full retention curve. "
        "Do not infer exact replay timestamps, song titles, artists, or causal reasons. "
        "If sample sizes are small, say conclusions are preliminary. "
        "Return concise Markdown with headings: Account diagnosis, What to repeat, What to test next, "
        "7-day action plan, and What to measure. Give practical creator/business advice. "
        "Do not claim that posting time or hashtags guarantee reach.\n\n"
        f"ACCOUNT DATA:\n{json.dumps(compact, ensure_ascii=False, separators=(',', ':'))}"
    )
    content, meta = call_free_llm(
        [
            {"role": "system", "content": "You are a careful, evidence-grounded Instagram growth coach."},
            {"role": "user", "content": prompt},
        ],
        temperature=0.4,
        max_tokens=1100,
        timeout=(8, 35),
    )
    if content:
        return content, "AI coaching generated from your latest synced Instagram data."
    if not meta.get("configured"):
        return None, "AI provider is not configured. Showing evidence-based coaching from your Instagram data."
    return None, f"AI coaching could not be generated ({_safe_text(meta.get('error'), 220)}). Showing evidence-based coaching instead."
