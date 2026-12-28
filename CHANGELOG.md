# Changelog

All notable changes to this project are documented here. The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [0.2.0] - 2026-12-28

### Added

- GitHub Actions runner command files (`GITHUB_ENV`, `GITHUB_PATH`, `GITHUB_OUTPUT`) with `KEY=VALUE` and heredoc `KEY<<EOF` parsing plus `${{ steps.<id>.outputs.<name> }}` expression resolution (`#4`).
- `strategy.matrix` parsing (dimensions, `include`, `exclude`), `${{ matrix.<key> }}` interpolation, and repeatable `--matrix KEY=VALUE` CLI filtering (`#3`).
- `[f]iles` action in the interactive failure debugger showing `docker diff` / `podman diff` container filesystem changes (capped at 80 entries, with clear notice in local engine mode) (`#5`).

### Changed

- README: added the PyPI badge and a live `pipx`/`uvx` install line now that the package is published on PyPI.
- Project Homepage now points to the independent project page at https://www.shenouda.nl/cistep/ while Repository, Issues and Changelog stay on GitHub. The page source lives in `docs/shenouda-page/index.html`.

## [0.1.1] - 2026-12-20

### Changed

- First PyPI release: 0.1.1 is the first tag that contains the OIDC trusted-publishing `.github/workflows/release.yml` workflow, so publishing to PyPI works.

### Fixed

- Hardened the aggregate `ci-ok` job: it now always runs (`if: always()`) and fails unless every required job succeeded, so skipped or failed jobs can no longer satisfy branch protection or Dependabot auto-merge.

## [0.1.0] - 2026-12-18

### Added

- Interactive local GitHub Actions step-debugger with line-aware workflow parser recording exact `run:` block spans.
- Per-step container snapshot cache for Docker/Podman keyed by SHA-256(pre_snapshot, run_cmd, uses, working_directory, env), with cache hits and automatic fallback to a local POSIX shell.
- Failure freeze loop: retry, live edit, interactive shell, unified diff, apply and continue.
- Lossless YAML auto-patcher with unified diff preview and atomic file replacement (comments and indentation preserved byte for byte).
- Expression resolution and secret masking; label-scoped cache cleanup.
- CLI commands: `list`, `run`, `cache`, `clean`, `doctor` and `--version`.
- Cross-platform CI (Ubuntu and Windows on Python 3.10, 3.12 and 3.13), zero-network gate and 15 unit/integration tests.
