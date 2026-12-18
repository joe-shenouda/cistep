# Contributing to cistep

Thanks for helping improve cistep. The project uses only the Python standard library and edits workflow files without ever dumping YAML through a serializer; contributions must keep it that way.

## Development setup

```bash
python -m pip install --no-deps -e .
python -m unittest discover -s tests -v
cistep doctor
cistep list
```

Requires Python 3.10 or newer. Docker or Podman is optional; the local engine (bash/sh) is used as a fallback and the test suite uses a fake container driver.

## Ground rules

- Keep `dependencies = []` in pyproject.toml; the runtime must stay standard-library only.
- Do not add outbound network imports or telemetry; CI runs a zero-network gate over `src/cistep/`.
- Never rewrite workflow YAML with a YAML dumper. All edits must go through `RunBlockSpan` + `build_patch_proposal` + `apply_patch` so comments and indentation stay byte-identical.
- Every image cistep creates must carry `LABEL cistep.managed=true`; cache/clean may only touch labelled images.
- Secret values must stay masked as `***` in displayed stdout/stderr and `--json` summaries.
- New behaviour needs tests; run the full suite before opening a PR.

## Pull requests

- Keep PRs focused and describe what changed and how you tested it.
- CI must pass on Ubuntu and Windows across Python 3.10, 3.12 and 3.13 plus the zero-network gate (macOS passed the initial matrix runs).
- Report security issues privately as described in SECURITY.md rather than opening a public issue.
