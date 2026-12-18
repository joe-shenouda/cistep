"""Zero-dependency line-aware GitHub Actions YAML workflow parser."""
from __future__ import annotations

import re
from pathlib import Path

from cistep.models import JobSpec, RunBlockSpan, StepSpec, WorkflowSpec


def _indent(line: str) -> int:
    return len(line) - len(line.lstrip(" "))


def _unquote(val: str) -> str:
    v = val.strip()
    return v[1:-1] if len(v) >= 2 and v[0] == v[-1] and v[0] in ('"', "'") else v


def _consume_block_scalar(lines: list[str], start_idx: int, parent_indent: int, style: str) -> tuple[str, int]:
    """Read a `|` / `>` block scalar body; returns (text, 0-based index of its last line)."""
    block_lines: list[str] = []
    block_indent: int | None = None
    idx, last_idx = start_idx, start_idx - 1
    while idx < len(lines):
        raw = lines[idx]
        if not raw.strip():
            block_lines.append("")
            idx += 1
            continue
        ind = _indent(raw)
        if ind <= parent_indent:
            break
        if block_indent is None:
            block_indent = ind
        block_lines.append(raw[block_indent:] if len(raw) >= block_indent else "")
        last_idx = idx
        idx += 1
    while block_lines and block_lines[-1] == "":
        block_lines.pop()
    if style.startswith(">"):
        text = " ".join(p.strip() for p in block_lines if p.strip())
    else:
        text = "\n".join(block_lines)
    return text, max(start_idx - 1, last_idx)


def _parse_kv_mapping(lines: list[str], start_idx: int, parent_indent: int) -> tuple[dict[str, str], int]:
    mapping: dict[str, str] = {}
    idx = start_idx
    while idx < len(lines):
        raw = lines[idx]
        s = raw.strip()
        if not s or s.startswith("#"):
            idx += 1
            continue
        if _indent(raw) <= parent_indent:
            break
        if ":" in s and not s.startswith("- "):
            k, v = s.split(":", 1)
            mapping[k.strip()] = _unquote(v)
        idx += 1
    return mapping, idx


def parse_workflow_text(path: Path, text: str) -> WorkflowSpec:
    """Parse a GitHub Actions workflow while tracking exact 1-based line spans for `run:` blocks."""
    lines = text.splitlines()
    wf_name, wf_env, jobs = path.stem, {}, {}
    idx, n = 0, len(lines)
    while idx < n:
        raw = lines[idx]
        s = raw.strip()
        if not s or s.startswith("#"):
            idx += 1
            continue
        ind = _indent(raw)
        if ind == 0 and s.startswith("name:"):
            wf_name = _unquote(s.split(":", 1)[1])
            idx += 1
            continue
        if ind == 0 and s == "env:":
            wf_env, idx = _parse_kv_mapping(lines, idx + 1, 0)
            continue
        if ind == 0 and s == "jobs:":
            idx += 1
            while idx < n:
                jraw = lines[idx]
                jstr = jraw.strip()
                if not jstr or jstr.startswith("#"):
                    idx += 1
                    continue
                jind = _indent(jraw)
                if jind == 0:
                    break
                mj = re.match(r"^([A-Za-z0-9_-]+):\s*(?:#.*)?$", jstr)
                if not mj:
                    idx += 1
                    continue
                job_id = mj.group(1)
                jname, runs_on, container_img, jwd = job_id, "ubuntu-latest", "", ""
                jenv, steps = {}, []
                idx += 1
                while idx < n:
                    sraw = lines[idx]
                    sstr = sraw.strip()
                    if not sstr or sstr.startswith("#"):
                        idx += 1
                        continue
                    sind = _indent(sraw)
                    if sind <= jind:
                        break
                    if sstr.startswith("name:"):
                        jname = _unquote(sstr.split(":", 1)[1])
                        idx += 1
                    elif sstr.startswith("runs-on:"):
                        runs_on = _unquote(sstr.split(":", 1)[1])
                        idx += 1
                    elif sstr.startswith("container:"):
                        v = _unquote(sstr.split(":", 1)[1])
                        if v:
                            container_img = v
                            idx += 1
                        else:
                            cm, idx = _parse_kv_mapping(lines, idx + 1, sind)
                            container_img = cm.get("image", "")
                    elif sstr == "env:":
                        jenv, idx = _parse_kv_mapping(lines, idx + 1, sind)
                    elif sstr == "defaults:":
                        idx += 1
                        while idx < n:
                            dr = lines[idx]
                            ds = dr.strip()
                            if not ds or ds.startswith("#"):
                                idx += 1
                                continue
                            if _indent(dr) <= sind:
                                break
                            if ds.startswith("working-directory:"):
                                jwd = _unquote(ds.split(":", 1)[1])
                            idx += 1
                    elif sstr == "steps:":
                        steps, idx = _parse_steps(lines, idx + 1, sind)
                    else:
                        idx += 1
                jobs[job_id] = JobSpec(job_id, jname, runs_on, container_img, jwd, jenv, tuple(steps))
            continue
        idx += 1
    return WorkflowSpec(path=path, name=wf_name, env=wf_env, jobs=jobs)


def _parse_steps(lines: list[str], start_idx: int, steps_indent: int) -> tuple[list[StepSpec], int]:
    steps: list[StepSpec] = []
    idx, n = start_idx, len(lines)
    cur: dict[str, object] | None = None
    item_indent: int | None = None

    def _flush() -> None:
        nonlocal cur
        if cur is None:
            return
        num = len(steps) + 1
        first_run = str(cur.get("run") or "").strip().splitlines()
        name = str(cur.get("name") or cur.get("uses") or (first_run[0][:48] if first_run else f"Step {num}"))
        steps.append(
            StepSpec(
                index=num,
                name=name,
                step_id=str(cur.get("id") or ""),
                uses=str(cur.get("uses") or ""),
                run=str(cur.get("run") or ""),
                shell=str(cur.get("shell") or "bash"),
                working_directory=str(cur.get("working-directory") or ""),
                if_expr=str(cur.get("if") or ""),
                continue_on_error=str(cur.get("continue-on-error") or "").lower() == "true",
                env=dict(cur.get("env") or {}),  # type: ignore[arg-type]
                with_args=dict(cur.get("with") or {}),  # type: ignore[arg-type]
                run_span=cur.get("run_span"),  # type: ignore[arg-type]
            )
        )
        cur = None

    while idx < n:
        raw = lines[idx]
        s = raw.strip()
        if not s or s.startswith("#"):
            idx += 1
            continue
        ind = _indent(raw)
        if ind <= steps_indent:
            break
        is_dash = s.startswith("- ")
        if is_dash and (item_indent is None or ind == item_indent):
            _flush()
            item_indent = ind
            cur = {"env": {}, "with": {}}
            key_ind = ind + 2
            kv = s[2:].strip()
        elif cur is not None:
            key_ind = ind
            kv = s
        else:
            idx += 1
            continue
        if ":" not in kv:
            idx += 1
            continue
        key, val_raw = kv.split(":", 1)
        key, val_clean = key.strip(), val_raw.strip()
        if key == "run":
            start_1 = idx + 1
            if val_clean in ("|", "|-", "|+", ">", ">-", ">+"):
                body, last_0 = _consume_block_scalar(lines, idx + 1, key_ind, val_clean)
                cur["run"] = body
                cur["run_span"] = RunBlockSpan(start_1, last_0 + 1, ind if is_dash else key_ind, is_dash, True)
                idx = last_0 + 1
            else:
                cur["run"] = _unquote(val_clean)
                cur["run_span"] = RunBlockSpan(start_1, start_1, ind if is_dash else key_ind, is_dash, False)
                idx += 1
        elif key in ("env", "with") and not val_clean:
            cur[key], idx = _parse_kv_mapping(lines, idx + 1, key_ind)
        else:
            cur[key] = _unquote(val_clean)
            idx += 1
    _flush()
    return steps, idx


def discover_workflows(workspace_root: Path) -> list[WorkflowSpec]:
    wf_dir = workspace_root / ".github" / "workflows"
    if not wf_dir.is_dir():
        return []
    return [
        parse_workflow_text(p, p.read_text(encoding="utf-8"))
        for p in sorted(wf_dir.iterdir())
        if p.is_file() and p.suffix.lower() in (".yml", ".yaml")
    ]
