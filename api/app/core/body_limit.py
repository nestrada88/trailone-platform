"""Refuse request bodies above a byte limit before they are buffered.

Starlette parses a multipart body completely before the route runs, so a size
check inside the route sees the file only after it has been received. This ASGI
middleware stops the request earlier: at once when Content-Length is over the
limit, and as soon as the running total passes it when no length is sent.
"""

from __future__ import annotations

import json

from starlette.types import ASGIApp, Message, Receive, Scope, Send


class _BodyTooLarge(Exception):
    pass


class BodySizeLimitMiddleware:
    def __init__(self, app: ASGIApp, max_body_bytes: int) -> None:
        if max_body_bytes <= 0:
            raise ValueError('max_body_bytes must be greater than zero.')
        self.app = app
        self.max_body_bytes = max_body_bytes

    async def _refuse(self, send: Send) -> None:
        body = json.dumps(
            {'detail': f'Request body exceeds the limit of {self.max_body_bytes} bytes.'}
        ).encode()
        await send({
            'type': 'http.response.start',
            'status': 413,
            'headers': [
                (b'content-type', b'application/json'),
                (b'content-length', str(len(body)).encode()),
                (b'connection', b'close'),
            ],
        })
        await send({'type': 'http.response.body', 'body': body})

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope['type'] != 'http':
            await self.app(scope, receive, send)
            return

        for name, value in scope.get('headers', []):
            if name == b'content-length':
                try:
                    declared = int(value)
                except ValueError:
                    declared = -1
                if declared > self.max_body_bytes:
                    await self._refuse(send)
                    return
                break

        received = 0
        exceeded = False
        response_started = False
        refused = False

        async def limited_receive() -> Message:
            nonlocal received, exceeded
            if exceeded:
                raise _BodyTooLarge
            message = await receive()
            if message['type'] == 'http.request':
                received += len(message.get('body', b''))
                if received > self.max_body_bytes:
                    exceeded = True
                    raise _BodyTooLarge
            return message

        async def guarded_send(message: Message) -> None:
            # Frameworks may turn the receive error into their own response (FastAPI
            # answers 400 "error parsing the body"); once the limit is exceeded, the
            # client gets the 413 instead, whatever the inner app sends.
            nonlocal response_started, refused
            if exceeded and not response_started:
                if not refused:
                    refused = True
                    await self._refuse(send)
                return
            if message['type'] == 'http.response.start':
                response_started = True
            await send(message)

        try:
            await self.app(scope, limited_receive, guarded_send)
        except _BodyTooLarge:
            if not response_started and not refused:
                await self._refuse(send)
