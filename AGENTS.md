# AGENTS.md

- Install editable: `python3 -m pip install --no-deps -e .`
- Run tests: `python3 -m unittest discover -s tests -v`
- Rules: Keep `dependencies = []` (stdlib only); never rewrite YAML via naive dump (always preserve comments via `RunBlockSpan`).

## Module map

| Module | Responsibility |
| :--- | :--- |
| `src/cistep/workflow_parser.py` | Line-aware parser: jobs, `runs-on`, `container`, `env`, `defaults`, and single/multi-line `run:` blocks with exact line spans. |
| `src/cistep/yaml_patcher.py` | Unified diffs and atomic replacement of only the edited `run:` span while preserving comments and indentation. |
| `src/cistep/expressions.py` | `${{ env.* }}`, `${{ secrets.* }}`, `${{ github.* }}`, `${{ runner.* }}` resolution and secret masking. |
| `src/cistep/runtime.py` | Docker/Podman image creation, per-step commit snapshots, cache hits, interactive shells, label-based cleanup, local fallback. |
| `src/cistep/debugger.py` | `--break-at` breakpoints and the failure freeze loop: `[r]etry / [e]dit / [s]hell / [d]iff / [a]pply / [q]uit`. |
| `src/cistep/config.py` | Zero-dependency `.cistep.toml` loader (`tomllib` with a Python 3.10 fallback). |
| `src/cistep/models.py` | Frozen dataclasses: `RunBlockSpan`, `StepSpec`, `JobSpec`, `WorkflowSpec`, `StepResult`, `PatchProposal`. |
| `src/cistep/cli.py` | `list`, `run`, `cache`, `clean`, `doctor` commands. |
| `tests/test_cistep.py` | Unit, interactive replay-patch integration, CLI, and fake-Docker snapshot/cache tests. |

## Conventions

- Python 3.10+ compatible; use `from __future__ import annotations`.
- Keep the test suite runnable on Windows, macOS and Linux (tests use the local engine and a fake container driver; no Docker daemon required).
- Workflow edits made by the tool must go through `RunBlockSpan` + `build_patch_proposal` + `apply_patch`, never through a YAML dumper.
