<div align="center">

# cistep

**Kill `git commit -m "fix ci #14"` forever.**

An interactive local step-debugger, per-step Docker/Podman container snapshot cache, and lossless YAML auto-patcher for **GitHub Actions**. Pause on a failing step, drop into a shell or tweak the command live, replay **only that step in ~2 seconds** from the previous step's warm snapshot, and write the verified fix cleanly back into `.github/workflows/*.yml` without touching your comments.

[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)
[![CI](https://github.com/joe-shenouda/cistep/actions/workflows/ci.yml/badge.svg)](https://github.com/joe-shenouda/cistep/actions/workflows/ci.yml)
[![OpenSSF Scorecard](https://raw.githubusercontent.com/joe-shenouda/joe-shenouda/main/assets/badges/scorecard-cistep.svg)](https://securityscorecards.dev/viewer/?uri=github.com/joe-shenouda/cistep)
[![PyPI](https://badgen.net/pypi/v/cistep?color=007ec6)](https://pypi.org/project/cistep/)
[![Python 3.10+](https://img.shields.io/badge/python-3.10%2B-blue.svg)](https://www.python.org/downloads/)
[![Zero dependencies](https://img.shields.io/badge/runtime%20dependencies-0-brightgreen.svg)](#highlights)

![cistep workflow DAG report showing three jobs and CS001-CS008 security findings overlaid per job](docs/assets/screenshot.png)

![cistep terminal demo: CS001-CS008 lint findings, SARIF 2.1.0 export, Mermaid DAG and offline HTML DAG](docs/assets/demo.gif)

</div>

---

Stop debugging CI with `git commit -m "fix ci #14"`. **cistep** runs a GitHub Actions job step by step on your machine, commits a content-addressed container image after every passing step, and lets you replay only the failing step in about a second. When the fix works, cistep writes it back into `.github/workflows/*.yml` without touching a single comment or indentation.

```text
[Base Runner Image: ubuntu:24.04] + copy local repo -> commit step0
       |
       +--> Step 1 (install deps) --> PASS --> commit s1:<cache_key>  [CACHE HIT on next run]
       |
       +--> Step 2 (build app)    --> PASS --> commit s2:<cache_key>  [CACHE HIT on next run]
       |
       +--> Step 3 (lint/test)    --> FAIL (exit 1) --> FREEZE (s2:<cache_key> stays warm!)
                |
                |-- [s] shell  --> docker run -it --rm s2:<cache_key> bash
                |-- [e] edit   --> tweak the command in $EDITOR or inline
                |-- [r] retry  --> replay ONLY Step 3 on s2:<cache_key> (~1.5s)
                `-- PASS!      --> [a]pply unified diff directly into .github/workflows/ci.yml
```


Project page: [www.shenouda.nl/cistep](https://www.shenouda.nl/cistep/).

## Highlights

- **Zero third-party runtime dependencies.** Python 3.10+ standard library only; `dependencies = []`.
- **Per-step snapshot cache.** Every passing step commits a labelled container image keyed by `SHA-256(pre_snapshot, run_cmd, uses, working_directory, env)`. Failed steps never commit, so the pre-step snapshot stays pristine for instant retries.
- **Interactive freeze loop.** Retry, live-edit, open a shell, inspect the diff, continue or quit right at the failing step.
- **Lossless YAML patching.** The parser records exact 1-based `(start_line, end_line, key_indent, is_list_item)` spans for every `run:` block, so the patcher splices only the edited step back into the workflow file. Comments, blank lines and formatting elsewhere are preserved byte for byte.
- **Docker, Podman or local.** `engine = "auto"` picks Docker, then Podman, then a local POSIX shell (bash/sh; Git for Windows bash is detected on Windows).
- **Safe cleanup.** Every image cistep creates carries `LABEL cistep.managed=true`; `cistep cache` and `cistep clean` only ever touch images with that label, and every run container is removed in a `finally` block.

## Requirements

- Python 3.10 or newer
- Docker or Podman for container snapshots, **or** a POSIX shell (bash/sh) for `--engine local`

## Install

```bash
git clone https://github.com/joe-shenouda/cistep.git
cd cistep
python3 -m pip install --no-deps -e .
```

Install from PyPI: `pipx install cistep` or `uvx cistep`.

## Quick start

```bash
cistep doctor                         # diagnose config, engine and workflows
cistep list                           # list workflows, jobs and numbered steps
cistep lint                           # static GitHub Actions security & supply-chain audit (CS001-CS008)
cistep lint --format sarif > ci.sarif # SARIF 2.1.0 export for GitHub Code Scanning
cistep graph ci.yml --format html > dag.html  # visual workflow DAG + security overlay (Mermaid/HTML/JSON)
cistep run ci.yml --job build         # run the job with interactive prompts
cistep run ci.yml --break-at 2        # pause before step 2
cistep run ci.yml --non-interactive --json   # CI-friendly run, machine-readable summary
cistep cache                          # list cached step snapshots
cistep clean                          # remove every cistep-owned snapshot image
```

## Commands

| Command | Description |
| :--- | :--- |
| `cistep list [--root DIR]` | List workflows, jobs, and numbered steps. |
| `cistep lint [WORKFLOW] [--format text\|json\|sarif] [--fail-on critical\|high\|medium\|never] [--root DIR]` | Static GitHub Actions security & supply-chain linter (`CS001`–`CS008`: unpinned action tags, `${{ github.event.* }}` script injection, `pull_request_target` checkout, `permissions: write-all` / missing permissions, secret leaks, missing `timeout-minutes`, self-hosted runners, `curl \| sh`), 0–100 Hygiene Score & Grade (`A+`–`F`), and SARIF 2.1.0 export. |
| `cistep graph [WORKFLOW] [--format mermaid\|html\|json] [--root DIR]` | Export a visual workflow DAG (`needs:` dependencies, triggers, matrix fan-out, step breakdown, and inline security findings) as Mermaid `flowchart TD`, a standalone offline HTML report, or JSON. |
| `cistep run [WORKFLOW] [--job JOB] [--matrix KEY=VAL] [--break-at N] [--engine auto\|docker\|podman\|local] [--no-cache] [--non-interactive] [--json] [--root DIR]` | Run and step-debug a workflow job locally. `WORKFLOW` may be a file path, a file name (`ci.yml`), a stem (`ci`) or a workflow `name:`. |
| `cistep cache [--engine ...] [--root DIR]` | List cached cistep snapshot images. |
| `cistep clean [--engine ...] [--root DIR]` | Remove cistep snapshot images (only those labelled `cistep.managed=true`). |
| `cistep doctor [--root DIR]` | Show version, workspace, config file, detected engine and workflow count. |
| `cistep --version` | Print the version. |

### Debugger keys

When a step fails, cistep freezes on that step (the snapshot from the previous passing step stays warm):

| Key | Action while frozen on failing Step N |
| :--- | :--- |
| `r` (retry) | Spawn a clean container from Step N-1's snapshot and re-execute ONLY Step N. |
| `e` (edit) | Open the failing command in `$EDITOR` / `$VISUAL` (or type a replacement inline) and replay Step N live. |
| `s` (shell) | Drop into an interactive bash/sh shell inside Step N-1's snapshot with the exact job environment variables. |
| `d` (diff) | Print the unified diff against `.github/workflows/<file>.yml` before applying. |
| `a` (apply) | Offered automatically once an edited step passes. Atomically patches the workflow YAML file. |
| `c` (continue) | Continue past the failure to the next step. |
| `q` (quit) | Quit cleanly. |

With `--break-at N`, cistep pauses before Step N and accepts `c` (continue), `e` (edit), `s` (shell) or `q` (quit).

## How it works

### Snapshot chain and cache key

1. **Base snapshot.** A container is created from the runner image (`runs-on` mapped through `[images]`, or the job's `container:` image), the local repository is copied into `/github/workspace`, and the result is committed as `cistep-snap/<workflow>-<job>-step0:latest`.
2. **Per-step cache key.** `SHA-256(pre_snapshot, run_cmd, uses, working_directory, sorted(env))`, truncated to 16 hex characters.
3. **Passing step.** The step runs in a fresh container started from the pre-step snapshot. On exit code 0 the container is committed as `cistep-snap/<workflow>-<job>-s<N>:<cache_key>` with `LABEL cistep.managed=true`; the next step starts from that snapshot. On the next run, an existing image with the same tag is a cache hit and the step is skipped in 0 ms.
4. **Failing step.** The container is removed and nothing is committed, so the pre-step snapshot stays warm while you retry, edit or shell in.
5. **`actions/checkout`.** Recognised and satisfied from the copied local workspace; other `uses:` steps are skipped in v0.1.0.

### Lossless YAML patching

`workflow_parser.py` walks the raw lines of the workflow and records a `RunBlockSpan` for every `run:` (single-line, block scalar `|` / `>`, inline `- run:` list items, nested under `- name:`). `yaml_patcher.py` replaces only the lines in that span, leaves every other line untouched, prints a unified diff, and writes the file atomically (temp file + rename) only after you confirm with `a`.

## Configuration

cistep reads `.cistep.toml` from the workspace root (`--root`, default `.`). Every key is optional:

```toml
[runtime]
engine = "auto"               # "auto" | "docker" | "podman" | "local"
default_image = "ubuntu:24.04"
secrets_file = ".cistep.secrets"
step_timeout_seconds = 300
snapshot_prefix = "cistep-snap"
use_cache = true

[images]
ubuntu-latest = "ubuntu:24.04"
ubuntu-24.04 = "ubuntu:24.04"
ubuntu-22.04 = "ubuntu:22.04"
```

On Python 3.11+ the standard-library `tomllib` is used; on Python 3.10 a small built-in TOML-subset parser handles tables, strings, integers, booleans and lists.

## Expressions and secrets

`${{ env.NAME }}`, `${{ secrets.NAME }}`, `${{ matrix.NAME }}`, `${{ runner.os }}`, `${{ runner.temp }}`, `${{ runner.tool_cache }}` and `${{ github.repository }}`, `${{ github.ref_name }}`, `${{ github.sha }}`, `${{ github.event_name }}`, `${{ github.workspace }}` are resolved in step commands and `env:` values. Unknown expressions resolve to an empty string.

Secrets are read from the file named by `secrets_file` (default `.cistep.secrets`, gitignored) in `KEY=value` lines. Values of 4+ characters are masked as `***` in the stdout/stderr the debugger prints and in the `--json` summary (command, stdout, stderr). Never commit `.cistep.secrets`.

```dotenv
# .cistep.secrets  (gitignored)
API_KEY=your-token-here
```

## Limitations in v0.1.0

- External `uses:` actions are skipped (only `actions/checkout` is special-cased to sync the local workspace).
- `if:` expressions are parsed into `if_expr` but not evaluated yet: every step runs.
- `strategy.matrix` and service containers are not expanded yet.
- `GITHUB_ENV`, `GITHUB_PATH` and `GITHUB_OUTPUT` are not bridged between steps yet.
- Local mode runs each step in a fresh POSIX shell process from the repository root; it does not reset files between steps the way container snapshots do.
- The container snapshot engine talks to the real `docker` / `podman` CLI. Without either installed, `engine = "auto"` falls back to `local`.

## Repository layout

```text
cistep/
|-- pyproject.toml          # Zero third-party deps; entrypoint cistep = "cistep.cli:main"
|-- .cistep.toml            # Runner image map, engine, timeout, cache settings
|-- AGENTS.md / SECURITY.md / CONTRIBUTING.md / CHANGELOG.md / LICENSE / README.md
|-- docs/assets/demo.gif
|-- .github/
|   |-- workflows/{ci,release,dependabot-auto-merge,scorecard}.yml
|   |-- dependabot.yml
|   |-- CODEOWNERS
|   |-- PULL_REQUEST_TEMPLATE.md
|   |-- ISSUE_TEMPLATE/
|-- src/cistep/
|   |-- __init__.py  __main__.py  models.py  config.py  expressions.py
|   |-- workflow_parser.py  yaml_patcher.py  runtime.py  debugger.py  cli.py
|-- tests/test_cistep.py
```

## Development

```bash
python3 -m pip install --no-deps -e .
python3 -m unittest discover -s tests -v
```

CI runs the same suite on Ubuntu and Windows across Python 3.10, 3.12 and 3.13 plus a zero-network gate over `src/cistep/`, then self-checks with `cistep doctor && cistep list` (macOS passed the initial matrix runs). The suite exercises the local engine end to end and a fake Docker driver for snapshot commit and cache-hit logic.

## Roadmap

1. **v0.2.0 — Matrix expansion and service containers:** expand `strategy.matrix` combinations (`--matrix python-version=3.12`) and spin up job services (Postgres, Redis) on an ephemeral Docker bridge network attached to each step container.
2. **v0.3.0 — Persistent `GITHUB_ENV` / `GITHUB_PATH` / `GITHUB_OUTPUT` bridging:** mount ephemeral runner files so outputs written by Step N propagate into Step N+1's snapshot environment and `${{ steps.<id>.outputs.* }}` expressions.
3. **v0.4.0 — Local composite and JavaScript action execution:** run local composite actions (`uses: ./.github/actions/...`) and cache external GitHub Actions locally with Node 20/22 inside the runner image.
4. **v0.5.0 — Filesystem diff inspector between snapshots:** add a `[f]iles` command inside the frozen debugger prompt running `docker diff` so you can inspect every file created or modified by any step.

## Contributing

Contributions are welcome. See [CONTRIBUTING.md](CONTRIBUTING.md) for development setup, ground rules and the pull-request checklist. Release history lives in [CHANGELOG.md](CHANGELOG.md), and questions or ideas are welcome in [Discussions](https://github.com/joe-shenouda/cistep/discussions).

## License

MIT © Joe Shenouda
