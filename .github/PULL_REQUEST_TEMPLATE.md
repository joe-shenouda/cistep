## What does this PR change?

<!-- One or two sentences: what changed and why? -->

## Checklist

- [ ] No third-party runtime dependency added (dependencies = [] in pyproject.toml)
- [ ] No outbound network calls added (zero-network gate passes)
- [ ] YAML edits go through RunBlockSpan + build_patch_proposal + apply_patch
- [ ] Secret values remain masked in output and JSON summaries
- [ ] Full test suite passes locally: python -m unittest discover -s tests -v
- [ ] README / SECURITY.md / CHANGELOG.md updated where relevant
