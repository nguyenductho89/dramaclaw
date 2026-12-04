"""Local secret lookup and switching CE to the local gateway."""
from __future__ import annotations

import subprocess

import pytest

# Importing config loads .env once, here, so the fixtures below can clear it.
from novelvideo import config, local_gateway, model_gateway_settings
from novelvideo.shared import local_secrets

FAKE_KEY = "fake-deepseek-value-for-test"


class FakeKeychain:
    """Stands in for the `security` command and records every command line."""

    def __init__(self, items=None):
        self.items = dict(items or {})
        self.command_lines: list[list[str]] = []

    def run(self, command, stdin=None):
        self.command_lines.append(command)
        if command == ["security", "-i"]:
            parts = stdin.split('"')
            self.items[parts[3]] = parts[5]
            return subprocess.CompletedProcess(command, 0, "", "")
        value = self.items.get(command[command.index("-a") + 1])
        code = 0 if value else 44
        return subprocess.CompletedProcess(command, code, f"{value}\n" if value else "", "")


@pytest.fixture
def keychain(monkeypatch):
    fake = FakeKeychain()
    monkeypatch.setattr(local_secrets, "secret_store_name", lambda: "keychain")
    # local_gateway imported the name, so it needs its own patch (a Linux sandbox has no store).
    monkeypatch.setattr(local_gateway, "secret_store_name", lambda: "keychain")
    monkeypatch.setattr(local_secrets, "_run", fake.run)
    for name in ("DEEPSEEK_API_KEY", "FAKE_GATEWAY_API_KEY"):
        monkeypatch.delenv(name, raising=False)
    return fake


def test_the_environment_wins_over_the_store(keychain, monkeypatch):
    keychain.items["DEEPSEEK_API_KEY"] = "from-store"
    monkeypatch.setenv("DEEPSEEK_API_KEY", "from-env")

    assert local_secrets.get_secret("DEEPSEEK_API_KEY") == "from-env"
    assert local_secrets.secret_source("DEEPSEEK_API_KEY") == "env"


def test_a_missing_secret_says_how_to_set_it(keychain):
    with pytest.raises(local_secrets.MissingSecretError, match="secrets set DEEPSEEK_API_KEY"):
        local_secrets.get_secret("DEEPSEEK_API_KEY")


def test_a_stored_value_never_appears_on_a_command_line(keychain):
    local_secrets.store_secret("DEEPSEEK_API_KEY", FAKE_KEY)

    assert keychain.items["DEEPSEEK_API_KEY"] == FAKE_KEY
    assert not any(FAKE_KEY in part for line in keychain.command_lines for part in line)


@pytest.mark.parametrize("value", ["", "has space", 'quo"te', "back\\slash", "two\nlines"])
def test_a_value_that_would_change_the_command_is_refused(keychain, value):
    with pytest.raises(local_secrets.SecretStoreError) as caught:
        local_secrets.store_secret("DEEPSEEK_API_KEY", value)
    assert keychain.items == {}
    if value:
        assert value not in str(caught.value)


def test_a_store_that_silently_drops_the_value_is_reported(keychain, monkeypatch):
    monkeypatch.setattr(
        local_secrets, "_run", lambda command, stdin=None: subprocess.CompletedProcess(command, 0, "", "")
    )

    with pytest.raises(local_secrets.SecretStoreError, match="did not save"):
        local_secrets.store_secret("DEEPSEEK_API_KEY", FAKE_KEY)


def test_a_machine_without_a_store_asks_for_the_environment(monkeypatch):
    monkeypatch.setattr(local_secrets, "secret_store_name", lambda: "")

    with pytest.raises(local_secrets.SecretStoreError, match="environment variable"):
        local_secrets.store_secret("DEEPSEEK_API_KEY", FAKE_KEY)


def test_the_gateway_token_is_created_once(keychain):
    first = local_secrets.ensure_token("FAKE_GATEWAY_API_KEY")

    assert len(first) >= 32
    assert local_secrets.ensure_token("FAKE_GATEWAY_API_KEY") == first


# ── switching CE to the local gateway ───────────────────────────────────────


@pytest.fixture
def settings_db(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "STATE_DIR", str(tmp_path))
    return tmp_path / "local" / "settings.db"


def _saved_gateway(url, key):
    model_gateway_settings.save_custom_newapi_gateway(base_url=url, api_key=key)


def _on_disk(settings_db) -> bytes:
    return b"".join(path.read_bytes() for path in settings_db.parent.glob("settings.db*"))


def test_migrating_moves_the_deepseek_key_out_of_the_database(keychain, settings_db):
    _saved_gateway("https://api.deepseek.com", FAKE_KEY)

    local_gateway.use_local_gateway("local-token", migrate_deepseek_key=True)

    assert keychain.items["DEEPSEEK_API_KEY"] == FAKE_KEY
    saved = model_gateway_settings.get_model_gateway_settings()
    assert saved["custom_newapi_api_key"] == "local-token"
    assert saved["custom_newapi_base_url"] == "http://127.0.0.1:8790/v1"
    assert saved["model_gateway_mode"] == "custom"
    assert FAKE_KEY.encode() not in _on_disk(settings_db)


@pytest.mark.parametrize("url", ["https://api.deepseek.com", "https://gateway.example.com"])
def test_a_saved_provider_key_is_not_destroyed_without_being_asked(keychain, settings_db, url):
    _saved_gateway(url, FAKE_KEY)

    with pytest.raises(local_gateway.SavedKeyAtRisk) as caught:
        local_gateway.use_local_gateway("local-token")

    assert FAKE_KEY not in str(caught.value)
    assert model_gateway_settings.get_model_gateway_settings()["custom_newapi_api_key"] == FAKE_KEY


def test_a_key_already_in_the_store_can_be_replaced(keychain, settings_db):
    _saved_gateway("https://api.deepseek.com", FAKE_KEY)
    keychain.items["DEEPSEEK_API_KEY"] = FAKE_KEY

    local_gateway.use_local_gateway("local-token")

    assert FAKE_KEY.encode() not in _on_disk(settings_db)


def test_a_key_only_in_the_environment_is_still_moved_to_the_store(
    keychain, settings_db, monkeypatch
):
    """The environment may be a .env file, which the gateway process never reads."""
    _saved_gateway("https://api.deepseek.com", FAKE_KEY)
    monkeypatch.setenv("DEEPSEEK_API_KEY", FAKE_KEY)

    with pytest.raises(local_gateway.SavedKeyAtRisk, match="--migrate-deepseek-key"):
        local_gateway.use_local_gateway("local-token")


def test_a_sandbox_without_a_store_may_keep_the_key_in_its_environment(
    keychain, settings_db, monkeypatch
):
    _saved_gateway("https://api.deepseek.com", FAKE_KEY)
    monkeypatch.setattr(local_gateway, "secret_store_name", lambda: "")
    monkeypatch.setenv("DEEPSEEK_API_KEY", FAKE_KEY)

    local_gateway.use_local_gateway("local-token")

    assert FAKE_KEY.encode() not in _on_disk(settings_db)


@pytest.mark.parametrize(("stored", "expected"), [(False, ""), (True, "keychain")])
def test_a_dotenv_copy_does_not_count_for_the_gateway(
    keychain, monkeypatch, tmp_path, stored, expected
):
    dotenv = tmp_path / ".env"
    dotenv.write_text(f"DEEPSEEK_API_KEY={FAKE_KEY}\n", encoding="utf-8")
    monkeypatch.setenv("DEEPSEEK_API_KEY", FAKE_KEY)  # what loading .env does
    if stored:
        keychain.items["DEEPSEEK_API_KEY"] = FAKE_KEY

    result = local_gateway.gateway_secret_source("DEEPSEEK_API_KEY", dotenv_path=dotenv)

    assert result == (expected, True)


def test_the_gateway_must_be_on_this_machine(keychain, settings_db):
    with pytest.raises(ValueError, match="on this machine"):
        local_gateway.use_local_gateway("local-token", url="http://gateway.example.com")
