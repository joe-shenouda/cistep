"""Command-line interface for cistep."""
from __future__ import annotations

import argparse
import json
import shutil
import sys
from pathlib import Path

from cistep import __version__
from cistep.config import load_config
from cistep.debugger import StepDebugger
from cistep.expressions import load_secrets_file, mask_secrets
from cistep.runtime import RuntimeErrorCistep, SnapshotRuntime, detect_engine
from cistep.workflow_parser import discover_workflows, expand_job_matrix, parse_workflow_text


def _parse_matrix_args(items: list[str] | None) -> dict[str, str]:
    filters: dict[str, str] = {}
    for raw in items or ():
        if "=" not in raw:
            raise ValueError(f"Invalid --matrix argument '{raw}': expected KEY=VALUE")
        k, v = raw.split("=", 1)
        k = k.strip()
        if not k:
            raise ValueError(f"Invalid --matrix argument '{raw}': empty key")
        filters[k] = v.strip()
    return filters


def _resolve_workflow(root: Path, target: str | None):
    wfs = discover_workflows(root)
    if target:
        direct = Path(target)
        if direct.is_file():
            return parse_workflow_text(direct.resolve(), direct.read_text(encoding="utf-8"))
        for wf in wfs:
            if wf.path.name == target or wf.path.stem == target or wf.name.lower() == target.lower():
                return wf
        raise FileNotFoundError(f"Workflow not found: {target}")
    if not wfs:
        raise FileNotFoundError(f"No workflows found in {root / '.github' / 'workflows'}")
    return wfs[0]


def _cmd_list(args: argparse.Namespace) -> int:
    wfs = discover_workflows(Path(args.root).resolve())
    if not wfs:
        print("No workflows found in .github/workflows/")
        return 0
    for wf in wfs:
        print(f"Workflow: {wf.path.name} ({wf.name})")
        for jid, job in wf.jobs.items():
            mat_note = f" [matrix: {', '.join(job.matrix.keys())}]" if job.matrix else ""
            print(f"  Job: {jid}  [runs-on: {job.runs_on}]{mat_note} ({len(job.steps)} steps)")
            for s in job.steps:
                kind = f"uses: {s.uses}" if s.uses else f"run: {s.run.splitlines()[0][:60] if s.run else ''}"
                print(f"    {s.index:2d}. {s.name:30s}  {kind}")
    return 0


def _cmd_run(args: argparse.Namespace) -> int:
    root = Path(args.root).resolve()
    cfg = load_config(root)
    wf = _resolve_workflow(root, args.workflow)
    job = wf.jobs.get(args.job) if args.job else next(iter(wf.jobs.values()), None)
    if job is None:
        sys.stderr.write(f"Job not found in {wf.path.name}\n")
        return 2
    filters = _parse_matrix_args(args.matrix)
    combos = expand_job_matrix(job, filters or None)
    debugger = StepDebugger(cfg, SnapshotRuntime(cfg, engine=args.engine))
    summaries = [
        (
            combo,
            debugger.run_job(
                wf,
                job,
                break_at=args.break_at,
                use_cache=not args.no_cache and cfg.use_cache,
                interactive=not args.non_interactive and sys.stdin.isatty(),
                matrix=combo or None,
            ),
        )
        for combo in combos
    ]
    all_passed = all(s.all_passed for _, s in summaries)
    if args.json:
        secrets = load_secrets_file(root / cfg.secrets_file)

        def _mask_steps(summary):
            steps_payload = []
            for res in summary.results:
                entry = res.to_dict()
                for field in ("command", "stdout", "stderr"):
                    entry[field] = mask_secrets(str(entry[field]), secrets)
                steps_payload.append(entry)
            return steps_payload

        if len(summaries) == 1:
            combo, summary = summaries[0]
            payload = {
                "workflow": summary.workflow_name,
                "job": summary.job_id,
                "all_passed": summary.all_passed,
                "patches_applied": summary.patches_applied,
                "steps": _mask_steps(summary),
            }
            if combo:
                payload["matrix"] = combo
            print(json.dumps(payload, indent=2))
        else:
            print(
                json.dumps(
                    {
                        "workflow": wf.name,
                        "job": job.job_id,
                        "all_passed": all_passed,
                        "runs": [
                            {
                                "matrix": combo,
                                "all_passed": s.all_passed,
                                "patches_applied": s.patches_applied,
                                "steps": _mask_steps(s),
                            }
                            for combo, s in summaries
                        ],
                    },
                    indent=2,
                )
            )
    return 0 if all_passed else 1


def _cmd_cache(args: argparse.Namespace) -> int:
    snaps = SnapshotRuntime(load_config(Path(args.root).resolve()), engine=args.engine).list_cached_snapshots()
    print("\n".join(f"  {l}" for l in snaps) if snaps else "No cached cistep snapshots found.")
    return 0


def _cmd_clean(args: argparse.Namespace) -> int:
    n = SnapshotRuntime(load_config(Path(args.root).resolve()), engine=args.engine).clean_snapshots()
    print(f"Removed {n} cistep snapshot image(s).")
    return 0


def _cmd_doctor(args: argparse.Namespace) -> int:
    root = Path(args.root).resolve()
    cfg = load_config(root)
    print(f"cistep doctor (v{__version__})\n  Workspace : {root}\n  Config    : {cfg.config_file or '(defaults)'}")
    print(f"  Engine    : {detect_engine(cfg.engine)} (docker={bool(shutil.which('docker'))}, podman={bool(shutil.which('podman'))})")
    print(f"  Workflows : {len(discover_workflows(root))} file(s) in .github/workflows/")
    return 0


from cistep.graph import build_workflow_graph, render_html_graph, render_mermaid_graph
from cistep.linter import lint_workspace, render_lint_sarif, render_lint_text, should_fail_lint


def _cmd_lint(args: argparse.Namespace) -> int:
    root = Path(args.root).resolve()
    report = lint_workspace(root, args.workflow)
    if args.format == "json":
        print(json.dumps(report, indent=2))
    elif args.format == "sarif":
        print(render_lint_sarif(report))
    else:
        print(render_lint_text(report))
    return 1 if should_fail_lint(report, args.fail_on) else 0


def _cmd_graph(args: argparse.Namespace) -> int:
    root = Path(args.root).resolve()
    wf = _resolve_workflow(root, args.workflow)
    graph = build_workflow_graph(wf.path, wf.path.read_text(encoding="utf-8"))
    if args.format == "json":
        print(json.dumps(graph, indent=2))
    elif args.format == "html":
        print(render_html_graph(graph))
    else:
        print(render_mermaid_graph(graph), end="")
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="cistep", description="Interactive step-debugger, security linter & DAG visualizer for GitHub Actions.")
    p.add_argument("--version", action="version", version=f"cistep {__version__}")
    sub = p.add_subparsers(dest="subcommand", required=True)
    pl = sub.add_parser("list", help="List workflows, jobs, and numbered steps")
    pl.add_argument("--root", default=".")
    pl.set_defaults(func=_cmd_list)
    pr = sub.add_parser("run", help="Run & step-debug a workflow job locally")
    pr.add_argument("workflow", nargs="?", default=None)
    pr.add_argument("--job", default=None)
    pr.add_argument("--matrix", action="append", default=None, help="Filter matrix combination as KEY=VALUE (repeatable)")
    pr.add_argument("--break-at", type=int, default=None)
    pr.add_argument("--engine", choices=["auto", "docker", "podman", "local"], default=None)
    pr.add_argument("--no-cache", action="store_true")
    pr.add_argument("--non-interactive", action="store_true")
    pr.add_argument("--json", action="store_true")
    pr.add_argument("--root", default=".")
    pr.set_defaults(func=_cmd_run)
    pli = sub.add_parser("lint", help="Static GitHub Actions security & supply-chain linter (CS001-CS008)")
    pli.add_argument("workflow", nargs="?", default=None)
    pli.add_argument("--format", choices=["text", "json", "sarif"], default="text")
    pli.add_argument("--fail-on", choices=["critical", "high", "medium", "never"], default="high")
    pli.add_argument("--root", default=".")
    pli.set_defaults(func=_cmd_lint)
    pg = sub.add_parser("graph", help="Export visual workflow DAG with security overlays (Mermaid/HTML/JSON)")
    pg.add_argument("workflow", nargs="?", default=None)
    pg.add_argument("--format", choices=["mermaid", "html", "json"], default="mermaid")
    pg.add_argument("--root", default=".")
    pg.set_defaults(func=_cmd_graph)
    pc = sub.add_parser("cache", help="List cached step snapshots")
    pc.add_argument("--engine", choices=["auto", "docker", "podman", "local"], default=None)
    pc.add_argument("--root", default=".")
    pc.set_defaults(func=_cmd_cache)
    px = sub.add_parser("clean", help="Remove cistep snapshot images")
    px.add_argument("--engine", choices=["auto", "docker", "podman", "local"], default=None)
    px.add_argument("--root", default=".")
    px.set_defaults(func=_cmd_clean)
    pd = sub.add_parser("doctor", help="Diagnose runtime and workflows")
    pd.add_argument("--root", default=".")
    pd.set_defaults(func=_cmd_doctor)
    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        return int(args.func(args))
    except (FileNotFoundError, ValueError) as exc:
        sys.stderr.write(f"cistep: {exc}\n")
        return 2
    except RuntimeErrorCistep as exc:
        sys.stderr.write(f"cistep: {exc}\n")
        return 2
    except KeyboardInterrupt:
        sys.stderr.write("\ncistep: interrupted\n")
        return 130
