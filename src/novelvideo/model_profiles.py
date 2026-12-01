"""Model profiles: which model each text task uses (DeepSeek, or Claude through the wrapper), switchable from Settings.

Built-in profiles are the committed ``profiles/*.env`` files and are read-only.
A user profile lives under ``state/local/model_profiles`` (outside git) and
stores nothing but model choices on top of a built-in one, so editing a
profile from the UI can never set any other environment variable.

``scripts/start-gpu-stack.sh`` renders the active profile to an env file before
every API start: ``python -m novelvideo.model_profiles render``.
"""

from __future__ import annotations

import json
import re
import sys
from dataclasses import dataclass
from pathlib import Path

from dotenv import dotenv_values

BUILTIN_DIR = Path(__file__).resolve().parents[2] / "profiles"
DEFAULT_PROFILE = "deepseek-qwen-h3"
DEEPSEEK_MODELS = ("deepseek-flash", "deepseek-v4-pro")
# A Claude name routes that task to the claude-code-openai-wrapper (config.claude_wrapper_enabled_for).
CLAUDE_MODELS = ("opus", "sonnet", "haiku")
ALLOWED_MODELS = DEEPSEEK_MODELS + CLAUDE_MODELS
VISION_MODEL = "deepseek-flash"
# deepseek-v4-pro cannot take images; the wrapper patch forwards image_url parts to Claude.
VISION_MODELS = (VISION_MODEL,) + CLAUDE_MODELS
# Cognee drives litellm/Instructor with tool or JSON modes the wrapper does not offer.
GATEWAY_ONLY_TASKS = frozenset({"COGNEE_LLM_MODEL"})
# These calls attach images, which only VISION_MODELS accept. MODEL_NAME and
# SUPERPOWER_MODEL are the fallbacks of older call sites that also send images.
VISION_TASKS = frozenset({
    "FREEZONE_VISION_MODEL", "STYLE_ANALYZER_MODEL", "KEYFRAME_PROMPT_MODEL", "VIDEO_PROMPT_MODEL",
    "GLOBAL_VIDEO_OPTIMIZER_MODEL", "GLOBAL_VIDEO_IDENTITY_DETECTOR_MODEL",
    "SCENE_OVERLAP_ANALYSIS_MODEL", "SCENE_SPATIAL_CONTRACT_MODEL",
    "MODEL_NAME", "SUPERPOWER_MODEL",
})
# Written into the rendered env file so the running API knows what it loaded.
RUNNING_PROFILE_ENV = "DRAMACLAW_MODEL_PROFILE"
_NAME_RE = re.compile(r"[a-z0-9][a-z0-9-]{0,39}")


class ProfileError(ValueError):
    """A profile request that cannot be honoured. ``code`` is stable for the UI."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


@dataclass(frozen=True)
class Profile:
    name: str
    builtin: bool
    base: str
    models: dict[str, str]


def store_dir() -> Path:
    from novelvideo import config

    return Path(config.STATE_DIR) / "local" / "model_profiles"


def restart_marker() -> Path:
    """Present when the API exited because it wants to be started again."""
    return store_dir() / "restart-requested"


def _check_name(name: str) -> str:
    # The name becomes a file name, so nothing but this alphabet is accepted.
    if not _NAME_RE.fullmatch(name or ""):
        raise ProfileError("invalid_name", "Use 1-40 lowercase letters, digits or hyphens.")
    return name


def builtin_names() -> list[str]:
    return sorted(path.stem for path in BUILTIN_DIR.glob("*.env") if _NAME_RE.fullmatch(path.stem))


def _builtin_models(name: str) -> dict[str, str]:
    values = dotenv_values(BUILTIN_DIR / f"{name}.env")
    return {key: value for key, value in values.items() if value in ALLOWED_MODELS}


def _validate_models(base: str, models: dict[str, str]) -> None:
    editable = _builtin_models(base)
    for task, model in models.items():
        if task not in editable:
            raise ProfileError("unknown_task", f"{task} is not a model setting of this profile.")
        if model not in ALLOWED_MODELS:
            raise ProfileError("unknown_model", f"{task}: model must be one of {', '.join(ALLOWED_MODELS)}.")
        if task in VISION_TASKS and model not in VISION_MODELS:
            raise ProfileError(
                "needs_vision", f"{task} sends images, so it must use one of {', '.join(VISION_MODELS)}."
            )
        if task in GATEWAY_ONLY_TASKS and model in CLAUDE_MODELS:
            raise ProfileError("gateway_only", f"{task} only runs on DeepSeek.")


def load_profile(name: str) -> Profile:
    _check_name(name)
    if name in builtin_names():
        return Profile(name, True, name, _builtin_models(name))
    path = store_dir() / f"{name}.json"
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        base, overrides = str(data["base"]), dict(data["models"])
    except FileNotFoundError:
        raise ProfileError("not_found", f"Profile {name} does not exist.") from None
    except (OSError, ValueError, KeyError, TypeError):
        raise ProfileError("corrupt", f"Profile {name} cannot be read.") from None
    if base not in builtin_names():
        raise ProfileError("corrupt", f"Profile {name} is based on a missing profile.")
    _validate_models(base, overrides)
    return Profile(name, False, base, {**_builtin_models(base), **overrides})


def list_profiles() -> list[Profile]:
    names = builtin_names()
    if store_dir().is_dir():
        names += sorted(p.stem for p in store_dir().glob("*.json") if p.stem not in names)
    profiles = []
    for name in names:
        try:
            profiles.append(load_profile(name))
        except ProfileError:
            continue  # a damaged user file must not hide the others
    return profiles


def save_profile(name: str, base: str, models: dict[str, str]) -> Profile:
    _check_name(name)
    if name in builtin_names():
        raise ProfileError("read_only", "Built-in profiles cannot be changed. Save under a new name.")
    if base not in builtin_names():
        raise ProfileError("not_found", f"Base profile {base} does not exist.")
    _validate_models(base, models)
    defaults = _builtin_models(base)
    # Only differences are stored, so a later change to the base still applies.
    overrides = {task: model for task, model in models.items() if defaults[task] != model}
    store_dir().mkdir(parents=True, exist_ok=True)
    temporary = store_dir() / f".{name}.json.tmp"
    temporary.write_text(json.dumps({"base": base, "models": overrides}, indent=2), encoding="utf-8")
    temporary.replace(store_dir() / f"{name}.json")
    return load_profile(name)


def active_name() -> str:
    """The profile the next API start uses; the default when the choice is unusable."""
    try:
        name = (store_dir() / "active").read_text(encoding="utf-8").strip()
        return load_profile(name).name
    except (OSError, ProfileError):
        return DEFAULT_PROFILE


def set_active(name: str) -> None:
    load_profile(name)
    store_dir().mkdir(parents=True, exist_ok=True)
    (store_dir() / "active").write_text(name + "\n", encoding="utf-8")


def delete_profile(name: str, *, in_use: tuple[str, ...] = ()) -> None:
    profile = load_profile(name)
    if profile.builtin:
        raise ProfileError("read_only", "Built-in profiles cannot be deleted.")
    if name == active_name() or name in in_use:
        raise ProfileError("in_use", "Switch to another profile before deleting this one.")
    (store_dir() / f"{name}.json").unlink()


def render(name: str) -> str:
    """The base env file with this profile's model choices put in place."""
    profile = load_profile(name)
    lines = []
    for line in (BUILTIN_DIR / f"{profile.base}.env").read_text(encoding="utf-8").splitlines():
        key = line.split("=", 1)[0]
        lines.append(f"{key}={profile.models[key]}" if "=" in line and key in profile.models else line)
    lines.append(f"{RUNNING_PROFILE_ENV}={profile.name}")
    return "\n".join(lines) + "\n"


def render_active_file() -> Path:
    store_dir().mkdir(parents=True, exist_ok=True)
    target = store_dir() / "active.env"
    target.write_text(render(active_name()), encoding="utf-8")
    return target


def main(argv: list[str]) -> None:
    from novelvideo import env  # noqa: F401  (NOVELVIDEO_STATE_DIR may come from .env, as for the API)

    if argv == ["render"]:
        print(render_active_file())
    elif argv == ["marker"]:
        print(restart_marker())
    else:
        sys.exit("usage: python -m novelvideo.model_profiles render|marker")


if __name__ == "__main__":
    main(sys.argv[1:])
