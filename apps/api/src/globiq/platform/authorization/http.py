"""The answers of the protected owner routes, in one place.

The status comes from IC-EP04-071. The body of these older routes is still {"detail": ...}: the common
error body waits for the owner's decision on note N-1, and changes here only.
"""
import logging

from django.core.exceptions import PermissionDenied, SuspiciousOperation
from django.http import Http404
from rest_framework.exceptions import APIException
from rest_framework.response import Response
from rest_framework.views import APIView

from . import denial

logger = logging.getLogger(__name__)


def answer(reply, detail):
    return Response({"detail": detail}, status=reply.status)


class OwnerView(APIView):
    """A route declares its own errors first. Anything that it did not declare is the sanitized 500."""

    def handle_exception(self, exc):
        if isinstance(exc, (APIException, Http404, PermissionDenied, SuspiciousOperation)):
            return super().handle_exception(exc)
        # The type only: a message could carry protected content.
        logger.error("Undeclared failure of a protected route: %s", type(exc).__name__)
        return answer(denial.UNCLASSIFIED_FAILURE, denial.UNCLASSIFIED_FAILURE.message)
