# Security Policy

cistep executes the commands of your GitHub Actions workflows locally, with your privileges. It is a developer tool: only run it against repositories whose workflows you trust.

## Design guarantees

1. **Secret isolation.** Never commit `.cistep.secrets` (it is gitignored). Secret values are loaded at runtime, substituted only through `${{ secrets.* }}` expressions, and masked as `***` in the stdout/stderr that cistep displays. Secret values shorter than 4 characters are not masked, and secrets are passed to step processes as environment variables, so they are visible to those processes and to anything that can inspect your local container or process environment.
2. **Snapshot hygiene.** Every snapshot carries `LABEL cistep.managed=true`. `cistep cache` and `cistep clean` filter on that label, so `cistep clean` never deletes user Docker images.
3. **Ephemeral containers.** Every run container is removed in a `finally` block (`docker rm -f` / `podman rm -f`), leaving zero zombie containers after a run, pass or fail.
4. **Minimal, atomic YAML edits.** cistep never dumps YAML through a serializer. It replaces only the line span of the `run:` block of the step you edited and writes the file through a temporary file followed by an atomic rename.
5. **No third-party dependencies.** The package imports only the Python standard library, so there is no dependency supply chain to compromise.

## Reporting a vulnerability

Please report security issues privately through GitHub's [private vulnerability reporting](https://github.com/joe-shenouda/cistep/security/advisories/new) (Security tab, "Report a vulnerability") instead of opening a public issue.
