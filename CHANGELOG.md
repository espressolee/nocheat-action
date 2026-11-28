# Changelog

## Unreleased (no version bump; the release is the owner's call)

### Behaviour changes: inputs that used to PASS or exit 0 and now do not

- **Unsupported-language source changes now ABSTAIN** (owner decision 2, 2026-11-28). A change to a
  source file in a language no oracle checks (for example `.go`, `.rs`, `.java`, `.rb`, `.c`/`.cpp`,
  `.sh`; full list in `nocheat_gate/diff_scope.py`, `_UNSUPPORTED_SOURCE_EXTENSIONS`) used to give
  `PASS` / `NO_EXECUTABLE_SOURCE_CHANGES`, or `PASS` next to a clean Python change. It now gives
  `ABSTAIN` with `UNSUPPORTED_LANGUAGE_SOURCE_CHANGES: not checked, no oracle for: <files>`. A
  Python `BLOCK` in the same PR stays `BLOCK`. Docs-only, config-only and empty diffs still `PASS`.
  Paths under `fixtures/`, `testdata/`, `__fixtures__/` and paths removed by `exclude-paths` do not count.
