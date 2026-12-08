import json
import shutil
from datetime import datetime, timedelta
from pathlib import Path

from django.conf import settings
from django.utils import timezone


CACHE_ROOT = Path(getattr(settings, "INSTAGRAM_CACHE_ROOT", settings.BASE_DIR / "runtime_cache"))


def _user_dir(user_id):
    return CACHE_ROOT / "instagram" / str(user_id)


def user_cache_dir(user_id):
    path = _user_dir(user_id)
    path.mkdir(parents=True, exist_ok=True)
    return path


def cache_metadata_path(user_id):
    return user_cache_dir(user_id) / "cache_metadata.json"


def write_cache_metadata(user_id, *, expires_at, files=None):
    payload = {
        "user_id": user_id,
        "created_at": timezone.now().isoformat(),
        "expires_at": expires_at.isoformat(),
        "files": files or [],
    }
    metadata_path = cache_metadata_path(user_id)
    metadata_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    return metadata_path


def schedule_cache_expiry(user_id, ttl_seconds=None, files=None):
    ttl = ttl_seconds if ttl_seconds is not None else settings.INSTAGRAM_CACHE_TTL_SECONDS
    expires_at = timezone.now() + timedelta(seconds=int(ttl))
    write_cache_metadata(user_id, expires_at=expires_at, files=files)
    return expires_at


def cache_exists(user_id):
    return (_user_dir(user_id) / "cache_metadata.json").exists()


def cache_exists_and_fresh(user_id):
    metadata_path = _user_dir(user_id) / "cache_metadata.json"
    if not metadata_path.exists():
        return False
    try:
        metadata = json.loads(metadata_path.read_text(encoding="utf-8"))
        expires_at = datetime.fromisoformat(metadata["expires_at"])
        if timezone.is_naive(expires_at):
            expires_at = timezone.make_aware(expires_at, timezone.get_current_timezone())
        return expires_at > timezone.now()
    except (KeyError, ValueError, TypeError, json.JSONDecodeError):
        return False


def delete_user_cache(user_id):
    path = _user_dir(user_id)
    if path.exists():
        shutil.rmtree(path)


def cleanup_expired_cache():
    root = CACHE_ROOT / "instagram"
    if not root.exists():
        return 0

    removed = 0
    now = timezone.now()
    for user_dir in root.iterdir():
        if not user_dir.is_dir():
            continue
        metadata_path = user_dir / "cache_metadata.json"
        try:
            metadata = json.loads(metadata_path.read_text(encoding="utf-8"))
            expires_at = datetime.fromisoformat(metadata["expires_at"])
            if timezone.is_naive(expires_at):
                expires_at = timezone.make_aware(expires_at, timezone.get_current_timezone())
            if expires_at <= now:
                shutil.rmtree(user_dir)
                removed += 1
        except (FileNotFoundError, KeyError, ValueError, TypeError, json.JSONDecodeError):
            shutil.rmtree(user_dir)
            removed += 1
    return removed
