# Tapir Fork Status

Page: https://claude.ai/artifact/7UsLxgMcZRai2vNPNSoBgx

What Ben's fork got accepted upstream (ENZYME-APD/tapir-archicad-automation), and what the build Ben runs
(`ben/stable`, plus `ben/next` under test) still carries on top of the upstream release.

- `build.py` reads git and GitHub (`gh`), joins them with `curated.json`, and writes `facts.json` and `index.html`.
- `curated.json` holds only what git and GitHub can't say: each merged PR's theme, each carried change's
  reason, branch, commits and issue file, and the upstream issues we wait on.

To update: edit `curated.json` for what changed, run `python3 -I artifacts/fork-upstream-status/build.py
[--tag <release>]`, fix any "check failed" lines it prints (a commit on top of the release that no carried
change lists), then publish `index.html` with the Artifact tool to the URL above.

This page lives on branch `ben/artifacts` (worktree `.claude/worktrees/artifacts`, branched from `main`), so its commits stay out of
the builds and out of the "carried on top" check.
