from django.core.management.base import BaseCommand
from django.contrib.auth.models import User

from insights_app.models import InstagramConnection
from insights_app.services.diagnostics import configuration_report, connection_report


class Command(BaseCommand):
    help = "Check Instagram/Meta application configuration and connected-account health."

    def add_arguments(self, parser):
        parser.add_argument(
            "--live",
            action="store_true",
            help="Perform a live profile API request for each active connection.",
        )

    def handle(self, *args, **options):
        report = configuration_report()
        self.stdout.write("Instagram / Meta configuration")
        for item in report["settings"]:
            marker = "OK" if item["configured"] else "MISSING"
            self.stdout.write(f"  [{marker}] {item['name']}")
        if report["missing_required_scopes"]:
            self.stdout.write(self.style.WARNING(
                "Missing required scopes: " + ", ".join(report["missing_required_scopes"])
            ))
        else:
            self.stdout.write(self.style.SUCCESS("Required scopes are configured."))

        connections = InstagramConnection.objects.filter(is_active=True).select_related("user")
        if not connections.exists():
            self.stdout.write("No active Instagram connections found.")
            return

        self.stdout.write("\nConnected accounts")
        for connection in connections:
            current = connection_report(connection, live_probe=options["live"])
            token_marker = "OK" if current["token_valid"] else "EXPIRED"
            self.stdout.write(
                f"  @{connection.instagram_username or connection.instagram_user_id} "
                f"(user={connection.user.username}) token={token_marker} "
                f"last_sync={connection.last_sync_at or 'never'}"
            )
            if options["live"] and current["live_probe"]:
                if current["live_probe"]["ok"]:
                    self.stdout.write(self.style.SUCCESS("    live profile probe: OK"))
                else:
                    self.stdout.write(self.style.ERROR(
                        f"    live profile probe: FAILED — {current['live_probe']['error']}"
                    ))
