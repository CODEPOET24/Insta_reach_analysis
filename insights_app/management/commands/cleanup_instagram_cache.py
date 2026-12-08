from datetime import timedelta

from django.conf import settings
from django.core.management.base import BaseCommand
from django.utils import timezone

from insights_app.models import DataDeletionRequest
from insights_app.services.cache import cleanup_expired_cache


class Command(BaseCommand):
    help = "Delete expired Instagram analytics cache and old data-deletion status records."

    def handle(self, *args, **options):
        removed_cache = cleanup_expired_cache()
        cutoff = timezone.now() - timedelta(seconds=settings.DATA_DELETION_RECORD_TTL_SECONDS)
        removed_deletions, _ = DataDeletionRequest.objects.filter(requested_at__lt=cutoff).delete()
        noun = "directory" if removed_cache == 1 else "directories"
        self.stdout.write(
            self.style.SUCCESS(
                f"Removed {removed_cache} expired Instagram cache {noun} and "
                f"{removed_deletions} old data-deletion records."
            )
        )
