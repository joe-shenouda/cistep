"""Container snapshot engine (Docker / Podman) with content-addressed step caching + local mode."""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import time
import uuid
from pathlib import Path
from typing import Callable

from cistep.config import CistepConfig
from cistep.models import JobSpec, StepResult, StepSpec

RunCmdFn = Callable[..., subprocess.CompletedProcess[str]]


class RuntimeErrorCistep(RuntimeError):
    pass


def detect_engine(preferred: str = "auto") -> str:
    if preferred in ("docker", "podman", "local"):
        return preferred
    for candidate in ("docker", "podman"):
        if shutil.which(candidate):
            return candidate
    return "local"


def find_posix_shell() -> str | None:
    """Locate a usable POSIX shell for local mode.

    On Windows, `shutil.which("bash")` can return the WindowsApps WSL stub,
    which fails when WSL is not installed. Skip that stub and prefer the
    bash/sh shipped with Git for Windows.
    """
    candidates: list[str] = []
    for name in ("bash", "sh"):
        found = shutil.which(name)
        if found and "windowsapps" not in found.lower():
            candidates.append(found)
    if os.name == "nt":
        for env_var in ("ProgramFiles", "ProgramFiles(x86)"):
            base = os.environ.get(env_var)
            if not base:
                continue
            for rel in (("Git", "bin", "bash.exe"), ("Git", "usr", "bin", "sh.exe")):
                cand = Path(base).joinpath(*rel)
                if cand.is_file():
                    candidates.append(str(cand))
    return candidates[0] if candidates else None


def _local_shell_command(command: str) -> list[str]:
    shell = find_posix_shell()
    if shell:
        if Path(shell).name.lower().startswith("bash"):
            return [shell, "-eo", "pipefail", "-c", command]
        return [shell, "-e", "-c", command]
    if os.name == "nt":
        return [os.environ.get("COMSPEC", "cmd.exe"), "/d", "/s", "/c", command]
    return ["/bin/sh", "-e", "-c", command]


def _timeout_result(
    step: StepSpec, command: str, pre_snapshot: str, cache_key: str, timeout_seconds: int, exc: subprocess.TimeoutExpired, dur_ms: int
) -> StepResult:
    out = exc.stdout.decode("utf-8", "replace") if isinstance(exc.stdout, bytes) else (exc.stdout or "")
    err = exc.stderr.decode("utf-8", "replace") if isinstance(exc.stderr, bytes) else (exc.stderr or "")
    err = (err + f"\n[cistep] Step timed out after {timeout_seconds}s").strip()
    return StepResult(step.index, step.name, command, 124, out, err, dur_ms, False, pre_snapshot, pre_snapshot, cache_key)


def compute_step_cache_key(*, pre_snapshot: str, command: str, uses: str, working_directory: str, env: dict[str, str]) -> str:
    payload = json.dumps(
        {"pre": pre_snapshot, "run": command, "uses": uses, "wd": working_directory, "env": sorted(env.items())},
        sort_keys=True,
        separators=(",", ":"),
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:16]


class SnapshotRuntime:
    def __init__(self, config: CistepConfig, *, engine: str | None = None, run_cmd: RunCmdFn = subprocess.run) -> None:
        self.config = config
        self.engine = detect_engine(engine or config.engine)
        self.run_cmd = run_cmd

    def resolve_base_image(self, job: JobSpec) -> str:
        return job.container_image or self.config.runner_images.get(job.runs_on, self.config.default_image)

    def _image_exists(self, tag: str) -> bool:
        if self.engine == "local":
            return False
        return self.run_cmd([self.engine, "image", "inspect", tag], capture_output=True, text=True, check=False).returncode == 0

    def create_base_workspace_snapshot(self, job: JobSpec, workflow_slug: str) -> str:
        base_image = self.resolve_base_image(job)
        if self.engine == "local":
            return f"local:{self.config.workspace_root}"
        tag = f"{self.config.snapshot_prefix}/{workflow_slug}-{job.job_id}-step0:latest"
        cname = f"cistep-init-{uuid.uuid4().hex[:10]}"
        try:
            p1 = self.run_cmd(
                [self.engine, "create", "--name", cname, "-w", "/github/workspace", base_image, "sh", "-c", "mkdir -p /github/workspace"],
                capture_output=True,
                text=True,
                check=False,
            )
            if p1.returncode != 0:
                raise RuntimeErrorCistep(f"Failed creating base container from {base_image}: {p1.stderr.strip()}")
            p2 = self.run_cmd(
                [self.engine, "cp", f"{self.config.workspace_root.as_posix()}/.", f"{cname}:/github/workspace"],
                capture_output=True,
                text=True,
                check=False,
            )
            if p2.returncode != 0:
                raise RuntimeErrorCistep(f"Failed copying workspace into {cname}: {p2.stderr.strip()}")
            p3 = self.run_cmd(
                [self.engine, "commit", "--change", "LABEL cistep.managed=true", cname, tag],
                capture_output=True,
                text=True,
                check=False,
            )
            if p3.returncode != 0:
                raise RuntimeErrorCistep(f"Failed committing workspace snapshot {tag}: {p3.stderr.strip()}")
            return tag
        finally:
            self.run_cmd([self.engine, "rm", "-f", cname], capture_output=True, text=True, check=False)

    def execute_step(
        self,
        *,
        step: StepSpec,
        command: str,
        pre_snapshot: str,
        workflow_slug: str,
        job_id: str,
        env: dict[str, str],
        working_directory: str,
        use_cache: bool = True,
    ) -> StepResult:
        cache_key = compute_step_cache_key(
            pre_snapshot=pre_snapshot, command=command, uses=step.uses, working_directory=working_directory, env=env
        )
        post_tag = f"{self.config.snapshot_prefix}/{workflow_slug}-{job_id}-s{step.index}:{cache_key}"

        if step.uses and not command.strip():
            if step.uses.startswith("actions/checkout"):
                msg = f"[cistep] Synced local workspace for {step.uses}\n"
            else:
                msg = f"[cistep] Skipped external action {step.uses} (v0.1.0)\n"
            return StepResult(step.index, step.name, f"# uses: {step.uses}", 0, msg, "", 1, False, pre_snapshot, pre_snapshot, cache_key)
        if self.engine == "local":
            return self._execute_local(step, command, pre_snapshot, env, working_directory, cache_key)
        if use_cache and self._image_exists(post_tag):
            return StepResult(step.index, step.name, command, 0, f"[cistep] CACHE HIT -> {post_tag}\n", "", 0, True, pre_snapshot, post_tag, cache_key)

        cname = f"cistep-run-{uuid.uuid4().hex[:10]}"
        workdir = "/github/workspace" if not working_directory else f"/github/workspace/{working_directory.lstrip('/')}"
        shell_bin = "bash" if step.shell in ("bash", "") else step.shell
        shell_flag = ["-eo", "pipefail", "-c"] if shell_bin == "bash" else ["-e", "-c"]
        cmd_args = [self.engine, "run", "--name", cname, "-w", workdir]
        for k, v in sorted(env.items()):
            cmd_args.extend(["-e", f"{k}={v}"])
        cmd_args.extend([pre_snapshot, shell_bin, *shell_flag, command])

        t0 = time.monotonic()
        try:
            try:
                proc = self.run_cmd(
                    cmd_args, capture_output=True, text=True, check=False, timeout=self.config.step_timeout_seconds
                )
            except subprocess.TimeoutExpired as exc:
                return _timeout_result(
                    step, command, pre_snapshot, cache_key, self.config.step_timeout_seconds, exc, int((time.monotonic() - t0) * 1000)
                )
            dur_ms = int((time.monotonic() - t0) * 1000)
            stderr = proc.stderr
            if proc.returncode == 0:
                p_commit = self.run_cmd(
                    [self.engine, "commit", "--change", "LABEL cistep.managed=true", cname, post_tag],
                    capture_output=True,
                    text=True,
                    check=False,
                )
                if p_commit.returncode == 0:
                    final_snap = post_tag
                else:
                    final_snap = pre_snapshot
                    stderr = (stderr + f"\n[cistep] Warning: snapshot commit failed; caching disabled for this step: {p_commit.stderr.strip()}").strip()
            else:
                final_snap = pre_snapshot
            return StepResult(step.index, step.name, command, proc.returncode, proc.stdout, stderr, dur_ms, False, pre_snapshot, final_snap, cache_key)
        finally:
            self.run_cmd([self.engine, "rm", "-f", cname], capture_output=True, text=True, check=False)

    def _execute_local(
        self,
        step: StepSpec,
        command: str,
        pre_snapshot: str,
        env: dict[str, str],
        working_directory: str,
        cache_key: str,
    ) -> StepResult:
        cwd = (self.config.workspace_root / working_directory).resolve() if working_directory else self.config.workspace_root
        merged_env = os.environ.copy()
        merged_env.update(env)
        t0 = time.monotonic()
        shell_cmd = _local_shell_command(command)
        try:
            proc = self.run_cmd(
                shell_cmd, cwd=str(cwd), env=merged_env, capture_output=True, text=True, check=False, timeout=self.config.step_timeout_seconds
            )
        except subprocess.TimeoutExpired as exc:
            return _timeout_result(
                step, command, pre_snapshot, cache_key, self.config.step_timeout_seconds, exc, int((time.monotonic() - t0) * 1000)
            )
        except OSError as exc:
            return StepResult(
                step.index, step.name, command, 127, "", f"[cistep] Failed to start local shell: {exc}",
                int((time.monotonic() - t0) * 1000), False, pre_snapshot, pre_snapshot, cache_key,
            )
        return StepResult(
            step.index, step.name, command, proc.returncode, proc.stdout, proc.stderr,
            int((time.monotonic() - t0) * 1000), False, pre_snapshot, pre_snapshot, cache_key,
        )

    def open_interactive_shell(self, snapshot_tag: str, env: dict[str, str]) -> int:
        if self.engine == "local":
            shell = find_posix_shell()
            if shell:
                argv = [shell]
            elif os.name == "nt":
                argv = [os.environ.get("COMSPEC", "cmd.exe")]
            else:
                argv = ["/bin/sh"]
            merged_env = os.environ.copy()
            merged_env.update(env)
            return int(self.run_cmd(argv, cwd=str(self.config.workspace_root), env=merged_env, check=False).returncode)
        args = [self.engine, "run", "-it", "--rm", "-w", "/github/workspace"]
        for k, v in sorted(env.items()):
            args.extend(["-e", f"{k}={v}"])
        args.extend([snapshot_tag, "sh", "-c", "command -v bash >/dev/null && exec bash || exec sh"])
        return int(self.run_cmd(args, check=False).returncode)

    def list_cached_snapshots(self) -> list[str]:
        if self.engine == "local":
            return []
        proc = self.run_cmd(
            [self.engine, "images", "--filter", "label=cistep.managed=true", "--format", "{{.Repository}}:{{.Tag}}\t{{.Size}}\t{{.CreatedSince}}"],
            capture_output=True, text=True, check=False,
        )
        return [l for l in proc.stdout.splitlines() if l.strip()] if proc.returncode == 0 else []

    def clean_snapshots(self) -> int:
        if self.engine == "local":
            return 0
        proc = self.run_cmd(
            [self.engine, "images", "--filter", "label=cistep.managed=true", "-q"], capture_output=True, text=True, check=False
        )
        ids = sorted({line.strip() for line in proc.stdout.splitlines() if line.strip()})
        if not ids:
            return 0
        self.run_cmd([self.engine, "rmi", "-f", *ids], capture_output=True, text=True, check=False)
        return len(ids)
