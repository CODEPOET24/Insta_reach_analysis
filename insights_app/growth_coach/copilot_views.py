import json
import re

from django.contrib.auth.decorators import login_required
from django.http import JsonResponse
from django.shortcuts import render
from django.conf import settings
from zoneinfo import ZoneInfo
from django.utils import timezone
from django.views.decorators.http import require_http_methods, require_POST

from ..models import InstagramConnection
from ..services.cache import cache_exists_and_fresh, user_cache_dir
from .service import build_growth_brief
from .chat import answer_creator_question
from .audio_library import search_playable_tracks
from .audio_recommender import recommend_reel_audio
from .audio_sources import fetch_trending_audios
from .calendar_service import build_weekly_calendar, refresh_week_ideas, update_calendar_day


def _load_brief(user):
    connection = InstagramConnection.objects.filter(user=user, is_active=True).first()
    if not connection:
        return None, None, "Connect your Instagram Professional account first."
    if not cache_exists_and_fresh(user.id):
        return None, connection, "Your Instagram analytics cache is missing or expired. Sync Instagram data from the dashboard first."
    root = user_cache_dir(user.id)
    csv_path = root / "instagram_data.csv"
    if not csv_path.exists():
        return None, connection, "No synced post data was found. Run an Instagram sync first."
    account_path = root / "account_insights.csv"
    try:
        brief = build_growth_brief(csv_path, account_csv_path=account_path if account_path.exists() else None)
        return brief, connection, ""
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        return None, connection, f"Could not read your latest analytics: {str(exc)[:180]}"


@login_required
def copilot_page(request):
    brief, connection, error = _load_brief(request.user)
    try:
        reporting_tz = ZoneInfo(getattr(settings, "INSTAGRAM_ANALYTICS_TIME_ZONE", "Asia/Kolkata"))
    except Exception:
        reporting_tz = ZoneInfo("Asia/Kolkata")
    local_now = timezone.localtime(timezone.now(), reporting_tz)
    hour = local_now.hour
    if 5 <= hour < 12:
        greeting = "Good morning"
    elif 12 <= hour < 17:
        greeting = "Good afternoon"
    elif 17 <= hour < 21:
        greeting = "Good evening"
    else:
        greeting = "Good night"
    preferred_name = (request.user.first_name or "").strip()
    instagram_name = (connection.instagram_username if connection else "") or request.user.get_username()
    display_name = preferred_name or (f"@{instagram_name}" if connection and connection.instagram_username else instagram_name)
    return render(request, "insights_app/copilot.html", {
        "brief_ready": brief is not None,
        "copilot_error": error,
        "greeting": greeting,
        "display_name": display_name,
        "preferred_name": preferred_name,
    })


@login_required
@require_POST
def copilot_chat(request):
    try:
        payload = json.loads(request.body.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        return JsonResponse({"error": "Invalid request."}, status=400)
    question = str(payload.get("message", "")).strip()
    if not question:
        return JsonResponse({"error": "Please say something first."}, status=400)
    if len(question) > 1200:
        return JsonResponse({"error": "Please keep your question under 1,200 characters."}, status=400)

    # Persist an explicitly requested preferred name in Django's existing User.first_name field.
    remember_patterns = (
        r"\bremember(?: that)?(?: my name is| my name as| to call me| me as)\s+([A-Za-z][A-Za-z '\-]{0,39})[.!?]*$",
        r"\bcall me\s+([A-Za-z][A-Za-z '\-]{0,39})[.!?]*$",
        r"\bmy name is\s+([A-Za-z][A-Za-z '\-]{0,39})[.!?]*$",
    )
    for pattern in remember_patterns:
        match = re.search(pattern, question, re.IGNORECASE)
        if match:
            name = re.sub(r"\s+", " ", match.group(1)).strip(" .!?-")[:40]
            if name:
                request.user.first_name = name
                request.user.save(update_fields=["first_name"])
                return JsonResponse({"answer": f"Of course, {name}. I'll use that name when I greet you."})

    brief, _connection, error = _load_brief(request.user)
    if error:
        return JsonResponse({"error": error}, status=409)
    history = payload.get("history", [])
    if not isinstance(history, list):
        history = []
    answer, provider_error = answer_creator_question(question, brief, history)
    if provider_error:
        if provider_error.startswith("RATE_LIMITED:"):
            message = provider_error.split(":", 1)[1].strip()
            return JsonResponse({"error": message, "retryable": True}, status=429, headers={"Retry-After": "60"})
        return JsonResponse({"error": provider_error, "retryable": True}, status=503)
    return JsonResponse({"answer": answer})


@login_required
@require_POST
def growth_coach_audio_search(request):
    """Return real playable tracks with verified permissive reuse metadata."""
    try:
        payload = json.loads(request.body.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        return JsonResponse({"error": "Invalid audio search request."}, status=400)
    topic = str(payload.get("topic", "")).strip()
    mood = str(payload.get("mood", "auto")).strip()
    if not topic:
        return JsonResponse({"error": "Enter what your Reel is about."}, status=400)
    if len(topic) > 240:
        return JsonResponse({"error": "Keep the Reel topic under 240 characters."}, status=400)
    result = search_playable_tracks(topic, mood=mood, limit=6)
    if not result.get("tracks") and "temporarily unavailable" in result.get("message", ""):
        return JsonResponse(result, status=503)
    return JsonResponse(result)


@login_required
@require_POST
def growth_coach_audio_recommend(request):
    """Recommend 3-4 playable audio tracks from an uploaded Reel and/or description."""
    content_type = (request.content_type or "").lower()
    video_features = {}
    if content_type.startswith("multipart/form-data"):
        description = str(request.POST.get("description") or request.POST.get("topic") or "").strip()
        mood = str(request.POST.get("mood") or "auto").strip()
        region = str(request.POST.get("region") or "in").strip()
        source_mode = str(request.POST.get("source_mode") or "all").strip()
        raw_vf = request.POST.get("video_features") or ""
        if raw_vf:
            try:
                parsed_vf = json.loads(raw_vf)
                if isinstance(parsed_vf, dict):
                    video_features = parsed_vf
            except json.JSONDecodeError:
                video_features = {}
        uploaded = request.FILES.get("video")
        if uploaded is not None:
            video_features.setdefault("filename", getattr(uploaded, "name", ""))
            video_features.setdefault("file_size_bytes", getattr(uploaded, "size", 0))
    else:
        try:
            payload = json.loads(request.body.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            return JsonResponse({"error": "Invalid audio recommendation request."}, status=400)
        description = str(payload.get("description") or payload.get("topic") or "").strip()
        mood = str(payload.get("mood") or "auto").strip()
        region = str(payload.get("region") or "in").strip()
        source_mode = str(payload.get("source_mode") or "all").strip()
        raw_vf = payload.get("video_features")
        if isinstance(raw_vf, dict):
            video_features = raw_vf

    if len(description) > 240:
        return JsonResponse({"error": "Keep the Reel description under 240 characters."}, status=400)

    has_video = bool(video_features)
    if not description and not has_video and mood.lower() in ("", "auto", "choose mood automatically"):
        return JsonResponse(
            {"error": "Upload a Reel video or describe your Reel content first."},
            status=400,
        )

    result = recommend_reel_audio(
        description=description,
        mood=mood,
        video_features=video_features,
        region=region,
        source_mode=source_mode,
        limit=4,
    )
    if not result.get("tracks") and "could not be fetched" in result.get("message", "").lower():
        return JsonResponse(result, status=503)
    return JsonResponse(result)


@login_required
@require_http_methods(["GET", "POST"])
def growth_coach_audio_trending(request):
    """Return live playable trending audio tracks from free public charts (no Facebook login)."""
    if request.method == "POST":
        try:
            payload = json.loads(request.body.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            payload = {}
        region = str(payload.get("region") or "in").strip()
        category = str(payload.get("category") or "all").strip()
        raw_limit = payload.get("limit", 10)
    else:
        region = str(request.GET.get("region") or "in").strip()
        category = str(request.GET.get("category") or "all").strip()
        raw_limit = request.GET.get("limit", 10)

    try:
        limit = max(4, min(15, int(raw_limit)))
    except (TypeError, ValueError):
        limit = 10

    result = fetch_trending_audios(region=region, category=category, limit=limit)
    if not result.get("tracks") and "temporarily unreachable" in result.get("message", "").lower():
        return JsonResponse(result, status=503)
    return JsonResponse(result)


@login_required
@require_http_methods(["GET"])
def growth_coach_calendar_week(request):
    """Return the 7-day Instagram Creator Calendar for a given week."""
    brief, _conn, _err = _load_brief(request.user)
    week_start = str(request.GET.get("week_start") or "").strip() or None
    try:
        week_offset = int(request.GET.get("week_offset") or 0)
    except (TypeError, ValueError):
        week_offset = 0
    return JsonResponse(build_weekly_calendar(request.user.id, brief=brief, week_offset=week_offset, week_start_str=week_start))


@login_required
@require_POST
def growth_coach_calendar_update(request):
    """Update a day's status (posted/pending/upcoming/auto) or custom idea on the Creator Calendar."""
    try:
        payload = json.loads(request.body.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        return JsonResponse({"error": "Invalid calendar update request."}, status=400)

    date_str = str(payload.get("date") or "").strip()
    week_start = str(payload.get("week_start") or "").strip() or None
    if not date_str:
        return JsonResponse({"error": "Calendar date is required."}, status=400)

    try:
        update_calendar_day(
            request.user.id,
            date_str,
            status=payload.get("status"),
            title=payload.get("title"),
            idea=payload.get("idea"),
            format_label=payload.get("format_label"),
            post_time=payload.get("post_time"),
            clear_override=bool(payload.get("clear_override")),
        )
    except ValueError as exc:
        return JsonResponse({"error": str(exc)}, status=400)

    brief, _conn, _err = _load_brief(request.user)
    return JsonResponse(build_weekly_calendar(request.user.id, brief=brief, week_start_str=week_start))


@login_required
@require_POST
def growth_coach_calendar_refresh(request):
    """Refresh pending/upcoming content ideas for the selected week."""
    try:
        payload = json.loads(request.body.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        payload = {}
    week_start = str(payload.get("week_start") or "").strip() or None
    use_ai = bool(payload.get("use_ai", True))
    brief, _conn, _err = _load_brief(request.user)
    return JsonResponse(refresh_week_ideas(request.user.id, brief=brief, week_start_str=week_start, use_ai=use_ai))
