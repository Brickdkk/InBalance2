import logging
from django.http import Http404, HttpResponse, JsonResponse
from django.core.exceptions import PermissionDenied, SuspiciousOperation
from django.shortcuts import redirect

logger = logging.getLogger(__name__)


class FriendlyErrorMiddleware:
    """Catch unhandled exceptions and redirect to a friendly error screen."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        response = self.get_response(request)
        if response.status_code in (400, 403, 404, 500) and not request.path.startswith(('/api/', '/static/', '/error/')):
            return redirect('error_page')
        return response

    def process_exception(self, request, exception):
        if isinstance(exception, (Http404, PermissionDenied, SuspiciousOperation)):
            logger.warning("Handled HTTP error at %s: %s", request.path, exception)
        else:
            logger.exception("Unhandled exception at %s", request.path, exc_info=exception)

        if request.path.startswith('/api/'):
            status = 404 if isinstance(exception, Http404) else (403 if isinstance(exception, PermissionDenied) else 500)
            return JsonResponse(
                {'error': 'Ups, hubo un problema. Inténtalo nuevamente.'},
                status=status,
            )

        if request.path == '/error/':
            return HttpResponse('<h1>Ups, hubo un problema</h1>', status=500)

        return redirect('error_page')
