"""Loopback access checks and bounded JSON parsing before route dispatch."""

import json

from starlette.datastructures import Headers, MutableHeaders
from starlette.requests import Request
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from egoflow.entrypoints.http.exceptions import error_json, error_response


class LocalRequestMiddleware:
    def __init__(self, app: ASGIApp):
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        started = False

        async def send_headers(message: Message) -> None:
            nonlocal started
            if message["type"] == "http.response.start":
                started = True
                headers = MutableHeaders(scope=message)
                headers.setdefault("Cache-Control", "no-store")
                headers["X-Content-Type-Options"] = "nosniff"
                headers["Content-Security-Policy"] = "default-src 'self'; frame-ancestors 'none'"
            await send(message)

        method = scope["method"]
        headers = Headers(scope=scope)
        port = scope["server"][1]
        hosts = {f"127.0.0.1:{port}", f"localhost:{port}"}
        allowed = headers.get("host") in hosts
        if method == "POST":
            allowed = allowed and headers.get("origin") in {f"http://{host}" for host in hosts}
        if not allowed:
            message = "same-origin request required" if method == "POST" else "local host required"
            await error_json(403, {"error": message})(scope, receive, send_headers)
            return

        try:
            if method == "POST":
                length = int(headers.get("content-length", "0"))
                if not 0 < length <= 1024 * 1024:
                    raise ValueError("invalid body length")
                request = Request(scope, receive)
                body = bytearray()
                async for chunk in request.stream():
                    body.extend(chunk)
                    if len(body) > length:
                        raise ValueError("invalid body length")
                if len(body) != length:
                    raise ValueError("invalid body length")
                value = json.loads(body)
                if not isinstance(value, dict):
                    raise ValueError("request body must be an object")
                scope.setdefault("state", {})["json_body"] = value
                # The former server accepts JSON regardless of Content-Type.
                MutableHeaders(scope=scope)["content-type"] = "application/json"
                original_receive = receive
                replayed = False

                async def replay() -> Message:
                    nonlocal replayed
                    if not replayed:
                        replayed = True
                        return {"type": "http.request", "body": bytes(body), "more_body": False}
                    return await original_receive()

                receive = replay

            # Keep the existing trailing-slash behavior without redirecting POSTs.
            if scope["path"].startswith("/api/"):
                scope["path"] = scope["path"].rstrip("/")
            await self.app(scope, receive, send_headers)
        except Exception as error:
            if started:
                raise
            await error_response(method, error)(scope, receive, send_headers)
