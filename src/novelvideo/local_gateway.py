"""Point a CE install at the local fake gateway without leaving provider keys on disk.

settings.db ends up holding only a random token that opens the gateway on this
machine. The DeepSeek key lives in the environment or the OS secret store, and
only the gateway process reads it.
"""

from __future__ import annotations

import os
from pathlib import Path
from urllib.parse import urlsplit

from dotenv import dotenv_values

from novelvideo import model_gateway_settings as gateway_settings
from novelvideo.shared.local_secrets import (
    find_secret,
    secret_source,
    secret_store_name,
    store_secret,
    stored_secret,
)

DEEPSEEK_KEY = "DEEPSEEK_API_KEY"
GATEWAY_TOKEN = "FAKE_GATEWAY_API_KEY"
DEFAULT_GATEWAY_URL = "http://127.0.0.1:8790"
_LOOPBACK_HOSTS = {"127.0.0.1", "localhost", "::1"}


class SavedKeyAtRisk(RuntimeError):
    """settings.db holds a provider key that switching would destroy."""


def gateway_secret_source(name: str, *, dotenv_path: Path | None = None) -> tuple[str, bool]:
    """Where the gateway process would find a secret, and whether .env also holds it.

    The CLI loads .env but the gateway does not, so an environment value that
    merely mirrors .env must not count.
    """
    path = dotenv_path or Path(__file__).resolve().parents[2] / ".env"
    in_dotenv = (dotenv_values(path).get(name) or "").strip() if path.is_file() else ""
    if in_dotenv and os.environ.get(name, "").strip() == in_dotenv:
        return (secret_store_name() if stored_secret(name) else ""), True
    return secret_source(name), bool(in_dotenv)


def use_local_gateway(
    token: str,
    *,
    url: str = DEFAULT_GATEWAY_URL,
    migrate_deepseek_key: bool = False,
    discard_saved_key: bool = False,
) -> list[str]:
    """Save the local gateway as CE's custom gateway. Returns what was done."""
    if (urlsplit(url).hostname or "") not in _LOOPBACK_HOSTS:
        raise ValueError(f"the local gateway must be on this machine, got {url!r}")
    saved = gateway_settings.get_model_gateway_settings()
    old_url = saved.get("custom_newapi_base_url", "")
    old_key = saved.get("custom_newapi_api_key", "")
    done: list[str] = []

    old_host = urlsplit(old_url).hostname or ""
    # A loopback gateway's key is a local token, not something worth keeping.
    if old_key and old_key != token and old_host not in _LOOPBACK_HOSTS and not discard_saved_key:
        if old_host != "api.deepseek.com":
            raise SavedKeyAtRisk(
                f"settings.db holds a key for {old_host or 'an unknown gateway'}. "
                "Keep a copy of it, then pass --discard-saved-key."
            )
        # An environment value may come from a .env file that the gateway never
        # reads, so with a secret store only the store counts as keeping the key.
        stored = stored_secret(DEEPSEEK_KEY) if secret_store_name() else find_secret(DEEPSEEK_KEY)
        if stored != old_key:
            if stored:
                raise SavedKeyAtRisk(
                    f"{DEEPSEEK_KEY} is saved with a different value than the key in "
                    "settings.db. Pass --discard-saved-key to drop the one in settings.db."
                )
            if not migrate_deepseek_key:
                raise SavedKeyAtRisk(
                    "settings.db holds your DeepSeek key. Pass --migrate-deepseek-key to "
                    "move it into the OS secret store first."
                )
            done.append(f"moved the DeepSeek key to {store_secret(DEEPSEEK_KEY, old_key)}")

    gateway_settings.save_custom_newapi_gateway(base_url=url, api_key=token)
    gateway_settings.set_custom_llm_mode(gateway_settings.CUSTOM_LLM_MODE_ADVANCED)
    gateway_settings.scrub_deleted_settings()
    done.append(f"gateway set to {gateway_settings.normalize_relay_base_url(url)}")
    return done
