"""GitHub Actions ${{ ... }} expression resolver and secret redaction engine."""
from __future__ import annotations

import os
import re
from pathlib import Path

EXPR_RE = re.compile(r"\$\{\{\s*([^}]+?)\s*\}\}")


def load_secrets_file(path: Path) -> dict[str, str]:
    if not path.is_file():
        return {}
    out: dict[str, str] = {}
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        s = line.strip()
        if s and not s.startswith("#") and "=" in s:
            k, v = s.split("=", 1)
            out[k.strip()] = v.strip().strip('"').strip("'")
    return out


from typing import Any


def build_context(
    *,
    workspace_root: Path,
    env: dict[str, str],
    secrets: dict[str, str],
    matrix: dict[str, str] | None = None,
    steps_outputs: dict[str, dict[str, str]] | None = None,
    runner_os: str = "Linux",
) -> dict[str, Any]:
    steps_ctx = {
        sid: {"outputs": dict(outputs)}
        for sid, outputs in (steps_outputs or {}).items()
    }
    return {
        "env": dict(env),
        "secrets": dict(secrets),
        "matrix": dict(matrix or {}),
        "steps": steps_ctx,
        "runner": {"os": runner_os, "temp": "/tmp", "tool_cache": "/opt/hostedtoolcache"},
        "github": {
            "workspace": "/github/workspace",
            "repository": workspace_root.name,
            "ref_name": os.environ.get("GITHUB_REF_NAME", "main"),
            "sha": os.environ.get("GITHUB_SHA", "0" * 40),
            "event_name": "push",
        },
    }


def resolve_expressions(text: str, ctx: dict[str, Any]) -> str:
    if "${{" not in text:
        return text

    def _sub(match: re.Match[str]) -> str:
        expr = match.group(1).strip()
        parts = [p.strip() for p in expr.split(".")]
        if len(parts) >= 2:
            ns = parts[0].lower()
            cur: Any = ctx.get(ns)
            if ns == "steps" and len(parts) == 4 and parts[2].lower() == "outputs":
                if isinstance(cur, dict):
                    step_entry = cur.get(parts[1])
                    if isinstance(step_entry, dict):
                        outs = step_entry.get("outputs")
                        if isinstance(outs, dict) and parts[3] in outs:
                            return str(outs[parts[3]])
                return ""
            rest = ".".join(parts[1:])
            if isinstance(cur, dict) and rest in cur:
                return str(cur[rest])
            for part in parts[1:]:
                if isinstance(cur, dict) and part in cur:
                    cur = cur[part]
                else:
                    return ""
            if isinstance(cur, (str, int, float, bool)):
                return str(cur)
        return ""

    return EXPR_RE.sub(_sub, text)


def mask_secrets(text: str, secrets: dict[str, str]) -> str:
    out = text
    for val in sorted(secrets.values(), key=len, reverse=True):
        if len(val) >= 4 and val in out:
            out = out.replace(val, "***")
    return out
