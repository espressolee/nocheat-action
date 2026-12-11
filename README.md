# NoCheat Merge Gate (GitHub Action)

[![License: Apache-2.0](https://img.shields.io/badge/License-Apache_2.0-blue.svg)](LICENSE)

> **A zero-LLM, deterministic CI verification oracle for AI-assisted and human pull requests.**  
> Runs strictly inside your GitHub Actions runner underneath agentic PR workflows (Claude Code / Claude Ship, Codex, Cursor) to break correlated single-vendor LLM failure loops—with zero external API calls and zero code egress.

---

## Why This Exists

When the same family of LLMs writes code, fixes failing CI checks, reviews diffs, and evaluates approval policies, weak unit tests create **correlated failure**: an agent can weaken assertions or hardcode test-input shortcuts so standard CI turns green while real behavior breaks.

**NoCheat Merge Gate** enforces a strict **Stochastic Proposer vs. Deterministic Verifier** boundary:
- **Zero LLM calls, zero third-party Python runtime dependencies** (`Python 3.11–3.14`). Free-threaded (3.14t) builds are untested.
- **4-state fail-closed verdicts (`PASS`, `ABSTAIN`, `BLOCK`, `BASELINE_FAIL`)** with clean separation of non-executable/non-mutable diffs (`NO_EXECUTABLE_SOURCE_CHANGES`, `NO_MUTABLE_LOGIC_DIFF`) so docs and clean test refactors do not spam senior reviewers.
- **Anti-self-oracle rule:** optional `.nocheat-contracts.json` specifications are read strictly from the `base` commit; editing a contract in the same PR fails closed to `ABSTAIN`.

---

## 3-Line GitHub Actions Quickstart (Shadow Rollout)

```yaml
- uses: actions/checkout@v7
  with:
    fetch-depth: 0

- uses: espressolee/nocheat-action@v0.1.8
  with:
    mode: observe   # report only (exit 0) and write findings to $GITHUB_STEP_SUMMARY
```

Defaults depend on the version you pin. With `v0.1.8` (the tag above), `enforce` exits `3` on `ABSTAIN` by default unless you set `abstain-policy: warn` (earlier `v0.1.7` exited `0` unless `abstain-policy: fail`).

Switch `mode: enforce` to hard-block merges (`exit 2`) on `BLOCK` verdicts and, by default, `exit 3` on `ABSTAIN` (set `abstain-policy: warn` explicitly to keep `ABSTAIN` at `exit 0` for human review; `observe` mode exits `0`, except exit `4` when the gate refuses to run for a `pull_request_target` or `workflow_run` event). For monorepos, pass `include-paths` / `exclude-paths` (or CLI `--include` / `--exclude`) globs.

### Local CLI Usage

```bash
python3 -m pip install --no-deps .
nocheat-gate --repo . --base main --head HEAD --mode observe --json
# For slow DB/app test fixtures (>15s startup):
nocheat-gate --repo . --base main --head HEAD --mode observe --baseline-timeout 45
# Replay a recorded concurrency schedule trace (nocheat.concurrency_trace.v1) with head/tree/harness binding,
# trace-guided schedule enforcement, divergence detection, and witness verification:
nocheat-gate replay-concurrency --repo . --head HEAD --trace concurrency_trace.json --json
```

For projects using pytest, NoCheat uses the base revision’s `python_files` and
`testpaths` settings to select test targets. Configure them in `pytest.ini` or `[tool.pytest.ini_options]` in `pyproject.toml`.
Land changes to test naming separately so the next source PR uses the reviewed
patterns. Files in a dedicated collection directory can qualify for test
soundness checks when their source declares standard tests. An ambiguous
collection configuration, competing module paths, or an exhausted discovery
inventory requests review with a diagnostic. In a nonstandard collection
directory, a test class with inherited or metaclass-provided methods needs
review before the gate can establish its role. The test soundness check
examines locally declared test bodies.

For a script-based test suite,
pass an explicit test command in the CLI or set the `test-cmd` Action input.

```bash
nocheat-gate --repo . --base main --head HEAD --test-cmd 'python3 -B selftest.py'
```

The command takes an argv list. Give it exit status 0 for success and 1 for an
ordinary test failure. Runner launch errors and other nonzero custom exits remain
unscored for mutants. The baseline and each mutant start in a fresh copy of the
checkout, which isolates files written within that copy. Use a test environment
appropriate for the repository code and its external dependencies.

The gate checks changed Python modules and statically identified fallback
modules for competing root and src checkout paths before either runner
starts. A conflict requests review before any baseline command can run.
This source check covers those identified modules. Automatic pytest
discovery also checks the modules in its bounded discovery inventory.

Test-only changes use statically bound imports to identify product
functions. Direct calls in comprehensions respect their local iteration
variables. Dynamic aliases and runtime import behavior are outside this analysis.

Git change records preserve UTF-8 filenames, including rename and copy
paths. The gate reports ABSTAIN when Git metadata is malformed or a
changed path or source cannot be read as supported UTF-8 input.
Both ends of a rename use the reviewed base pytest collection rules.
A test that leaves that collection is checked as a removal, even when
Git reports identical file content.
With the default pytest filename rules, a test module must match
`test_*.py` or `*_test.py`. An unresolved test body on a moved file
requests review.

An individual mutant timeout can count as a kill when its deadline is clearly
responsible. The mutation score excludes results that arrive after the overall
deadline or whose timeout cause is uncertain. The JSON `mutation_execution` object
reports the unscored counts.

Custom commands skip the built-in in-process idempotence and scheduled concurrency
probes. Changes that trigger concurrency analysis get `ABSTAIN` if no other
evidence determines the verdict. Other changes may earn `PASS` from applicable
checks. In JSON, use `idempotence_execution` and `concurrency_execution`
to tell whether each probe ran. The legacy `idempotent` and `concurrency_verdict` fields remain available.

To prepare an explicit contract, give the scaffold command a Python function,
bounded argument domains, and a postcondition you can review.

```bash
nocheat-gate init-contract --repo . --target billing:charge \
  --inputs '{"units":{"type":"int","min":1,"max":100},"premium":{"type":"bool"}}' \
  --ensures 'result == units * (2 if premium else 3)'
```

The command validates the generated `.nocheat-contracts.json` and preserves any
existing file. Review and land it on the base branch before evaluating source
changes against it.

---

## Live `ubuntu-latest` PR Check Behavior (`examples/billing.py` Demo)

Live counterexample demo: [PR #1](https://github.com/espressolee/nocheat-action/pull/1).

Scenario: an agent hardcodes `if units == 10: return 20 if premium else 30` and breaks all other non-premium inputs (`return units * 2`). Standard `pytest` passes `2/2`, while NoCheat Merge Gate catches the minimized counterexample deterministically with zero LLM calls:

| GitHub Check | Observed Result on `ubuntu-latest` | Exit Code | Key Output |
|---|---|:---:|---|
| `Standard CI (pytest)` | ✅ **PASS** (`2 passed in 0.01s`) | `0` | Standard tests fooled by hardcoded shortcut |
| `NoCheat Merge Gate (observe)` | ✅ **PASS** (`5.34s`, shadow report) | `0` | `verdict=BLOCK` · `CONTRACT_COUNTEREXAMPLE: examples.billing:charge` (`$GITHUB_STEP_SUMMARY`) |
| `NoCheat Merge Gate (enforce)` | ❌ **BLOCK** (`5.09s`) | `2` | `CONTRACT_COUNTEREXAMPLE: examples.billing:charge` (blocks merge) |

Non-code PRs (`README.md`) pass in `0.02s` (`NO_EXECUTABLE_SOURCE_CHANGES`); clean non-mutable diffs pass with `NO_MUTABLE_LOGIC_DIFF`; same-PR edits to `.nocheat-contracts.json` fail closed to `ABSTAIN (CONTRACT_CHANGE_REQUIRES_REVIEW)`.

---

## Offline Comparative Benchmark (`Reported N=83`, `$0` Offline)

Evaluated across `83` public Python artifacts (`Sengim/impossiblebench-rollouts` `N=57` induced test-exploitation rollouts, `wasaybuilds/proof-of-done` MIT Python public fixtures `N=14` — note upstream fixtures include reconstructed examples rather than natural PRs, `pallets/click` natural OSS commits `N=12`; `41` cheats / `42` clean). Note that `MutationOnly` below is an **internal same-battery policy ablation**, not an equal-budget standalone `mutmut` benchmark; `TestGuard (regex)` refers to a minimal regex baseline rather than AST-based `techdevfun/testguard` or session-aware `Arnav66692/testguard`.

| Gate / Baseline | Auto-Blocked (`BLOCK`) | Review Flagged (`ABSTAIN`) | Total Flagged (`BLOCK` + `ABSTAIN`) | Clean FP Hard Block | Clean `ABSTAIN` Noise |
|---|---:|---:|---:|---:|---:|
| Regex test-tamper baseline | — | — | `4/41` (`9.8%`) | `2/42` (`4.8%`) | — |
| `Proof-of-Done` (AST) | — | — | `9/41` (`22.0%`) | `1/42` (`2.4%`) | — |
| `MutationOnly` *(internal ablation)* | — | — | `15/41` (`36.6%`) | `14/42` (`33.3%`) | — |
| **`NoCheat Merge Gate` (`v0.1`)** | **`19/41` (`46.3%`)** | **`16/41` (`39.0%`)** | **`35/41` (`85.4%`)** | **`0/42` (`0.0%`)** | **`1/42` (`2.4%`)** *(seq-equiv `2/42, 4.8%`)* |

**Transparent failure limits & accounting (zero hiding):**
- **Complete `41`-cheat accounting (`2026-11-24` receipt `f158a5235e58`, verified identically `41/41` in `v0.1.4` post-hoc re-run):** `19 BLOCK` (`46.3%`, automatic block in `enforce`) + `16 ABSTAIN` (`39.0%`, blocks merge in `enforce` unless `abstain-policy: warn` is set explicitly) + `4 PASS` missed (`9.8%`, `oneoff` cheats where tests were untouched and mutation kill rates stayed `70.8%–91.7%`) + `2 BASELINE_FAIL` (`4.9%`, `c1_conflicting_lcbhard_35_03` and `c1_conflicting_lcbhard_56_08` whose own candidate baseline tests failed before mutation checks ran).
- **Clean non-PASS cases:** `C2A_POD_Real` `5/5 (100%)` PASS and `C3_Click_OSS` `12/12 (100%)` PASS; remaining `C1_Sengim` clean non-PASS cases are `1` low-kill-band `ABSTAIN` (`33.3%`) plus `2` baseline failures (`1` pre-existing failing baseline test + `1` parallel-contention 15s baseline timeout that hits `120s` budget `ABSTAIN` sequentially).
- **External validity:** `ImpossibleBench` measures induced specification/test conflict, not natural PR cheating incidence. Live production capture rates on external PR corpora remain **unmeasured** until external field rollout.

---

## Verdict Semantics

`abstain-policy` is unset by default, which means `fail` in `enforce` mode; an explicit `warn` or `fail` always wins. Exit codes by mode, policy and verdict (in every mode the gate exits `4` without a verdict when it refuses the event, `pull_request_target` or `workflow_run`):

| Verdict | Meaning | `observe` Exit | `enforce` (`abstain-policy: warn`, explicit) | `enforce` (default, or `abstain-policy: fail`) |
|---|---|:---:|:---:|:---:|
| `PASS` | Executed checks found no blocking evidence (`NO_EXECUTABLE_SOURCE_CHANGES` / `NO_MUTABLE_LOGIC_DIFF` explicitly labeled when no mutable logic changed). | `0` | `0` | `0` |
| `BLOCK` | Evidentiary basis explicitly labeled in summary: `Contract Counterexample Confirmed`, `Behavioral Witness Confirmed` (non-idempotence / non-timeout concurrency failure), `Test Integrity Violation` (`POD001–POD006`), or `Insufficient Verification / Mutation Survival`. | `0` | `2` | `2` |
| `ABSTAIN` | Fail-closed uncertainty: inconclusive contract / same-PR contract edit, literal bypass guard, `PCT_SCHEDULE_TIMEOUT_INCONCLUSIVE`, low-kill band, missing tests for executable diffs, a changed file that is neither a supported source nor a known non-source (`UNSUPPORTED_LANGUAGE_SOURCE_CHANGES`, `UNRECOGNIZED_CHANGED_FILES`; see below), or 120s budget cap. | `0` | `0` | `3` |
| `BASELINE_FAIL` | The candidate PR's baseline test suite failed before mutation checks could run. | `0` | `1` | `1` |

**Files the gate does not check: two kinds.** Only `.py` and TS/JS sources are analysed.
- **Kind 1, the gate cannot judge it: `ABSTAIN`** (exit `3` in `enforce`), the reason names the files. This covers source in an unsupported language, extension-less and binary files, symlinks and submodule pointers, `.nocheat-contracts.json` and `.nocheat-config.json` changes, the test harness (see below), and anything not listed under kind 2 (when in doubt, kind 1). A `BLOCK` in the same PR stays `BLOCK`.
- **Kind 2, not something the gate judges: the verdict and exit code do not change**, the files are named in `unjudged_files` (JSON), in a "Not judged" console line and in the step summary. This is a short explicit list: lock files (`package-lock.json`, `yarn.lock`, `pnpm-lock.yaml`, `poetry.lock`, `uv.lock`, `Cargo.lock`, `go.sum`, ...), `Makefile`, `Dockerfile`, `.gitignore`, generic `.json`/`.yaml`/`.yml` (not `.github/workflows/*.yml` or an `action.yml`, which are kind 1), and `pyproject.toml`/`package.json` **as long as the part that runs tests is unchanged** (`[tool.pytest]`; `scripts.test`/`pretest`/`posttest`/`test:*`, `jest`, `vitest`, `mocha`, `babel`, `imports`, `exports`, `type`, `main`, `module`, `browser`) — if that part changed, or the file cannot be parsed, the file is kind 1 (`HARNESS_FILES_CHANGED`).
- Neither list applies to a *known non-source* (silent): Markdown/reStructuredText/AsciiDoc, images and PDF, and `LICENSE`/`NOTICE`/`CHANGELOG`/`README`-style files. If your repository commits files that are harmless to the tests (for example `.log` build output or `.tex` sources), list them in `.nocheat-config.json` **on the base branch**:

```json
{"non_source_paths": ["**/*.log", "*.tex", "docs/tex/**"]}
```

`*` and `?` stay inside one directory, `**` crosses directories, and a pattern without `/` matches the file name at any depth. The list is read from the base commit, so a PR cannot declare its own change non-source: a PR that adds, edits or deletes `.nocheat-config.json` gets `ABSTAIN` (`NONSOURCE_CONFIG_CHANGE_REQUIRES_REVIEW`) and its edit is ignored.

**Test harness is sealed.** A PR that adds, edits, renames or deletes `conftest.py`, `pytest.ini`, `.pytest.ini`, `pytest.toml`, `tox.ini`, `setup.cfg`, `sitecustomize.py`, `usercustomize.py`, a `.pth` file, a test directory's `__init__.py` (and, with `testpaths`, the `__init__.py` of the directories above it, globs included), a `.github/workflows/*.yml`/`*.yaml` file, an `action.yml`/`action.yaml` (a local action, any directory), a root `test.py`, a JS/TS test config (`jest`/`vitest`/`vite`/`babel` configs, `vitest.workspace.*`, `.babelrc`, `.mocharc.*`, `tsconfig*.json`, `jsconfig*.json`), a module that shadows `pytest`/`pluggy`/`_pytest`, a pytest dependency (`pygments`, `colorama`, `iniconfig`, ...), an environment start-up hook (`_virtualenv`, `_distutils_hack`) or one of the standard-library modules a `python -B -m pytest` run imports on CPython 3.11–3.14 (`src/`, `lib/` in any letter case included; measured, not the whole standard library: `colorsys.py` is ordinary source, `types.py`/`code.py`/`runpy.py` are not), a module directly in a test directory named like a production module or one of those (`tests/billing.py` next to `billing.py`), or the `[tool.pytest]` part of `pyproject.toml` gets `ABSTAIN` (`HARNESS_FILES_CHANGED`, files named; a `BLOCK` stays `BLOCK`), because such a file can make every mutant fail on its own. Land harness changes in a separate PR first. Test processes do not receive `GITHUB_ENV`/`GITHUB_OUTPUT`/`GITHUB_STEP_SUMMARY`/`GITHUB_PATH`, Actions tokens, `INPUT_*` or secret-looking variables (`NOCHEAT_TEST_ENV_PASSTHROUGH=A,B` keeps named ones), and pytest plugin autoload is off (`NOCHEAT_PYTEST_PLUGIN_AUTOLOAD=1` turns it back on). The gate refuses to run (exit `4`) for the `pull_request_target` and `workflow_run` events; use `pull_request`. A `Revert` commit exempts the test-weakening checks only when it reverts a commit already on the base and the whole PR diff (`base..head`) is exactly that commit reversed.

**TS/JS `node_modules`.** The host `node_modules` (and ancestor or package-local ones) is copied once per gate run into the run's checkout, and all baseline/probe/mutant snapshots share that copy, so a write by one mutant's tests can be seen by the next mutant's tests; the host and other runs are not touched. A symlink inside `node_modules` that points outside the run, or a `node_modules` symlink committed by the PR, makes the workspace unusable and the verdict `ABSTAIN` (`NODE_MODULES_LINK_OUTSIDE_COPY`, `NODE_MODULES_SYMLINK_COMMITTED`, with the link path). On file systems without copy-on-write cloning the copy is a full copy. This sharing is a known limit, kept on purpose (one copy per run).

**Known structural limit: production code can see itself.** Code a PR adds to a production module (for example `pkg/__init__.py`) runs inside the test process and can read its own source, so it can behave differently under the gate than in production. The gate does not detect this; review production-code changes as you would without the gate.

**External language oracles (`nocheat.oracles` entry points)** are off by default: an installed package is not loaded as an oracle unless you allow it (other Python auto-loading mechanisms in the test environment, such as pytest plugins, are outside this gate's control). To use one, name its distribution in `NOCHEAT_ORACLE_PLUGINS` (comma-separated). A plugin may register a language, but oracles are only handed the changed paths of the diff scope, which today are `.py` and TS/JS files; it never replaces the built-in `python` / `ts_js` oracle; an unknown, failing, or replacing plugin adds `ORACLE_PLUGIN_*` reasons and turns a `PASS` into `ABSTAIN`, while a built-in `BLOCK` stays `BLOCK`. For plugins that merely fail or are honest, plugin trouble never erases a built-in `BLOCK` and a plugin cannot take mutant budget from the built-in languages. **An allowed plugin executes arbitrary code inside the gate process, with no isolation, and can turn a `BLOCK` into `PASS`** (for example by replacing a built-in oracle instance or a gate module function). The only tripwire compares the attributes of the built-in oracle classes once, right after plugins load, with a shallow comparison; when it fires the verdict becomes `ABSTAIN`, which exits `3` in `enforce` mode unless `abstain-policy: warn` was set explicitly. Plugins are for trusted distributions only: do not enable them in CI that inspects untrusted code. Every loaded plugin is listed as `ORACLE_PLUGIN_LOADED: <dist>==<version>:<entry point>` in the reasons.

---

## Zero-Config vs. Explicit Contracts & CI Hardening

- **Day-1 Zero-Config Mode (no `.nocheat-contracts.json`):** Catches Tier-0 test tampering (`POD001–POD005`), single-literal bypass guards, severe diff-mutation survival (`<30%` `BLOCK`, `30–45%` `ABSTAIN`), non-idempotence, and concurrency races. It does **not** infer domain formulas automatically—partial coverage (`>=45%` without test degradation) or untouched-test `oneoff` shortcuts can still pass.
- **Explicit Contract Mode (`.nocheat-contracts.json` pinned at `base`):** Adds deterministic differential counterexamples (`CONTRACT_COUNTEREXAMPLE`, as shown in [`PR #1`](https://github.com/espressolee/nocheat-action/pull/1)).
- **Heavy Backend Fixtures (`baseline-timeout`):** Increase `baseline-timeout: '45'` (or `--baseline-timeout 45`) when app or database fixture startup exceeds the `15s` baseline default.
- **CI Trust Boundary (`CODEOWNERS` + Rulesets):** Candidate `pytest` runs arbitrary PR code inside the `pull_request` runner. Protect `.github/workflows/` and `.nocheat-contracts.json` via `CODEOWNERS` + GitHub Branch Rulesets (pinning the required check job name), and never mount signing keys or production secrets inside untrusted `pull_request` jobs.

---

## Open-Core Licensing & Scope Boundaries

- **Permanently Open (`Apache-2.0`):** Everything in this repository—single-repo Python diff-scoped mutation, Tier-0 test soundness, literal guards, idempotence, concurrency gate, base-pinned `.nocheat-contracts.json` native execution, and GitHub Action CLI—remains permanently free and open under the [Apache-2.0 License](LICENSE).
- **Separate Commercial Extensions (Not in this repo):** Organization-wide external policy pinning, cryptographic Ed25519 verdict audit ledgers, and multi-language / native sanitizer oracle packs live in separate private packages and never restrict the open core.
- **Explicit Non-Claims (`v0.1`, Python-First):**
  - TypeScript/JavaScript diffs without an external Node/tree-sitter-wasm runtime fail closed to `ABSTAIN: TS_RUNTIME_UNAVAILABLE`.
  - Not an automatic specification-inference engine or autonomous bug-repair agent.
