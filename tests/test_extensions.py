"""Unit tests for GITHUB_ENV/PATH/OUTPUT bridging, strategy.matrix/--matrix, and [f]iles container diff."""
from __future__ import annotations

import contextlib
import io
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from cistep import cli  # noqa: E402
from cistep.config import CistepConfig  # noqa: E402
from cistep.debugger import StepDebugger  # noqa: E402
from cistep.runtime import SnapshotRuntime, parse_github_kv_file, parse_github_path_file  # noqa: E402
from cistep.workflow_parser import expand_job_matrix, parse_workflow_text  # noqa: E402

RUNNER_FILES_WORKFLOW = r"""name: Runner Files WF
jobs:
  bridge:
    runs-on: ubuntu-latest
    steps:
      - id: prep
        name: Export env, path, and outputs
        run: |
          echo "BUILD_TAG=v2.4.0" >> "$GITHUB_ENV"
          printf 'MULTI<<EOF\nline1\nline2\nEOF\n' >> "$GITHUB_ENV"
          echo "/opt/custom/bin" >> "$GITHUB_PATH"
          echo "artifact=pkg.whl" >> "$GITHUB_OUTPUT"
      - name: Consume downstream
        run: |
          echo "TAG=$BUILD_TAG"
          echo "OUT=${{ steps.prep.outputs.artifact }}"
          echo "PATH_HAS=/opt/custom/bin:$PATH"
"""

MATRIX_WORKFLOW = """name: Matrix WF
jobs:
  test:
    runs-on: ubuntu-latest
    strategy:
      matrix:
        python: ["3.10", "3.12"]
        os:
          - ubuntu
          - macos
        exclude:
          - python: "3.10"
            os: macos
        include:
          - python: "3.12"
            os: ubuntu
            extra: fast
    steps:
      - name: Show matrix
        run: echo "py=${{ matrix.python }} os=${{ matrix.os }} extra=${{ matrix.extra }}"
"""


class TestCistepExtensions(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name).resolve()
        (self.root / ".github" / "workflows").mkdir(parents=True)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_kv_and_path_file_parsers(self) -> None:
        kv = parse_github_kv_file("FOO=bar=baz\nNOTES<<END_MARK\nhello\nworld\nEND_MARK\n")
        self.assertEqual(kv["FOO"], "bar=baz")
        self.assertEqual(kv["NOTES"], "hello\nworld")
        self.assertEqual(parse_github_path_file("/a/bin\n\n/b/bin\n"), ("/a/bin", "/b/bin"))

    def test_github_env_path_output_propagation_local(self) -> None:
        wf_path = self.root / ".github" / "workflows" / "bridge.yml"
        wf_path.write_text(RUNNER_FILES_WORKFLOW, encoding="utf-8")
        wf = parse_workflow_text(wf_path, RUNNER_FILES_WORKFLOW)
        cfg = CistepConfig(workspace_root=self.root, engine="local")
        summary = StepDebugger(cfg, SnapshotRuntime(cfg, engine="local"), out=io.StringIO()).run_job(
            wf, wf.jobs["bridge"], interactive=False
        )
        self.assertTrue(summary.all_passed)
        step2_out = summary.results[1].stdout
        self.assertIn("TAG=v2.4.0", step2_out)
        self.assertIn("OUT=pkg.whl", step2_out)
        self.assertIn("/opt/custom/bin", step2_out)

    def test_matrix_parsing_expansion_and_cli_filtering(self) -> None:
        wf_path = self.root / ".github" / "workflows" / "matrix.yml"
        wf_path.write_text(MATRIX_WORKFLOW, encoding="utf-8")
        wf = parse_workflow_text(wf_path, MATRIX_WORKFLOW)
        job = wf.jobs["test"]
        combos = expand_job_matrix(job)
        self.assertEqual(len(combos), 3)
        self.assertIn({"python": "3.12", "os": "ubuntu", "extra": "fast"}, combos)
        self.assertNotIn({"python": "3.10", "os": "macos"}, combos)

        filtered = expand_job_matrix(job, {"python": "3.12", "os": "ubuntu"})
        self.assertEqual(filtered, [{"python": "3.12", "os": "ubuntu", "extra": "fast"}])

        with self.assertRaises(ValueError):
            expand_job_matrix(job, {"nonexistent": "1"})

        buf, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(err):
            rc = cli.main(
                [
                    "run", "matrix.yml", "--root", str(self.root), "--engine", "local",
                    "--matrix", "python=3.12", "--matrix", "os=ubuntu", "--non-interactive", "--json",
                ]
            )
            bad_rc = cli.main(
                ["run", "matrix.yml", "--root", str(self.root), "--engine", "local", "--matrix", "badkey=1", "--non-interactive"]
            )
        self.assertEqual(rc, 0)
        self.assertEqual(bad_rc, 2)
        self.assertIn("Unknown matrix key", err.getvalue())
        out_json = buf.getvalue()[buf.getvalue().index("{"):]
        data = json.loads(out_json)
        self.assertIn("py=3.12 os=ubuntu extra=fast", data["steps"][0]["stdout"])

    def test_files_debugger_prompt_docker_diff_and_local_notice(self) -> None:
        wf_path = self.root / ".github" / "workflows" / "fail.yml"
        wf_text = "name: Fail WF\njobs:\n  j:\n    runs-on: ubuntu-latest\n    steps:\n      - name: Boom\n        run: false\n"
        wf_path.write_text(wf_text, encoding="utf-8")
        wf = parse_workflow_text(wf_path, wf_text)

        def fake_docker(cmd, **kwargs):
            if cmd[1] == "image" and cmd[2] == "inspect":
                return subprocess.CompletedProcess(cmd, 1, "", "")
            if cmd[1] == "run":
                return subprocess.CompletedProcess(cmd, 1, "", "boom\n")
            if cmd[1] == "diff":
                return subprocess.CompletedProcess(cmd, 0, "A /github/workspace/tmp.log\nC /etc/hosts\n", "")
            return subprocess.CompletedProcess(cmd, 0, "ok\n", "")

        cfg_d = CistepConfig(workspace_root=self.root, engine="docker")
        out_d = io.StringIO()
        answers_d = iter(["f", "q"])
        StepDebugger(
            cfg_d, SnapshotRuntime(cfg_d, engine="docker", run_cmd=fake_docker),
            out=out_d, prompt_fn=lambda _: next(answers_d),
        ).run_job(wf, wf.jobs["j"], interactive=True)
        self.assertIn("A /github/workspace/tmp.log", out_d.getvalue())
        self.assertIn("C /etc/hosts", out_d.getvalue())

        # Local mode gives clear notice
        cfg_l = CistepConfig(workspace_root=self.root, engine="local")
        out_l = io.StringIO()
        answers_l = iter(["f", "q"])
        StepDebugger(
            cfg_l, SnapshotRuntime(cfg_l, engine="local"),
            out=out_l, prompt_fn=lambda _: next(answers_l),
        ).run_job(wf, wf.jobs["j"], interactive=True)
        self.assertIn("unavailable in local mode", out_l.getvalue())


if __name__ == "__main__":
    unittest.main()
