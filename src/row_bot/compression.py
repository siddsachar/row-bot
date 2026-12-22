"""Responses leave compressed only where that makes them smaller: text, never media or a file served as it is."""

from __future__ import annotations

import re

from starlette.datastructures import Headers
from starlette.middleware.gzip import GZipMiddleware, GZipResponder
from starlette.types import ASGIApp, Message, Receive, Scope, Send

# Everything else Row-Bot serves (video, sound, pictures, PDF, archives, fonts) is compressed already: gzip spent
# seconds of the event loop on a video and made it no smaller.
_TEXT = re.compile(r"text/|image/svg\+xml|application/(?:[a-z0-9.-]+\+)?(?:json|xml|javascript|wasm)\b")


class _TextOnly(GZipResponder):
    async def send_with_compression(self, message: Message) -> None:
        await super().send_with_compression(message)
        if message["type"] == "http.response.start":  # Held back until the first piece of the body.
            headers = Headers(raw=message["headers"])
            # A file being saved, or a part of one, keeps its own bytes and length, text or not.
            if (message["status"] == 206 or headers.get("content-disposition", "").startswith("attachment")
                    or not _TEXT.match(headers.get("content-type", "").lower())):
                self.content_type_is_excluded = True


class TextGZipMiddleware(GZipMiddleware):
    """Starlette's gzip (which leaves ``text/event-stream`` alone), for text alone."""

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        app: ASGIApp = self.app
        if scope["type"] == "http" and "gzip" in Headers(scope=scope).get("Accept-Encoding", ""):
            app = _TextOnly(self.app, self.minimum_size, compresslevel=self.compresslevel)
        await app(scope, receive, send)
