"""Static GitHub Actions security & supply-chain linter (CS001-CS008) with SARIF 2.1.0 export."""
from __future__ import annotations

import json
import re
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

from cistep import __version__
from cistep.workflow_parser import discover_workflows, parse_workflow_text

SEVERITY_RANK = {"LOW": 1, "MEDIUM": 2, "HIGH": 3, "CRITICAL": 4}
SEVERITY_PENALTY = {"CRITICAL": 28, "HIGH": 15, "MEDIUM": 7, "LOW": 2}

LINT_RULES: tuple[dict[str, str], ...] = (
    {"rule_id": "CS001", "severity": "HIGH", "category": "unpinned-action", "remediation": "Pin third-party actions to a full 40-character commit SHA (e.g. actions/checkout@<sha> # v4)."},
    {"rule_id": "CS002", "severity": "CRITICAL", "category": "script-injection", "remediation": "Pass untrusted github.event.* values via an intermediate env: variable instead of interpolating ${{ ... }} directly in run:."},
    {"rule_id": "CS003", "severity": "CRITICAL", "category": "pwn-request", "remediation": "Never checkout untrusted PR head refs inside a pull_request_target workflow; use pull_request or split privileged steps."},
    {"rule_id": "CS004", "severity": "HIGH", "category": "excessive-permissions", "remediation": "Declare explicit least-privilege permissions (e.g. permissions: { contents: read }) and avoid write-all."},
    {"rule_id": "CS005", "severity": "CRITICAL", "category": "secret-exposure", "remediation": "Do not echo, dump (toJSON(secrets)), or send ${{ secrets.* }} directly to external URLs in run steps."},
    {"rule_id": "CS006", "severity": "MEDIUM", "category": "missing-timeout", "remediation": "Set timeout-minutes on every job to prevent hung runners and runaway CI minutes."},
    {"rule_id": "CS007", "severity": "HIGH", "category": "self-hosted-runner", "remediation": "Avoid running untrusted pull_request workflows on persistent self-hosted runners; use ephemeral runners."},
    {"rule_id": "CS008", "severity": "MEDIUM", "category": "curl-pipe-shell", "remediation": "Download scripts to a file, verify checksum/signature, and execute instead of piping curl/wget into sh/bash."},
)

_SHA40_RE = re.compile(r"^[0-9a-fA-F]{40}$")
_UNTRUSTED_EXPR_RE = re.compile(
    r"\$\{\{\s*(?:github\.event\.(?:issue|pull_request|comment|review|review_comment|discussion|pages|head_commit|commits\b)[^}]*\.(?:title|body|name|message|label|ref)|github\.head_ref)\s*\}\}",
    re.I,
)
_SECRET_LEAK_RE = re.compile(
    r"toJSON\s*\(\s*secrets\s*\)|(?:echo|printf|curl|wget)\b[^\n]*\$\{\{\s*secrets\.[A-Za-z0-9_]+\s*\}\}",
    re.I,
)
_CURL_PIPE_RE = re.compile(r"\b(?:curl|wget)\b[^\n|]*\|\s*(?:sudo\s+)?(?:ba|z|da)?sh\b", re.I)
_USES_LINE_RE = re.compile(r"^\s*(?:-\s*)?uses\s*:\s*['\"]?([^'\"#\s]+)['\"]?")
_PERMS_WRITE_ALL_RE = re.compile(r"^\s*permissions\s*:\s*write-all\b", re.I)
_PERMS_ANY_RE = re.compile(r"^\s*permissions\s*:", re.I)
_PR_TARGET_RE = re.compile(r"\bpull_request_target\b")
_UNTRUSTED_CHECKOUT_REF_RE = re.compile(r"github\.event\.pull_request\.head\.(?:sha|ref)|github\.head_ref", re.I)
_TIMEOUT_RE = re.compile(r"^\s*timeout-minutes\s*:", re.I)


@dataclass(frozen=True)
class LintFinding:
    rule_id: str
    severity: str
    category: str
    file_path: str
    line: int
    job_id: str
    message: str
    evidence: str

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _grade_from_score(score: int) -> str:
    if score >= 95:
        return "A+"
    if score >= 85:
        return "A"
    if score >= 75:
        return "B"
    if score >= 60:
        return "C"
    if score >= 45:
        return "D"
    return "F"


def _find_line(lines: list[str], needle: str, start: int = 1) -> int:
    for idx in range(max(1, start), len(lines) + 1):
        if needle in lines[idx - 1]:
            return idx
    return start


def lint_workflow_text(path: Path, text: str, *, display_path: str | None = None) -> list[LintFinding]:
    """Run static security and supply-chain checks (CS001-CS008) on a workflow YAML file."""
    rel = display_path or path.name
    raw_lines = text.splitlines()
    wf = parse_workflow_text(path, text)
    findings: list[LintFinding] = []

    has_pr_target = any(_PR_TARGET_RE.search(ln) and not ln.lstrip().startswith("#") for ln in raw_lines)
    has_any_permissions = False
    for idx, ln in enumerate(raw_lines, start=1):
        if ln.lstrip().startswith("#"):
            continue
        if _PERMS_WRITE_ALL_RE.match(ln):
            has_any_permissions = True
            findings.append(LintFinding(
                "CS004", "HIGH", "excessive-permissions", rel, idx, "",
                "Workflow grants `permissions: write-all`", ln.strip()[:120],
            ))
        elif _PERMS_ANY_RE.match(ln):
            has_any_permissions = True
        m_uses = _USES_LINE_RE.match(ln)
        if m_uses:
            uses_val = m_uses.group(1)
            if not uses_val.startswith("./") and not uses_val.startswith("docker://") and "@" in uses_val:
                ref = uses_val.rsplit("@", 1)[1]
                if not _SHA40_RE.match(ref):
                    findings.append(LintFinding(
                        "CS001", "HIGH", "unpinned-action", rel, idx, "",
                        f"Action `{uses_val}` is not pinned to a 40-char commit SHA", uses_val,
                    ))

    if not has_any_permissions:
        findings.append(LintFinding(
            "CS004", "HIGH", "excessive-permissions", rel, 1, "",
            "Workflow does not declare explicit `permissions:` (relies on repository default token scope)",
            "missing permissions block",
        ))

    # Map job start lines for accurate job-level checks (timeout-minutes, self-hosted, pwn-request)
    job_lines: dict[str, int] = {}
    for jid in wf.jobs:
        pat = re.compile(rf"^\s+{re.escape(jid)}\s*:")
        for idx, ln in enumerate(raw_lines, start=1):
            if pat.match(ln):
                job_lines[jid] = idx
                break

    ordered_jobs = sorted(job_lines.items(), key=lambda kv: kv[1])
    for pos, (jid, start_ln) in enumerate(ordered_jobs):
        end_ln = ordered_jobs[pos + 1][1] - 1 if pos + 1 < len(ordered_jobs) else len(raw_lines)
        job_slice = raw_lines[start_ln - 1:end_ln]
        if not any(_TIMEOUT_RE.match(ln) for ln in job_slice):
            findings.append(LintFinding(
                "CS006", "MEDIUM", "missing-timeout", rel, start_ln, jid,
                f"Job `{jid}` has no `timeout-minutes:` guard", f"job:{jid}",
            ))

    for jid, job in wf.jobs.items():
        j_start = job_lines.get(jid, 1)
        if "self-hosted" in (job.runs_on or "").lower():
            findings.append(LintFinding(
                "CS007", "HIGH", "self-hosted-runner", rel, j_start, jid,
                f"Job `{jid}` targets a self-hosted runner (`{job.runs_on}`)", job.runs_on,
            ))
        for step in job.steps:
            if has_pr_target and step.uses.startswith("actions/checkout"):
                ref_arg = str(step.with_args.get("ref", ""))
                if _UNTRUSTED_CHECKOUT_REF_RE.search(ref_arg):
                    ln = _find_line(raw_lines, ref_arg, j_start)
                    findings.append(LintFinding(
                        "CS003", "CRITICAL", "pwn-request", rel, ln, jid,
                        f"Job `{jid}` checks out untrusted PR head ref under `pull_request_target`", ref_arg[:120],
                    ))
            if step.run:
                base_ln = step.run_span.start_line if step.run_span else j_start
                for offset, rline in enumerate(step.run.splitlines()):
                    cur_ln = base_ln + offset
                    m_inj = _UNTRUSTED_EXPR_RE.search(rline)
                    if m_inj:
                        findings.append(LintFinding(
                            "CS002", "CRITICAL", "script-injection", rel, cur_ln, jid,
                            f"Untrusted event expression `{m_inj.group(0)}` interpolated directly in shell `run:`",
                            rline.strip()[:120],
                        ))
                    if _SECRET_LEAK_RE.search(rline):
                        findings.append(LintFinding(
                            "CS005", "CRITICAL", "secret-exposure", rel, cur_ln, jid,
                            "Potential secret exfiltration or echo in `run:` step", rline.strip()[:120],
                        ))
                    if _CURL_PIPE_RE.search(rline):
                        findings.append(LintFinding(
                            "CS008", "MEDIUM", "curl-pipe-shell", rel, cur_ln, jid,
                            "Remote script piped directly into shell (`curl/wget | sh`)", rline.strip()[:120],
                        ))

    findings.sort(key=lambda f: (-SEVERITY_RANK.get(f.severity, 0), f.file_path, f.line, f.rule_id))
    return findings


def lint_workspace(root: Path, workflow_target: str | None = None) -> dict[str, Any]:
    """Lint one workflow file or all workflows in `.github/workflows/` and compute a hygiene score."""
    targets: list[Path] = []
    if workflow_target:
        p = Path(workflow_target)
        if p.is_file():
            targets = [p.resolve()]
        else:
            for wf in discover_workflows(root):
                if wf.path.name == workflow_target or wf.path.stem == workflow_target or wf.name.lower() == workflow_target.lower():
                    targets = [wf.path]
                    break
            if not targets:
                raise FileNotFoundError(f"Workflow not found: {workflow_target}")
    else:
        targets = [wf.path for wf in discover_workflows(root)]

    all_findings: list[LintFinding] = []
    for p in targets:
        try:
            rel = str(p.relative_to(root)).replace("\\", "/")
        except ValueError:
            rel = p.name
        all_findings.extend(lint_workflow_text(p, p.read_text(encoding="utf-8"), display_path=rel))

    all_findings.sort(key=lambda f: (-SEVERITY_RANK.get(f.severity, 0), f.file_path, f.line, f.rule_id))
    penalty = sum(SEVERITY_PENALTY.get(f.severity, 2) for f in all_findings)
    score = max(0, 100 - min(100, penalty))
    highest = all_findings[0].severity if all_findings else "NONE"
    return {
        "version": __version__,
        "workflows_scanned": len(targets),
        "hygiene_score": score,
        "grade": _grade_from_score(score),
        "highest_severity": highest,
        "finding_count": len(all_findings),
        "findings": [f.to_dict() for f in all_findings],
    }


def should_fail_lint(report: dict[str, Any], fail_on: str) -> bool:
    highest = str(report.get("highest_severity", "NONE")).upper()
    if fail_on == "never" or highest == "NONE":
        return False
    return SEVERITY_RANK.get(highest, 0) >= SEVERITY_RANK.get(fail_on.upper(), 4)


def render_lint_text(report: dict[str, Any]) -> str:
    lines = [
        f"cistep lint v{report['version']} | Workflows: {report['workflows_scanned']} | Score: {report['hygiene_score']}/100 (Grade {report['grade']}) | Highest: {report['highest_severity']}",
        "-" * 96,
    ]
    if not report["findings"]:
        lines.append("No security or supply-chain issues found.")
        return "\n".join(lines)
    for f in report["findings"]:
        job_part = f" [job:{f['job_id']}]" if f["job_id"] else ""
        lines.append(f"  [{f['severity']:8s}] {f['rule_id']}  {f['file_path']}:{f['line']}{job_part} — {f['message']}")
    return "\n".join(lines)


def render_lint_sarif(report: dict[str, Any]) -> str:
    lvl = {"CRITICAL": "error", "HIGH": "error", "MEDIUM": "warning", "LOW": "note"}
    rules = [
        {
            "id": r["rule_id"],
            "name": r["category"],
            "shortDescription": {"text": f"{r['rule_id']} ({r['category']})"},
            "help": {"text": r["remediation"]},
            "defaultConfiguration": {"level": lvl.get(r["severity"], "warning")},
            "properties": {"tags": ["security", "github-actions", r["category"]], "severity": r["severity"]},
        }
        for r in LINT_RULES
    ]
    results = [
        {
            "ruleId": f["rule_id"],
            "level": lvl.get(f["severity"], "warning"),
            "message": {"text": f"{f['message']} ({f['evidence']})"},
            "locations": [{
                "physicalLocation": {
                    "artifactLocation": {"uri": f["file_path"]},
                    "region": {"startLine": max(1, int(f["line"]))},
                }
            }],
        }
        for f in report["findings"]
    ]
    return json.dumps({
        "$schema": "https://json.schemastore.org/sarif-2.1.0.json",
        "version": "2.1.0",
        "runs": [{
            "tool": {
                "driver": {
                    "name": "cistep",
                    "version": __version__,
                    "informationUri": "https://github.com/joe-shenouda/cistep",
                    "rules": rules,
                }
            },
            "results": results,
        }],
    }, indent=2)
