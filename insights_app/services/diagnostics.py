import json
from pathlib import Path

from django.conf import settings
from django.urls import reverse
from django.utils import timezone

from .cache import cache_exists_and_fresh, user_cache_dir
from .instagram import InstagramAPIError, fetch_profile


REQUIRED_SETTINGS = (
    "SECRET_KEY",
    "INSTAGRAM_APP_ID",
    "INSTAGRAM_APP_SECRET",
    "INSTAGRAM_REDIRECT_URI",
    "INSTAGRAM_GRAPH_API_VERSION",
    "INSTAGRAM_WEBHOOK_VERIFY_TOKEN",
)


def configuration_report(request=None):
    items = []
    for name in REQUIRED_SETTINGS:
        value = getattr(settings, name, "")
        configured = bool(value)
        # The development-only Django fallback is intentionally reported as a warning.
        if name == "SECRET_KEY" and value == "django-insecure-local-development-only-change-me":
            configured = False
        items.append({"name": name, "configured": configured})

    scopes = list(getattr(settings, "INSTAGRAM_SCOPES", []))
    required_scopes = {"instagram_business_basic", "instagram_business_manage_insights"}
    missing_scopes = sorted(required_scopes - set(scopes))

    callback_urls = {}
    if request is not None:
        callback_urls = {
            "oauth_redirect_uri": request.build_absolute_uri(reverse("instagram_callback")),
            "webhook_url": request.build_absolute_uri(reverse("instagram_webhook")),
            "deauthorize_url": request.build_absolute_uri(reverse("instagram_deauthorize")),
            "data_deletion_url": request.build_absolute_uri(reverse("instagram_data_deletion")),
        }

    return {
        "ok": all(item["configured"] for item in items) and not missing_scopes,
        "settings": items,
        "configured_scopes": scopes,
        "missing_required_scopes": missing_scopes,
        "callback_urls": callback_urls,
        "graph_api_version": getattr(settings, "INSTAGRAM_GRAPH_API_VERSION", ""),
    }


def cache_diagnostics(user_id):
    cache_dir = user_cache_dir(user_id)
    metadata_path = cache_dir / "cache_metadata.json"
    payload = {}
    if metadata_path.exists():
        try:
            payload = json.loads(metadata_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            payload = {}
    return {
        "exists": cache_dir.exists(),
        "fresh": cache_exists_and_fresh(user_id),
        "expires_at": payload.get("expires_at"),
        "files": payload.get("files", []),
    }


def sync_diagnostics(user_id):
    path = user_cache_dir(user_id) / "sync_diagnostics.json"
    if not path.exists():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None


def connection_report(connection, *, live_probe=False):
    report = {
        "instagram_user_id": connection.instagram_user_id,
        "instagram_username": connection.instagram_username,
        "is_active": connection.is_active,
        "connected_at": connection.connected_at,
        "token_expires_at": connection.token_expires_at,
        "token_valid": connection.has_valid_token(),
        "last_sync_at": connection.last_sync_at,
        "last_sync_error": connection.last_sync_error,
        "last_webhook_at": connection.last_webhook_at,
        "cache_expires_at": connection.cache_expires_at,
        "cache": cache_diagnostics(connection.user_id),
        "sync_metrics": sync_diagnostics(connection.user_id),
        "live_probe": None,
    }
    if live_probe:
        try:
            profile = fetch_profile(connection.get_access_token())
            report["live_probe"] = {
                "ok": True,
                "profile_id": str(profile.get("id", "")),
                "username": profile.get("username", ""),
                "checked_at": timezone.now(),
            }
        except (InstagramAPIError, ValueError) as exc:
            report["live_probe"] = {
                "ok": False,
                "error": str(exc),
                "checked_at": timezone.now(),
            }
    return report
