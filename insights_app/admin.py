from django.contrib import admin

from .models import DataDeletionRequest, InstagramConnection


@admin.register(InstagramConnection)
class InstagramConnectionAdmin(admin.ModelAdmin):
    list_display = (
        'user', 'instagram_username', 'instagram_user_id', 'is_active',
        'last_sync_at', 'cache_expires_at', 'sync_requested_at', 'last_webhook_at',
    )
    search_fields = ('user__username', 'instagram_username', 'instagram_user_id')
    readonly_fields = ('connected_at', 'last_sync_at', 'last_webhook_at')


@admin.register(DataDeletionRequest)
class DataDeletionRequestAdmin(admin.ModelAdmin):
    list_display = ('confirmation_code', 'status', 'requested_at', 'completed_at')
    search_fields = ('confirmation_code',)
    readonly_fields = ('confirmation_code', 'requested_at', 'completed_at')
