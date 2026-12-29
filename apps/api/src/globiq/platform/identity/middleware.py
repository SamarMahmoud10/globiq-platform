"""The outer boundary of every answer: who may write a session cookie, and what may be cached."""
from django.conf import settings
from django.utils.cache import patch_cache_control, patch_vary_headers

from .attempts import from_trusted_proxy

SESSION_COOKIE = settings.SESSION_COOKIE_NAME
CSRF_COOKIE = settings.CSRF_COOKIE_NAME
SESSION_ROUTES = "/auth/"
_PERMITTED = "_globiq_permitted_cookies"


def permit_cookies(request, *names):
    setattr(request, _PERMITTED, names)


class SessionBoundary:
    """Django writes cookies as a side effect: an unreadable session is deleted, a malformed
    CSRF cookie is replaced, a sign-in whose commit failed has already changed both. Only a
    route that names a cookie sends it.
    """

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        if not from_trusted_proxy(request):
            request.META.pop("HTTP_X_FORWARDED_PROTO", None)
        response = self.get_response(request)
        permitted = getattr(request, _PERMITTED, ())
        for name in (SESSION_COOKIE, CSRF_COOKIE):
            if name not in permitted:
                response.cookies.pop(name, None)
        if request.path_info.startswith(SESSION_ROUTES):
            response = self._session_answer(response)
            patch_cache_control(response, no_store=True)
            patch_vary_headers(response, ("Cookie",))
        return response

    @staticmethod
    def _session_answer(response):
        """An error that Django made outside a route still gets the answer of the contract."""
        code = {400: "INVALID_REQUEST", 500: "INTERNAL_ERROR"}.get(response.status_code)
        if code is None or response.headers.get("Content-Type") == "application/json":
            return response
        from .views import refusal  # The views import the cookie names from here.
        return refusal(code)
