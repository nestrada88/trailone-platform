
import logging

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

logger = logging.getLogger('app.errors')


class GPXProcessingError(ValueError):
    """Domain-specific exception for invalid GPX processing requests."""


def register_exception_handlers(app: FastAPI) -> None:
    @app.exception_handler(GPXProcessingError)
    async def handle_gpx_error(_: Request, exc: GPXProcessingError) -> JSONResponse:
        return JSONResponse(status_code=400, content={'detail': str(exc)})

    # Anything else is a server fault, not a client error: log it with the
    # traceback and answer with a generic message, never the exception text.
    @app.exception_handler(Exception)
    async def handle_unexpected_error(request: Request, exc: Exception) -> JSONResponse:
        logger.error('Unhandled error on %s %s', request.method, request.url.path, exc_info=exc)
        return JSONResponse(status_code=500, content={'detail': 'Internal server error.'})
