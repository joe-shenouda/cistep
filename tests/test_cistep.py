"""Complete unit & interactive replay-patch integration tests for cistep."""
from __future__ import annotations

import contextlib
import io
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from cistep import cli  # noqa: E402
from cistep.config import CistepConfig, _parse_toml_fallback, load_config  # noqa: E402
from cistep.debugger import StepDebugger  # noqa: E402
from cistep.expressions import build_context, mask_secrets, resolve_expressions  # noqa: E402
from cistep.runtime import SnapshotRuntime, compute_step_cache_key  # noqa: E402
from cistep.workflow_parser import parse_workflow_text  # noqa: E402
from cistep.yaml_patcher import apply_patch, build_patch_proposal  # noqa: E402

SAMPLE_WORKFLOW = """# Keep this top comment intact!
name: CI Pipeline
env:
  APP_ENV: test
jobs:
  build:
    runs-on: ubuntu-latest
    steps:
      - name: Checkout code
        uses: actions/checkout@v4
      - name: Run unit tests
        # Keep this inline comment intact!
        run: |
          echo "starting tests"
          false
      - name: Build artifact
        run: echo "built ok"
"""

LIST_ITEM_WORKFLOW = """# top comment stays
name: List Item Workflow
jobs:
  lint:
    runs-on: ubuntu-latest
    steps:
      - run: |
          echo one
          false
      - name: After
        run: echo after
"""

PASSING_WORKFLOW = """name: Passing WF
jobs:
  ok:
    runs-on: ubuntu-latest
    steps:
      - name: Say hi
        run: echo hello-cistep
"""


class TestCistep(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name).resolve()
        wf_dir = self.root / ".github" / "workflows"
        wf_dir.mkdir(parents=True)
        self.wf_path = wf_dir / "ci.yml"
        self.wf_path.write_text(SAMPLE_WORKFLOW, encoding="utf-8")

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_line_aware_parser_and_lossless_yaml_patch(self) -> None:
        wf = parse_workflow_text(self.wf_path, SAMPLE_WORKFLOW)
        step2 = wf.jobs["build"].steps[1]
        prop = build_patch_proposal(self.wf_path, step2, 'echo "starting tests"\necho "tests green"')
        self.assertIn("-          false", prop.unified_diff)
        apply_patch(prop)
        patched = self.wf_path.read_text(encoding="utf-8")
        self.assertIn("# Keep this top comment intact!", patched)
        self.assertIn("# Keep this inline comment intact!", patched)
        self.assertIn('echo "tests green"', parse_workflow_text(self.wf_path, patched).jobs["build"].steps[1].run)

    def test_expressions_and_secret_masking(self) -> None:
        ctx = build_context(workspace_root=self.root, env={"MODE": "ci"}, secrets={"API_KEY": "supersecret99"})
        res = resolve_expressions("MODE=${{ env.MODE }} KEY=${{ secrets.API_KEY }} OS=${{ runner.os }}", ctx)
        self.assertEqual(res, "MODE=ci KEY=supersecret99 OS=Linux")
        self.assertEqual(mask_secrets(res, {"API_KEY": "supersecret99"}), "MODE=ci KEY=*** OS=Linux")

    def test_docker_snapshot_commit_and_cache_hit(self) -> None:
        committed: set[str] = set()

        def fake_docker(cmd, **kwargs):
            if cmd[1] == "image" and cmd[2] == "inspect":
                return subprocess.CompletedProcess(cmd, 0 if cmd[3] in committed else 1, "", "")
            if cmd[1] == "commit":
                committed.add(cmd[-1])
                return subprocess.CompletedProcess(cmd, 0, "sha256:abc", "")
            return subprocess.CompletedProcess(cmd, 0, "ok\n", "")

        cfg = CistepConfig(workspace_root=self.root, engine="docker")
        rt = SnapshotRuntime(cfg, engine="docker", run_cmd=fake_docker)
        job = parse_workflow_text(self.wf_path, SAMPLE_WORKFLOW).jobs["build"]
        s0 = rt.create_base_workspace_snapshot(job, "ci")
        r1 = rt.execute_step(
            step=job.steps[2], command=job.steps[2].run, pre_snapshot=s0, workflow_slug="ci", job_id="build",
            env={}, working_directory="", use_cache=True,
        )
        r2 = rt.execute_step(
            step=job.steps[2], command=job.steps[2].run, pre_snapshot=s0, workflow_slug="ci", job_id="build",
            env={}, working_directory="", use_cache=True,
        )
        self.assertTrue(r1.ok and not r1.cached and r2.ok and r2.cached and r1.cache_key == r2.cache_key)

    def test_interactive_freeze_edit_replay_and_auto_patch_end_to_end(self) -> None:
        cfg = CistepConfig(workspace_root=self.root, engine="local")
        wf = parse_workflow_text(self.wf_path, SAMPLE_WORKFLOW)
        answers = iter(["e", "a"])
        dbg = StepDebugger(
            cfg, SnapshotRuntime(cfg, engine="local"), out=io.StringIO(),
            prompt_fn=lambda _: next(answers), editor_fn=lambda _: 'echo "fixed live!"',
        )
        summary = dbg.run_job(wf, wf.jobs["build"], interactive=True)
        self.assertTrue(summary.all_passed and summary.patches_applied == 1)
        self.assertIn('echo "fixed live!"', self.wf_path.read_text(encoding="utf-8"))

    def test_config_loader(self) -> None:
        (self.root / ".cistep.toml").write_text('[runtime]\nengine = "podman"\nstep_timeout_seconds = 120\n', encoding="utf-8")
        cfg = load_config(self.root)
        self.assertEqual(cfg.engine, "podman")
        self.assertEqual(cfg.step_timeout_seconds, 120)

    def test_toml_fallback_parser(self) -> None:
        raw = _parse_toml_fallback(
            '# comment\n[runtime]\nengine = "podman" # trailing comment\n'
            "step_timeout_seconds = 120\nuse_cache = false\n[images]\nubuntu-latest = \"ubuntu:22.04\"\n"
        )
        self.assertEqual(raw["runtime"]["engine"], "podman")
        self.assertEqual(raw["runtime"]["step_timeout_seconds"], 120)
        self.assertIs(raw["runtime"]["use_cache"], False)
        self.assertEqual(raw["images"]["ubuntu-latest"], "ubuntu:22.04")

    def test_run_block_as_list_item_roundtrip(self) -> None:
        path = self.root / ".github" / "workflows" / "list.yml"
        path.write_text(LIST_ITEM_WORKFLOW, encoding="utf-8")
        wf = parse_workflow_text(path, LIST_ITEM_WORKFLOW)
        job = wf.jobs["lint"]
        self.assertEqual(len(job.steps), 2)
        self.assertEqual(job.steps[0].run, "echo one\nfalse")
        self.assertTrue(job.steps[0].run_span is not None and job.steps[0].run_span.is_list_item)
        prop = build_patch_proposal(path, job.steps[0], 'echo "one"\necho "two"')
        apply_patch(prop)
        patched = path.read_text(encoding="utf-8")
        self.assertIn("# top comment stays", patched)
        reparsed = parse_workflow_text(path, patched).jobs["lint"]
        self.assertEqual(reparsed.steps[0].run, 'echo "one"\necho "two"')
        self.assertEqual(reparsed.steps[1].name, "After")
        self.assertEqual(reparsed.steps[1].run, "echo after")

    def test_cache_key_is_sensitive_to_env_and_command(self) -> None:
        k1 = compute_step_cache_key(pre_snapshot="s0", command="echo hi", uses="", working_directory="", env={"A": "1"})
        k2 = compute_step_cache_key(pre_snapshot="s0", command="echo hi", uses="", working_directory="", env={"A": "2"})
        k3 = compute_step_cache_key(pre_snapshot="s0", command="echo hi", uses="", working_directory="", env={"A": "1"})
        k4 = compute_step_cache_key(pre_snapshot="s0", command="echo bye", uses="", working_directory="", env={"A": "1"})
        self.assertNotEqual(k1, k2)
        self.assertNotEqual(k1, k4)
        self.assertEqual(k1, k3)
        self.assertEqual(len(k1), 16)

    def test_non_interactive_run_fails_fast_without_patching(self) -> None:
        def _unexpected(_prompt: str) -> str:
            raise AssertionError("prompt_fn must not be called in non-interactive mode")

        cfg = CistepConfig(workspace_root=self.root, engine="local")
        wf = parse_workflow_text(self.wf_path, SAMPLE_WORKFLOW)
        dbg = StepDebugger(cfg, SnapshotRuntime(cfg, engine="local"), out=io.StringIO(), prompt_fn=_unexpected)
        summary = dbg.run_job(wf, wf.jobs["build"], interactive=False)
        self.assertFalse(summary.all_passed)
        self.assertEqual(summary.patches_applied, 0)
        self.assertEqual([r.exit_code for r in summary.results], [0, 1])
        self.assertEqual(self.wf_path.read_text(encoding="utf-8"), SAMPLE_WORKFLOW)

    def test_breakpoint_continue_then_quit(self) -> None:
        cfg = CistepConfig(workspace_root=self.root, engine="local")
        wf = parse_workflow_text(self.wf_path, SAMPLE_WORKFLOW)
        answers = iter(["c", "q"])
        out = io.StringIO()
        dbg = StepDebugger(cfg, SnapshotRuntime(cfg, engine="local"), out=out, prompt_fn=lambda _: next(answers))
        summary = dbg.run_job(wf, wf.jobs["build"], break_at=2, interactive=True)
        self.assertFalse(summary.all_passed)
        self.assertIn("[BREAKPOINT] Paused before Step 2", out.getvalue())

    def test_timeout_reports_exit_code_124(self) -> None:
        def timeout_docker(cmd, **kwargs):
            if cmd[1] == "run":
                raise subprocess.TimeoutExpired(cmd, 1)
            if cmd[1] == "image":
                return subprocess.CompletedProcess(cmd, 1, "", "")
            return subprocess.CompletedProcess(cmd, 0, "", "")

        cfg = CistepConfig(workspace_root=self.root, engine="docker", step_timeout_seconds=5)
        rt = SnapshotRuntime(cfg, engine="docker", run_cmd=timeout_docker)
        job = parse_workflow_text(self.wf_path, SAMPLE_WORKFLOW).jobs["build"]
        res = rt.execute_step(
            step=job.steps[2], command=job.steps[2].run, pre_snapshot="snap0", workflow_slug="ci", job_id="build",
            env={}, working_directory="", use_cache=True,
        )
        self.assertEqual(res.exit_code, 124)
        self.assertEqual(res.post_snapshot, "snap0")
        self.assertFalse(res.ok)
        self.assertIn("timed out", res.stderr)

    def test_cli_list_doctor_and_local_json_run(self) -> None:
        (self.root / ".github" / "workflows" / "pass.yml").write_text(PASSING_WORKFLOW, encoding="utf-8")
        buf = io.StringIO()
        err = io.StringIO()
        with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(err):
            self.assertEqual(cli.main(["list", "--root", str(self.root)]), 0)
            self.assertEqual(cli.main(["doctor", "--root", str(self.root)]), 0)
            rc = cli.main(["run", "pass.yml", "--root", str(self.root), "--engine", "local", "--non-interactive", "--json"])
            missing_rc = cli.main(["run", "does-not-exist.yml", "--root", str(self.root)])
        self.assertEqual(rc, 0)
        self.assertEqual(missing_rc, 2)
        text = buf.getvalue()
        self.assertIn("Passing WF", text)
        self.assertIn("hello-cistep", text)
        self.assertIn("cistep doctor", text)
        self.assertIn("Workflow not found", err.getvalue())


    def test_patch_preserves_crlf_line_endings(self) -> None:
        path = self.root / ".github" / "workflows" / "crlf.yml"
        path.write_bytes(SAMPLE_WORKFLOW.replace("\n", "\r\n").encode("utf-8"))
        wf = parse_workflow_text(path, path.read_text(encoding="utf-8"))
        prop = build_patch_proposal(path, wf.jobs["build"].steps[1], 'echo "crlf fixed"')
        self.assertNotIn("\n", prop.updated_content.replace("\r\n", ""))
        apply_patch(prop)
        data = path.read_bytes()
        self.assertIn(b"# Keep this top comment intact!\r\n", data)
        self.assertIn(b'echo "crlf fixed"\r\n', data)

    def test_json_output_masks_secrets(self) -> None:
        (self.root / ".cistep.secrets").write_text("API_KEY=supersecret99\n", encoding="utf-8")
        wf_dir = self.root / ".github" / "workflows"
        (wf_dir / "secret.yml").write_text(
            "name: Secret WF\njobs:\n  s:\n    runs-on: ubuntu-latest\n    steps:\n      - name: Echo secret\n        run: echo token=${{ secrets.API_KEY }}\n",
            encoding="utf-8",
        )
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = cli.main(["run", "secret.yml", "--root", str(self.root), "--engine", "local", "--non-interactive", "--json"])
        self.assertEqual(rc, 0)
        out = buf.getvalue()
        self.assertNotIn("supersecret99", out)
        self.assertIn("token=***", out)

    def test_local_interactive_shell_receives_job_env(self) -> None:
        seen: dict[str, object] = {}

        def fake_run(cmd, **kwargs):
            seen["cmd"] = cmd
            seen["env"] = kwargs.get("env")
            return subprocess.CompletedProcess(cmd, 0)

        cfg = CistepConfig(workspace_root=self.root, engine="local")
        rt = SnapshotRuntime(cfg, engine="local", run_cmd=fake_run)
        rc = rt.open_interactive_shell("local:x", {"APP_ENV": "test"})
        self.assertEqual(rc, 0)
        env = seen["env"]
        self.assertIsInstance(env, dict)
        self.assertEqual(env.get("APP_ENV"), "test")  # type: ignore[union-attr]


if __name__ == "__main__":
    unittest.main()
