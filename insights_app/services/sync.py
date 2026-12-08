import json
import re
from datetime import timedelta

import pandas as pd
from django.conf import settings
from django.db import transaction
from django.utils import timezone

from ..models import InstagramConnection
from .analytics_live import generate_live_analytics
from .cache import schedule_cache_expiry, user_cache_dir
from .instagram import (
    InstagramAPIError,
    fetch_account_insights,
    fetch_media,
    fetch_media_insights,
    fetch_reel_intelligence,
    refresh_long_lived_token,
    token_expiry_from_payload,
)

HASHTAG_RE = re.compile(r"#([A-Za-z0-9_]+)")


def normalize_media_rows(media_items, media_errors):
    rows = []
    for media in media_items:
        metrics = media.get("_insights", {})
        reach = metrics.get("reach", 0) or 0
        views = metrics.get("views", 0) or 0
        likes = metrics.get("likes", media.get("like_count", 0)) or 0
        comments = metrics.get("comments", media.get("comments_count", 0)) or 0
        saved = metrics.get("saved", 0) or 0
        shares = metrics.get("shares", 0) or 0
        total_interactions = metrics.get("total_interactions", 0) or 0
        caption = media.get("caption", "") or ""
        hashtags = " ".join(f"#{match.group(1)}" for match in HASHTAG_RE.finditer(caption))
        legacy_impressions = reach if reach else views
        rows.append(
            {
                "Post ID": media.get("id", ""),
                "Date": media.get("timestamp", ""),
                "Media Type": media.get("media_type", ""),
                "Media Product Type": media.get("media_product_type", ""),
                "Caption": caption,
                "Hashtags": hashtags,
                "Permalink": media.get("permalink", ""),
                "Media URL": media.get("media_url", ""),
                "Audio Type": media.get("media_audio_type", ""),
                "Reel Avg Watch Time": (media.get("_reel_insights") or {}).get("ig_reels_avg_watch_time"),
                "Reel Total Watch Time": (media.get("_reel_insights") or {}).get("ig_reels_video_view_total_time"),
                "Reel Skip Rate": (media.get("_reel_insights") or {}).get("reels_skip_rate"),
                "Likes": likes,
                "Comments": comments,
                "Shares": shares,
                "Saves": saved,
                "Views": views,
                "Reach": reach,
                "Impressions": legacy_impressions,
                "Total Interactions": total_interactions,
            }
        )
    return rows


def _refresh_token_if_needed(connection):
    if not connection.token_expires_at:
        return False

    seconds_left = (connection.token_expires_at - timezone.now()).total_seconds()
    threshold = settings.INSTAGRAM_TOKEN_REFRESH_THRESHOLD_SECONDS
    if seconds_left <= 0:
        raise InstagramAPIError(
            "The stored Instagram access token has expired. Reconnect Instagram to continue."
        )
    if seconds_left > threshold:
        return False

    current_token = connection.get_access_token()
    payload = refresh_long_lived_token(current_token)
    new_token = payload.get("access_token")
    if not new_token:
        raise InstagramAPIError("Instagram token refresh did not return a new access token.")
    connection.set_access_token(new_token)
    connection.token_expires_at = token_expiry_from_payload(payload)
    connection.save(update_fields=["access_token_encrypted", "token_expires_at"])
    return True


def _claim_sync(connection_id):
    now = timezone.now()
    with transaction.atomic():
        current = InstagramConnection.objects.select_for_update().get(pk=connection_id)
        if not current.is_active:
            raise InstagramAPIError("This Instagram connection is inactive.")

        if current.sync_started_at:
            lease_age = now - current.sync_started_at
            if lease_age < timedelta(seconds=settings.INSTAGRAM_SYNC_LEASE_SECONDS):
                raise InstagramAPIError("An Instagram sync is already running for this account.")

        current.sync_started_at = now
        current.save(update_fields=["sync_started_at"])
        return current


def _finish_sync(connection_id, *, success, error_message="", cache_expires_at=None):
    updates = ["sync_started_at", "last_sync_error", "sync_requested_at"]
    with transaction.atomic():
        current = InstagramConnection.objects.select_for_update().get(pk=connection_id)
        current.sync_started_at = None
        current.last_sync_error = error_message[:5000]
        if success:
            current.last_sync_at = timezone.now()
            current.sync_requested_at = None
            updates.append("last_sync_at")
            if cache_expires_at is not None:
                current.cache_expires_at = cache_expires_at
                updates.append("cache_expires_at")
        current.save(update_fields=updates)


def sync_instagram_account(connection):
    connection = _claim_sync(connection.pk)
    token_refreshed = False
    try:
        token_refreshed = _refresh_token_if_needed(connection)
        if not connection.has_valid_token():
            raise InstagramAPIError(
                "The stored Instagram token has expired. Reconnect Instagram to continue."
            )

        access_token = connection.get_access_token()
        # A user-triggered sync always performs a fresh Graph API media-edge
        # request (no local snapshot is reused). Keep the complete paginated
        # response and explicitly identify the newest post Instagram returned.
        media = fetch_media(access_token, connection.instagram_user_id)
        media_timestamps = [
            pd.to_datetime(item.get("timestamp"), utc=True, errors="coerce")
            for item in media
            if item.get("timestamp")
        ]
        valid_media_timestamps = [value for value in media_timestamps if not pd.isna(value)]
        latest_media_at = (
            max(valid_media_timestamps).isoformat()
            if valid_media_timestamps else None
        )

        media_errors = []
        for item in media:
            insights, error = fetch_media_insights(
                access_token,
                item["id"],
                item.get("media_type"),
            )
            item["_insights"] = insights
            if error:
                media_errors.append({"scope": "media", "media_id": item["id"], "error": error})

            is_reel = str(item.get("media_product_type", "")).upper() == "REELS"
            item["_reel_insights"] = {}
            item["_reel_insight_errors"] = {}
            if is_reel:
                reel_values, reel_errors = fetch_reel_intelligence(
                    access_token, item["id"]
                )
                item["_reel_insights"] = reel_values
                item["_reel_insight_errors"] = reel_errors

        normalized = normalize_media_rows(media, media_errors)
        account_rows, account_errors, account_api_responses = fetch_account_insights(
            access_token,
            connection.instagram_user_id,
        )

        cache_dir = user_cache_dir(connection.user_id)
        media_path = cache_dir / "media_raw.json"
        data_path = cache_dir / "instagram_data.csv"
        account_path = cache_dir / "account_insights.csv"
        errors_path = cache_dir / "sync_errors.json"

        media_path.write_text(json.dumps(media, indent=2, default=str), encoding="utf-8")
        pd.DataFrame(normalized).to_csv(data_path, index=False)
        pd.DataFrame(account_rows).to_csv(account_path, index=False)

        errors = media_errors + account_errors
        errors_path.write_text(json.dumps(errors, indent=2), encoding="utf-8")

        requested_media_metrics = list(settings.INSTAGRAM_MEDIA_INSIGHT_METRICS)
        returned_media_metrics = sorted({
            metric_name
            for item in media
            for metric_name in (item.get("_insights") or {}).keys()
        })
        requested_account_metrics = list(settings.INSTAGRAM_ACCOUNT_INSIGHT_METRICS)
        returned_account_metrics = sorted({
            str(row.get("Metric"))
            for row in account_rows
            if row.get("Metric")
        })
        diagnostics = {
            "generated_at": timezone.now().isoformat(),
            "api_version": settings.INSTAGRAM_GRAPH_API_VERSION,
            "requested_media_metrics": requested_media_metrics,
            "returned_media_metrics": returned_media_metrics,
            "unavailable_media_metrics": sorted(set(requested_media_metrics) - set(returned_media_metrics)),
            "requested_account_metrics": requested_account_metrics,
            "returned_account_metrics": returned_account_metrics,
            "unavailable_account_metrics": sorted(set(requested_account_metrics) - set(returned_account_metrics)),
            "warning_count": len(errors),
            "media_count": len(media),
            "latest_media_at": latest_media_at,
            "account_api_responses": account_api_responses,
            "reel_metrics": {
                "requested": [
                    "ig_reels_avg_watch_time",
                    "ig_reels_video_view_total_time",
                    "reels_skip_rate",
                ],
                "returned": sorted({
                    metric_name
                    for item in media
                    for metric_name in (item.get("_reel_insights") or {}).keys()
                }),
                "reel_count": sum(
                    1 for item in media
                    if str(item.get("media_product_type", "")).upper() == "REELS"
                ),
                "errors": [
                    {"media_id": item.get("id"), "metrics": item.get("_reel_insight_errors", {})}
                    for item in media if item.get("_reel_insight_errors")
                ],
            },
        }
        diagnostics_path = cache_dir / "sync_diagnostics.json"
        diagnostics_path.write_text(json.dumps(diagnostics, indent=2), encoding="utf-8")

        analytics = generate_live_analytics(
            pd.DataFrame(normalized),
            cache_dir,
            pd.DataFrame(account_rows),
        )

        cached_files = [
            "media_raw.json",
            "instagram_data.csv",
            "account_insights.csv",
            "sync_errors.json",
            "sync_diagnostics.json",
            "analytics.json",
            *[filename for filename in analytics.get("chart_files", {}).values()],
        ]
        cached_files.extend(analytics.get("model_feature_files", []))
        cached_files.extend(analytics.get("best_time_files", []))
        cached_files.extend(analytics.get("hashtag_caption_files", []))
        cached_files.extend(analytics.get("media_type_files", []))
        cached_files = list(dict.fromkeys(cached_files))

        expires_at = schedule_cache_expiry(
            connection.user_id,
            ttl_seconds=settings.INSTAGRAM_CACHE_TTL_SECONDS,
            files=cached_files,
        )
        _finish_sync(
            connection.pk,
            success=True,
            error_message="",
            cache_expires_at=expires_at,
        )

        return {
            "media_count": len(normalized),
            "latest_media_at": latest_media_at,
            "account_insight_rows": len(account_rows),
            "errors": errors,
            "cache_expires_at": expires_at,
            "data_path": str(data_path),
            "account_path": str(account_path),
            "analytics": analytics,
            "token_refreshed": token_refreshed,
        }
    except Exception as exc:
        _finish_sync(connection.pk, success=False, error_message=str(exc))
        raise
