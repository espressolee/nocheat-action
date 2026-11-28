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
- **`ABSTAIN` now exits 3 in `enforce` mode by default** (owner decision 3, 2026-11-28). Before, an
  `ABSTAIN` exited `0` unless `abstain-policy: fail` was set. `--abstain-policy` (and the Action input)
  is now unset by default, which means `fail` in `enforce`; an explicit `warn` still exits `0`
  and always wins. `observe` mode still always exits `0`. The Action input default changed from
  `warn` to empty. Anyone who relied on the old default must now set `abstain-policy: warn`.
  The step summary states the exit code of an enforce-mode `ABSTAIN`.

  | mode | `abstain-policy` | PASS | ABSTAIN | BLOCK | BASELINE_FAIL |
  |---|---|:-:|:-:|:-:|:-:|
  | observe | any | 0 | 0 | 0 | 0 |
  | enforce | unset (default) | 0 | **3** (was 0) | 2 | 1 |
  | enforce | `fail` | 0 | 3 | 2 | 1 |
  | enforce | `warn` | 0 | 0 | 2 | 1 |

### Other changes

- **Host `node_modules` is mounted as an isolated copy, not a shared writable symlink** (owner
  decision 4, 2026-11-28). A test runner's writes under `node_modules` (for example `.vite` caches)
  used to land in the host directory and carry over to later runs. They now stay inside the run
  (copy-on-write clone on macOS APFS and reflink-capable Linux file systems, full copy otherwise,
  so a TS/JS run on other file systems can be slower and use more disk). If the copy fails, no
  mount is made and the runner is reported unavailable (`ABSTAIN`). This is a behaviour change only
  for TS/JS runs; no result that was PASS or BLOCK changes by itself.
