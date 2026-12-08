from django.contrib.auth.views import LoginView
from django.urls import path
from . import views
from .forms import CaseInsensitiveAuthenticationForm
from .growth_coach import views as growth_coach_views
from .growth_coach import copilot_views

urlpatterns = [
    path('', views.home, name='home'),
    path('signup/', views.signup_view, name='signup'),
    path(
        'login/',
        LoginView.as_view(
            template_name='insights_app/login.html',
            authentication_form=CaseInsensitiveAuthenticationForm,
            redirect_authenticated_user=True,
        ),
        name='login',
    ),
    path('logout/', views.logout_user, name='logout'),
    path('instagram/connect/', views.connect_instagram, name='instagram_connect'),
    path('instagram/callback/', views.instagram_callback, name='instagram_callback'),
    path('instagram/sync/', views.sync_instagram, name='instagram_sync'),
    path('instagram/disconnect/', views.disconnect_instagram, name='instagram_disconnect'),
    path('instagram/setup/', views.instagram_setup, name='instagram_setup'),
    path('instagram/diagnostics/', views.instagram_diagnostics, name='instagram_diagnostics'),
    path('instagram/cache/<str:filename>', views.instagram_cache_asset, name='instagram_cache_asset'),
    path('instagram/webhook/', views.instagram_webhook, name='instagram_webhook'),
    path('instagram/deauthorize/', views.instagram_deauthorize, name='instagram_deauthorize'),
    path('instagram/data-deletion/', views.instagram_data_deletion, name='instagram_data_deletion'),
    path('instagram/data-deletion-status/<str:confirmation_code>/', views.instagram_data_deletion_status, name='instagram_data_deletion_status'),
    path('privacy/', views.privacy_policy, name='privacy_policy'),
    path('dashboard/', views.dashboard, name='dashboard'),
    path('growth-coach/', growth_coach_views.growth_coach, name='growth_coach'),
    path('copilot/chat/', copilot_views.copilot_chat, name='copilot_chat'),
    path('growth-coach/audio/search/', copilot_views.growth_coach_audio_search, name='growth_coach_audio_search'),
    path('growth-coach/audio/recommend/', copilot_views.growth_coach_audio_recommend, name='growth_coach_audio_recommend'),
    path('growth-coach/audio/trending/', copilot_views.growth_coach_audio_trending, name='growth_coach_audio_trending'),
    path('growth-coach/calendar/', copilot_views.growth_coach_calendar_week, name='growth_coach_calendar_week'),
    path('growth-coach/calendar/update/', copilot_views.growth_coach_calendar_update, name='growth_coach_calendar_update'),
    path('growth-coach/calendar/refresh/', copilot_views.growth_coach_calendar_refresh, name='growth_coach_calendar_refresh'),
]
