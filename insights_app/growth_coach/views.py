import json
from zoneinfo import ZoneInfo
from django.conf import settings
from django.utils import timezone

from django.contrib.auth.decorators import login_required
from django.shortcuts import render

from ..models import InstagramConnection
from ..services.cache import cache_exists_and_fresh, user_cache_dir
from .calendar_service import build_weekly_calendar
from .service import build_growth_brief, generate_ai_coaching


@login_required
def growth_coach(request):
    connection = InstagramConnection.objects.filter(
        user=request.user, is_active=True
    ).first()
    try:
        reporting_tz = ZoneInfo(getattr(settings, "INSTAGRAM_ANALYTICS_TIME_ZONE", "Asia/Kolkata"))
    except Exception:
        reporting_tz = ZoneInfo("Asia/Kolkata")
    local_hour = timezone.localtime(timezone.now(), reporting_tz).hour
    if 5 <= local_hour < 12:
        time_greeting = "Good morning"
    elif 12 <= local_hour < 17:
        time_greeting = "Good afternoon"
    elif 17 <= local_hour < 21:
        time_greeting = "Good evening"
    else:
        time_greeting = "Good night"
    context = {
        "time_greeting": time_greeting,
        "display_name": (request.user.first_name or "").strip(),
        "instagram_connection": connection,
        "coach_ready": False,
        "coach_error": "",
        "brief": None,
        "ai_coaching": "",
        "coach_status": "",
        "using_ai": False,
    }

    if not connection:
        context["display_name"] = context["display_name"] or request.user.get_username()
        context["coach_error"] = "Connect an Instagram Professional account first. The Growth Coach uses your private account insights."
        context["creator_calendar"] = build_weekly_calendar(request.user.id, brief=None)
        return render(request, "insights_app/growth_coach.html", context)

    context["display_name"] = context["display_name"] or (f"@{connection.instagram_username}" if connection.instagram_username else request.user.get_username())

    if not cache_exists_and_fresh(request.user.id):
        context["coach_error"] = "Your private Instagram analytics cache is missing or expired. Return to the dashboard and sync Instagram Data, then reopen the Growth Coach."
        context["creator_calendar"] = build_weekly_calendar(request.user.id, brief=None)
        return render(request, "insights_app/growth_coach.html", context)

    csv_path = user_cache_dir(request.user.id) / "instagram_data.csv"
    if not csv_path.exists():
        context["coach_error"] = "No synced post data was found. Run an Instagram sync before generating your growth plan."
        context["creator_calendar"] = build_weekly_calendar(request.user.id, brief=None)
        return render(request, "insights_app/growth_coach.html", context)

    account_csv_path = user_cache_dir(request.user.id) / "account_insights.csv"
    try:
        brief = build_growth_brief(
            csv_path,
            account_csv_path=account_csv_path if account_csv_path.exists() else None,
        )
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        context["coach_error"] = f"Could not analyze the latest synced posts: {str(exc)[:240]}"
        context["creator_calendar"] = build_weekly_calendar(request.user.id, brief=None)
        return render(request, "insights_app/growth_coach.html", context)

    context.update({
        "coach_ready": True,
        "brief": brief,
        "creator_calendar": build_weekly_calendar(request.user.id, brief=brief),
        "coach_status": "",
    })

    if request.method == "POST":
        ai_text, status = generate_ai_coaching(brief)
        context["coach_status"] = status
        if ai_text:
            context["ai_coaching"] = ai_text
            context["using_ai"] = True

    return render(request, "insights_app/growth_coach.html", context)
