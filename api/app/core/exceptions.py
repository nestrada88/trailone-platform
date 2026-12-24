
import logging

from fastapi import FastAPI, Request
from fastapi.encoders import jsonable_encoder
from fastapi.exception_handlers import request_validation_exception_handler
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

logger = logging.getLogger('app.errors')


class GPXProcessingError(ValueError):
    """Domain-specific exception for invalid GPX processing requests."""


def register_exception_handlers(app: FastAPI) -> None:
    @app.exception_handler(GPXProcessingError)
    async def handle_gpx_error(_: Request, exc: GPXProcessingError) -> JSONResponse:
        return JSONResponse(status_code=400, content={'detail': str(exc)})

    # The standard 422 repeats the refused input. JSON cannot hold NaN or infinity, so
    # repeating one would turn the refusal into a 500: leave the input out then.
    @app.exception_handler(RequestValidationError)
    async def handle_validation_error(request: Request, exc: RequestValidationError) -> JSONResponse:
        try:
            return await request_validation_exception_handler(request, exc)
        except ValueError:
            errors = [{k: v for k, v in error.items() if k != 'input'} for error in exc.errors()]
            return JSONResponse(status_code=422, content={'detail': jsonable_encoder(errors)})

    # Anything else is a server fault, not a client error: log it with the
    # traceback and answer with a generic message, never the exception text.
    @app.exception_handler(Exception)
    async def handle_unexpected_error(request: Request, exc: Exception) -> JSONResponse:
        logger.error('Unhandled error on %s %s', request.method, request.url.path, exc_info=exc)
        return JSONResponse(status_code=500, content={'detail': 'Internal server error.'})
