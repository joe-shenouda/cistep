"""Unit tests for cistep security linter (CS001-CS008), SARIF 2.1.0, and visual workflow DAG exporter."""
from __future__ import annotations

import io
import json
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from cistep.cli import main as cli_main
from cistep.graph import build_workflow_graph, render_html_graph, render_mermaid_graph
from cistep.linter import LINT_RULES, lint_workflow_text, render_lint_sarif

RISKY_WORKFLOW = """\
name: Risky PR Pipeline
on:
  pull_request_target:
    types: [opened]

permissions: write-all

jobs:
  triage:
    runs-on: self-hosted
    steps:
      - name: Checkout untrusted PR head
        uses: actions/checkout@v4
        with:
          ref: ${{ github.event.pull_request.head.sha }}
      - name: Greet author
        run: |
          echo "PR: ${{ github.event.pull_request.title }}"
          echo ${{ secrets.DEPLOY_KEY }}
          curl -sSL https://example.com/install.sh | bash
  deploy:
    needs: [triage]
    runs-on: ubuntu-latest
    steps:
      - name: Ship
        run: echo "shipping"
"""

HARDENED_WORKFLOW = """\
name: Hardened CI
on: [push, pull_request]

permissions:
  contents: read

jobs:
  test:
    runs-on: ubuntu-latest
    timeout-minutes: 15
    steps:
      - name: Checkout pinned
        uses: actions/checkout@b4ffde65f46336ab88eb53be808477a3936bae11
      - name: Safe script
        env:
          PR_TITLE: ${{ github.event.pull_request.title }}
        run: echo "$PR_TITLE"
  package:
    needs: test
    runs-on: ubuntu-latest
    timeout-minutes: 10
    steps:
      - name: Build
        run: echo "ok"
"""


class TestLintAndGraph(unittest.TestCase):
    def test_detects_all_cs001_to_cs008_rules(self) -> None:
        findings = lint_workflow_text(Path("risky.yml"), RISKY_WORKFLOW)
        rules = {f.rule_id for f in findings}
        self.assertEqual(rules, {"CS001", "CS002", "CS003", "CS004", "CS005", "CS006", "CS007", "CS008"})

    def test_hardened_workflow_scores_100_grade_a_plus(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            wf_dir = Path(td) / ".github" / "workflows"
            wf_dir.mkdir(parents=True)
            (wf_dir / "ci.yml").write_text(HARDENED_WORKFLOW, encoding="utf-8")

            buf = io.StringIO()
            with redirect_stdout(buf):
                rc = cli_main(["lint", "--root", td, "--format", "json"])
            self.assertEqual(rc, 0)
            data = json.loads(buf.getvalue())
            self.assertEqual(data["hygiene_score"], 100)
            self.assertEqual(data["grade"], "A+")
            self.assertEqual(data["finding_count"], 0)

    def test_cli_lint_sarif_and_fail_on_gate(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            wf_dir = Path(td) / ".github" / "workflows"
            wf_dir.mkdir(parents=True)
            (wf_dir / "risky.yml").write_text(RISKY_WORKFLOW, encoding="utf-8")

            buf = io.StringIO()
            with redirect_stdout(buf):
                rc = cli_main(["lint", "--root", td, "--format", "sarif", "--fail-on", "critical"])
            self.assertEqual(rc, 1)
            sarif = json.loads(buf.getvalue())
            self.assertEqual(sarif["version"], "2.1.0")
            driver = sarif["runs"][0]["tool"]["driver"]
            self.assertEqual(len(driver["rules"]), len(LINT_RULES))
            self.assertGreaterEqual(len(sarif["runs"][0]["results"]), 8)

            buf2 = io.StringIO()
            with redirect_stdout(buf2):
                rc2 = cli_main(["lint", "--root", td, "--fail-on", "never"])
            self.assertEqual(rc2, 0)
            self.assertIn("CS002", buf2.getvalue())

    def test_graph_mermaid_html_and_json_cli(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            wf_dir = Path(td) / ".github" / "workflows"
            wf_dir.mkdir(parents=True)
            wf_file = wf_dir / "risky.yml"
            wf_file.write_text(RISKY_WORKFLOW, encoding="utf-8")

            graph = build_workflow_graph(wf_file, RISKY_WORKFLOW)
            self.assertEqual(graph["edges"], [{"from": "triage", "to": "deploy"}])
            self.assertIn("pull_request_target", graph["triggers"])

            mermaid = render_mermaid_graph(graph)
            self.assertIn("flowchart TD", mermaid)
            self.assertIn("triage --> deploy", mermaid)

            html_doc = render_html_graph(graph)
            self.assertIn("cistep Workflow DAG", html_doc)
            self.assertIn("CS002", html_doc)

            buf = io.StringIO()
            with redirect_stdout(buf):
                rc = cli_main(["graph", "risky.yml", "--root", td, "--format", "html"])
            self.assertEqual(rc, 0)
            self.assertIn("<!doctype html>", buf.getvalue())

            buf_json = io.StringIO()
            with redirect_stdout(buf_json):
                rc_json = cli_main(["graph", "risky.yml", "--root", td, "--format", "json"])
            self.assertEqual(rc_json, 0)
            self.assertEqual(len(json.loads(buf_json.getvalue())["nodes"]), 2)


if __name__ == "__main__":
    unittest.main()
