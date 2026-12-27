"""Interactive step-breakpoint, live-edit, replay, and YAML-patching debugger loop."""
from __future__ import annotations

import os
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from typing import Callable, TextIO

from cistep.config import CistepConfig
from cistep.expressions import build_context, load_secrets_file, mask_secrets, resolve_expressions
from cistep.models import JobSpec, StepResult, WorkflowSpec
from cistep.runtime import SnapshotRuntime
from cistep.yaml_patcher import apply_patch, build_patch_proposal

PromptFn = Callable[[str], str]


@dataclass
class DebugSummary:
    workflow_name: str
    job_id: str
    results: list[StepResult]
    patches_applied: int
    all_passed: bool


def _edit_command_in_editor(initial_cmd: str) -> str:
    editor = os.environ.get("EDITOR") or os.environ.get("VISUAL")
    if not editor:
        return initial_cmd
    with tempfile.NamedTemporaryFile("w+", suffix=".sh", delete=False, encoding="utf-8") as tf:
        tf.write(initial_cmd + ("\n" if not initial_cmd.endswith("\n") else ""))
        tmp_path = tf.name
    try:
        subprocess.run([*editor.split(), tmp_path], check=False)
        with open(tmp_path, "r", encoding="utf-8") as fh:
            return fh.read().strip("\n")
    finally:
        if os.path.exists(tmp_path):
            os.unlink(tmp_path)


class StepDebugger:
    def __init__(
        self,
        config: CistepConfig,
        runtime: SnapshotRuntime,
        *,
        out: TextIO = sys.stdout,
        prompt_fn: PromptFn | None = None,
        editor_fn: Callable[[str], str] = _edit_command_in_editor,
    ) -> None:
        self.config, self.runtime, self.out = config, runtime, out
        self.prompt_fn, self.editor_fn = prompt_fn or input, editor_fn

    def _emit(self, msg: str) -> None:
        self.out.write(msg + "\n")
        self.out.flush()

    def run_job(
        self,
        workflow: WorkflowSpec,
        job: JobSpec,
        *,
        break_at: int | None = None,
        use_cache: bool = True,
        interactive: bool = True,
        matrix: dict[str, str] | None = None,
    ) -> DebugSummary:
        secrets = load_secrets_file(self.config.workspace_root / self.config.secrets_file)
        wf_slug = "".join(c if c.isalnum() else "-" for c in workflow.path.stem.lower()).strip("-") or "wf"
        matrix_tag = f" | Matrix: {', '.join(f'{k}={v}' for k, v in sorted((matrix or {}).items()))}" if matrix else ""
        self._emit(f"[cistep] Workflow: {workflow.name} | Job: {job.job_id} | Engine: {self.runtime.engine}{matrix_tag}")
        current_snap = self.runtime.create_base_workspace_snapshot(job, wf_slug)
        results: list[StepResult] = []
        patches_applied = 0
        all_passed = True
        dynamic_env: dict[str, str] = {}
        dynamic_paths: list[str] = []
        steps_outputs: dict[str, dict[str, str]] = {}

        def _record_step_state(step_id: str, step_res: StepResult) -> None:
            if step_res.exported_env:
                dynamic_env.update(step_res.exported_env)
            if step_res.added_paths:
                for p in reversed(step_res.added_paths):
                    if p not in dynamic_paths:
                        dynamic_paths.insert(0, p)
            if step_id and step_res.step_outputs:
                steps_outputs.setdefault(step_id, {}).update(step_res.step_outputs)

        for step in job.steps:
            merged_env = {**workflow.env, **job.env, **dynamic_env, **step.env}
            if dynamic_paths:
                base_path = merged_env.get("PATH") or os.environ.get("PATH", "")
                merged_env["PATH"] = os.pathsep.join([*dynamic_paths, *([base_path] if base_path else [])])
            ctx = build_context(
                workspace_root=self.config.workspace_root,
                env=merged_env,
                secrets=secrets,
                matrix=matrix,
                steps_outputs=steps_outputs,
            )
            resolved_env = {k: resolve_expressions(v, ctx) for k, v in merged_env.items()}
            active_cmd = resolve_expressions(step.run, ctx) if step.run else ""
            raw_edited_run = step.run
            wd = step.working_directory or job.working_directory

            if interactive and break_at == step.index:
                self._emit(f"\n[BREAKPOINT] Paused before Step {step.index}: {step.name}")
                action = self.prompt_fn("Breakpoint [c]ontinue / [e]dit / [s]hell / [q]uit > ").strip().lower()
                if action == "q":
                    all_passed = False
                    break
                if action == "s":
                    self.runtime.open_interactive_shell(current_snap, resolved_env)
                elif action == "e" and step.run_span is not None:
                    raw_edited_run = self.editor_fn(raw_edited_run)
                    active_cmd = resolve_expressions(raw_edited_run, ctx)

            while True:
                res = self.runtime.execute_step(
                    step=step,
                    command=active_cmd,
                    pre_snapshot=current_snap,
                    workflow_slug=wf_slug,
                    job_id=job.job_id,
                    env=resolved_env,
                    working_directory=wd,
                    use_cache=use_cache and (raw_edited_run == step.run),
                )
                tag = "CACHE" if res.cached else ("PASS" if res.ok else f"FAIL({res.exit_code})")
                self._emit(f"  [{tag:7s}] Step {step.index}/{len(job.steps)}: {step.name} ({res.duration_ms} ms)")

                if res.ok:
                    results.append(res)
                    _record_step_state(step.step_id, res)
                    current_snap = res.post_snapshot
                    if raw_edited_run != step.run and step.run_span is not None and interactive:
                        prop = build_patch_proposal(workflow.path, step, raw_edited_run)
                        self._emit("\nStep passed after live edit! Proposed YAML patch:\n" + prop.unified_diff)
                        if self.prompt_fn("Apply fix to workflow YAML? [a]pply / [k]eep > ").strip().lower() in ("a", "y", "yes"):
                            apply_patch(prop)
                            patches_applied += 1
                            self._emit(f"[cistep] Patched {workflow.path}")
                    break

                if res.stdout.strip():
                    self._emit("  --- stdout ---\n" + mask_secrets(res.stdout.strip()[-1200:], secrets))
                if res.stderr.strip():
                    self._emit("  --- stderr ---\n" + mask_secrets(res.stderr.strip()[-1200:], secrets))
                if step.continue_on_error:
                    results.append(res)
                    _record_step_state(step.step_id, res)
                    break
                if not interactive:
                    results.append(res)
                    return DebugSummary(workflow.name, job.job_id, results, patches_applied, False)

                self._emit(f"\n[FROZEN] Step {step.index} failed. Pre-step snapshot preserved: {current_snap}")
                choice = self.prompt_fn("[r]etry / [e]dit / [s]hell / [f]iles / [d]iff / [c]ontinue / [q]uit > ").strip().lower()
                if choice == "r":
                    continue
                if choice == "e":
                    if step.run_span is None:
                        self._emit("  Cannot edit a `uses:` step inline.")
                        continue
                    edited = self.editor_fn(raw_edited_run)
                    if edited == raw_edited_run:
                        inline = self.prompt_fn("Replacement command > ").strip()
                        if inline:
                            edited = inline
                    raw_edited_run = edited
                    active_cmd = resolve_expressions(raw_edited_run, ctx)
                    continue
                if choice == "s":
                    self.runtime.open_interactive_shell(current_snap, resolved_env)
                    continue
                if choice == "f":
                    if self.runtime.engine == "local":
                        self._emit("  [cistep] Container filesystem diff ([f]iles) requires docker or podman engine (unavailable in local mode).")
                    elif not res.changed_files:
                        self._emit("  (No filesystem changes detected in failed container.)")
                    else:
                        cap = 80
                        self._emit("  --- changed container files ---")
                        for line in res.changed_files[:cap]:
                            self._emit(f"  {line}")
                        if len(res.changed_files) > cap:
                            self._emit(f"  ... (+{len(res.changed_files) - cap} more entries)")
                    continue
                if choice == "d" and step.run_span is not None:
                    self._emit(build_patch_proposal(workflow.path, step, raw_edited_run).unified_diff or "(No edits yet)")
                    continue
                if choice == "c":
                    results.append(res)
                    all_passed = False
                    break
                if choice == "q":
                    results.append(res)
                    return DebugSummary(workflow.name, job.job_id, results, patches_applied, False)

        return DebugSummary(workflow.name, job.job_id, results, patches_applied, all_passed)
