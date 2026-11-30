"""Load and save config.yaml.

config.example.yaml holds the defaults. Any setting missing from config.yaml is filled
in from the example, so older config files keep working after an update.
"""
import copy
import shutil
from typing import Any

import yaml

from . import paths


def _deep_merge(defaults: dict, user: dict) -> dict:
    """Return defaults overridden by user values (nested dicts are merged, not replaced)."""
    result = copy.deepcopy(defaults)
    for key, value in (user or {}).items():
        if isinstance(value, dict) and isinstance(result.get(key), dict):
            result[key] = _deep_merge(result[key], value)
        else:
            result[key] = value
    return result


def _read_yaml(path) -> dict:
    with open(path, encoding="utf-8") as f:
        data = yaml.safe_load(f) or {}
    if not isinstance(data, dict):
        raise ValueError(f"{path.name} should contain settings (key: value), not a list or text.")
    return data


def ensure_config_file() -> None:
    """Create config.yaml from the example on first run."""
    if paths.CONFIG_PATH.exists():
        return
    paths.CONFIG_PATH.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(paths.CONFIG_TEMPLATE, paths.CONFIG_PATH)
    if paths.DEMO:
        # Demo mode works without internet or AI
        cfg = _read_yaml(paths.CONFIG_PATH)
        cfg["ai"]["provider"] = "demo"
        save_config(cfg)


def load_config() -> dict[str, Any]:
    ensure_config_file()
    defaults = _read_yaml(paths.CONFIG_TEMPLATE)
    try:
        user = _read_yaml(paths.CONFIG_PATH)
    except yaml.YAMLError as e:
        raise ValueError(f"config.yaml has a formatting mistake: {e}") from e
    return _deep_merge(defaults, user)


def save_config(cfg: dict) -> None:
    # Note: saving rewrites the file, so comments in config.yaml are not kept.
    with open(paths.CONFIG_PATH, "w", encoding="utf-8") as f:
        yaml.safe_dump(cfg, f, sort_keys=False, allow_unicode=True)
