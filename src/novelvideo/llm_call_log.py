"""Full input/output log of text LLM calls, for inspection on the LLM Logs screen.

Every pydantic-ai model request and every ``litellm.acompletion`` call is
recorded with its prompt, settings, response, usage and latency, tagged with
the task that made it. The log lives in its own SQLite file under
``RUNTIME_DIR``: nothing else reads it, so it can be cleared at any time, and
it trims its oldest rows once it passes ``LLM_CALL_LOG_MAX_MB``.

Logging is best-effort. A failure here is logged once and never reaches the
model call that triggered it.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import sqlite3
import time
from contextlib import closing
from pathlib import Path
from typing import Any

from novelvideo.sqlite_pragmas import configure_sqlite_connection
from novelvideo.sqlite_schema import ensure_sqlite_schema
from novelvideo.utils.error_redaction import redact_secrets

logger = logging.getLogger(__name__)

_SCHEMA_COMPONENT = "llm_call_log"
_SCHEMA_VERSION = 2
_DEFAULT_MAX_MB = 200
# A single string bigger than this is cut; a prompt is never this large, an
# accidental base64 blob is.
_MAX_STRING_CHARS = 1_000_000
_VACUUM_EVERY = 200
_SENSITIVE_KEYS = {"api_key", "authorization", "x-api-key", "extra_headers", "headers"}
_SK_TOKEN_RE = re.compile(r"\bsk-[A-Za-z0-9_-]{8,}")

_SUMMARY_COLUMNS = (
    "id, created_at, source, model, status, duration_ms, input_tokens,"
    " output_tokens, task_type, task_id, project_id, bytes, error, violation_count"
)

_insert_count = 0
_warned = False


def enabled() -> bool:
    raw = (os.environ.get("LLM_CALL_LOG_ENABLED") or "").strip().lower()
    return raw not in {"0", "false", "no", "off"}


def max_bytes() -> int:
    raw = (os.environ.get("LLM_CALL_LOG_MAX_MB") or "").strip()
    try:
        value = int(raw) if raw else _DEFAULT_MAX_MB
    except ValueError:
        value = _DEFAULT_MAX_MB
    return max(value, 1) * 1024 * 1024


def db_path() -> Path:
    from novelvideo import config

    return Path(config.RUNTIME_DIR) / "llm_logs" / "llm_calls.db"


def _initialize(conn: sqlite3.Connection) -> None:
    conn.execute("PRAGMA auto_vacuum=INCREMENTAL")
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS llm_calls (
            id             INTEGER PRIMARY KEY AUTOINCREMENT,
            created_at     TEXT NOT NULL,
            source         TEXT NOT NULL DEFAULT '',
            model          TEXT NOT NULL DEFAULT '',
            status         TEXT NOT NULL DEFAULT 'ok',
            duration_ms    INTEGER NOT NULL DEFAULT 0,
            input_tokens   INTEGER,
            output_tokens  INTEGER,
            task_type      TEXT NOT NULL DEFAULT '',
            task_id        TEXT NOT NULL DEFAULT '',
            project_id     TEXT NOT NULL DEFAULT '',
            request_json   TEXT NOT NULL DEFAULT '{}',
            response_json  TEXT NOT NULL DEFAULT 'null',
            error          TEXT NOT NULL DEFAULT '',
            bytes          INTEGER NOT NULL DEFAULT 0,
            violation_count     INTEGER NOT NULL DEFAULT 0,
            language_violations TEXT NOT NULL DEFAULT ''
        );
        CREATE INDEX IF NOT EXISTS idx_llm_calls_created ON llm_calls(created_at);
        CREATE INDEX IF NOT EXISTS idx_llm_calls_task_type ON llm_calls(task_type);
        CREATE INDEX IF NOT EXISTS idx_llm_calls_project ON llm_calls(project_id);
        CREATE INDEX IF NOT EXISTS idx_llm_calls_task_id ON llm_calls(task_id);
        """
    )
    # Version 2: request-language violations. Older databases gain the columns in place.
    columns = {row[1] for row in conn.execute("PRAGMA table_info(llm_calls)")}
    if "violation_count" not in columns:
        conn.execute("ALTER TABLE llm_calls ADD COLUMN violation_count INTEGER NOT NULL DEFAULT 0")
    if "language_violations" not in columns:
        conn.execute("ALTER TABLE llm_calls ADD COLUMN language_violations TEXT NOT NULL DEFAULT ''")


def _connect() -> sqlite3.Connection:
    path = db_path()
    ensure_sqlite_schema(
        path,
        component=_SCHEMA_COMPONENT,
        version=_SCHEMA_VERSION,
        initialize=_initialize,
    )
    conn = sqlite3.connect(path, timeout=10, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    configure_sqlite_connection(conn)
    return conn


# ── serialisation ───────────────────────────────────────────────────────────


def _redact_string(text: str) -> str:
    text = _SK_TOKEN_RE.sub("sk-[redacted]", redact_secrets(text))
    if len(text) > _MAX_STRING_CHARS:
        text = text[:_MAX_STRING_CHARS] + f"… [truncated {len(text) - _MAX_STRING_CHARS} chars]"
    return text


def sanitize(value: Any) -> Any:
    """JSON-safe copy with secrets removed and binary payloads reduced to a size."""
    if isinstance(value, dict):
        if value.get("kind") == "binary" and isinstance(value.get("data"), str):
            size = len(value["data"]) * 3 // 4
            return {**value, "data": f"<{size} bytes {value.get('media_type') or ''}>".strip()}
        return {
            str(key): sanitize(item)
            for key, item in value.items()
            if str(key).lower() not in _SENSITIVE_KEYS
        }
    if isinstance(value, (list, tuple, set)):
        return [sanitize(item) for item in value]
    if isinstance(value, (bytes, bytearray)):
        return f"<{len(value)} bytes>"
    if isinstance(value, str):
        return _redact_string(value)
    if value is None or isinstance(value, (bool, int, float)):
        return value
    dump = getattr(value, "model_dump", None)
    if callable(dump):
        try:
            return sanitize(dump(mode="json"))
        except Exception:
            pass
    return _redact_string(repr(value))


def _task_tags() -> dict[str, str]:
    try:
        from novelvideo.task_backend.subprocesses import current_task_process_scope

        scope = current_task_process_scope() or {}
    except Exception:
        scope = {}
    tags = {
        "task_type": str(scope.get("task_type") or ""),
        "task_id": str(scope.get("task_id") or ""),
        "project_id": str(scope.get("project_id") or ""),
    }
    if not all(tags.values()):
        try:
            from novelvideo.model_gateway_runtime import current_model_gateway_context

            ctx = current_model_gateway_context()
        except Exception:
            ctx = None
        if ctx is not None:
            tags["task_type"] = tags["task_type"] or str(getattr(ctx, "task_type", "") or "")
            tags["task_id"] = tags["task_id"] or str(getattr(ctx, "root_task_id", "") or "")
            tags["project_id"] = tags["project_id"] or str(getattr(ctx, "project_id", "") or "")
    return tags


# ── writes ──────────────────────────────────────────────────────────────────


def record_call(
    *,
    source: str,
    model: str,
    request: Any,
    response: Any = None,
    error: BaseException | str | None = None,
    duration_ms: int = 0,
    input_tokens: int | None = None,
    output_tokens: int | None = None,
    tags: dict[str, str] | None = None,
    violations: list[dict[str, Any]] | None = None,
) -> None:
    """Persist one call. Never raises."""
    global _warned
    if not enabled():
        return
    try:
        tags = tags if tags is not None else _task_tags()
        request_json = json.dumps(sanitize(request), ensure_ascii=False)
        response_json = json.dumps(sanitize(response), ensure_ascii=False)
        error_text = _redact_string(
            f"{type(error).__name__}: {error}" if isinstance(error, BaseException) else str(error or "")
        )
        violations = violations or []
        violations_json = json.dumps(sanitize(violations), ensure_ascii=False) if violations else ""
        blocked = type(error).__name__ == "RequestLanguageError"
        size = len(request_json) + len(response_json) + len(error_text) + len(violations_json)
        with closing(_connect()) as conn:
            conn.execute(
                """INSERT INTO llm_calls
                   (created_at, source, model, status, duration_ms, input_tokens,
                    output_tokens, task_type, task_id, project_id, request_json,
                    response_json, error, bytes, violation_count, language_violations)
                   VALUES (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'), ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    source,
                    model or "",
                    "blocked" if blocked else ("error" if error else "ok"),
                    int(duration_ms),
                    input_tokens,
                    output_tokens,
                    tags.get("task_type", ""),
                    tags.get("task_id", ""),
                    tags.get("project_id", ""),
                    request_json,
                    response_json,
                    error_text,
                    size,
                    len(violations),
                    violations_json,
                ),
            )
            _enforce_retention(conn)
            conn.commit()
    except Exception as exc:
        if not _warned:
            _warned = True
            logger.warning("LLM call log write failed: %s", exc)


async def record_call_async(**kwargs: Any) -> None:
    if not enabled():
        return
    kwargs.setdefault("tags", _task_tags())
    try:
        await asyncio.to_thread(record_call, **kwargs)
    except Exception:
        pass


def _enforce_retention(conn: sqlite3.Connection) -> None:
    global _insert_count
    limit = max_bytes()
    total = conn.execute("SELECT COALESCE(SUM(bytes), 0) FROM llm_calls").fetchone()[0]
    if total > limit:
        target = int(limit * 0.9)
        cutoff = None
        running = 0
        for row in conn.execute("SELECT id, bytes FROM llm_calls ORDER BY id DESC"):
            running += row["bytes"]
            if running > target:
                cutoff = row["id"]
                break
        if cutoff is not None:
            conn.execute("DELETE FROM llm_calls WHERE id <= ?", (cutoff,))
    _insert_count += 1
    if _insert_count % _VACUUM_EVERY == 0:
        conn.execute("PRAGMA incremental_vacuum")


# ── reads / clear ───────────────────────────────────────────────────────────


def list_calls(
    *,
    task_type: str = "",
    project_id: str = "",
    task_id: str = "",
    status: str = "",
    q: str = "",
    violations_only: bool = False,
    limit: int = 50,
    before_id: int | None = None,
) -> dict[str, Any]:
    clauses: list[str] = []
    params: list[Any] = []
    for column, value in (
        ("task_type", task_type),
        ("project_id", project_id),
        ("task_id", task_id),
        ("status", status),
    ):
        if value:
            clauses.append(f"{column} = ?")
            params.append(value)
    if q:
        clauses.append("(model LIKE ? OR request_json LIKE ? OR response_json LIKE ? OR error LIKE ?)")
        params.extend([f"%{q}%"] * 4)
    if violations_only:
        clauses.append("violation_count > 0")
    if before_id:
        clauses.append("id < ?")
        params.append(int(before_id))
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    limit = max(1, min(int(limit), 200))
    with closing(_connect()) as conn:
        rows = conn.execute(
            f"SELECT {_SUMMARY_COLUMNS} FROM llm_calls {where} ORDER BY id DESC LIMIT ?",
            (*params, limit + 1),
        ).fetchall()
    items = [dict(row) for row in rows[:limit]]
    next_before_id = items[-1]["id"] if len(rows) > limit and items else None
    return {"items": items, "next_before_id": next_before_id}


def get_call(call_id: int) -> dict[str, Any] | None:
    with closing(_connect()) as conn:
        row = conn.execute("SELECT * FROM llm_calls WHERE id = ?", (int(call_id),)).fetchone()
    if row is None:
        return None
    item = dict(row)
    raw_violations = item.pop("language_violations", "") or ""
    try:
        item["violations"] = json.loads(raw_violations) if raw_violations else []
    except ValueError:
        item["violations"] = []
    for key, target in (("request_json", "request"), ("response_json", "response")):
        raw = item.pop(key)
        try:
            item[target] = json.loads(raw)
        except ValueError:
            item[target] = raw
    return item


def filter_options() -> dict[str, list[str]]:
    with closing(_connect()) as conn:
        task_types = [r[0] for r in conn.execute(
            "SELECT DISTINCT task_type FROM llm_calls WHERE task_type != '' ORDER BY task_type"
        )]
        projects = [r[0] for r in conn.execute(
            "SELECT DISTINCT project_id FROM llm_calls WHERE project_id != '' ORDER BY project_id"
        )]
    return {"task_types": task_types, "project_ids": projects}


def _file_bytes() -> int:
    path = db_path()
    return sum(
        candidate.stat().st_size
        for candidate in (path, Path(f"{path}-wal"), Path(f"{path}-shm"))
        if candidate.exists()
    )


def stats() -> dict[str, Any]:
    with closing(_connect()) as conn:
        count = conn.execute("SELECT COUNT(*) FROM llm_calls").fetchone()[0]
        violation_calls = conn.execute(
            "SELECT COUNT(*) FROM llm_calls WHERE violation_count > 0"
        ).fetchone()[0]
    return {
        "count": count,
        "violation_calls": violation_calls,
        "bytes": _file_bytes(),
        "max_bytes": max_bytes(),
        "enabled": enabled(),
    }


def clear_calls(before: str | None = None) -> dict[str, Any]:
    """Delete logged calls (all, or those older than ``before``) and free the disk."""
    with closing(_connect()) as conn:
        if before:
            cursor = conn.execute("DELETE FROM llm_calls WHERE created_at < ?", (before,))
        else:
            cursor = conn.execute("DELETE FROM llm_calls")
        deleted = cursor.rowcount or 0
        conn.commit()
        conn.execute("VACUUM")
        conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    return {"deleted": deleted, "bytes_after": _file_bytes()}


# ── capture helpers ─────────────────────────────────────────────────────────


def pydantic_ai_request_payload(messages: Any, settings: Any, parameters: Any) -> dict[str, Any]:
    from pydantic_ai.messages import ModelMessagesTypeAdapter

    try:
        dumped_messages = ModelMessagesTypeAdapter.dump_python(list(messages), mode="json")
    except Exception:
        dumped_messages = repr(messages)
    payload: dict[str, Any] = {"messages": dumped_messages, "model_settings": dict(settings or {})}
    if parameters is not None:
        payload["output_mode"] = getattr(parameters, "output_mode", None)
        payload["output_object"] = getattr(parameters, "output_object", None)
        payload["output_tools"] = getattr(parameters, "output_tools", None)
        payload["function_tools"] = getattr(parameters, "function_tools", None)
    return payload


def pydantic_ai_response_payload(response: Any) -> tuple[Any, int | None, int | None]:
    from pydantic_ai.messages import ModelMessagesTypeAdapter

    usage = getattr(response, "usage", None)
    input_tokens = getattr(usage, "input_tokens", None)
    output_tokens = getattr(usage, "output_tokens", None)
    try:
        dumped = ModelMessagesTypeAdapter.dump_python([response], mode="json")[0]
    except Exception:
        dumped = repr(response)
    return dumped, input_tokens, output_tokens


def install_litellm_call_log() -> None:
    """Wrap ``litellm.acompletion`` once so every litellm text call is logged.

    Must run before cognee builds its instructor adapter, which captures the
    function reference at construction.
    """
    try:
        import litellm
    except ImportError:
        return
    original = litellm.acompletion
    if getattr(original, "_novelvideo_call_logged", False):
        return

    async def logged_acompletion(*args: Any, **kwargs: Any) -> Any:
        start = time.monotonic()
        violations: list[dict[str, Any]] = []
        exempt = ""
        try:
            from novelvideo.utils import language_guard

            violations, exempt = language_guard.inspect_request(
                *language_guard.litellm_request_texts(kwargs)
            )
        except Exception:
            violations = []
        request = {
            key: value
            for key, value in kwargs.items()
            if key not in {"api_key", "api_base", "base_url", "extra_headers", "headers"}
        }
        if args:
            request["args"] = list(args)
        model = str(kwargs.get("model") or (args[0] if args else ""))
        try:
            if violations:
                language_guard.enforce_request_language(
                    violations, site=f"litellm {model}", exempt=exempt
                )
            response = await original(*args, **kwargs)
        except BaseException as exc:
            await record_call_async(
                source="litellm",
                model=model,
                request=request,
                error=exc,
                duration_ms=int((time.monotonic() - start) * 1000),
                violations=violations,
            )
            raise
        usage = getattr(response, "usage", None)
        await record_call_async(
            source="litellm",
            model=model,
            request=request,
            response=response,
            duration_ms=int((time.monotonic() - start) * 1000),
            input_tokens=getattr(usage, "prompt_tokens", None),
            output_tokens=getattr(usage, "completion_tokens", None),
            violations=violations,
        )
        return response

    logged_acompletion._novelvideo_call_logged = True
    # Keep markers set by earlier wrappers (e.g. the org gateway routing patch).
    for marker in ("_novelvideo_org_gateway_routed",):
        if getattr(original, marker, False):
            setattr(logged_acompletion, marker, True)
    litellm.acompletion = logged_acompletion
