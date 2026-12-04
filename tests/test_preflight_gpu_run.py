import importlib.util
import sqlite3
import sys
from pathlib import Path


SPEC = importlib.util.spec_from_file_location("preflight_gpu_run", Path(__file__).parents[1] / "scripts" / "preflight_gpu_run.py")
pre = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = pre  # dataclasses look their module up here
SPEC.loader.exec_module(pre)

HEAD = "a" * 40


def _health(**kw):
    base = {"ok": True, "commit": HEAD, "features": {"multishot_profiles": ["v16", "ref2va"]}}
    return {**base, **kw}


def test_a_gateway_older_than_the_checkout_fails():
    assert pre.check_gateway(_health(), HEAD).status == "ok"
    assert pre.check_gateway(_health(commit="b" * 40), HEAD).status == "fail"
    assert "restart" in pre.check_gateway({"ok": True}, HEAD).detail  # an old gateway has no commit in /healthz
    assert pre.check_gateway(None, HEAD).status == "fail"


def test_a_missing_profile_or_unreachable_comfy_fails():
    assert pre.check_gateway(_health(), HEAD, "fast").status == "fail"
    down = _health(ok=False, comfy="ConnectError")
    assert pre.check_gateway(down, HEAD).status == "ok"  # before the pod exists ComfyUI is down on purpose
    assert pre.check_gateway(down, HEAD, comfy_required=True).status == "fail"


def test_a_process_started_before_the_newest_change_runs_old_code():
    assert pre.process_started_before_change(3600, 60, "api").status == "fail"
    assert pre.process_started_before_change(30, 60, "api").status == "ok"
    assert pre.process_started_before_change(None, 60, "api").status == "warn"


def test_missing_tables_are_found_from_the_codes_schema(tmp_path):
    db = tmp_path / "data.db"
    conn = sqlite3.connect(db)
    conn.execute("CREATE TABLE beats (n INTEGER)")
    conn.commit()
    conn.close()
    sql = "CREATE TABLE IF NOT EXISTS beats (n INTEGER);\nCREATE TABLE IF NOT EXISTS h3_takes (a INTEGER);"
    assert pre.missing_tables(db, sql) == ["h3_takes"]


def test_a_take_beat_with_a_numeric_key_is_refused_by_the_task_envelope():
    good = {"beat_number": 1, "take": {"shots": [{"beat_number": 1}]}}
    bad = {"beat_number": 2, "take": {"shots": {1: {"beat_number": 1}}}}
    assert pre.check_envelope_payloads([good]).status == "ok"
    result = pre.check_envelope_payloads([good, bad])
    assert result.status == "fail" and "[2]" in result.detail


def test_time_limits_are_compared_per_segment():
    take = {"anchor": 1, "seconds": 12, "segments": [[1], [2], [3]]}
    # 36 s of video at 30 s per second is 18 min against 30 min per segment (90 min for the take)
    ok = pre.timeout_report([take], 1800)[0]
    assert ok.status == "ok" and "18 min against 90 min" in ok.detail
    # a task limit that is not scaled by segments (the old behaviour: 30 min for the whole take) would be too short
    one = {"anchor": 1, "seconds": 12, "segments": [[1]]}
    slow = pre.timeout_report([one], 1800, seconds_per_video_second=200)[0]
    assert slow.status == "fail" and "task limit is 30 min" in slow.detail.replace("the task limit", "task limit")
def test_budget_uses_the_smaller_of_ceiling_and_balance():
    takes = [{"anchor": 1, "seconds": 12, "segments": [[1]]}] * 10  # 120 s of video, 1 h at 30 s/s, plus setup
    ok = pre.check_budget(takes, credit=5.0, rate=1.0, ceiling=4.0)
    assert ok.status == "ok" and "cap of $4.00" in ok.detail
    low = pre.check_budget(takes, credit=1.2, rate=1.0, ceiling=4.0)  # cap 0.9, the run needs about 1.25
    assert low.status == "fail" and "ceiling is above the balance" in low.detail


def test_prompt_checks_flag_missing_stale_and_unsent_references():
    ok = {"prompt": {"ready": True, "source": "generated", "issues": []}, "assets": {"items": []}}
    checks = {c.name: c for c in pre.check_prompts({
        1: ok,
        2: {"prompt": {"ready": False, "source": "", "issues": []}, "assets": {"items": []}},
        3: {"prompt": {"ready": True, "source": "fallback", "issues": [{"code": "unknown_picture"}]},
            "assets": {"items": [{"key": "scene:a", "selected": True, "exists": False}, {"key": "voice:x", "selected": False, "exists": False}]}},
    })}
    assert checks["prompt, take 1"].status == "ok"
    assert checks["prompt, take 2"].status == "fail" and "no prompt" in checks["prompt, take 2"].detail
    detail = checks["prompt, take 3"].detail
    assert "fallback" in detail and "missing reference files ['scene:a']" in detail and "voice:x" not in detail


def test_the_take_plan_check_reports_a_violation_and_passes_a_valid_plan():
    beats = [{"beat_number": n, "scene_ref": {"scene_id": "A", "variant_id": ""}, "time_of_day": "night",
              "narration_segment": "", "audio_type": "silence", "detected_identities": ["Maya"], "detected_props": []}
             for n in (1, 2, 3)]
    good = [{"anchor": 1, "beats": [1, 2, 3], "segments": [[1, 2, 3]], "seconds": 9, "engine": "v16"}]
    assert pre.check_take_plan(good, beats).status == "ok"
    bad = [{**good[0], "beats": [1, 2]}]  # beat 3 is in no take
    result = pre.check_take_plan(bad, beats)
    assert result.status == "fail" and "violations, first:" in result.detail
