"""Visual GitHub Actions workflow DAG & security overlay exporter (Mermaid, HTML, JSON)."""
from __future__ import annotations

import html
import json
import re
from pathlib import Path
from typing import Any

from cistep import __version__
from cistep.linter import lint_workflow_text
from cistep.workflow_parser import expand_job_matrix, parse_workflow_text


def _extract_job_needs(text: str, job_ids: list[str]) -> dict[str, list[str]]:
    """Extract `needs:` dependencies for each job from raw workflow YAML lines."""
    lines = text.splitlines()
    starts: list[tuple[str, int]] = []
    for jid in job_ids:
        pat = re.compile(rf"^\s+{re.escape(jid)}\s*:")
        for idx, ln in enumerate(lines):
            if pat.match(ln):
                starts.append((jid, idx))
                break
    starts.sort(key=lambda kv: kv[1])
    needs_map: dict[str, list[str]] = {jid: [] for jid in job_ids}
    for pos, (jid, s_idx) in enumerate(starts):
        e_idx = starts[pos + 1][1] if pos + 1 < len(starts) else len(lines)
        block = lines[s_idx:e_idx]
        i = 0
        while i < len(block):
            m = re.match(r"^(\s+)needs\s*:\s*(.*)$", block[i])
            if m:
                indent = len(m.group(1))
                rest = m.group(2).split("#", 1)[0].strip()
                if rest.startswith("[") and rest.endswith("]"):
                    items = [x.strip().strip("'\"") for x in rest[1:-1].split(",") if x.strip()]
                    needs_map[jid].extend(items)
                elif rest:
                    needs_map[jid].append(rest.strip("'\""))
                else:
                    j = i + 1
                    while j < len(block):
                        m_item = re.match(r"^(\s+)-\s+(.+)$", block[j])
                        if m_item and len(m_item.group(1)) >= indent:
                            needs_map[jid].append(m_item.group(2).split("#", 1)[0].strip().strip("'\""))
                            j += 1
                        elif not block[j].strip():
                            j += 1
                        else:
                            break
                    i = j - 1
            i += 1
    return needs_map


def _extract_triggers(text: str) -> list[str]:
    triggers: list[str] = []
    lines = text.splitlines()
    for idx, ln in enumerate(lines):
        m = re.match(r"^on\s*:\s*(.*)$", ln)
        if not m:
            continue
        rest = m.group(1).split("#", 1)[0].strip()
        if rest.startswith("[") and rest.endswith("]"):
            triggers.extend(x.strip().strip("'\"") for x in rest[1:-1].split(",") if x.strip())
        elif rest:
            triggers.append(rest.strip("'\""))
        else:
            for sub in lines[idx + 1:]:
                if sub and not sub[0].isspace():
                    break
                m_sub = re.match(r"^\s{1,4}([A-Za-z0-9_-]+)\s*:", sub)
                if m_sub:
                    triggers.append(m_sub.group(1))
        break
    return triggers or ["workflow_dispatch"]


def build_workflow_graph(path: Path, text: str) -> dict[str, Any]:
    wf = parse_workflow_text(path, text)
    findings = lint_workflow_text(path, text, display_path=path.name)
    needs_map = _extract_job_needs(text, list(wf.jobs.keys()))
    triggers = _extract_triggers(text)

    findings_by_job: dict[str, list[dict[str, Any]]] = {}
    wf_findings: list[dict[str, Any]] = []
    for f in findings:
        if f.job_id:
            findings_by_job.setdefault(f.job_id, []).append(f.to_dict())
        else:
            wf_findings.append(f.to_dict())

    nodes: list[dict[str, Any]] = []
    edges: list[dict[str, str]] = []
    for jid, job in wf.jobs.items():
        combos = expand_job_matrix(job)
        j_findings = findings_by_job.get(jid, [])
        nodes.append({
            "id": jid,
            "name": job.name or jid,
            "runs_on": job.runs_on,
            "step_count": len(job.steps),
            "matrix_size": len(combos),
            "needs": needs_map.get(jid, []),
            "finding_count": len(j_findings),
            "max_severity": j_findings[0]["severity"] if j_findings else "NONE",
            "steps": [{"index": s.index, "name": s.name, "uses": s.uses, "has_run": bool(s.run)} for s in job.steps],
            "findings": j_findings,
        })
        for dep in needs_map.get(jid, []):
            edges.append({"from": dep, "to": jid})

    return {
        "version": __version__,
        "workflow": wf.name,
        "file": path.name,
        "triggers": triggers,
        "nodes": nodes,
        "edges": edges,
        "workflow_findings": wf_findings,
        "total_findings": len(findings),
    }


def _safe_id(raw: str) -> str:
    return re.sub(r"[^A-Za-z0-9_]", "_", raw)


def render_mermaid_graph(graph: dict[str, Any]) -> str:
    lines = ["flowchart TD"]
    trig_label = ", ".join(graph["triggers"]).replace('"', "'")
    lines.append(f'    TRIGGER(["on: {trig_label}"])')
    for n in graph["nodes"]:
        nid = _safe_id(n["id"])
        mat = f" x{n['matrix_size']}" if n["matrix_size"] > 1 else ""
        risk = f" | {n['finding_count']} {n['max_severity']}" if n["finding_count"] else " | CLEAN"
        label = f"{n['name']} [{n['runs_on']}{mat}] ({n['step_count']} steps{risk})".replace('"', "'")
        lines.append(f'    {nid}["{label}"]')
        if not n["needs"]:
            lines.append(f"    TRIGGER --> {nid}")
    for e in graph["edges"]:
        lines.append(f"    {_safe_id(e['from'])} --> {_safe_id(e['to'])}")
    return "\n".join(lines) + "\n"


def render_html_graph(graph: dict[str, Any]) -> str:
    mermaid_src = render_mermaid_graph(graph)
    cards = []
    for n in graph["nodes"]:
        sev = n["max_severity"]
        cls = "crit" if sev == "CRITICAL" else ("high" if sev == "HIGH" else ("med" if sev == "MEDIUM" else "ok"))
        needs_txt = ", ".join(n["needs"]) if n["needs"] else "trigger"
        steps_li = "".join(
            f"<li><code>#{s['index']}</code> {html.escape(s['name'])} "
            f"<span class='muted'>{html.escape(s['uses'] or ('run' if s['has_run'] else ''))}</span></li>"
            for s in n["steps"]
        )
        find_li = "".join(
            f"<div class='find {f['severity'].lower()}'><b>[{html.escape(f['severity'])}] {html.escape(f['rule_id'])}</b> "
            f"(line {f['line']}): {html.escape(f['message'])}</div>"
            for f in n["findings"]
        )
        cards.append(
            f"<div class='job-card {cls}'>"
            f"<div class='job-hdr'><b>{html.escape(n['name'])}</b> <span class='badge {cls}'>{html.escape(sev if n['finding_count'] else 'CLEAN')}</span></div>"
            f"<div class='muted'>id: <code>{html.escape(n['id'])}</code> · runner: <code>{html.escape(n['runs_on'])}</code> · matrix: x{n['matrix_size']} · needs: {html.escape(needs_txt)}</div>"
            f"{find_li}<ol class='steps'>{steps_li}</ol></div>"
        )
    wf_find = "".join(
        f"<div class='find {f['severity'].lower()}'><b>[{html.escape(f['severity'])}] {html.escape(f['rule_id'])}</b> "
        f"(line {f['line']}): {html.escape(f['message'])}</div>"
        for f in graph["workflow_findings"]
    )
    return (
        f"<!doctype html><html lang='en'><head><meta charset='utf-8'>"
        f"<title>cistep graph — {html.escape(graph['workflow'])}</title>"
        "<style>body{font-family:system-ui,sans-serif;background:#0d1117;color:#e6edf3;margin:0;padding:24px}"
        ".wrap{max-width:1180px;margin:0 auto}.hdr{display:flex;justify-content:space-between;align-items:center;border-bottom:1px solid #30363d;padding-bottom:14px;margin-bottom:18px}"
        ".grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(310px,1fr));gap:14px}"
        ".job-card{background:#161b22;border:1px solid #30363d;border-top:4px solid #238636;border-radius:10px;padding:14px}"
        ".job-card.crit{border-top-color:#f85149}.job-card.high{border-top-color:#e3b341}.job-card.med{border-top-color:#58a6ff}"
        ".job-hdr{display:flex;justify-content:space-between;align-items:center;margin-bottom:6px}"
        ".badge{padding:2px 8px;border-radius:6px;font-size:11px;font-weight:700}.badge.crit{background:#da3633;color:#fff}.badge.high{background:#d29922;color:#000}.badge.med{background:#1f6feb;color:#fff}.badge.ok{background:#238636;color:#fff}"
        ".muted{color:#8b949e;font-size:12px}.steps{padding-left:18px;font-size:13px;margin:10px 0 0}"
        ".find{margin:8px 0;padding:6px 10px;border-radius:6px;font-size:12px;background:#21262d;border-left:4px solid #e3b341}"
        ".find.critical{border-left-color:#f85149}pre{background:#161b22;border:1px solid #30363d;border-radius:8px;padding:12px;overflow-x:auto;font-size:12px}</style></head>"
        f"<body><div class='wrap'><div class='hdr'><div><h2 style='margin:0'>cistep Workflow DAG — {html.escape(graph['workflow'])}</h2>"
        f"<div class='muted'>{html.escape(graph['file'])} · triggers: {html.escape(', '.join(graph['triggers']))} · {len(graph['nodes'])} job(s) · {graph['total_findings']} security finding(s)</div></div></div>"
        f"{wf_find}<div class='grid'>{''.join(cards)}</div>"
        f"<h3>Mermaid DAG</h3><pre>{html.escape(mermaid_src)}</pre></div></body></html>"
    )
