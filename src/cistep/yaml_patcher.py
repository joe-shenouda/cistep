"""Lossless line-span YAML patcher: updates only the edited step's `run:` block."""
from __future__ import annotations

import difflib
from pathlib import Path

from cistep.models import PatchProposal, StepSpec


def format_run_block(new_run: str, *, key_indent: int, is_list_item: bool) -> list[str]:
    prefix = (" " * key_indent) + ("- run:" if is_list_item else "run:")
    body_indent = " " * (key_indent + (4 if is_list_item else 2))
    cleaned = new_run.strip("\n")
    if "\n" not in cleaned and not any(ch in cleaned for ch in (": ", "#", "{", "}", "[", "]", "'", '"')):
        return [f"{prefix} {cleaned}"]
    return [f"{prefix} |", *[f"{body_indent}{line}" if line.strip() else "" for line in cleaned.splitlines()]]


def build_patch_proposal(workflow_path: Path, step: StepSpec, new_run: str) -> PatchProposal:
    if step.run_span is None:
        raise ValueError(f"Step {step.index} ({step.name}) has no editable `run:` block.")
    raw = workflow_path.read_bytes()
    eol = "\r\n" if b"\r\n" in raw else "\n"
    orig = raw.decode("utf-8")
    lines = orig.splitlines()
    span = step.run_span
    rep = format_run_block(new_run, key_indent=span.key_indent, is_list_item=span.is_list_item)
    updated = eol.join(lines[: span.start_line - 1] + rep + lines[span.end_line :]) + (eol if orig.endswith("\n") else "")
    diff = "".join(
        difflib.unified_diff(
            orig.splitlines(keepends=True),
            updated.splitlines(keepends=True),
            fromfile=f"a/{workflow_path.name}",
            tofile=f"b/{workflow_path.name}",
        )
    )
    return PatchProposal(workflow_path, step.index, step.name, step.run, new_run, diff, updated)


def apply_patch(proposal: PatchProposal) -> Path:
    tmp = proposal.workflow_path.with_suffix(proposal.workflow_path.suffix + ".cistep.tmp")
    tmp.write_bytes(proposal.updated_content.encode("utf-8"))
    tmp.replace(proposal.workflow_path)
    return proposal.workflow_path
