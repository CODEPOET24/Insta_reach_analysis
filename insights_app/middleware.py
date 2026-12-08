"""Prevent browsers from caching authenticated pages across logout/back navigation."""


class NoStoreAuthenticatedPagesMiddleware:
    """Attach no-store cache headers to authenticated HTML views and auth transitions."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        was_authenticated = bool(getattr(request, "user", None) and request.user.is_authenticated)
        response = self.get_response(request)

        content_type = str(response.get("Content-Type", "")).lower()
        path = request.path or ""
        if path.startswith("/static/"):
            return response

        is_auth_route = path in {"/login/", "/logout/", "/signup/"}
        is_now_authenticated = bool(getattr(request, "user", None) and request.user.is_authenticated)

        if (was_authenticated or is_now_authenticated or is_auth_route) and (
            "text/html" in content_type or response.status_code in {301, 302, 303}
        ):
            response["Cache-Control"] = "no-store, no-cache, must-revalidate, max-age=0, private"
            response["Pragma"] = "no-cache"
            response["Expires"] = "0"

        return response
