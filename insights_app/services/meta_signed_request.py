import base64
import hashlib
import hmac
import json
import time

from django.conf import settings


class InvalidSignedRequest(ValueError):
    pass


def _b64decode(value):
    padded = value + "=" * (-len(value) % 4)
    try:
        return base64.urlsafe_b64decode(padded.encode("ascii"))
    except (ValueError, UnicodeError) as exc:
        raise InvalidSignedRequest("Invalid base64url payload.") from exc


def parse_signed_request(signed_request):
    if not signed_request or "." not in signed_request:
        raise InvalidSignedRequest("Missing or malformed signed_request.")

    encoded_sig, encoded_payload = signed_request.split(".", 1)
    try:
        signature = _b64decode(encoded_sig)
        payload_bytes = _b64decode(encoded_payload)
        payload = json.loads(payload_bytes.decode("utf-8"))
    except (json.JSONDecodeError, UnicodeDecodeError) as exc:
        raise InvalidSignedRequest("Signed request payload is not valid JSON.") from exc

    secret = getattr(settings, "INSTAGRAM_APP_SECRET", "")
    if not secret:
        raise InvalidSignedRequest("Instagram app secret is not configured.")

    expected = hmac.new(
        secret.encode("utf-8"),
        encoded_payload.encode("ascii"),
        hashlib.sha256,
    ).digest()
    if not hmac.compare_digest(signature, expected):
        raise InvalidSignedRequest("Invalid signed request signature.")

    algorithm = str(payload.get("algorithm", "")).upper()
    if algorithm and algorithm != "HMAC-SHA256":
        raise InvalidSignedRequest("Unsupported signed request algorithm.")

    issued_at = payload.get("issued_at")
    if issued_at is not None:
        try:
            issued_at = int(issued_at)
        except (TypeError, ValueError) as exc:
            raise InvalidSignedRequest("Invalid issued_at value.") from exc
        max_age = int(getattr(settings, "META_SIGNED_REQUEST_MAX_AGE_SECONDS", 86400))
        if issued_at > int(time.time()) + 300 or int(time.time()) - issued_at > max_age:
            raise InvalidSignedRequest("Signed request has expired.")

    if not payload.get("user_id"):
        raise InvalidSignedRequest("Signed request did not contain a user_id.")

    return payload
