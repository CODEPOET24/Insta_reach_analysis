import json
import os
import secrets
import uuid
from datetime import timezone as dt_timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import pandas as pd
import matplotlib
matplotlib.use('Agg')

from django.conf import settings
from django.contrib import messages
from django.contrib.auth import logout
from django.contrib.auth.decorators import login_required
from django.db import IntegrityError
from django.http import FileResponse, Http404, HttpResponse, JsonResponse
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_GET, require_POST

from .analytics import load_data, evaluate_model
from .forms import SignupForm
from .models import DataDeletionRequest, InstagramConnection
from .services.cache import (
    cache_exists,
    cache_exists_and_fresh,
    cleanup_expired_cache,
    delete_user_cache,
    schedule_cache_expiry,
    user_cache_dir,
)
from .services.instagram import (
    InstagramAPIError,
    build_authorization_url,
    exchange_code_for_short_lived_token,
    exchange_for_long_lived_token,
    fetch_profile,
    token_expiry_from_payload,
)
from .services.meta_signed_request import InvalidSignedRequest, parse_signed_request
from .services.sync import sync_instagram_account
from .services.diagnostics import configuration_report, connection_report

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def home(request):
    cleanup_expired_cache()
    if request.user.is_authenticated:
        return redirect('dashboard')
    return redirect('login')


def signup_view(request):
    cleanup_expired_cache()
    if request.user.is_authenticated:
        return redirect('dashboard')

    if request.method == 'POST':
        form = SignupForm(request.POST)
        if form.is_valid():
            form.save()
            return redirect('login')
    else:
        form = SignupForm()

    return render(request, 'insights_app/signup.html', {'form': form})


@login_required
def connect_instagram(request):
    try:
        state = secrets.token_urlsafe(32)
        request.session['instagram_oauth_state'] = state
        return redirect(build_authorization_url(state))
    except InstagramAPIError as exc:
        messages.error(request, str(exc))
        return redirect('dashboard')


@login_required
def instagram_callback(request):
    cleanup_expired_cache()

    expected_state = request.session.pop('instagram_oauth_state', None)
    received_state = request.GET.get('state')
    if not expected_state or not received_state or not secrets.compare_digest(expected_state, received_state):
        messages.error(request, 'Instagram login could not be verified. Please try connecting again.')
        return redirect('dashboard')

    if request.GET.get('error'):
        description = request.GET.get('error_description') or request.GET.get('error')
        messages.error(request, f'Instagram authorization was not completed: {description}')
        return redirect('dashboard')

    code = request.GET.get('code')
    if not code:
        messages.error(request, 'Instagram did not return an authorization code.')
        return redirect('dashboard')

    try:
        short_token_payload = exchange_code_for_short_lived_token(code)
        short_token = short_token_payload['access_token']
        long_token_payload = exchange_for_long_lived_token(short_token)
        access_token = long_token_payload['access_token']
        profile = fetch_profile(access_token)
        token_expires_at = token_expiry_from_payload(long_token_payload)
    except (InstagramAPIError, KeyError) as exc:
        messages.error(request, f'Instagram connection failed: {exc}')
        return redirect('dashboard')

    instagram_user_id = str(profile['id'])
    instagram_username = profile.get('username', '')

    existing_owner = InstagramConnection.objects.filter(
        instagram_user_id=instagram_user_id,
    ).exclude(user=request.user).first()
    if existing_owner:
        messages.error(request, 'This Instagram account is already connected to another application account.')
        return redirect('dashboard')

    old_connection = InstagramConnection.objects.filter(user=request.user).first()
    if old_connection and old_connection.instagram_user_id != instagram_user_id:
        delete_user_cache(request.user.id)

    connection, _ = InstagramConnection.objects.get_or_create(user=request.user)
    connection.instagram_user_id = instagram_user_id
    connection.instagram_username = instagram_username
    connection.set_access_token(access_token)
    connection.token_expires_at = token_expires_at
    connection.last_sync_at = None
    connection.sync_started_at = None
    connection.sync_requested_at = timezone.now()
    connection.last_webhook_at = None
    connection.last_sync_error = ''
    connection.cache_expires_at = None
    connection.is_active = True
    try:
        connection.save()
    except IntegrityError:
        messages.error(request, 'This Instagram account is already connected elsewhere.')
        return redirect('dashboard')

    try:
        result = sync_instagram_account(connection)
        if result.get('errors'):
            messages.warning(
                request,
                f'Instagram account @{instagram_username or instagram_user_id} connected. '
                f'Initial sync completed with {len(result["errors"])} metric-level warnings.'
            )
        else:
            messages.success(
                request,
                f'Instagram account @{instagram_username or instagram_user_id} connected and '
                f'{result["media_count"]} media items were analyzed.'
            )
    except InstagramAPIError as exc:
        messages.warning(
            request,
            f'Instagram account @{instagram_username or instagram_user_id} connected, '
            f'but the initial data sync failed: {exc}'
        )
    return redirect('dashboard')


@never_cache
@login_required
@require_POST
def logout_user(request):
    """End only the local web session; keep the Meta authorization available."""
    user_id = request.user.id
    try:
        connection = InstagramConnection.objects.get(user_id=user_id, is_active=True)
        if cache_exists(user_id):
            expires_at = schedule_cache_expiry(
                user_id,
                ttl_seconds=settings.INSTAGRAM_LOGOUT_CACHE_TTL_SECONDS,
            )
            connection.cache_expires_at = expires_at
            connection.save(update_fields=['cache_expires_at'])
    except InstagramConnection.DoesNotExist:
        pass

    logout(request)
    return redirect('login')


@login_required
@require_POST
def disconnect_instagram(request):
    """Remove the local connection, token and cached analytics without changing site logout."""
    connection = InstagramConnection.objects.filter(user=request.user).first()
    if connection:
        delete_user_cache(request.user.id)
        connection.delete()
        messages.success(request, 'Instagram has been disconnected from this analytics account. You can reconnect it any time.')
    else:
        messages.info(request, 'No Instagram connection was present.')
    return redirect('dashboard')


@login_required
@require_POST
def sync_instagram(request):
    cleanup_expired_cache()
    connection = InstagramConnection.objects.filter(user=request.user, is_active=True).first()
    if not connection:
        messages.error(request, 'Connect an Instagram account before syncing data.')
        return redirect('dashboard')
    try:
        connection.sync_requested_at = timezone.now()
        connection.save(update_fields=['sync_requested_at'])
        result = sync_instagram_account(connection)
        latest_post = result.get('latest_media_at')
        latest_post_label = 'Instagram did not return a post timestamp.'
        if latest_post:
            try:
                latest_dt = timezone.datetime.fromisoformat(latest_post)
                if timezone.is_naive(latest_dt):
                    latest_dt = timezone.make_aware(latest_dt, timezone=dt_timezone.utc)
                try:
                    reporting_tz = ZoneInfo(getattr(settings, 'INSTAGRAM_ANALYTICS_TIME_ZONE', 'Asia/Kolkata'))
                except Exception:
                    reporting_tz = dt_timezone.utc
                latest_post_label = f"Newest post returned by Instagram: {timezone.localtime(latest_dt, reporting_tz).strftime('%b %d, %Y, %I:%M %p %Z')}."
            except (TypeError, ValueError):
                latest_post_label = f"Newest post timestamp returned by Instagram: {latest_post}."
        if result['errors']:
            messages.warning(
                request,
                f"Fresh Instagram sync finished: {result['media_count']} media items fetched, "
                f"with {len(result['errors'])} metric-level warnings. {latest_post_label} "
                "Available fields were saved to your private cache."
            )
        else:
            messages.success(
                request,
                f"Fresh Instagram sync completed: {result['media_count']} media items fetched. "
                f"{latest_post_label} Dashboard and Owl data have been refreshed."
            )
    except InstagramAPIError as exc:
        messages.error(request, f'Instagram sync failed: {exc}')
    return redirect('dashboard')


@login_required
def instagram_cache_asset(request, filename):
    if not filename or Path(filename).name != filename:
        raise Http404("Invalid cache asset name")

    cache_dir = user_cache_dir(request.user.id)
    asset = cache_dir / filename
    if not asset.exists() or not asset.is_file():
        raise Http404("Cache asset not found")

    allowed = {'.png': 'image/png', '.jpg': 'image/jpeg', '.jpeg': 'image/jpeg'}
    content_type = allowed.get(asset.suffix.lower())
    if not content_type:
        raise Http404("Unsupported cache asset")

    response = FileResponse(asset.open('rb'), content_type=content_type)
    response['Cache-Control'] = 'private, no-store'
    response['X-Content-Type-Options'] = 'nosniff'
    return response


@csrf_exempt
def instagram_webhook(request):
    """Verify Meta's callback on GET and mark accounts for sync on POST."""
    if request.method == 'GET':
        mode = request.GET.get('hub.mode')
        token = request.GET.get('hub.verify_token')
        challenge = request.GET.get('hub.challenge')
        expected = settings.INSTAGRAM_WEBHOOK_VERIFY_TOKEN
        if mode == 'subscribe' and token and challenge and expected and secrets.compare_digest(token, expected):
            return HttpResponse(challenge, content_type='text/plain')
        return HttpResponse('Forbidden', status=403)

    if request.method != 'POST':
        return HttpResponse(status=405)

    try:
        payload = json.loads(request.body.decode('utf-8') or '{}')
    except (UnicodeDecodeError, json.JSONDecodeError):
        return JsonResponse({'ok': False, 'error': 'Invalid JSON'}, status=400)

    accepted = 0
    now = timezone.now()
    for entry in payload.get('entry', []):
        instagram_user_id = str(entry.get('id') or '')
        if not instagram_user_id:
            continue
        updated = InstagramConnection.objects.filter(
            instagram_user_id=instagram_user_id,
            is_active=True,
        ).update(sync_requested_at=now, last_webhook_at=now)
        accepted += updated

    return JsonResponse({'ok': True, 'accounts_marked_for_sync': accepted})


@csrf_exempt
@require_POST
def instagram_deauthorize(request):
    """Handle Meta's signed deauthorization callback."""
    try:
        signed_request = request.POST.get('signed_request')
        payload = parse_signed_request(signed_request)
    except InvalidSignedRequest as exc:
        return JsonResponse({'ok': False, 'error': str(exc)}, status=400)

    instagram_user_id = str(payload['user_id'])
    connection = InstagramConnection.objects.filter(instagram_user_id=instagram_user_id).first()
    if connection:
        delete_user_cache(connection.user_id)
        connection.delete()

    return JsonResponse({'ok': True})


@csrf_exempt
@require_POST
def instagram_data_deletion(request):
    """Handle Meta's signed data-deletion request and return a confirmation URL."""
    confirmation_code = uuid.uuid4().hex
    record = DataDeletionRequest.objects.create(
        confirmation_code=confirmation_code,
        status='completed',
        completed_at=timezone.now(),
    )

    try:
        signed_request = request.POST.get('signed_request')
        payload = parse_signed_request(signed_request)
        instagram_user_id = str(payload['user_id'])
        connection = InstagramConnection.objects.filter(instagram_user_id=instagram_user_id).first()
        if connection:
            delete_user_cache(connection.user_id)
            connection.delete()
    except InvalidSignedRequest:
        record.status = 'failed'
        record.completed_at = timezone.now()
        record.save(update_fields=['status', 'completed_at'])
        return JsonResponse({'ok': False, 'error': 'Invalid signed request.'}, status=400)
    except Exception:
        record.status = 'failed'
        record.completed_at = timezone.now()
        record.save(update_fields=['status', 'completed_at'])
        return JsonResponse({'ok': False, 'error': 'Data deletion could not be completed.'}, status=500)

    status_url = request.build_absolute_uri(
        reverse('instagram_data_deletion_status', args=[confirmation_code])
    )
    return JsonResponse({
        'url': status_url,
        'confirmation_code': confirmation_code,
    })


@require_GET
def instagram_data_deletion_status(request, confirmation_code):
    try:
        record = DataDeletionRequest.objects.get(confirmation_code=confirmation_code)
    except DataDeletionRequest.DoesNotExist:
        return JsonResponse({'status': 'unknown'}, status=404)
    return JsonResponse({
        'status': record.status,
        'confirmation_code': record.confirmation_code,
        'requested_at': record.requested_at.isoformat(),
        'completed_at': record.completed_at.isoformat() if record.completed_at else None,
    })


def privacy_policy(request):
    return render(request, 'insights_app/privacy.html')


@login_required
def dashboard(request):
    cleanup_expired_cache()

    connection = InstagramConnection.objects.filter(
        user=request.user,
        is_active=True,
    ).first()

    live_mode = False
    analytics_payload = None
    data_path = os.path.join(
        BASE_DIR, 'insights_app', 'static', 'insights_app', 'Instagram data.csv'
    )

    if connection and cache_exists_and_fresh(request.user.id):
        cache_dir = user_cache_dir(request.user.id)
        live_data_path = cache_dir / 'instagram_data.csv'
        analytics_path = cache_dir / 'analytics.json'
        if live_data_path.exists() and analytics_path.exists():
            try:
                analytics_payload = json.loads(analytics_path.read_text(encoding='utf-8'))
                data_path = str(live_data_path)
                live_mode = True
            except (OSError, ValueError, TypeError):
                live_mode = False

    try:
        df = load_data(data_path)
    except Exception as e:
        return render(request, 'insights_app/dashboard.html', {'error': f"Error loading data: {e}"})

    if live_mode and analytics_payload:
        metrics = dict(analytics_payload.get('metrics', {}))
        model_metrics = analytics_payload.get('model_metrics', {})
        insights = analytics_payload.get('insights', [])
        best_days = analytics_payload.get('best_days', [])
        best_hours = analytics_payload.get('best_hours', [])
        analytics_timezone = analytics_payload.get('analytics_timezone', 'Asia/Kolkata')
        chart_files = analytics_payload.get('chart_files', {})
        live_chart_urls = {
            key: reverse('instagram_cache_asset', args=[filename])
            for key, filename in chart_files.items()
        }
        model_feature_images = [reverse('instagram_cache_asset', args=[name]) for name in analytics_payload.get('model_feature_files', [])]
        best_time_images = [reverse('instagram_cache_asset', args=[name]) for name in analytics_payload.get('best_time_files', [])]
        hashtag_caption_images = [reverse('instagram_cache_asset', args=[name]) for name in analytics_payload.get('hashtag_caption_files', [])]
        media_type_images = [reverse('instagram_cache_asset', args=[name]) for name in analytics_payload.get('media_type_files', [])]
    else:
        # The seeded/demo dataset does not have a trained model result cached.
        # Keep the existing demo metric behavior by evaluating Impressions against
        # Likes as the historical proxy used elsewhere in this project.
        y_true = df['Impressions']
        y_pred = df['Likes']
        metrics = evaluate_model(y_true, y_pred)
        metrics['TT'] = '0.12s'
        metrics['total_posts'] = len(df)
        metrics['total_impressions'] = int(df['Impressions'].sum())
        metrics['total_likes'] = int(df['Likes'].sum())
        metrics['total_comments'] = int(df['Comments'].sum())
        metrics['total_shares'] = int(df['Shares'].sum())
        metrics['total_saves'] = int(df['Saves'].sum())
        metrics['top_hashtag'] = df['Hashtags'].mode()[0] if not df['Hashtags'].mode().empty else 'N/A'
        model_metrics = {}
        insights = []
        best_days = []
        best_hours = []
        analytics_timezone = 'Asia/Kolkata'
        live_chart_urls = {}
        model_feature_images = [
            '15featuresofXGBoost.jpg', 'xgboost.jpg', 'model comparision.jpg',
            'model comparision1.jpg', 'predicion error.jpg', 'residual.jpg',
        ]
        best_time_images = ['bestday.jpg', 'besthour.jpg', 'avgreachbydayandhour.jpg', 'besthashtagcount.jpg']
        hashtag_caption_images = ['top20_hashtags.png', 'hashtagwordcloud.jpg', 'captionwordcloud.jpg', 'avgreachbycaptionlength.jpg']
        media_type_images = ['bestmediatype.jpg']

    return render(request, 'insights_app/dashboard.html', {
        'metrics': metrics,
        'model_metrics': model_metrics,
        'insights': insights,
        'best_days': best_days,
        'best_hours': best_hours,
        'analytics_timezone': analytics_timezone,
        'instagram_connection': connection,
        'using_demo_data': not live_mode,
        'using_live_data': live_mode,
        'cache_expires_at': connection.cache_expires_at if connection else None,
        'last_sync_at': connection.last_sync_at if connection else None,
        'last_sync_error': connection.last_sync_error if connection else '',
        'sync_requested_at': connection.sync_requested_at if connection else None,
        'live_chart_urls': live_chart_urls,
        'model_feature_images': model_feature_images,
        'best_time_images': best_time_images,
        'hashtag_caption_images': hashtag_caption_images,
        'media_type_images': media_type_images,
    })


@login_required
def instagram_setup(request):
    connection = InstagramConnection.objects.filter(user=request.user, is_active=True).first()
    context = {
        "configuration": configuration_report(request),
        "connection_report": connection_report(connection) if connection else None,
    }
    return render(request, "insights_app/instagram_setup.html", context)


@login_required
def instagram_diagnostics(request):
    connection = InstagramConnection.objects.filter(user=request.user, is_active=True).first()
    payload = {
        "configuration": configuration_report(request),
        "connection": connection_report(connection, live_probe=True) if connection else None,
    }
    return JsonResponse(payload, safe=True)
