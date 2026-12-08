import base64
import hashlib
import os

from cryptography.fernet import Fernet, InvalidToken
from django.conf import settings
from django.contrib.auth.models import User
from django.db import models
from django.utils import timezone


def _fernet():
    """Build a Fernet key from the private Django SECRET_KEY."""
    secret = os.environ.get("SECRET_KEY", settings.SECRET_KEY).encode("utf-8")
    key = base64.urlsafe_b64encode(hashlib.sha256(secret).digest())
    return Fernet(key)


class InstagramConnection(models.Model):
    user = models.OneToOneField(
        User,
        on_delete=models.CASCADE,
        related_name="instagram_connection",
    )
    instagram_user_id = models.CharField(max_length=100, unique=True)
    instagram_username = models.CharField(max_length=150, blank=True)
    access_token_encrypted = models.TextField()
    token_expires_at = models.DateTimeField(null=True, blank=True)
    connected_at = models.DateTimeField(auto_now_add=True)
    last_sync_at = models.DateTimeField(null=True, blank=True)
    sync_started_at = models.DateTimeField(null=True, blank=True)
    sync_requested_at = models.DateTimeField(null=True, blank=True)
    last_webhook_at = models.DateTimeField(null=True, blank=True)
    last_sync_error = models.TextField(blank=True)
    cache_expires_at = models.DateTimeField(null=True, blank=True)
    is_active = models.BooleanField(default=True)

    class Meta:
        indexes = [
            models.Index(fields=["user", "is_active"]),
            models.Index(fields=["cache_expires_at"]),
            models.Index(fields=["sync_requested_at"]),
            models.Index(fields=["is_active", "last_sync_at"]),
        ]

    def set_access_token(self, token: str) -> None:
        if not token:
            raise ValueError("Instagram access token cannot be empty.")
        self.access_token_encrypted = _fernet().encrypt(token.encode("utf-8")).decode("utf-8")

    def get_access_token(self) -> str:
        if not self.access_token_encrypted:
            raise ValueError("No Instagram access token is stored.")
        try:
            return _fernet().decrypt(self.access_token_encrypted.encode("utf-8")).decode("utf-8")
        except InvalidToken as exc:
            raise ValueError("Stored Instagram access token could not be decrypted.") from exc

    def has_valid_token(self) -> bool:
        if not self.is_active:
            return False
        if self.token_expires_at is None:
            return True
        return self.token_expires_at > timezone.now()

    def __str__(self):
        label = self.instagram_username or self.instagram_user_id
        return f"{self.user.username} → @{label}"


class DataDeletionRequest(models.Model):
    STATUS_CHOICES = [
        ("completed", "Completed"),
        ("failed", "Failed"),
    ]

    confirmation_code = models.CharField(max_length=80, unique=True)
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default="completed")
    requested_at = models.DateTimeField(auto_now_add=True)
    completed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        indexes = [models.Index(fields=["requested_at"])]

    def __str__(self):
        return f"Data deletion {self.confirmation_code} ({self.status})"
