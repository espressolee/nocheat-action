# Changelog

## Unreleased (no version bump; the release is the owner's call)

### Behaviour changes: inputs that used to PASS or exit 0 and now do not

- **Unknown changed files now ABSTAIN** (owner decision 2, 2026-11-28, scope widened the same day
  from "listed languages" to "everything that is not known"). A changed path that is neither a
  supported source (`.py`, TS/JS) nor a *known non-source* makes the verdict `ABSTAIN` and the reason
  names the files (first five and the total): `UNSUPPORTED_LANGUAGE_SOURCE_CHANGES` for listed
  languages (`.go .rs .java .rb .c .cpp .sh` ...) and `UNRECOGNIZED_CHANGED_FILES` for everything
  else (extension-less files, binaries, `.sql`, `.vue`, `.pyx`, `Makefile`, `Dockerfile`, workflow
  YAML, `package.json`, `pyproject.toml`, lock files, generic `.json/.yaml/.toml/.ini/.csv/.txt/.log`,
  `.d.ts`, `.pyi`, submodule pointers, symlinks, files under `fixtures/` or `testdata/` at any depth).
  This used to be `PASS`, or `PASS` next to a clean Python change. A `BLOCK` in the same PR stays
  `BLOCK`; paths removed by `exclude-paths` are not counted. Renames count both paths, deletions and
  mode-only changes count. Empty diffs still `PASS`.
  **Default known non-source list** (narrow on purpose): `.md .markdown .rst .adoc`, images and
  documents `.png .jpg .jpeg .gif .webp .ico .bmp .svg .pdf`, and `LICENSE/LICENCE/COPYING/NOTICE/
  AUTHORS/CONTRIBUTORS/CHANGELOG/README` without extension or with `.txt`. Nothing that can change
  what runs or which dependencies are installed is on it. Lock files are deliberately not on it
  (they decide which dependency versions the tests run against).
  **Extend it per repository** with `.nocheat-config.json` (read from the *base* commit):
  `{"non_source_paths": ["**/*.log", "*.tex", "docs/tex/**"]}` (`*`/`?` stay inside a directory, `**`
  crosses directories, a pattern without `/` matches the file name at any depth). A PR that adds,
  edits, renames or deletes that file gets `NONSOURCE_CONFIG_CHANGE_REQUIRES_REVIEW` and the new
  content is not applied; an unusable base config gives `NONSOURCE_CONFIG_INVALID` and no extras.
  The config file itself is never a known non-source. The earlier top-level `fixtures/`/`testdata/`
  exemption is gone; add `testdata/**` to the config if you want it.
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
  used to land in the host directory and carry over to later runs. The directory is now **copied once
  per gate run** (`cp -c` clone on macOS, `cp --reflink=auto` on Linux, full copy where cloning is
  unavailable; once more for each ancestor or package-local `node_modules`), and the baseline, probe
  and mutant snapshots of that run all use that one copy through a symlink. If the copy fails, no
  mount is made and the runner is reported unavailable (`ABSTAIN`).
  **Links that leave the copy are refused:** a symlink inside `node_modules` whose target is outside
  the run (absolute, or relative and climbing out) makes the workspace unusable and the verdict
  `ABSTAIN` with `NODE_MODULES_LINK_OUTSIDE_COPY: <link> -> <target>`; a `node_modules` symlink committed
  by the PR (at any depth) gives `NODE_MODULES_SYMLINK_COMMITTED: <path> -> <target>`.
  **Limits:** because the snapshots of one run share the copy, a write by one mutant's tests is visible
  to the next mutant's tests (the host and other runs are not affected); the test process runs as the
  same user and can write to the host path directly. Making the shared copy read-only was not enabled:
  tools that write under `node_modules` (for example a Vite cache directory) would fail, which is
  unverified here because no Node tooling was run.
  **Cost** (one Mac, synthetic files, the numbers are in the report): 40,000 files took about 9 s to
  copy once (5,000 files: 1 s) and a snapshot then costs a symlink instead of a copy, so a 26-snapshot run
  (baseline, probe, 24 mutants) pays one copy instead of 27. Linux is unmeasured.
- **Changed source files that no oracle matches now ABSTAIN** (`NO_ORACLE_MATCHED_CHANGED_SOURCE`),
  for example `Billing.PY`: the diff scope counts the extension case-insensitively but the Python
  oracle matches case-sensitively, so such a change used to be skipped silently and could `PASS`.
- **Repository CI:** `verify-action.yml` Scenario 4 now sets `abstain-policy: warn` explicitly and a
  new Scenario 4b expects exit 3 under the default policy; `nocheat-pr-check.yml`'s enforce job uses
  the default policy, so an `ABSTAIN` on a PR to this repository now fails that job.
