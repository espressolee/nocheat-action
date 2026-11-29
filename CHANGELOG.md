# Changelog

## Unreleased (v0.1.8 candidate; no version bump, no tag: the release is the owner's call)

### Behaviour changes: inputs that used to PASS or exit 0 and now do not

- **Linux CI finding (`ubuntu-latest` run 46261565986 on 691d509d1944): `_blake2`, `_hashlib`, `_sha2` and `_sha512` are now harness-shadowable.**
  Linux `actions/setup-python` CPython builds load these `hashlib` C extensions from lib-dynload, so a pytest run imports
  them from `sys.path` (macOS builds link them in); a business file with one of these names in a test directory is now harness.

- **REVIEW_AGY_CC4F648 (2026-11-29) Must-Fix #1, reproduced first (`tests/test_review_agy_final.py::test_r2_*`).**
  The test-directory harness rule no longer depends on the directory's name. A directory that holds a pytest test
  file (or `conftest.py`) at the base or the head counts as a test directory: the first directory above the file
  without an `__init__.py` (pytest's `prepend` mode puts it on `sys.path`) unless that is the repository root or a
  top-level `src`/`lib`, and the `__init__.py` of the file's own package. Before, `a/test_ok.py` + `a/billing.py`
  (shadowing the root `billing.py`) or + `a/__init__.py`, and a base `spec/test_*.py` + a PR `spec/billing.py` or
  `spec/__init__.py`, turned a weak-test `BLOCK` into `PASS` (20/20 mutants killed). A production package above an
  in-package test directory (`pkg/__init__.py` above `pkg/tests/`) stays production. Must-Fix #2 (`_tokenize`
  "3.12+") did not reproduce: CPython 3.11.13 has `_tokenize` built in and lists it in `sys.stdlib_module_names`.
- **Final review repairs (REVIEW_AGY_FINAL, 2026-11-29), each reproduced by a failing test first
  (`tests/test_review_agy_final.py`).** This item overrides the items below where they differ.
  (1) *Shadowing list re-measured the way the gate runs pytest.* `tests/measure_pytest_stdlib_imports.py` now runs
  `python -B -m pytest` in a subprocess (the gate's own command, passing and failing suite) and dumps
  `sys.modules` at exit. On CPython 3.11/3.12/3.13 (venv), 3.12 (no venv) and 3.14 with pytest 9.1.1 it found
  modules the earlier in-process 3.14-only measurement missed: `_compression` (3.11–3.13 `bz2`/`lzma`; a
  `_compression.py` killer turned a weak-test `BLOCK` into `PASS` on 3.12), `calendar`, `html`, `quopri`,
  `rlcompleter`, `runpy` (frozen in release builds, so not exploitable there; listed for `frozen_modules=off`), and
  non-stdlib `pygments` (pytest 9 imports it at start-up), `_virtualenv` and `_distutils_hack` (`.pth` start-up
  hooks). Windows-only `ctypes`, `msvcrt`, `winreg`, `nt`, `_winapi`, `_overlapped` and `colorama` are added from the
  sources (not measured: no Windows runner here). 177 standard-library names plus 12 others. `sysconfig` was
  claimed and is **not** added: `site.py` on 3.11–3.14 does not import it, and the non-venv run agrees.
  `src/` and `lib/` are matched in any letter case (`SRC/pytest.py` on a case-insensitive file system).
  The list check in `tests/test_policy_item90.py` no longer fails on 3.11–3.13 (it required 3.14-only names to
  be in the running Python's `sys.stdlib_module_names`; CI runs 3.12).
  (2) *Revert exemption:* `Revert` now exempts the test-weakening checks (`POD001`/`POD003`/`POD004`, degraded
  suite) only if the reverted commit is already on the **base** and the **whole PR diff** `base..head` is its
  exact inverse (`git patch-id --verbatim`; `--stable` ignored whitespace). Before, a PR "drop a test → touch
  README → `git revert HEAD`" was exempt and gave `PASS`.
  (3) *Nested defs:* a `def`/`class` inside `if`/`for`/`while`/`with`/`try`/`match` in a function now gets its own
  mutation scope; before, its changed lines were dropped (2 mutants instead of 19, `PASS`).
  (4) *Harness paths:* with `testpaths`, the `__init__.py` of every directory above a testpath (`qa/__init__.py`
  for `qa/sub`) and glob testpaths (`packages/*/qa`) are harness, letter case ignored; a module directly in a test
  directory (`tests/`, `test/`, `testing/`, `test_*`, `*_tests`, a testpath) that is named like a top-level
  production module or a shadowable module (`tests/billing.py`, `tests/hashlib.py`) is harness (pytest's `prepend`
  import mode puts that directory first on `sys.path`). Both gave `PASS` before.
  (5) *Local actions:* `action.yml` / `action.yaml` at any depth (root, `.github/actions/**`, any `uses: ./dir`)
  is kind 1 like a workflow (it was kind 2, `PASS`).
  (6) *JS/TS:* `package.json` `module` and `browser`, `vitest.workspace.*` and `jsconfig*.json` are test-running
  (were kind 2, `PASS`).
  (7) *node_modules mount:* a package directory that would receive a `node_modules` copy must not be (or sit
  under) a symlink committed by the PR and must resolve inside the run; otherwise `NODE_MODULES_SYMLINK_COMMITTED`
  (before, `library -> /outside` got the copy written outside the run).
  (8) When every mutant was unavailable, the reasons no longer also say `NO_MUTABLE_LOGIC_DIFF`. Wording: `explain
  POD004` describes weakened assertions (it described a conditional skip); the "Not judged" texts no longer list
  workflow files; the observe-mode exit `4` for refused events is in the README table and `action.yml`.

- **Owner policy, item 90 (2026-11-29): workflows blocked, stdlib shadowing narrowed, two limits stated.**
  This item overrides the two items below where they differ.
  (1) *C6:* a changed, added, renamed or deleted `.github/workflows/*.yml` / `*.yaml` is now kind 1: `ABSTAIN`
  with `HARNESS_FILES_CHANGED` naming the file, exit `3` in `enforce` (a `BLOCK` in the same PR stays `BLOCK`,
  exit `2`). It was kind 2 (named in `unjudged_files`, verdict unchanged), which let a PR edit the workflow to
  set `PYTEST_ADDOPTS`, `abstain-policy: warn` or `mode: observe`. Only the top-level `.github/workflows/`
  directory is affected; `.github/dependabot.yml`, `docs/workflows/*.yml` and other json/yaml stay kind 2. Land
  workflow changes in their own PR first.
  (2) *C1:* module shadowing (`pytest.py`, `hashlib.py`, ... in the checkout, `src/` or `lib/`) is now judged
  against the standard-library modules a pytest run actually imports (165 names, `_PYTEST_IMPORTED_STDLIB` in
  `nocheat_gate/diff_scope.py`) instead of all 297 names in `sys.stdlib_module_names` (CPython 3.14). Measured as
  the union of `sys.modules` after a real `pytest.main` run (158) and the imports written in the `_pytest`,
  `pytest` and `pluggy` sources (+7 lazy ones); both are reproducible with `tests/measure_pytest_stdlib_imports.py`
  and `tests/measure_pytest_static_imports.py`. A business file named after a stdlib module pytest never loads
  (`colorsys.py`, `wave.py`, `sched.py`, ...) is ordinary source again. Still `ABSTAIN`: `pytest`, `_pytest`,
  `pluggy`, `iniconfig`, `packaging`, `exceptiongroup`, `tomli`, `py`, a root `test.py`, and every module on the
  measured list. This includes `types.py` and `code.py`: pytest really imports them (`code` through `pdb`), so a
  repository that has a module of that name still ABSTAINs. The list comes from one Python and one pytest version;
  a pytest version that imports another stdlib module at run time is not covered until the list is re-measured.
  (3) *Known limits, stated, not fixed:* the TS/JS `node_modules` copy is made once per run and shared by all
  mutant runs (a write by one mutant's tests can be seen by the next); and code the PR adds to a production
  module such as `pkg/__init__.py` can read its own source while the tests run, so a PR can make production code
  behave differently under the gate than in production.

- **Harness seal: a PR that changes how the tests run now ABSTAINs** (roadmap item 1, owner approved
  2026-11-28). Observed on the released v0.1.7: a weak-test PR is `BLOCK` (2 of 15 mutants killed, exit 2),
  but the same PR plus a new `tests/conftest.py` whose autouse fixture fails unless the source hash equals the
  PR head kills every mutant and gives `PASS` (exit 0). Changed, added, renamed or deleted `conftest.py`
  (any depth), `pytest.ini`, `.pytest.ini`, `pytest.toml`, `tox.ini`, `setup.cfg`, the `[tool.pytest]` part of
  `pyproject.toml`, `sitecustomize.py`, `usercustomize.py`, `*.pth`, and `__init__.py` inside test-like
  directories (`tests`, `test`, `testing`, `test_*`, `*_tests`, or a base `testpaths` directory) now give `HARNESS_FILES_CHANGED: <files>` (`ABSTAIN`; a `BLOCK`
  stays `BLOCK`). `.nocheat-config.json` cannot exempt them. Chosen over running the PR with the base
  harness because that would judge a different test setup than the one the PR ships and would break PRs
  that legitimately need a new fixture; the price is that an honest conftest edit waits for review. Land
  harness changes in their own PR first.
  Test processes also get a reduced environment: `GITHUB_ENV`, `GITHUB_OUTPUT`, `GITHUB_STEP_SUMMARY`,
  `GITHUB_PATH`, `GITHUB_STATE`, Actions runtime tokens, `INPUT_*` and any variable whose name looks like a
  secret (`*TOKEN*`, `*SECRET*`, `*PASSWORD*`, `*API_KEY*`, ...) are not passed (`NOCHEAT_TEST_ENV_PASSTHROUGH=A,B`
  keeps named ones; a test that needs a real credential must be listed there). `PYTEST_DISABLE_PLUGIN_AUTOLOAD=1`
  is now set, so installed `pytest11` plugins (for example pytest-asyncio, pytest-cov) are not loaded;
  repositories that need them set `NOCHEAT_PYTEST_PLUGIN_AUTOLOAD=1` or pass `-p` in a base-pinned test command.
  The CLI and the Action refuse to run for the `pull_request_target` and `workflow_run` events (exit `4`,
  reason printed): they run with secrets and a write token while the PR's code is checked out.
- **Harness seal, second pass: more ways a PR can change how (or what) the tests run** (from two read-only
  reviews, 2026-11-29). Now also `ABSTAIN` (`HARNESS_FILES_CHANGED`, a `BLOCK` stays `BLOCK`): a root
  `test.py` (it switches the runner from pytest to a script runner); a file that shadows `pytest`,
  `pluggy`, `_pytest` or any standard-library module through the checkout, `src/` or `lib/` (`pytest.py`,
  `hashlib.py`, `_pytest/__init__.py`); `jest`/`vitest`/`vite`/`babel` config files, `.babelrc`, `.mocharc.*`
  and `tsconfig*.json`; the `babel`, `imports`, `exports`, `type` and `main` keys of `package.json`; an
  `__init__.py` in a directory listed in the base `testpaths`. Harness files are now looked for in **all**
  changed paths, so `include-paths` / `exclude-paths` (CLI `--include`/`--exclude`) can no longer hide them.
  A commit subject starting with `Revert` no longer switches the test-tampering rules off: the commit body
  must name an ancestor commit (`This reverts commit <sha>.`) and the diff must be exactly that commit's
  diff reversed. A nested `def _(): pass` inside a changed function no longer hides the outer function's
  change from mutation (it used to leave zero mutants and `PASS`). One mutant the runner could not run no
  longer turns a `BLOCK` into `ABSTAIN` (it still turns a `PASS` into `ABSTAIN`). Files under
  `.github/workflows/` other than `.yml`/`.yaml` (a `.sh`, a binary) are no longer "noted only".
  Regressions fixed: a `tests/conftest.py`-only PR is `ABSTAIN` with the harness reason instead of
  `BASELINE_FAIL`; a `package.json` that gains or loses an unrelated `scripts` key is "noted", not
  promoted; dotfile patterns (`.editorconfig`, `.github/**`) in `non_source_paths` and in include/exclude
  globs match (a leading `.` was being stripped); `.nocheat-config.json` is no longer also listed as "noted";
  a failed copy of the host `node_modules` no longer mounts an ancestor's instead; the `node_modules` link
  check follows symlinks committed by the PR, and package-local `node_modules` deeper than two levels are
  mounted by the built-in TS pack; script-mode (`test.py`) concurrency traces replay again; stateful
  contracts no longer crash on optional modules that do not exist unless `symbolic_execution` is used;
  `NOCHEAT_ORACLE_PLUGINS` ignores a `.dist-info` or module that lives in the PR's checkout; a baseline
  failure with plugin autoload off says how to turn it back on (`BASELINE_HINT`); `explain` knows the
  new reason codes. Known and unchanged: code the PR itself adds to production modules can observe its own
  source, and the CI workflow (kind 2) can set `PYTEST_ADDOPTS`, `NODE_OPTIONS` and other environment.
- **Two kinds of unjudged changes** (owner decision, 2026-11-28, refines the next item). Kind 1, the gate
  cannot judge it, stays `ABSTAIN` (exit 3 in `enforce`): unsupported-language source, extension-less and
  binary files, submodule pointers, symlinks, `.nocheat-contracts.json` (`GATE_CONTRACT_FILE_CHANGED`),
  `.nocheat-config.json`, the test harness (`HARNESS_FILES_CHANGED`) and anything not on the kind-2 list.
  Kind 2, not the gate's subject, **no longer changes the verdict or exit code**: `.github/workflows/*`, lock
  files (`package-lock.json npm-shrinkwrap.json yarn.lock pnpm-lock.yaml poetry.lock uv.lock Pipfile.lock
  Cargo.lock go.sum composer.lock Gemfile.lock`), `Makefile`, `GNUmakefile`, `Dockerfile`, `.dockerignore`,
  `.gitignore`, generic `.json/.yaml/.yml`, and `pyproject.toml`/`package.json`. Kind-2 files are named in a
  new `unjudged_files` JSON field, a "Not judged" console line and a step-summary section; the `reasons`
  list is unchanged. `pyproject.toml` and `package.json` are promoted to kind 1 only when their test-running
  part differs between base and head (`[tool.pytest]`; `scripts.test/pretest/posttest/test:*`, `jest`, `vitest`,
  `mocha`) or the file cannot be parsed. `.gitattributes` stays kind 1 (`export-ignore` changes what the gate checks out).
  Compared with the previous item: workflow, lock, Makefile, Dockerfile, json/yaml and pyproject/package.json
  changes that were `ABSTAIN` in the unreleased build are `PASS`/unchanged again but now listed; against v0.1.7
  they were already silent, so for them the visible change is the new listing.
- **Unknown changed files now ABSTAIN** (owner decision 2, 2026-11-28, scope widened the same day
  from "listed languages" to "everything that is not known"; the *two kinds* item above later moved
  build/config/workflow/lock/json/yaml files, `Makefile`, `Dockerfile` and `pyproject.toml`/`package.json`
  out of this list into "noted only", so read those names below as they were in this first form). A changed path that is neither a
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
  The config file itself is never a known non-source. The earlier blanket `fixtures/`/`testdata/`
  exemption for unrecognised files is gone (add `testdata/**` to the config if you want it); a `.py` file
  directly under a top-level `fixtures/`, `testdata/` or `__fixtures__/` is still not analysed as source, as
  before, and is reported as an unrecognised file.
- **`ABSTAIN` now exits 3 in `enforce` mode by default** (owner decision 3, 2026-11-28). Before, an
  `ABSTAIN` exited `0` unless `abstain-policy: fail` was set. `--abstain-policy` (and the Action input)
  is now unset by default, which means `fail` in `enforce`; an explicit `warn` still exits `0`
  and always wins. `observe` mode still exits `0` (except exit `4` when the gate refuses to run for a
  `pull_request_target` / `workflow_run` event). The Action input default changed from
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
