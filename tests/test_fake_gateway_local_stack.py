"""The gateway as the single local endpoint: DeepSeek forwarding, token, reference relay."""
from __future__ import annotations

import socket
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import httpx
import pytest
import uvicorn
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scripts.fake_media_gateway import __main__ as gateway_cli  # noqa: E402
from scripts.fake_media_gateway import relay  # noqa: E402
from scripts.fake_media_gateway.server import _ratio_from, create_app  # noqa: E402

from novelvideo.shared import local_secrets  # noqa: E402
from novelvideo.storage.s3_relay import S3Relay  # noqa: E402

TOKEN = "fake-local-token"


@pytest.mark.parametrize("ratio", ["auto", "Adaptive"])
def test_a_ratio_left_to_the_model_uses_the_default(ratio):
    assert _ratio_from({"metadata": {"ratio": ratio}}, "1:1") == "1:1"


# ── command-line settings ───────────────────────────────────────────────────


@pytest.fixture
def secrets_store(monkeypatch):
    values = {"DEEPSEEK_API_KEY": "fake-deepseek", "FAKE_GATEWAY_API_KEY": TOKEN}
    monkeypatch.setattr(local_secrets, "find_secret", lambda name: values.get(name, ""))
    monkeypatch.setattr(local_secrets, "ensure_token", lambda name: values.setdefault(name, "made"))
    return values


def test_a_plain_start_forwards_text_to_deepseek_behind_a_token(secrets_store):
    settings = gateway_cli.gateway_settings({})

    assert settings == {
        "api_key": TOKEN,
        "text_upstream_url": "https://api.deepseek.com/v1",
        "text_upstream_api_key": "fake-deepseek",
        "text_model": "deepseek-flash",
    }


@pytest.mark.parametrize("upstream", ["https://llm.example.com/v1", "https://api.deepseek.com.evil.test/v1"])
def test_the_deepseek_key_is_never_sent_to_another_host(secrets_store, upstream):
    settings = gateway_cli.gateway_settings({"FAKE_GATEWAY_TEXT_UPSTREAM_URL": upstream})

    assert settings["text_upstream_api_key"] == ""


def test_the_deepseek_key_is_never_sent_in_the_clear(secrets_store):
    with pytest.raises(SystemExit, match="non-https"):
        gateway_cli.gateway_settings({"FAKE_GATEWAY_TEXT_UPSTREAM_URL": "http://api.deepseek.com/v1"})


def test_forwarding_text_always_gets_a_token(secrets_store):
    del secrets_store["FAKE_GATEWAY_API_KEY"]

    assert gateway_cli.gateway_settings({})["api_key"] == "made"


def test_a_start_without_any_key_serves_media_only(secrets_store):
    secrets_store.clear()

    settings = gateway_cli.gateway_settings({})

    assert settings["text_upstream_url"] == ""
    assert settings["api_key"] == ""


# ── text forwarding errors ──────────────────────────────────────────────────


@pytest.fixture
def broken_upstream():
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass

        def do_POST(self):
            self.rfile.read(int(self.headers.get("Content-Length", 0)))
            body = b"<html>bad gateway</html>"
            self.send_response(503)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_port}"
    server.shutdown()


@pytest.mark.parametrize("reachable", [True, False])
def test_an_upstream_failure_is_a_502_not_a_crash(tmp_path, broken_upstream, reachable):
    url = broken_upstream if reachable else "http://127.0.0.1:1"
    app = create_app(output_dir=tmp_path / "out", text_upstream_url=url, text_upstream_api_key="x")

    with TestClient(app) as client:
        response = client.post("/v1/chat/completions", json={"model": "m", "messages": []})

    assert response.status_code == 502
    assert "text upstream" in response.json()["error"]["message"]


# ── reference relay ─────────────────────────────────────────────────────────


@pytest.fixture
def live_gateway(tmp_path):
    """A real server: the app's S3 client speaks HTTP, not ASGI."""
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    app = create_app(output_dir=tmp_path / "out", api_key=TOKEN)
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="error"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    for _ in range(200):
        if server.started:
            break
        time.sleep(0.02)
    yield f"http://127.0.0.1:{port}"
    server.should_exit = True
    thread.join(timeout=5)


def _client_relay(endpoint, key):
    return S3Relay(
        endpoint=endpoint,
        bucket_name=relay.BUCKET,
        access_key_id=key,
        access_key_secret="unused-by-the-stand-in",
        path_style=True,
    )


def test_the_apps_s3_relay_round_trips_through_the_gateway(live_gateway):
    data = bytes(range(256)) * 400

    url = _client_relay(live_gateway, relay.access_key(TOKEN)).upload_bytes(data, ext="png")

    assert httpx.get(url).content == data
    assert TOKEN not in url


def test_the_relay_refuses_a_stranger(live_gateway):
    with pytest.raises(Exception):
        _client_relay(live_gateway, "someone-else").upload_bytes(b"data", ext="png")
    assert httpx.get(f"{live_gateway}/relay/relay/anything.png").status_code == 403
    assert httpx.put(f"{live_gateway}/relay/x", content=b"1").status_code == 403


def test_the_relay_key_does_not_open_the_gateway_api(live_gateway):
    response = httpx.post(
        f"{live_gateway}/v1/images/generations",
        headers={"Authorization": f"Bearer {relay.access_key(TOKEN)}"},
        json={"prompt": "x"},
    )

    assert response.status_code == 401
