#!/usr/bin/env python3
"""Free checks to run before renting a GPU for H3 clips (it rents nothing and writes nothing).

    uv run --no-sync python scripts/preflight_gpu_run.py <project_id> <episode> \\
        [--credit 2.66 --rate 0.97 --ceiling 4 --setup-hours 0.25 --takes 49 158]

Each check answers a mistake that cost money or time on a real run: a gateway or API that still runs old code, a
task payload the task queue rejects, a database without the tables the code expects, time limits shorter than a
multishot take, prompts that are missing or stale, a spend ceiling above the account balance. Exit status 1 when
any check fails; warnings do not fail.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sqlite3
import subprocess
import sys
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Any

REPO = Path(__file__).resolve().parents[1]
SECONDS_PER_VIDEO_SECOND = 30.0  # pessimistic: 22-58 s of GPU per second of video were measured
GENERATOR_POLL_SECONDS = 5
GATEWAY_RENDER_SECONDS = 1800  # FAKE_GATEWAY_RENDER_TIMEOUT_S default, per segment
SPEND_MARGIN_USD = 0.3


@dataclass
class Check:
    name: str
    status: str  # "ok" | "warn" | "fail"
    detail: str = ""


def _get(url: str, timeout: float = 20.0) -> Any:
    with urllib.request.urlopen(url, timeout=timeout) as response:  # noqa: S310 - local services
        return json.load(response)


def _health(url: str) -> dict[str, Any] | None:
    """The /healthz body, also when it comes with 503 (ComfyUI down); None when nothing answers."""
    import urllib.error

    try:
        return _get(url, timeout=10)
    except urllib.error.HTTPError as exc:
        try:
            return json.load(exc)
        except ValueError:
            return None
    except Exception:  # noqa: BLE001
        return None


def check_gateway(health: dict[str, Any] | None, head: str, profile: str = "v16", comfy_required: bool = False) -> Check:
    """The gateway process must run the checkout's code and know the multishot profile the run needs."""
    if health is None:
        return Check("gateway", "fail", "no answer on /healthz: start it with scripts/start-gpu-stack.sh gateway")
    commit = str(health.get("commit") or "")
    if not commit:
        return Check("gateway", "fail", "/healthz has no commit: the gateway is older than this check, restart it")
    if commit != head:
        return Check("gateway", "fail", f"runs {commit[:8]} but the checkout is {head[:8]}: restart the gateway")
    profiles = (health.get("features") or {}).get("multishot_profiles") or []
    if profile not in profiles:
        return Check("gateway", "fail", f"multishot profile {profile!r} is not offered (has {profiles})")
    if comfy_required and not health.get("ok"):
        return Check("gateway", "fail", f"ComfyUI is not reachable: {health.get('comfy')}")
    return Check("gateway", "ok", f"commit {commit[:8]}, profiles {profiles}")


def process_started_before_change(started_seconds_ago: float | None, newest_change_seconds_ago: float, name: str) -> Check:
    """A long-running process started before the newest source change still runs the old code."""
    if started_seconds_ago is None:
        return Check(name, "warn", "could not read the process start time")
    if started_seconds_ago > newest_change_seconds_ago:
        mins = int((started_seconds_ago - newest_change_seconds_ago) // 60)
        return Check(name, "fail", f"started {mins} min before the newest source change: restart it")
    return Check(name, "ok", "started after the newest source change")


def missing_tables(db_path: Path, schema_sql: str) -> list[str]:
    """Tables the code's schema defines that the project database does not have."""
    wanted = set(re.findall(r"CREATE TABLE IF NOT EXISTS\s+(\w+)", schema_sql))
    conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    try:
        have = {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
    finally:
        conn.close()
    return sorted(wanted - have)


def check_envelope_payloads(take_beats: list[dict[str, Any]]) -> Check:
    """Every beat dict that travels in a task payload must pass the task envelope's JSON rules."""
    from novelvideo.task_backend.envelope import InvalidTaskEnvelope, _canonical_json

    bad = []
    for beat in take_beats:
        try:
            _canonical_json({"beat": beat})
        except InvalidTaskEnvelope:
            bad.append(beat.get("beat_number"))
    if bad:
        return Check("task payload", "fail", f"the task envelope rejects the take beats {bad} (non-string key or non-JSON value)")
    return Check("task payload", "ok", f"{len(take_beats)} take beats pass the envelope rules")


def timeout_report(takes: list[dict[str, Any]], task_limit_seconds: int, seconds_per_video_second: float = SECONDS_PER_VIDEO_SECOND) -> list[Check]:
    """Estimated render time of each take against the three limits on the path (task, generator polls, gateway)."""
    checks = []
    for take in takes:
        segments = max(1, len(take["segments"]))
        estimate = take["seconds"] * segments * seconds_per_video_second
        limits = {
            "task": task_limit_seconds * segments if task_limit_seconds > 0 else float("inf"),
            "generator": 360 * segments * GENERATOR_POLL_SECONDS,
            "gateway": GATEWAY_RENDER_SECONDS * segments,
        }
        tightest = min(limits, key=limits.get)
        name = f"time limits, take {take['anchor']}"
        if estimate > limits[tightest]:
            checks.append(Check(name, "fail", f"needs about {estimate / 60:.0f} min, the {tightest} limit is {limits[tightest] / 60:.0f} min"))
        else:
            checks.append(Check(name, "ok", f"about {estimate / 60:.0f} min against {limits[tightest] / 60:.0f} min ({tightest})"))
    return checks


def check_budget(takes: list[dict[str, Any]], credit: float, rate: float, ceiling: float, setup_hours: float = 0.25,
                 seconds_per_video_second: float = SECONDS_PER_VIDEO_SECOND) -> Check:
    """The spend cap is the smaller of the ceiling and the balance (less a margin); the run has to fit under it."""
    cap = min(ceiling, credit - SPEND_MARGIN_USD)
    hours = setup_hours + sum(t["seconds"] * max(1, len(t["segments"])) for t in takes) * seconds_per_video_second / 3600
    estimate = hours * rate
    detail = f"estimate ${estimate:.2f} ({hours:.1f} h at ${rate:.2f}/h) against a cap of ${cap:.2f} (ceiling ${ceiling:.2f}, balance ${credit:.2f})"
    if ceiling > credit:
        detail = f"the ceiling is above the balance: {detail}"
    return Check("budget", "fail" if estimate > cap else "ok", detail)


def check_take_plan(takes: list[dict[str, Any]], beats: list[dict[str, Any]]) -> Check:
    """The stored take plan must hold the constraints the planner promises (see ``validate_takes``)."""
    from novelvideo.seedance2_i2v.h3_takes import validate_takes

    problems = validate_takes(takes, beats)
    if problems:
        return Check("take plan", "fail", f"{len(problems)} violations, first: {problems[0]}")
    return Check("take plan", "ok", f"{len(takes)} takes cover {len(beats)} beats within every limit")


def check_prompts(statuses: dict[int, dict[str, Any]]) -> list[Check]:
    """Each take anchor needs a generated, fresh prompt whose references all go out."""
    checks = []
    for anchor, status in sorted(statuses.items()):
        prompt = status.get("prompt") or {}
        problems = []
        if not prompt.get("ready"):
            problems.append("no prompt")
        if prompt.get("source") not in ("generated", "edited"):
            problems.append(f"source {prompt.get('source')!r}")
        if prompt.get("issues"):
            problems.append(f"reference issues {prompt['issues']}")
        # Only a picture or voice that is sent counts: an unsent voice sample that is absent is normal for H3.
        absent = [i["key"] for i in (status.get("assets") or {}).get("items", []) if i.get("selected") and not i.get("exists")]
        if absent:
            problems.append(f"missing reference files {absent}")
        checks.append(Check(f"prompt, take {anchor}", "fail" if problems else "ok", "; ".join(problems)))
    return checks


def _process_started_seconds_ago(port: int) -> float | None:
    try:
        listing = subprocess.run(["ss", "-ltnp"], capture_output=True, text=True, timeout=10, check=False).stdout
        match = re.search(rf":{port}\b.*?pid=(\d+)", listing)
        if not match:
            return None
        out = subprocess.run(["ps", "-o", "etimes=", "-p", match.group(1)], capture_output=True, text=True, timeout=10, check=False)
        return float(out.stdout.strip())
    except (OSError, ValueError, subprocess.SubprocessError):
        return None


def _newest_source_change_seconds_ago() -> float:
    import time

    newest = max((p.stat().st_mtime for p in (REPO / "src").rglob("*.py")), default=0.0)
    newest = max(newest, *(p.stat().st_mtime for p in (REPO / "scripts" / "fake_media_gateway").glob("*.py")))
    return time.time() - newest


def run(args: argparse.Namespace) -> list[Check]:
    sys.path.insert(0, str(REPO / "src"))
    from novelvideo.seedance2_i2v.h3_takes import take_beat
    from novelvideo.sqlite_store import SQLITE_SCHEMA_SQL
    from novelvideo.task_backend.run_core import _task_timeout_seconds

    head = subprocess.run(["git", "rev-parse", "HEAD"], cwd=REPO, capture_output=True, text=True, check=False).stdout.strip()
    checks: list[Check] = []
    health = _health(f"{args.gateway}/healthz")
    checks.append(check_gateway(health, head, args.profile, comfy_required=args.comfy))
    change = _newest_source_change_seconds_ago()
    checks.append(process_started_before_change(_process_started_seconds_ago(args.api_port), change, "api process"))
    checks.append(process_started_before_change(_process_started_seconds_ago(args.gateway_port), change, "gateway process"))

    base = f"{args.api}/api/v1/projects/{args.project}"
    all_takes = _get(f"{base}/episodes/{args.episode}/h3-takes")["data"]["takes"]
    takes = [t for t in all_takes if t["anchor"] in args.takes] if args.takes else all_takes
    if not takes:
        return [*checks, Check("takes", "fail", "no takes planned: POST .../h3-takes/plan")]
    raw = _get(f"{base}/episodes/{args.episode}/beats")["data"]
    beats = raw if isinstance(raw, list) else raw["beats"]
    checks.append(check_take_plan(all_takes, beats))
    checks.append(check_envelope_payloads([take_beat(t, beats) for t in takes]))
    checks.extend(timeout_report(takes, _task_timeout_seconds({"payload": {"config": {}}})))
    statuses = {
        t["anchor"]: _get(f"{base}/episodes/{args.episode}/beats/{t['anchor']}/seedance2-status?assets_only=true")["data"]
        for t in takes
    }
    checks.extend(check_prompts(statuses))
    if args.db:
        gone = missing_tables(Path(args.db), SQLITE_SCHEMA_SQL)
        checks.append(Check("database", "fail" if gone else "ok", f"missing tables {gone}: restart the API (it migrates)" if gone else "all tables present"))
    if args.credit is not None and args.rate is not None:
        checks.append(check_budget(takes, args.credit, args.rate, args.ceiling, args.setup_hours))
    return checks


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("project")
    parser.add_argument("episode", type=int)
    parser.add_argument("--api", default=os.environ.get("DRAMACLAW_API_URL", "http://localhost:8780"))
    parser.add_argument("--gateway", default="http://localhost:8790")
    parser.add_argument("--api-port", type=int, default=8780)
    parser.add_argument("--gateway-port", type=int, default=8790)
    parser.add_argument("--profile", default="v16", help="multishot profile the run will use")
    parser.add_argument("--takes", type=int, nargs="*", help="anchor beats to render (default: all)")
    parser.add_argument("--db", help="project data.db to check for the tables the code expects")
    parser.add_argument("--comfy", action="store_true", help="also require ComfyUI behind the gateway (after the pod is up)")
    parser.add_argument("--credit", type=float, help="Vast balance in USD")
    parser.add_argument("--rate", type=float, help="pod price per hour, disk included")
    parser.add_argument("--ceiling", type=float, default=4.0)
    parser.add_argument("--setup-hours", type=float, default=0.25)
    checks = run(parser.parse_args())
    for check in checks:
        print(f"[{check.status.upper():4}] {check.name}: {check.detail}")
    failed = [c for c in checks if c.status == "fail"]
    print(f"\n{len(failed)} failed, {sum(c.status == 'warn' for c in checks)} warnings, {sum(c.status == 'ok' for c in checks)} ok")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
