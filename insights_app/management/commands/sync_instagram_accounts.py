from datetime import timedelta

from django.conf import settings
from django.core.management.base import BaseCommand
from django.utils import timezone

from insights_app.models import InstagramConnection
from insights_app.services.cache import cleanup_expired_cache
from insights_app.services.instagram import InstagramAPIError
from insights_app.services.sync import sync_instagram_account


class Command(BaseCommand):
    help = "Synchronize due Instagram connections into their private temporary caches."

    def add_arguments(self, parser):
        parser.add_argument(
            '--pending-only',
            action='store_true',
            help='Only sync accounts explicitly marked by a webhook/manual request.',
        )
        parser.add_argument(
            '--force',
            action='store_true',
            help='Sync every active connection regardless of the normal interval.',
        )

    def handle(self, *args, **options):
        cleanup_expired_cache()
        now = timezone.now()
        due_before = now - timedelta(seconds=settings.INSTAGRAM_SYNC_INTERVAL_SECONDS)
        connections = InstagramConnection.objects.filter(
            is_active=True,
        ).select_related('user').order_by('id')

        total = 0
        succeeded = 0
        skipped = 0
        failed = 0

        for connection in connections:
            total += 1
            explicitly_pending = connection.sync_requested_at is not None
            interval_due = connection.last_sync_at is None or connection.last_sync_at <= due_before
            should_sync = options['force'] or explicitly_pending or interval_due
            if options['pending_only'] and not explicitly_pending:
                skipped += 1
                continue
            if not should_sync:
                skipped += 1
                continue

            try:
                result = sync_instagram_account(connection)
                succeeded += 1
                warnings = len(result.get('errors', []))
                self.stdout.write(
                    self.style.SUCCESS(
                        f"{connection.user.username}: synced {result['media_count']} media items; "
                        f"warnings={warnings}; token_refreshed={result.get('token_refreshed', False)}"
                    )
                )
            except InstagramAPIError as exc:
                failed += 1
                self.stderr.write(
                    self.style.ERROR(
                        f"{connection.user.username}: sync failed: {exc}"
                    )
                )

        self.stdout.write(
            f"Finished: {total} checked, {succeeded} succeeded, {failed} failed, {skipped} skipped."
        )
