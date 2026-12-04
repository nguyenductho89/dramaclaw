"""Minimal path-style S3 stand-in for reference media: PUT/GET/HEAD/DELETE on /relay/<key>.

dramaclaw uploads local reference files through its S3 relay and hands the
signed URL back to the gateway, so no external storage service is needed.
Signatures are not verified; a request must name the relay's access key, which
is derived from the gateway token and opens nothing else.
"""
from __future__ import annotations

import hashlib
import time
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.responses import Response

BUCKET = "relay"
MAX_OBJECT_BYTES = 100 * 1024 * 1024
_KEEP_SECONDS = 24 * 3600


def access_key(gateway_token: str) -> str:
    """The relay's access key. It may appear in signed URLs, so it is not the token itself."""
    return hashlib.sha256(f"relay:{gateway_token}".encode()).hexdigest()[:32]


def mount_relay(app: FastAPI, root: Path, gateway_token: str) -> None:
    root.mkdir(parents=True, exist_ok=True)
    for old in root.iterdir():
        if old.is_file() and time.time() - old.stat().st_mtime > _KEEP_SECONDS:
            old.unlink(missing_ok=True)
    wanted = f"{access_key(gateway_token)}/" if gateway_token else ""

    def allowed(request: Request) -> bool:
        # A signed PUT names the key in Authorization, a signed URL in its query.
        presented = request.headers.get("authorization", "") + " " + request.query_params.get("X-Amz-Credential", "")
        return not wanted or wanted in presented

    @app.api_route(f"/{BUCKET}/{{key:path}}", methods=["PUT", "GET", "HEAD", "DELETE"])
    async def relay_object(key: str, request: Request) -> Response:
        if not allowed(request):
            return Response(status_code=403)
        # Hashing the key means a request can never name a file outside root.
        target = root / hashlib.sha256(key.encode()).hexdigest()
        if request.method == "PUT":
            body = bytearray()
            async for chunk in request.stream():
                body.extend(chunk)
                if len(body) > MAX_OBJECT_BYTES:
                    return Response(status_code=413)
            target.write_bytes(bytes(body))
            return Response(status_code=200, headers={"ETag": f'"{hashlib.md5(body, usedforsecurity=False).hexdigest()}"'})
        if request.method == "DELETE":
            target.unlink(missing_ok=True)
            return Response(status_code=204)
        if not target.is_file():
            return Response(status_code=404)
        return Response(target.read_bytes(), media_type="application/octet-stream")
