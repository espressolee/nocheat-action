# Changelog

## Unreleased (no version bump; the release is the owner's call)

### Behaviour changes: inputs that used to PASS or exit 0 and now do not

- **Unsupported-language source changes now ABSTAIN** (owner decision 2, 2026-11-28). A change to a
  source file in a language no oracle checks (for example `.go`, `.rs`, `.java`, `.rb`, `.c`/`.cpp`,
  `.sh`; full list in `nocheat_gate/diff_scope.py`, `_UNSUPPORTED_SOURCE_EXTENSIONS`) used to give
  `PASS` / `NO_EXECUTABLE_SOURCE_CHANGES`, or `PASS` next to a clean Python change. It now gives
  `ABSTAIN` with `UNSUPPORTED_LANGUAGE_SOURCE_CHANGES: not checked, no oracle for: <files>`. A
  Python `BLOCK` in the same PR stays `BLOCK`. Docs-only, config-only and empty diffs still `PASS`.
  Only **top-level** `fixtures/`, `testdata/` and `__fixtures__/` directories are exempt (a nested
  `src/fixtures/x.go` or `pkg/testdata/x.go` counts), as are paths removed by `exclude-paths`.
  The extension list is a deny list: source in a language that is not on it (for example `.sql`,
  `.vue`, `.pyx`, Dockerfiles) still passes silently.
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
  (`cp -c` clone on macOS, `cp --reflink=auto` on Linux, full copy where cloning is unavailable). If
  the copy fails, no mount is made and the runner is reported unavailable (`ABSTAIN`).
  **Cost:** the copy is repeated for every baseline, probe and mutant snapshot. Measured once on one
  Mac (details in the report): a synthetic `node_modules` of 40,000 files took about 5 s to mount and
  7 s per snapshot, so 24 mutants would exceed the default 120 s budget (an estimate, not an end to
  end run); 5,000 files took 0.7 s and 1 s. Linux is unmeasured. A run that runs out of budget
  scores fewer mutants and can therefore end `ABSTAIN` instead of `PASS` or `BLOCK`.
  **Limits:** an absolute symlink inside `node_modules`, and a `node_modules` symlink committed by
  the PR itself, still lead to the host directory (strict-xfail tests record both); the test process
  runs as the same user and can write to the host path directly.
- **Changed source files that no oracle matches now ABSTAIN** (`NO_ORACLE_MATCHED_CHANGED_SOURCE`),
  for example `Billing.PY`: the diff scope counts the extension case-insensitively but the Python
  oracle matches case-sensitively, so such a change used to be skipped silently and could `PASS`.
- **Repository CI:** `verify-action.yml` Scenario 4 now sets `abstain-policy: warn` explicitly and a
  new Scenario 4b expects exit 3 under the default policy; `nocheat-pr-check.yml`'s enforce job uses
  the default policy, so an `ABSTAIN` on a PR to this repository now fails that job.
