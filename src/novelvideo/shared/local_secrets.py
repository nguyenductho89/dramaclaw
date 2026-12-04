"""Secrets for a local install, kept out of the repository and config files.

Lookup order: the process environment (what a sandbox or CI injects), then the
OS secret store — macOS Keychain, or ``secret-tool`` (libsecret) on Linux.
Values never go on a command line, where any local process could read them from
the process list, and are never printed or put into error messages.
"""

from __future__ import annotations

import os
import secrets
import shutil
import subprocess
import sys

SERVICE = "dramaclaw"
_TIMEOUT_SECONDS = 30
# `security -i` parses a command line, so these would change its meaning.
_UNSTORABLE = ('"', "'", "\\", "\n", "\r", "\0", " ")


class MissingSecretError(RuntimeError):
    def __init__(self, name: str) -> None:
        super().__init__(
            f"{name} is not configured. Store it with `uv run novelvideo secrets set {name}`, "
            f"or set the {name} environment variable."
        )


class SecretStoreError(RuntimeError):
    """The OS secret store is unavailable or refused the operation."""


def secret_store_name() -> str:
    """``keychain``, ``secret-tool``, or "" when this machine has neither."""
    if sys.platform == "darwin" and shutil.which("security"):
        return "keychain"
    if shutil.which("secret-tool"):
        return "secret-tool"
    return ""


def _run(command: list[str], stdin: str | None = None) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        command, input=stdin, capture_output=True, text=True, timeout=_TIMEOUT_SECONDS, check=False
    )


def stored_secret(name: str) -> str:
    """The value in the OS secret store only, ignoring the environment."""
    store = secret_store_name()
    if not store:
        return ""
    command = (
        ["security", "find-generic-password", "-s", SERVICE, "-a", name, "-w"]
        if store == "keychain"
        else ["secret-tool", "lookup", "service", SERVICE, "name", name]
    )
    try:
        result = _run(command)
    except (OSError, subprocess.TimeoutExpired):
        return ""
    return result.stdout.strip() if result.returncode == 0 else ""


def secret_source(name: str) -> str:
    """Where a secret would be read from: ``env``, the store's name, or ""."""
    if os.environ.get(name, "").strip():
        return "env"
    return secret_store_name() if stored_secret(name) else ""


def find_secret(name: str) -> str:
    """The secret, or "" when it is configured nowhere."""
    return os.environ.get(name, "").strip() or stored_secret(name)


def get_secret(name: str) -> str:
    value = find_secret(name)
    if not value:
        raise MissingSecretError(name)
    return value


def store_secret(name: str, value: str) -> str:
    """Save to the OS secret store, replacing an earlier value. Returns the store."""
    value = value.strip()
    if not value:
        raise SecretStoreError(f"{name}: refusing to store an empty value")
    if any(mark in value for mark in _UNSTORABLE):
        raise SecretStoreError(f"{name}: the value contains spaces, quotes or backslashes")
    store = secret_store_name()
    if not store:
        raise SecretStoreError(
            "No OS secret store found (macOS Keychain or secret-tool). "
            f"Provide {name} as an environment variable instead."
        )
    if store == "keychain":
        result = _run(
            ["security", "-i"],
            f'add-generic-password -U -s "{SERVICE}" -a "{name}" -w "{value}"\n',
        )
    else:
        result = _run(
            ["secret-tool", "store", "--label", f"{SERVICE} {name}", "service", SERVICE, "name", name],
            value,
        )
    # `security -i` exits 0 even when a command inside it fails, so read it back.
    if result.returncode != 0 or stored_secret(name) != value:
        raise SecretStoreError(f"{name}: the {store} store did not save the value")
    return store


def ensure_token(name: str) -> str:
    """A random local token: reuse the configured one, else create and store it."""
    existing = find_secret(name)
    if existing:
        return existing
    token = secrets.token_urlsafe(32)
    store_secret(name, token)
    return token
