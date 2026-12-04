"""FastAPI app that mimics the NewAPI media contract dramaclaw talks to and renders on a ComfyUI server.

  POST /images/generations, /images/edits   -> Qwen-Image 2.1, synchronous, returns data[0].b64_json
  POST /video/generations                   -> MiniMax H3 v16 (or multishot for metadata.segments), queued, returns task_id
  GET  /video/generations/{task_id}         -> status / result_url
  POST /chat/completions                    -> forwarded to the text upstream, when one is configured
  PUT/GET /relay/<key>                      -> reference media (S3 stand-in, see relay.py)
"""
from __future__ import annotations

import asyncio
import base64
import contextlib
import hashlib
import math
import os
import random
import re
import subprocess
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path

import httpx
from fastapi import Depends, FastAPI, Request
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles

from . import h3_graph, h3_multishot_graph, qwen_graph, relay
from .comfy_client import ComfyClient
from .vast_billing import Ledger

DEFAULT_IMAGE_RATIO = "1:1"
DEFAULT_VIDEO_RATIO = "16:9"
DEFAULT_VIDEO_SECONDS = 5
# dramaclaw's default text models are opaque aliases that only the real NewAPI gateway resolves.
TEXT_ALIAS_RE = re.compile(r"DC-.+-LLM")


class RequestError(Exception):
    def __init__(self, message: str, status: int = 400) -> None:
        super().__init__(message)
        self.message = message
        self.status = status


@dataclass
class VideoTask:
    id: str
    prompt: str
    frames: int
    ratio: str
    seed: int
    images: list[str]
    voices: list[str]
    segments: list[tuple[str, int]] = field(default_factory=list)  # (prompt, frames) per segment; empty = one v16 clip
    profile: str = ""  # multishot model stack, see h3_multishot_graph.PROFILES
    context: dict = field(default_factory=dict)
    status: str = "queued"
    error: str = ""
    gpu_seconds: float = 0.0
    created: int = field(default_factory=lambda: int(time.time()))


def _git_commit() -> str:
    """The checkout's HEAD when this process started, so a client can tell a stale gateway from a current one."""
    try:
        out = subprocess.run(
            ["git", "rev-parse", "HEAD"], cwd=Path(__file__).resolve().parents[2],
            capture_output=True, text=True, timeout=5, check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return ""
    return out.stdout.strip() if out.returncode == 0 else ""


def _ratio_from(payload: dict, default: str) -> str:
    meta = payload.get("metadata") or {}
    ratio = str(meta.get("ratio") or "").strip()
    if not ratio and payload.get("width") and payload.get("height"):
        w, h = int(payload["width"]), int(payload["height"])
        g = math.gcd(w, h)
        ratio = f"{w // g}:{h // g}"
    # dramaclaw sends these when the caller leaves the ratio to the model; this renderer needs one.
    if ratio.lower() in ("auto", "adaptive"):
        ratio = ""
    ratio = ratio or default
    if not re.fullmatch(r"\d{1,2}:\d{1,2}", ratio) or 0 in (int(x) for x in ratio.split(":")):
        raise RequestError(f"invalid ratio {ratio!r}")
    return ratio


def _billing_context(value) -> dict:
    """The caller's `metadata.dc_context` (project/episode/beat), reduced to short scalar values."""
    if not isinstance(value, dict):
        return {}
    return {
        str(k)[:32]: v if isinstance(v, (int, float)) else str(v)[:64]
        for k, v in list(value.items())[:8]
        if isinstance(v, (str, int, float)) and not isinstance(v, bool)
    }


def _context_seed(context: dict) -> int | None:
    """A seed that depends only on where the clip belongs (project/episode/beat), so a rerun renders the same take."""
    if not context:
        return None
    key = "|".join(f"{k}={context[k]}" for k in sorted(context))
    return int.from_bytes(hashlib.sha256(key.encode()).digest()[:4], "big")


def _segments(value, ratio_frames) -> list[tuple[str, int]]:
    """`metadata.segments`: [{prompt, seconds}], one per multishot segment (2-4, all the same length)."""
    if value in (None, []):
        return []
    if not isinstance(value, list) or not all(isinstance(v, dict) for v in value):
        raise RequestError("metadata.segments must be a list of {prompt, seconds}")
    if len(value) == 1:
        raise RequestError("metadata.segments with a single segment: send it as prompt and duration")
    if len(value) > h3_multishot_graph.MAX_SEGMENTS:
        raise RequestError(f"at most {h3_multishot_graph.MAX_SEGMENTS} segments per multishot clip, got {len(value)}")
    out = []
    for seg in value:
        text = str(seg.get("prompt") or "").strip()
        try:
            seconds = float(seg.get("seconds"))
        except (TypeError, ValueError):
            raise RequestError("every segment needs prompt and seconds") from None
        if not text or not h3_graph.MIN_SECONDS <= seconds <= h3_graph.MAX_SECONDS:
            raise RequestError(f"every segment needs a prompt and {h3_graph.MIN_SECONDS}-{h3_graph.MAX_SECONDS} seconds")
        out.append((text, ratio_frames(seconds)))
    if len({n for _, n in out}) != 1:
        raise RequestError("multishot segments must have the same length")
    return out


def _str_list(value) -> list[str]:
    if not value:
        return []
    return [str(v).strip() for v in value if isinstance(v, str) and v.strip()]


def _image_refs(payload: dict) -> list[str]:
    """Reference images, as `image: [url]` or `images: [{image_url}]` (NEWAPI_IMAGE_EDIT_REFERENCE_FORMAT)."""
    refs = payload.get("image")
    refs = [refs] if isinstance(refs, str) else refs
    out = _str_list(refs)
    for item in payload.get("images") or []:
        url = item.get("image_url") if isinstance(item, dict) else item
        if isinstance(url, dict):
            url = url.get("url")
        if isinstance(url, str) and url.strip():
            out.append(url.strip())
    return out


async def _download(ref: str) -> tuple[bytes, str]:
    """Bytes and file extension of an http(s) URL or a data: URI."""
    if ref.startswith("data:"):
        head, _, body = ref.partition(",")
        mime = head[5:].split(";")[0] or "application/octet-stream"
        data = base64.b64decode(body) if ";base64" in head else body.encode()
        return data, "." + (mime.split("/")[-1].split("+")[0] or "bin")
    if not ref.startswith(("http://", "https://")):
        raise RequestError(f"only http(s) and data: references are supported, got {ref[:40]!r}")
    async with httpx.AsyncClient(timeout=60.0, follow_redirects=True) as client:
        resp = await client.get(ref)
    resp.raise_for_status()
    ext = Path(ref.split("?")[0]).suffix or "." + resp.headers.get("content-type", "image/png").split("/")[-1]
    return resp.content, ext


async def _upload_refs(comfy: ComfyClient, refs: list[str], prefix: str) -> list[str]:
    names = []
    for k, ref in enumerate(refs):
        data, ext = await _download(ref)
        names.append(await comfy.upload(f"{prefix}_{k}{ext}", data))
    return names


def create_app(
    *,
    comfy_url: str | None = None,
    output_dir: str | Path = "output/fake_media_gateway",
    api_key: str | None = None,
    comfy: ComfyClient | None = None,
    billing_dir: str | Path | None = None,
    text_upstream_url: str | None = None,
    text_upstream_api_key: str | None = None,
    text_model: str | None = None,
) -> FastAPI:
    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)
    # Next to the output dir, not inside it: /files serves the output dir.
    ledger = Ledger(billing_dir if billing_dir is not None else out.with_name(f"{out.name}_billing"))
    comfy = comfy or ComfyClient(
        comfy_url or os.environ.get("COMFY_URL", "http://127.0.0.1:8188"),
        timeout_s=float(os.environ.get("FAKE_GATEWAY_RENDER_TIMEOUT_S", "1800")),
    )
    expected_key = api_key if api_key is not None else os.environ.get("FAKE_GATEWAY_API_KEY", "")
    tasks: dict[str, VideoTask] = {}
    queue: asyncio.Queue[str] = asyncio.Queue()

    async def worker() -> None:
        while True:
            task = tasks[await queue.get()]
            task.status = "in_progress"
            try:
                names = await _upload_refs(comfy, task.images, f"{task.id}_img")
                voices = await _upload_refs(comfy, task.voices, f"{task.id}_voice")
                if task.segments:
                    graph = h3_multishot_graph.build_multishot_graph(
                        [p for p, _ in task.segments], [n for _, n in task.segments], task.ratio, names, voices, task.seed,
                        task.profile or None)
                    h3_multishot_graph.preflight(graph, await comfy.object_info())
                else:
                    graph = h3_graph.build_v16_graph(task.prompt, task.frames, task.ratio, names, voices, task.seed)
                    graph, _ = h3_graph.preflight(graph, await comfy.object_info(), len(names), len(voices))
                started = time.monotonic()
                try:
                    # A multishot take renders its segments one after the other: each gets the single-clip allowance.
                    video = await comfy.render_video(graph, timeout_s=comfy.timeout_s * max(1, len(task.segments)))
                finally:
                    task.gpu_seconds = time.monotonic() - started
                (out / f"{task.id}.mp4").write_bytes(video)
                task.status = "completed"
            except Exception as exc:  # noqa: BLE001 - any failure is reported through the task status
                task.status, task.error = "failed", f"{type(exc).__name__}: {exc}"
            if task.gpu_seconds > 0:  # a failed render still held the GPU
                ledger.record(task.id, task.gpu_seconds, task.context)

    @contextlib.asynccontextmanager
    async def lifespan(_: FastAPI):
        runner = asyncio.create_task(worker())
        yield
        runner.cancel()

    async def require_key(request: Request) -> None:
        if expected_key and request.headers.get("authorization") != f"Bearer {expected_key}":
            raise RequestError("invalid api key", 401)

    app = FastAPI(title="fake media gateway", lifespan=lifespan)
    app.mount("/files", StaticFiles(directory=out), name="files")

    @app.middleware("http")
    async def _strip_v1_prefix(request: Request, call_next):
        # CE normalizes every gateway base URL to end in /v1; the routes below are unprefixed.
        if request.scope["path"].startswith("/v1/"):
            request.scope["path"] = request.scope["path"][3:]
        return await call_next(request)

    @app.exception_handler(RequestError)
    async def _request_error(_: Request, exc: RequestError) -> JSONResponse:
        return JSONResponse({"error": {"message": exc.message}}, status_code=exc.status)

    async def image_endpoint(request: Request) -> JSONResponse:
        payload = await request.json()
        prompt = str(payload.get("prompt") or "").strip()
        if not prompt:
            raise RequestError("prompt is required")
        refs = _image_refs(payload)
        if len(refs) > qwen_graph.MAX_IMAGES - 1:
            raise RequestError(f"at most {qwen_graph.MAX_IMAGES - 1} reference images")
        ratio = _ratio_from(payload, DEFAULT_IMAGE_RATIO)
        try:
            canvas = await comfy.upload(f"canvas_{uuid.uuid4().hex[:8]}.png", qwen_graph.canvas_png(ratio))
            names = [canvas, *await _upload_refs(comfy, refs, f"ref_{uuid.uuid4().hex[:8]}")]
            graph = qwen_graph.compose_graph(qwen_graph.address_images(prompt, len(refs)), names, random.randrange(2**32))
            data = await comfy.render_image(graph)
        except RequestError:
            raise
        except Exception as exc:  # noqa: BLE001
            raise RequestError(f"render failed: {type(exc).__name__}: {exc}", 502) from exc
        return JSONResponse({"created": int(time.time()), "data": [{"b64_json": base64.b64encode(data).decode()}]})

    app.post("/images/generations", dependencies=[Depends(require_key)])(image_endpoint)
    app.post("/images/edits", dependencies=[Depends(require_key)])(image_endpoint)

    @app.post("/video/generations", dependencies=[Depends(require_key)])
    async def create_video(request: Request) -> JSONResponse:
        payload = await request.json()
        meta = payload.get("metadata") or {}
        segments = _segments(meta.get("segments"), h3_graph.frames_for)
        prompt = str(payload.get("prompt") or "").strip() or (segments[0][0] if segments else "")
        if not prompt:
            raise RequestError("prompt is required")
        if str(meta.get("last_frame_image") or "").strip():
            raise RequestError("last_frame_image is not supported by the H3 omni_reference workflow")
        if _str_list(meta.get("reference_videos")):
            raise RequestError("reference_videos are not supported by the H3 omni_reference workflow")
        raw = payload.get("duration")
        if raw in (None, "", "auto"):
            seconds = DEFAULT_VIDEO_SECONDS
        else:
            try:
                seconds = float(raw)
            except (TypeError, ValueError):
                raise RequestError(f"invalid duration {raw!r}") from None
        if not h3_graph.MIN_SECONDS <= seconds <= h3_graph.MAX_SECONDS:
            raise RequestError(f"duration must be {h3_graph.MIN_SECONDS}-{h3_graph.MAX_SECONDS} seconds")
        images = [*_str_list([payload.get("image")]), *_str_list(meta.get("reference_images"))]
        voices = _str_list(meta.get("reference_audios"))
        max_images = h3_multishot_graph.MAX_IMAGES if segments else h3_graph.MAX_IMAGES
        if not 1 <= len(images) <= max_images:
            raise RequestError(f"H3 {'multishot' if segments else 'v16'} needs 1-{max_images} reference images (image or metadata.reference_images), got {len(images)}")
        if len(voices) > h3_graph.MAX_VOICES:
            raise RequestError(f"at most {h3_graph.MAX_VOICES} reference audios")
        profile = str(meta.get("multishot_profile") or "").strip()
        if profile and profile not in h3_multishot_graph.PROFILES:
            raise RequestError(f"multishot_profile must be one of {', '.join(h3_multishot_graph.PROFILES)}")
        context = _billing_context(meta.get("dc_context"))
        seed = int(meta.get("seed") or _context_seed(context) or random.randrange(2**32))
        task = VideoTask(
            id=f"task_{uuid.uuid4().hex[:16]}", prompt=prompt, frames=h3_graph.frames_for(seconds),
            ratio=_ratio_from(payload, DEFAULT_VIDEO_RATIO), seed=seed,
            images=images, voices=voices, segments=segments, profile=profile, context=context)
        tasks[task.id] = task
        queue.put_nowait(task.id)
        return JSONResponse({"task_id": task.id, "id": task.id, "status": task.status, "created_at": task.created})

    @app.get("/video/generations/{task_id}", dependencies=[Depends(require_key)])
    async def get_video(task_id: str, request: Request) -> JSONResponse:
        task = tasks.get(task_id)
        if task is None:
            raise RequestError("task not found", 404)
        body: dict = {"task_id": task.id, "status": task.status}
        if task.gpu_seconds > 0:
            body["usage"] = {"gpu_seconds": round(task.gpu_seconds, 3)}
        if task.status == "completed":
            body["result_url"] = f"{str(request.base_url).rstrip('/')}/files/{task.id}.mp4"
        if task.status == "failed":
            body["error"] = task.error
        return JSONResponse(body)

    @app.get("/billing/tasks/{task_id}", dependencies=[Depends(require_key)])
    async def get_billing(task_id: str) -> JSONResponse:
        """gpu_seconds right away; usd only once `billing close` has spread the Vast credit drop."""
        if (billed := ledger.task(task_id)) is not None:
            return JSONResponse(billed)
        task = tasks.get(task_id)
        if task is None:
            raise RequestError("task not found", 404)
        return JSONResponse({"task_id": task.id, "session_id": None, "status": "unbilled",
                             "gpu_seconds": round(task.gpu_seconds, 3), "usd": None, "context": task.context})

    text_upstream = (text_upstream_url if text_upstream_url is not None else os.environ.get("FAKE_GATEWAY_TEXT_UPSTREAM_URL", "")).strip().rstrip("/")
    text_upstream_key = text_upstream_api_key if text_upstream_api_key is not None else os.environ.get("FAKE_GATEWAY_TEXT_UPSTREAM_KEY", "")

    alias_model = (text_model if text_model is not None else os.environ.get("FAKE_GATEWAY_TEXT_MODEL", "")).strip()

    if text_upstream:
        @app.post("/chat/completions", dependencies=[Depends(require_key)])
        async def chat_completions(request: Request) -> JSONResponse:
            """Text calls (prompt composers) are not rendered here: pass them to the real LLM gateway."""
            payload = await request.json()
            if payload.get("stream"):
                raise RequestError("stream is not supported by the text passthrough")
            if alias_model and TEXT_ALIAS_RE.fullmatch(str(payload.get("model") or "")):
                payload["model"] = alias_model
            try:
                async with httpx.AsyncClient(timeout=float(os.environ.get("FAKE_GATEWAY_TEXT_TIMEOUT_S", "300"))) as client:
                    resp = await client.post(
                        f"{text_upstream}/chat/completions",
                        json=payload,
                        headers={"Authorization": f"Bearer {text_upstream_key}"},
                    )
            except httpx.HTTPError as exc:
                raise RequestError(f"text upstream unreachable: {type(exc).__name__}", 502) from None
            try:
                body = resp.json()
            except ValueError:
                # A proxy error page, for instance. Keep the upstream status in the message.
                raise RequestError(f"text upstream answered HTTP {resp.status_code} without JSON", 502) from None
            return JSONResponse(body, status_code=resp.status_code)

    relay.mount_relay(app, out.with_name(f"{out.name}_relay"), expected_key)

    started = {"commit": _git_commit(), "started_at": int(time.time())}
    features = {
        "multishot_profiles": list(h3_multishot_graph.PROFILES),
        "default_multishot_profile": h3_multishot_graph.DEFAULT_PROFILE,
        "max_frames": h3_graph.MAX_FRAMES,
        "max_segments": h3_multishot_graph.MAX_SEGMENTS,
    }

    @app.get("/healthz")
    async def healthz() -> JSONResponse:
        """`ok` is about rendering (ComfyUI); `text` appears when text calls are forwarded. `commit`, `started_at` and
        `features` say what code this process runs, so a preflight can refuse a gateway older than the checkout."""
        status = {"text": True} if text_upstream else {}
        status.update(started)
        status["features"] = features
        try:
            await comfy.system_stats()
        except Exception as exc:  # noqa: BLE001
            return JSONResponse({"ok": False, **status, "comfy": f"{type(exc).__name__}: {exc}"}, status_code=503)
        return JSONResponse({"ok": True, **status})

    return app
