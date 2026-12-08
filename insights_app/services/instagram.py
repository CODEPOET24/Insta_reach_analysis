from datetime import timedelta
from urllib.parse import urlencode

import requests
from django.conf import settings
from django.utils import timezone
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry


class InstagramAPIError(RuntimeError):
    def __init__(self, message, *, retryable=False, status_code=None):
        super().__init__(message)
        self.retryable = retryable
        self.status_code = status_code


def _require_setting(name):
    value = getattr(settings, name, "")
    if not value:
        raise InstagramAPIError(
            f"Missing {name}. Configure it in your environment before connecting Instagram."
        )
    return value


def build_authorization_url(state):
    client_id = _require_setting("INSTAGRAM_APP_ID")
    redirect_uri = _require_setting("INSTAGRAM_REDIRECT_URI")
    scopes = settings.INSTAGRAM_SCOPES
    query = urlencode(
        {
            "client_id": client_id,
            "redirect_uri": redirect_uri,
            "response_type": "code",
            "scope": ",".join(scopes),
            "state": state,
            "enable_fb_login": "0",
            "force_authentication": "1",
        }
    )
    return f"https://www.instagram.com/oauth/authorize?{query}"


def _json_or_error(response, context):
    try:
        payload = response.json()
    except ValueError as exc:
        retryable = response.status_code >= 500 or response.status_code == 429
        raise InstagramAPIError(
            f"Meta returned a non-JSON response while {context}.",
            retryable=retryable,
            status_code=response.status_code,
        ) from exc

    if not response.ok or payload.get("error"):
        error = payload.get("error", {})
        code = error.get("code") or payload.get("code")
        detail = (
            payload.get("error_message")
            or error.get("message")
            or payload.get("message")
            or str(payload)
        )
        retryable = response.status_code == 429 or response.status_code >= 500
        if code in {4, 17, 32, 613}:
            retryable = True
        suffix = f" (code {code})" if code is not None else ""
        raise InstagramAPIError(
            f"Instagram API error while {context}{suffix}: {detail}",
            retryable=retryable,
            status_code=response.status_code,
        )
    return payload


def exchange_code_for_short_lived_token(code):
    client_id = _require_setting("INSTAGRAM_APP_ID")
    client_secret = _require_setting("INSTAGRAM_APP_SECRET")
    redirect_uri = _require_setting("INSTAGRAM_REDIRECT_URI")

    try:
        response = requests.post(
            "https://api.instagram.com/oauth/access_token",
            data={
                "client_id": client_id,
                "client_secret": client_secret,
                "grant_type": "authorization_code",
                "redirect_uri": redirect_uri,
                "code": code,
            },
            timeout=(5, 20),
        )
    except requests.RequestException as exc:
        raise InstagramAPIError(
            f"Network error while exchanging the authorization code: {exc}",
            retryable=True,
        ) from exc
    return _json_or_error(response, "exchanging the authorization code")


def exchange_for_long_lived_token(short_lived_token):
    client_secret = _require_setting("INSTAGRAM_APP_SECRET")
    try:
        response = requests.get(
            "https://graph.instagram.com/access_token",
            params={
                "grant_type": "ig_exchange_token",
                "client_secret": client_secret,
                "access_token": short_lived_token,
            },
            timeout=(5, 20),
        )
    except requests.RequestException as exc:
        raise InstagramAPIError(
            f"Network error while exchanging for a long-lived token: {exc}",
            retryable=True,
        ) from exc
    return _json_or_error(response, "exchanging for a long-lived access token")


def refresh_long_lived_token(access_token):
    try:
        response = requests.get(
            "https://graph.instagram.com/refresh_access_token",
            params={
                "grant_type": "ig_refresh_token",
                "access_token": access_token,
            },
            timeout=(5, 20),
        )
    except requests.RequestException as exc:
        raise InstagramAPIError(
            f"Network error while refreshing the long-lived token: {exc}",
            retryable=True,
        ) from exc
    return _json_or_error(response, "refreshing the long-lived access token")


def fetch_profile(access_token):
    response = _get_raw(
        "me",
        access_token,
        {"fields": "id,username"},
    )
    return _json_or_error(response, "reading the Instagram profile")


def token_expiry_from_payload(payload):
    expires_in = payload.get("expires_in")
    if expires_in is None:
        return None
    return timezone.now() + timedelta(seconds=int(expires_in))


def _base_url(path):
    version = settings.INSTAGRAM_GRAPH_API_VERSION.strip("/")
    return f"https://graph.instagram.com/{version}/{path.lstrip('/')}"


_SESSION = None


def _retry_session():
    global _SESSION
    if _SESSION is not None:
        return _SESSION

    retry = Retry(
        total=4,
        connect=4,
        read=4,
        status=4,
        backoff_factor=0.75,
        status_forcelist=(429, 500, 502, 503, 504),
        allowed_methods=frozenset({"GET"}),
        respect_retry_after_header=True,
        raise_on_status=False,
    )
    _SESSION = requests.Session()
    adapter = HTTPAdapter(max_retries=retry)
    _SESSION.mount("https://", adapter)
    _SESSION.mount("http://", adapter)
    return _SESSION


def _get_raw(path, access_token, params=None):
    request_params = dict(params or {})
    request_params["access_token"] = access_token
    try:
        response = _retry_session().get(
            _base_url(path),
            params=request_params,
            timeout=(5, 30),
        )
    except requests.RequestException as exc:
        raise InstagramAPIError(
            f"Network error while requesting {path}: {exc}",
            retryable=True,
        ) from exc
    return response


def _get(path, access_token, params=None):
    response = _get_raw(path, access_token, params)
    return _json_or_error(response, f"requesting {path}")


def _paginate(path, access_token, params=None):
    request_url = _base_url(path)
    request_params = dict(params or {})
    request_params["access_token"] = access_token

    while request_url:
        try:
            response = _retry_session().get(
                request_url,
                params=request_params,
                timeout=(5, 30),
            )
        except requests.RequestException as exc:
            raise InstagramAPIError(
                f"Network error while requesting {path}: {exc}",
                retryable=True,
            ) from exc
        payload = _json_or_error(response, f"requesting {path}")
        yield from payload.get("data", [])
        request_url = payload.get("paging", {}).get("next")
        request_params = {}


def _insight_values(payload):
    values = {}
    for metric in payload.get("data", []):
        name = metric.get("name")
        if not name:
            continue
        total_value = metric.get("total_value")
        if isinstance(total_value, dict) and "value" in total_value:
            values[name] = total_value["value"]
            continue
        raw_values = metric.get("values") or []
        if raw_values:
            latest = raw_values[-1]
            if isinstance(latest, dict):
                values[name] = latest.get("value", 0)
    return values


def fetch_media(access_token, instagram_user_id):
    fields = list(settings.INSTAGRAM_MEDIA_FIELDS)
    try:
        return list(_paginate(
            f"{instagram_user_id}/media",
            access_token,
            {"fields": ",".join(fields), "limit": 100},
        ))
    except InstagramAPIError as exc:
        # Optional audio classification must never break the established media sync.
        if "media_audio_type" not in fields:
            raise
        fallback_fields = [field for field in fields if field != "media_audio_type"]
        try:
            return list(_paginate(
                f"{instagram_user_id}/media",
                access_token,
                {"fields": ",".join(fallback_fields), "limit": 100},
            ))
        except InstagramAPIError:
            raise exc


def fetch_media_insights(access_token, media_id, media_type=None):
    metrics = settings.INSTAGRAM_MEDIA_INSIGHT_METRICS
    if not metrics:
        return {}, None

    try:
        payload = _get(
            f"{media_id}/insights",
            access_token,
            {"metric": ",".join(metrics)},
        )
        return _insight_values(payload), None
    except InstagramAPIError as bulk_error:
        values = {}
        errors = []
        for metric in metrics:
            try:
                payload = _get(
                    f"{media_id}/insights",
                    access_token,
                    {"metric": metric},
                )
                values.update(_insight_values(payload))
            except InstagramAPIError as exc:
                errors.append(f"{metric}: {exc}")
        if not values:
            detail = "; ".join(errors)
            return {}, f"bulk request failed: {bulk_error}; {detail}"
        return values, "; ".join(errors) if errors else None


def _account_metric_number(value):
    """Normalize scalar and breakdown-shaped Insights values without fabricating data."""
    if isinstance(value, (int, float)):
        return value
    if isinstance(value, dict):
        if isinstance(value.get("value"), (int, float)):
            return value["value"]
        # Some metrics return a breakdown instead of a top-level value.
        results = []
        for breakdown in value.get("breakdowns", []) or []:
            results.extend(breakdown.get("results", []) or [])
        numeric = [item.get("value") for item in results if isinstance(item, dict) and isinstance(item.get("value"), (int, float))]
        if numeric:
            return sum(numeric)
    return None


def _account_insight_rows(payload, default_metric=None):
    rows = []
    for item in payload.get("data", []):
        metric_name = item.get("name") or default_metric or ""
        if not metric_name:
            continue
        values = item.get("values") or []
        if not values:
            total = _account_metric_number(item.get("total_value"))
            if total is not None:
                rows.append({"Metric": metric_name, "Value": total, "End Time": ""})
            continue
        for point in values:
            value = _account_metric_number(point.get("value"))
            if value is None:
                continue
            rows.append({
                "Metric": metric_name,
                "Value": value,
                "End Time": point.get("end_time", ""),
            })
    return rows


def fetch_account_insights(access_token, instagram_user_id):
    metrics = list(settings.INSTAGRAM_ACCOUNT_INSIGHT_METRICS)
    end = timezone.now()
    start = end - timedelta(days=settings.INSTAGRAM_INSIGHTS_LOOKBACK_DAYS)
    since = int(start.timestamp())
    until = int(end.timestamp())
    # Account-level metrics must be requested as total_value for this API version.
    common_params = {
        "period": "day",
        "metric_type": "total_value",
        "since": since,
        "until": until,
    }

    rows = []
    errors = []
    api_responses = []
    bulk_failed = False

    def record_response(label, payload):
        data = payload.get("data", []) if isinstance(payload, dict) else []
        names = [item.get("name") for item in data if isinstance(item, dict) and item.get("name")]
        api_responses.append({
            "request": label,
            "success": True,
            "data_count": len(data),
            "returned_metric_names": names,
            "empty_data": len(data) == 0,
        })

    try:
        payload = _get(
            f"{instagram_user_id}/insights",
            access_token,
            {**common_params, "metric": ",".join(metrics)},
        )
        record_response("bulk", payload)
        rows.extend(_account_insight_rows(payload))
    except InstagramAPIError as bulk_error:
        bulk_failed = True
        errors.append({"scope": "account", "metric": "bulk", "error": str(bulk_error)})
        api_responses.append({
            "request": "bulk",
            "success": False,
            "error": str(bulk_error),
        })

    returned = {str(row.get("Metric", "")).lower() for row in rows}
    critical_metrics = ["profile_links_taps", "follows_and_unfollows"]
    retry_metrics = [
        metric for metric in critical_metrics
        if metric in metrics and metric not in returned
    ]
    if bulk_failed:
        retry_metrics = list(dict.fromkeys(retry_metrics + metrics))

    for metric in retry_metrics:
        try:
            payload = _get(
                f"{instagram_user_id}/insights",
                access_token,
                {**common_params, "metric": metric},
            )
            record_response(metric, payload)
            rows.extend(_account_insight_rows(payload, default_metric=metric))
        except InstagramAPIError as exc:
            errors.append({"scope": "account", "metric": metric, "error": str(exc)})
            api_responses.append({
                "request": metric,
                "success": False,
                "error": str(exc),
            })

    return rows, errors, api_responses


def fetch_reel_intelligence(access_token, media_id):
    """Fetch optional Reel-specific attention metrics independently.

    Individual requests are intentional: one unsupported metric must not block
    the normal post insights or the other Reel metrics.
    """
    metric_names = (
        "ig_reels_avg_watch_time",
        "ig_reels_video_view_total_time",
        "reels_skip_rate",
    )
    values = {}
    errors = {}
    for metric in metric_names:
        try:
            payload = _get(
                f"{media_id}/insights",
                access_token,
                {"metric": metric},
            )
            values.update(_insight_values(payload))
        except InstagramAPIError as exc:
            errors[metric] = str(exc)
    return values, errors
