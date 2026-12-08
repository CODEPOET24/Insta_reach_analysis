import ipaddress
import ssl
from datetime import datetime, timedelta, timezone
from pathlib import Path

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509.oid import NameOID

from django.conf import settings
from django.core.management.base import CommandError
from django.core.management.commands.runserver import Command as RunserverCommand
from django.core.servers.basehttp import WSGIServer, WSGIRequestHandler


CERT_DIR = Path(settings.BASE_DIR) / "devcerts"
CERT_FILE = CERT_DIR / "localhost.crt"
KEY_FILE = CERT_DIR / "localhost.key"


def ensure_certificate():
    """Create a localhost certificate containing 127.0.0.1 and localhost."""
    if CERT_FILE.exists() and KEY_FILE.exists():
        return

    CERT_DIR.mkdir(parents=True, exist_ok=True)

    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    subject = issuer = x509.Name(
        [
            x509.NameAttribute(NameOID.COUNTRY_NAME, "IN"),
            x509.NameAttribute(NameOID.ORGANIZATION_NAME, "Django Local Development"),
            x509.NameAttribute(NameOID.COMMON_NAME, "127.0.0.1"),
        ]
    )
    san = x509.SubjectAlternativeName(
        [
            x509.DNSName("localhost"),
            x509.IPAddress(ipaddress.ip_address("127.0.0.1")),
            x509.IPAddress(ipaddress.ip_address("::1")),
        ]
    )
    certificate = (
        x509.CertificateBuilder()
        .subject_name(subject)
        .issuer_name(issuer)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(datetime.now(timezone.utc))
        .not_valid_after(datetime.now(timezone.utc) + timedelta(days=825))
        .add_extension(san, critical=False)
        .sign(key, hashes.SHA256())
    )

    KEY_FILE.write_bytes(
        key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.TraditionalOpenSSL,
            serialization.NoEncryption(),
        )
    )
    CERT_FILE.write_bytes(certificate.public_bytes(serialization.Encoding.PEM))


class HTTPSRequestHandler(WSGIRequestHandler):
    def get_environ(self):
        environ = super().get_environ()
        environ["wsgi.url_scheme"] = "https"
        return environ


class HTTPSWSGIServer(WSGIServer):
    """Django's development WSGI server with TLS on every accepted connection."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        context.minimum_version = ssl.TLSVersion.TLSv1_2
        context.load_cert_chain(CERT_FILE, KEY_FILE)
        self._ssl_context = context

    def get_request(self):
        connection, address = super().get_request()
        try:
            return self._ssl_context.wrap_socket(connection, server_side=True), address
        except Exception:
            connection.close()
            raise


class Command(RunserverCommand):
    help = "Run the Django development server over HTTPS."

    server_cls = HTTPSWSGIServer

    def inner_run(self, *args, **options):
        try:
            ensure_certificate()
        except Exception as exc:
            raise CommandError(f"Could not create the local HTTPS certificate: {exc}") from exc

        self.stdout.write(
            self.style.SUCCESS(
                f"HTTPS development server: https://{self.addr}:{self.port}/"
            )
        )
        self.stdout.write(
            f"Meta callback: https://127.0.0.1:{self.port}/instagram/callback/"
        )
        return super().inner_run(*args, **options)
