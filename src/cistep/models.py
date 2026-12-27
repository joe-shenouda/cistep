"""Typed immutable data models for workflows, line-mapped steps, snapshots, and debug results."""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any


@dataclass(frozen=True)
class RunBlockSpan:
    start_line: int   # 1-based inclusive line of `run:` key
    end_line: int     # 1-based inclusive last line of `run:` value
    key_indent: int   # Leading spaces before `run:` (or `- run:`)
    is_list_item: bool
    is_multiline: bool


@dataclass(frozen=True)
class StepSpec:
    index: int
    name: str
    step_id: str = ""
    uses: str = ""
    run: str = ""
    shell: str = "bash"
    working_directory: str = ""
    if_expr: str = ""
    continue_on_error: bool = False
    env: dict[str, str] = field(default_factory=dict)
    with_args: dict[str, str] = field(default_factory=dict)
    run_span: RunBlockSpan | None = None


@dataclass(frozen=True)
class JobSpec:
    job_id: str
    name: str
    runs_on: str
    container_image: str = ""
    working_directory: str = ""
    env: dict[str, str] = field(default_factory=dict)
    steps: tuple[StepSpec, ...] = ()
    matrix: dict[str, tuple[str, ...]] = field(default_factory=dict)
    matrix_include: tuple[dict[str, str], ...] = ()
    matrix_exclude: tuple[dict[str, str], ...] = ()


@dataclass(frozen=True)
class WorkflowSpec:
    path: Path
    name: str
    env: dict[str, str] = field(default_factory=dict)
    jobs: dict[str, JobSpec] = field(default_factory=dict)


@dataclass(frozen=True)
class StepResult:
    step_index: int
    step_name: str
    command: str
    exit_code: int
    stdout: str
    stderr: str
    duration_ms: int
    cached: bool
    pre_snapshot: str
    post_snapshot: str
    cache_key: str
    exported_env: dict[str, str] = field(default_factory=dict)
    added_paths: tuple[str, ...] = ()
    step_outputs: dict[str, str] = field(default_factory=dict)
    changed_files: tuple[str, ...] = ()

    @property
    def ok(self) -> bool:
        return self.exit_code == 0

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class PatchProposal:
    workflow_path: Path
    step_index: int
    step_name: str
    original_run: str
    new_run: str
    unified_diff: str
    updated_content: str
