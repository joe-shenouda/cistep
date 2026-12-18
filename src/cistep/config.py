"""Zero-dependency TOML configuration loader for .cistep.toml (Python 3.10+)."""
from __future__ import annotations

import ast
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

try:
    import tomllib  # Python 3.11+
except ModuleNotFoundError:  # Python 3.10 fallback
    tomllib = None  # type: ignore[assignment]

DEFAULT_RUNNER_IMAGES: dict[str, str] = {
    "ubuntu-latest": "ubuntu:24.04",
    "ubuntu-24.04": "ubuntu:24.04",
    "ubuntu-22.04": "ubuntu:22.04",
    "debian-latest": "debian:bookworm",
}

_TABLE_RE = re.compile(r"^\[([A-Za-z0-9_.-]+)\]\s*(?:#.*)?$")


@dataclass(frozen=True)
class CistepConfig:
    workspace_root: Path
    engine: str = "auto"  # "auto" | "docker" | "podman" | "local"
    default_image: str = "ubuntu:24.04"
    runner_images: dict[str, str] = field(default_factory=lambda: dict(DEFAULT_RUNNER_IMAGES))
    secrets_file: str = ".cistep.secrets"
    step_timeout_seconds: int = 300
    snapshot_prefix: str = "cistep-snap"
    use_cache: bool = True
    config_file: Path | None = None


def _strip_comment(val: str) -> str:
    q, esc = None, False
    for i, ch in enumerate(val):
        if esc:
            esc = False
            continue
        if ch == "\\" and q == '"':
            esc = True
            continue
        if ch in ('"', "'"):
            q = ch if q is None else (None if q == ch else q)
        elif ch == "#" and q is None:
            return val[:i].strip()
    return val.strip()


def _parse_toml_fallback(text: str) -> dict[str, Any]:
    """Parse the TOML subset cistep needs (tables, strings, ints, bools, lists) on Python 3.10."""
    data: dict[str, Any] = {}
    cur = data
    for raw_line in text.splitlines():
        raw = raw_line.strip()
        if not raw or raw.startswith("#"):
            continue
        m = _TABLE_RE.match(raw)
        if m:
            node = data
            for part in m.group(1).split("."):
                node = node.setdefault(part, {})
            cur = node
            continue
        if "=" not in raw:
            continue
        k, v = raw.split("=", 1)
        k, v = k.strip().strip('"').strip("'"), _strip_comment(v.strip())
        if v in ("true", "false"):
            cur[k] = v == "true"
        elif re.fullmatch(r"-?\d+", v):
            cur[k] = int(v)
        else:
            try:
                cur[k] = ast.literal_eval(v)
            except Exception:
                cur[k] = v.strip('"').strip("'")
    return data


def load_config(workspace_root: Path | None = None) -> CistepConfig:
    root = (workspace_root or Path.cwd()).resolve()
    cfg_path = root / ".cistep.toml"
    if not cfg_path.is_file():
        return CistepConfig(workspace_root=root)
    text = cfg_path.read_text(encoding="utf-8")
    raw = tomllib.loads(text) if tomllib is not None else _parse_toml_fallback(text)
    rt = raw.get("runtime", {})
    imgs = dict(DEFAULT_RUNNER_IMAGES)
    if isinstance(raw.get("images"), dict):
        imgs.update({str(k): str(v) for k, v in raw["images"].items()})
    return CistepConfig(
        workspace_root=root,
        engine=str(rt.get("engine", "auto")).lower(),
        default_image=str(rt.get("default_image", "ubuntu:24.04")),
        runner_images=imgs,
        secrets_file=str(rt.get("secrets_file", ".cistep.secrets")),
        step_timeout_seconds=max(5, int(rt.get("step_timeout_seconds", 300))),
        snapshot_prefix=str(rt.get("snapshot_prefix", "cistep-snap")),
        use_cache=bool(rt.get("use_cache", True)),
        config_file=cfg_path,
    )
