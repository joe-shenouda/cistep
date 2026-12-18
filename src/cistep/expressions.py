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


def build_context(
    *,
    workspace_root: Path,
    env: dict[str, str],
    secrets: dict[str, str],
    matrix: dict[str, str] | None = None,
    runner_os: str = "Linux",
) -> dict[str, dict[str, str]]:
    return {
        "env": dict(env),
        "secrets": dict(secrets),
        "matrix": dict(matrix or {}),
        "runner": {"os": runner_os, "temp": "/tmp", "tool_cache": "/opt/hostedtoolcache"},
        "github": {
            "workspace": "/github/workspace",
            "repository": workspace_root.name,
            "ref_name": os.environ.get("GITHUB_REF_NAME", "main"),
            "sha": os.environ.get("GITHUB_SHA", "0" * 40),
            "event_name": "push",
        },
    }


def resolve_expressions(text: str, ctx: dict[str, dict[str, str]]) -> str:
    if "${{" not in text:
        return text

    def _sub(match: re.Match[str]) -> str:
        expr = match.group(1).strip()
        if "." in expr:
            ns, key = expr.split(".", 1)
            bucket = ctx.get(ns.strip().lower())
            if isinstance(bucket, dict) and key.strip() in bucket:
                return str(bucket[key.strip()])
        return ""

    return EXPR_RE.sub(_sub, text)


def mask_secrets(text: str, secrets: dict[str, str]) -> str:
    out = text
    for val in sorted(secrets.values(), key=len, reverse=True):
        if len(val) >= 4 and val in out:
            out = out.replace(val, "***")
    return out
