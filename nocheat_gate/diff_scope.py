"""Git diff hunk parsing and AST scope slicing for Python PRs."""

from __future__ import annotations

import ast
from collections.abc import Iterable, Iterator
import configparser
from dataclasses import dataclass
from fnmatch import fnmatchcase
import json
from pathlib import Path, PurePosixPath
import re
import shlex
import subprocess
import sys
import tomllib

_HUNK_HEADER_RE = re.compile(r"^@@ -\d+(?:,\d+)? \+(\d+)(?:,(\d+))? @@")
_PATH_STATUS_RE = re.compile(rb'(?:[ADMT]|[MRC][0-9]{1,3})')


class GitInputError(ValueError):
    """Git did not provide supported, complete input for the requested comparison."""


@dataclass(frozen=True)
class GitPathChange:
    status: str
    rel_path: str
    old_rel_path: str | None = None


@dataclass(frozen=True)
class ChangedScope:
    """An AST function/class/module slice overlapping changed diff lines."""

    rel_path: str
    scope_name: str
    start_line: int
    end_line: int
    diff_lines: frozenset[int]
    is_fallback_callee: bool = False


@dataclass(frozen=True)
class FileDiffSummary:
    """Summary of one Python file modified between base and head."""

    rel_path: str
    status: str  # Git status letter: A, M, D, R...
    added_lines: frozenset[int]
    removed_lines: tuple[str, ...]
    has_deletions: bool
    old_rel_path: str | None = None

    @property
    def base_rel_path(self) -> str:
        return self.old_rel_path if self.status == 'R' and self.old_rel_path is not None else self.rel_path


@dataclass(frozen=True)
class DiffScope:
    """Diff-scoped production and test slices extracted from a PR commit range."""

    base_ref: str
    head_ref: str
    prod_files: tuple[FileDiffSummary, ...]
    test_files: tuple[FileDiffSummary, ...]
    prod_scopes: tuple[ChangedScope, ...]
    callee_fallback_scopes: tuple[ChangedScope, ...]
    pytest_python_files: tuple[str, ...] | None = None
    pytest_testpaths: tuple[str, ...] = ()
    issues: tuple[str, ...] = ()
    # ABSTAIN reasons for changed paths (after include/exclude) that nothing checks; see unchecked_change_reasons.
    unchecked_reasons: tuple[str, ...] = ()
    # Changed build/config/workflow/lock/data files the gate does not judge (named, verdict unchanged).
    unjudged_files: tuple[str, ...] = ()


# Extensions of programming languages that no built-in oracle analyses. This is a new, deliberately
# short list (compiled and scripting languages); docs, config, data and binaries are not in it.
_UNSUPPORTED_SOURCE_EXTENSIONS = (
    ".go", ".rs", ".java", ".kt", ".kts", ".scala", ".groovy", ".rb", ".php", ".pl", ".lua", ".r",
    ".jl", ".c", ".h", ".cc", ".cpp", ".cxx", ".hpp", ".hh", ".cs", ".fs", ".vb", ".swift", ".m",
    ".mm", ".dart", ".ex", ".exs", ".erl", ".hs", ".clj", ".ml", ".sh", ".bash", ".zsh", ".ps1",
)


NONSOURCE_CONFIG_PATH = ".nocheat-config.json"
_CONTRACT_FILE = ".nocheat-contracts.json"  # judged by the contract check, not by this list

# Known non-source (default list). Deliberately narrow: documentation, licence-type files and pure
# media/document formats, none of which a test run reads as code or configuration. Not on the list on
# purpose: workflow YAML, package.json, pyproject.toml, setup.cfg, Makefile, Dockerfile, shell scripts,
# lock files, requirements.txt, generic .json/.yaml/.toml/.ini/.csv/.txt/.log (any of them can change
# what runs or which dependencies are installed), and .gitattributes/.gitignore. Extend per repository
# with `non_source_paths` in `.nocheat-config.json` (read from the base commit).
_KNOWN_NON_SOURCE_EXTENSIONS = (
    ".md", ".markdown", ".rst", ".adoc",
    ".png", ".jpg", ".jpeg", ".gif", ".webp", ".ico", ".bmp", ".svg", ".pdf",
)
_KNOWN_NON_SOURCE_NAME_RE = re.compile(
    r"(license|licence|copying|notice|authors|contributors|changelog|readme)([-._].*)?", re.IGNORECASE
)


def _is_known_non_source(rel_path: str, extra: tuple[re.Pattern, ...] = ()) -> bool:
    name = PurePosixPath(rel_path).name
    suffix = PurePosixPath(rel_path).suffix.lower()
    if suffix in _KNOWN_NON_SOURCE_EXTENSIONS:
        return True
    if suffix in ("", ".txt") and _KNOWN_NON_SOURCE_NAME_RE.fullmatch(name):
        return True
    return any(p.fullmatch(rel_path) for p in extra)


def _strip_leading_dot_slash(pattern: str) -> str:
    """Drop a leading `./` (and `/`) but keep the dot of dotfiles: `.github/**` is not `github/**`."""
    norm = pattern.strip()
    while norm.startswith("./"):
        norm = norm[2:]
    return norm.lstrip("/")


def _glob_to_regex(pattern: str) -> re.Pattern:
    """`**` crosses directories, `*` and `?` do not; a pattern without `/` matches the file name at any depth."""
    norm = _strip_leading_dot_slash(pattern)
    anywhere = "/" not in norm
    out, i = [], 0
    while i < len(norm):
        if norm.startswith("**/", i):
            out.append("(?:.*/)?")
            i += 3
        elif norm.startswith("**", i):
            out.append(".*")
            i += 2
        elif norm[i] == "*":
            out.append("[^/]*")
            i += 1
        elif norm[i] == "?":
            out.append("[^/]")
            i += 1
        else:
            out.append(re.escape(norm[i]))
            i += 1
    body = "".join(out)
    return re.compile(f"(?:.*/)?{body}" if anywhere else body)


def _special_mode_paths(repo_dir: Path, base: str, head: str) -> frozenset[str]:
    """Paths whose old or new git mode is a symlink (120000) or a submodule pointer (160000)."""
    raw = _run_git(repo_dir, ['diff-tree', '-r', '-z', '--no-renames', base, head, '--'])
    fields = raw.split(b'\0')
    special: set[str] = set()
    i = 0
    while i + 1 < len(fields):
        meta = fields[i].decode('utf-8', 'replace')
        if not meta.startswith(':'):
            i += 1
            continue
        modes = meta[1:].split()[:2]
        path = fields[i + 1].decode('utf-8', 'replace')
        if any(m in {'120000', '160000'} for m in modes):
            special.add(path)
        i += 2
    return frozenset(special)


# Files that control HOW the tests run. A PR that changes one of them can make every mutant fail (or the
# baseline pass) regardless of the code under test, so the gate cannot judge such a PR: ABSTAIN naming the
# file. Not exemptible by `.nocheat-config.json`. `__init__.py` counts only inside test-like directories.
_HARNESS_NAMES = frozenset({
    "conftest.py", "pytest.ini", ".pytest.ini", "pytest.toml", ".pytest.toml", "tox.ini", "setup.cfg",
    "sitecustomize.py", "usercustomize.py",  # pyproject.toml: judged by its [tool.pytest] part, see _test_part_changed
})


# Node/TS test configuration (jest, vitest/vite, babel, mocha, tsconfig): changes how the JS tests compile and run.
_JS_TEST_CONFIG_RE = re.compile(
    r"(jest|vitest|vite|babel)\.config\.(js|cjs|mjs|ts|cts|mts|json)|vitest\.workspace\.(js|cjs|mjs|ts|cts|mts|json)|"
    r"\.babelrc(\.\w+)?|\.mocharc\.(js|cjs|mjs|json|ya?ml)|(tsconfig|jsconfig)([.\-].*)?\.json",
    re.IGNORECASE,
)
# Modules a PR could shadow through the PYTHONPATH the gate gives the test process (the checkout, `src/`, `lib/`
# come BEFORE the standard library and site-packages). Policy item 90 (C1): not the whole standard library but the
# standard-library modules a pytest run actually imports (a business file named `colorsys.py` or `cgi.py` is not
# harness). The list is the union of: (1) tests/measure_pytest_stdlib_imports.py, which runs the gate's own command
# (`python -B -m pytest` in a subprocess, passing and failing suite) and dumps sys.modules at exit, on CPython 3.11,
# 3.12, 3.13, 3.14 (venv) and 3.12 (no venv) on macOS with pytest 9.1.1 (REVIEW_AGY_FINAL #1: the earlier in-process
# pytest.main measurement on 3.14 alone missed `runpy` from `-m`, `_compression` that 3.11-3.13 bz2/lzma load, and
# calendar/html/quopri/rlcompleter); (2) tests/measure_pytest_static_imports.py (import statements in
# _pytest/pytest/pluggy sources, adds 7 lazy ones: doctest, hashlib, pickle, pkgutil, tomllib, tracemalloc, urllib);
# (3) Windows-only modules not measurable here, from the sources: ctypes (colorama), msvcrt, winreg, nt, _winapi,
# _overlapped (asyncio windows_events, mimetypes); (4) the `hashlib` C extensions that Linux `actions/setup-python`
# CPython builds load from lib-dynload (a `path` import, so shadowable) but macOS builds link in: `_hashlib`, `_blake2`,
# `_sha2` (3.12+), `_sha512` (3.11), observed by the `ubuntu-latest` CI run 46261565986 on 691d509d1944. `_md5`, `_sha1`,
# `_sha256`, `_sha3` were not reported there and stay out. `runpy` is frozen in release builds (found before sys.path) but not
# with `-X frozen_modules=off`. The `test` package stays excluded (a `test/` test directory legitimately resembles
# it). Names a given Python does not have are harmless.
_PYTEST_IMPORTED_STDLIB = frozenset("""
__future__ _abc _ast _asyncio _bisect _blake2 _bz2 _codecs _collections _collections_abc _colorize _contextvars _csv
_datetime _decimal _elementtree _frozen_importlib _frozen_importlib_external _functools _hashlib _heapq _imp _interpreters
_io _json _locale _lzma _opcode _opcode_metadata _operator _posixsubprocess _py_warnings _pyrepl _queue _random
_sha2 _sha512 _signal _sitebuiltins _socket _sre _ssl _stat _string _struct _thread _tokenize _types _typing _uuid _warnings
_weakref _weakrefset _zstd abc annotationlib argparse array ast asyncio atexit base64 bdb binascii bisect builtins
bz2 cmd code codecs codeop collections compression concurrent contextlib contextvars copy copyreg csv dataclasses
datetime decimal difflib dis doctest email encodings enum errno faulthandler fcntl fnmatch functools gc genericpath
getpass gettext glob grp hashlib heapq importlib inspect io ipaddress itertools json keyword linecache locale
logging lzma marshal math ntpath numbers opcode operator os pathlib pdb pickle pkgutil platform posix posixpath
pprint pwd pyexpat queue random re readline reprlib select selectors shlex shutil signal site socket ssl stat
string struct subprocess sys tempfile termios textwrap threading time token tokenize tomllib traceback
tracemalloc types typing unicodedata unittest urllib uuid warnings weakref xml zipfile zipimport zlib
_compression calendar html quopri rlcompleter runpy
ctypes msvcrt winreg nt _winapi _overlapped
""".split())
# Non-stdlib modules the same measurement shows a pytest run loading from sys.path: pytest and its dependencies
# (pygments: _pytest/_io/terminalwriter.py; colorama: capture.py / terminalwriter.py on Windows) and the start-up
# `.pth` hooks of virtualenv/uv environments (_virtualenv) and setuptools (_distutils_hack).
_PYTEST_THIRD_PARTY = frozenset({
    "pytest", "_pytest", "pluggy", "iniconfig", "packaging", "exceptiongroup", "tomli", "py",
    "pygments", "colorama", "_virtualenv", "_distutils_hack",
})
_SHADOWABLE_MODULES = (_PYTEST_IMPORTED_STDLIB - {"test"}) | _PYTEST_THIRD_PARTY


def _is_workflow_file(rel_path: str) -> bool:
    return rel_path.lower().startswith(".github/workflows/") and PurePosixPath(rel_path).suffix.lower() in (".yml", ".yaml")


def _is_action_file(rel_path: str) -> bool:
    """A local (composite) action definition: `uses: ./` or `uses: ./.github/actions/x` runs it inside the job, so a
    PR can inject PYTEST_ADDOPTS / NODE_OPTIONS into $GITHUB_ENV or change the gate's inputs there (REVIEW_AGY_FINAL
    #7). `uses: ./<any dir>` is allowed, so the name counts at any depth."""
    return PurePosixPath(rel_path).name.lower() in {"action.yml", "action.yaml"}


def _is_test_dir_name(part: str) -> bool:
    low = part.lower()
    return low in {"tests", "test", "testing"} or low.startswith("test_") or low.endswith("_tests")


def _testpath_relation(dir_parts: tuple[str, ...], testpaths: tuple[str, ...]) -> str:
    """'inside' if a (lower-case) directory is a configured testpath or below one, 'parent' if it is a parent of one
    (Python runs a parent package's __init__.py before the test package below it), else ''. Glob segments match
    with fnmatch (`packages/*/qa`), REVIEW_AGY_FINAL #5a."""
    found = ""
    for tp in testpaths:
        tp_parts = tuple(p for p in PurePosixPath(tp.strip("/").lower()).parts if p != ".")
        if not tp_parts or not dir_parts:
            continue  # `testpaths = .` is the whole repository; it makes no directory a test directory
        n = min(len(dir_parts), len(tp_parts))
        if all(fnmatchcase(dir_parts[i], tp_parts[i]) for i in range(n)):
            if len(dir_parts) >= len(tp_parts):
                return "inside"
            found = "parent"
    return found


def _test_dirs_of(files, patterns: tuple[str, ...]) -> tuple[frozenset[str], frozenset[str]]:
    """(sys.path dirs, package dirs) of the pytest test files (and conftest.py) among `files`, one revision's tree.

    pytest's default `prepend` import mode inserts the first directory above a test file that has no __init__.py
    at the front of sys.path, and runs the __init__.py of the test file's own package while collecting it, whatever
    the directories are called (REVIEW_AGY_CC4F648 Must-Fix #1: `a/test_ok.py` + `a/billing.py` or `a/__init__.py`).
    The sys.path dir is left out when it is the repository root or a top-level `src`/`lib` (their modules are the
    production modules, already on the gate's PYTHONPATH); the package dir is only the test file's own directory, so
    a production package above an in-package test directory (`pkg/` above `pkg/tests/`) stays production."""
    inits = {PurePosixPath(f).parent.as_posix() for f in files if PurePosixPath(f).name == "__init__.py"}
    path_dirs: set[str] = set()
    package_dirs: set[str] = set()
    for f in files:
        pp = PurePosixPath(f)
        if not (pp.name == "conftest.py" or matches_pytest_file(f, patterns)):
            continue
        own = pp.parent
        if own.as_posix() == ".":
            continue
        top = own
        while top.as_posix() != "." and top.as_posix() in inits:
            top = top.parent
        if top != own:
            package_dirs.add(own.as_posix())
        if top.as_posix() != "." and not (len(top.parts) == 1 and top.parts[0].lower() in {"src", "lib"}):
            path_dirs.add(top.as_posix())
    return frozenset(path_dirs), frozenset(package_dirs)


def _is_harness_file(rel_path: str, testpaths: tuple[str, ...] = (),
                     production_modules: frozenset[str] = frozenset(),
                     test_dirs: frozenset[str] = frozenset(),
                     package_dirs: frozenset[str] = frozenset()) -> bool:
    pp = PurePosixPath(rel_path)
    name = pp.name.lower()
    if name in _HARNESS_NAMES or name.endswith(".pth") or _JS_TEST_CONFIG_RE.fullmatch(pp.name):
        return True
    if _is_workflow_file(rel_path) or _is_action_file(rel_path):  # policy item 90 (C6) and REVIEW_AGY_FINAL #7
        return True
    if rel_path.lower() == "test.py":  # a root test.py switches the runner from pytest to the script runner
        return True
    parts = pp.parts
    # `.lower()`: on a case-insensitive file system `SRC/` satisfies the runner's `(worktree / "src").is_dir()`
    importable = parts[1:] if len(parts) > 1 and parts[0].lower() in {"src", "lib"} else parts
    if len(importable) == 1 and importable[0].endswith(".py") and importable[0][:-3] in _SHADOWABLE_MODULES:
        return True  # e.g. pytest.py, pluggy.py, hashlib.py
    if len(importable) == 2 and importable[1] == "__init__.py" and importable[0] in _SHADOWABLE_MODULES:
        return True  # e.g. _pytest/__init__.py
    dir_low = tuple(p.lower() for p in parts[:-1])
    relation = _testpath_relation(dir_low, testpaths)
    # test_dirs / package_dirs: from _test_dirs_of (directories that really hold test files, REVIEW_AGY_CC4F648 #1)
    in_found_dir = any(dir_low[:len(d)] == d for d in (PurePosixPath(t.lower()).parts for t in test_dirs))
    in_test_dir = any(_is_test_dir_name(p) for p in parts[:-1]) or relation == "inside" or in_found_dir
    if name == "__init__.py":
        return in_test_dir or relation == "parent" or "/".join(dir_low) in {d.lower() for d in package_dirs}
    if in_test_dir and name.endswith(".py") and pp.name[:-3] in (_SHADOWABLE_MODULES | production_modules):
        # pytest's default `prepend` import mode puts a test directory without __init__.py first on sys.path, so
        # tests/billing.py replaces the root billing.py and tests/hashlib.py the stdlib one (REVIEW_AGY_FINAL #5b)
        return True
    return False


# Kind 2: build / config / workflow / lock / data files the gate does not look at. Narrow and explicit; anything
# not listed here is kind 1. `pyproject.toml` and `package.json` are judged by their test-running part.
_NOTED_ONLY_NAMES = frozenset({
    "package.json", "pyproject.toml",
    "package-lock.json", "npm-shrinkwrap.json", "yarn.lock", "pnpm-lock.yaml", "poetry.lock", "uv.lock",
    "pipfile.lock", "cargo.lock", "go.sum", "composer.lock", "gemfile.lock",
    "makefile", "gnumakefile", "dockerfile", ".dockerignore", ".gitignore",
})
_NOTED_ONLY_EXTENSIONS = (".json", ".yaml", ".yml")


def _is_noted_only(rel_path: str) -> bool:
    pp = PurePosixPath(rel_path)
    return (
        pp.name.lower() in _NOTED_ONLY_NAMES
        or pp.suffix.lower() in _NOTED_ONLY_EXTENSIONS
    )  # workflows are kind 1 now (_is_workflow_file), checked as harness before this is reached


# package.json keys, besides scripts.test*, that change how JS tests are compiled, resolved or configured.
_PACKAGE_JSON_TEST_KEYS = ("jest", "vitest", "mocha", "babel", "imports", "exports", "type", "main", "module", "browser")


def _test_part_changed(repo_dir: Path, base: str, head: str, rel_path: str) -> str:
    """For pyproject.toml / package.json: name the test-running part that differs between base and head ('' if none)."""
    name = PurePosixPath(rel_path).name.lower()
    if name not in {"pyproject.toml", "package.json"}:
        return ""
    try:
        old, new = git_show_file(repo_dir, base, rel_path), git_show_file(repo_dir, head, rel_path)
        if name == "pyproject.toml":
            def part(text):
                return None if text is None else tomllib.loads(text).get("tool", {}).get("pytest")
            return "tool.pytest" if part(old) != part(new) else ""

        def scripts(text):
            data = json.loads(text) if text is not None else {}  # an absent file has no test-running part
            sc = data.get("scripts") if isinstance(data, dict) else None
            picked = ({k: v for k, v in sc.items() if k.split(":")[0] in {"test", "pretest", "posttest"}}
                      if isinstance(sc, dict) else (sc or {}))  # no `scripts` key and `scripts: {}` are the same
            extra = ({k: data.get(k) for k in _PACKAGE_JSON_TEST_KEYS} if isinstance(data, dict) else None)
            return picked, extra
        return ("scripts.test / " + " / ".join(_PACKAGE_JSON_TEST_KEYS) if scripts(old) != scripts(new) else "")
    except Exception:  # unreadable or unparsable: cannot tell, so treat as test-running
        return "unreadable, treated as test-running"


def _top_level_modules(repo_dir: Path, revs: tuple[str, ...]) -> frozenset[str]:
    """Names importable from the repository root, `src/` and `lib/` (modules and directories) at either revision:
    a same-named module directly in a test directory shadows them (REVIEW_AGY_FINAL #5b)."""
    names: set[str] = set()
    for rev in revs:
        for prefix in ("", "src", "lib"):
            try:
                raw = _run_git(repo_dir, ["ls-tree", "-z", "--name-only", f"{rev}:{prefix}" if prefix else rev])
            except GitInputError:
                continue  # no such directory at this revision
            for entry in raw.split(b"\0"):
                item = entry.decode("utf-8", "replace")
                if item.endswith(".py"):
                    names.add(item[:-3])
                elif item and "." not in item:
                    names.add(item)
    return frozenset(names)


def _summarise(files: list[str]) -> str:
    uniq = sorted(set(files))
    shown = ", ".join(uniq[:5]) + (f" (+{len(uniq) - 5} more)" if len(uniq) > 5 else "")
    return f"({len(uniq)} files): {shown}"


def unchecked_change_reasons(
    repo_dir: Path,
    base: str,
    head: str,
    changes: tuple[GitPathChange, ...],
    all_changes: tuple[GitPathChange, ...],
    testpaths: tuple[str, ...] = (),
    python_files: tuple[str, ...] | None = None,
) -> tuple[tuple[str, ...], tuple[str, ...]]:
    """(ABSTAIN reasons, noted-only files) for changed paths that are not supported sources.

    Kind 1, cannot judge -> reason (ABSTAIN): unsupported-language source, anything unknown, symlinks,
    submodules, the gate's contract and config files, the test harness (including `.github/workflows/*.yml|yaml`,
    policy item 90 C6). Kind 2, not the gate's subject (lock files, Makefile/Dockerfile, generic json/yaml, pyproject.toml and package.json whose
    test-running part is unchanged): returned as noted-only names, the verdict does not change.
    Original text: ABSTAIN reasons for changed paths that are neither a supported source nor a known non-source.

    Known non-source = the default list plus `non_source_paths` of `.nocheat-config.json` as it is at the
    BASE commit. A PR that adds, edits, renames or deletes that config gets its own ABSTAIN reason and
    the new content is never used, so a PR cannot make its own change non-source.
    """
    reasons: list[str] = []
    extra: tuple[re.Pattern, ...] = ()
    try:
        text = git_show_file(repo_dir, base, NONSOURCE_CONFIG_PATH)
        if text is not None:
            data = json.loads(text)
            globs = data.get("non_source_paths") if isinstance(data, dict) else None
            if (not isinstance(globs, list) or not all(isinstance(g, str) and g.strip() for g in globs)):
                raise ValueError("non_source_paths must be a list of non-empty strings")
            extra = tuple(_glob_to_regex(g) for g in globs)
    except (ValueError, GitInputError) as exc:
        reasons.append(f"NONSOURCE_CONFIG_INVALID: {NONSOURCE_CONFIG_PATH} at the base commit is unusable "
                       f"({type(exc).__name__}); no extra non-source paths are applied")
        extra = ()
    if any(NONSOURCE_CONFIG_PATH in (ch.rel_path, ch.old_rel_path) for ch in all_changes):
        reasons.append(f"NONSOURCE_CONFIG_CHANGE_REQUIRES_REVIEW: {NONSOURCE_CONFIG_PATH} changed in this PR; "
                       "its non-source list is read from the base commit, so the PR's own edit grants nothing")
    special = _special_mode_paths(repo_dir, base, head)
    lang: list[str] = []
    other: list[str] = []
    harness: list[str] = []
    trust: list[str] = []
    noted: list[str] = []
    def paths_of(ch):
        return [ch.rel_path] + ([ch.old_rel_path] if ch.old_rel_path and ch.status == 'R' else [])

    # The harness decides how the whole checkout's tests run, so it is looked for in ALL changes: --include /
    # --exclude only narrow what is analysed, they never hide a file that still runs.
    harness_seen: set[str] = set()
    production = _top_level_modules(repo_dir, (base, head))
    test_dirs: frozenset[str] = frozenset()
    package_dirs: frozenset[str] = frozenset()
    for rev in (base, head):  # each revision's own tree: whether a directory has an __init__.py differs between them
        try:
            raw = _run_git(repo_dir, ["ls-tree", "-r", "-z", "--name-only", rev])
        except GitInputError:
            continue
        found = _test_dirs_of([e.decode("utf-8", "replace") for e in raw.split(b"\0") if e],
                              python_files if python_files is not None else _DEFAULT_PYTEST_FILES)
        test_dirs, package_dirs = test_dirs | found[0], package_dirs | found[1]
    for ch in all_changes:
        for p in paths_of(ch):
            if _is_harness_file(p, testpaths, production, test_dirs, package_dirs):
                harness.append(p)
                harness_seen.add(p)
            elif PurePosixPath(p).name.lower() in {"pyproject.toml", "package.json"}:
                part = _test_part_changed(repo_dir, base, head, p)
                if part:
                    harness.append(f"{p} [{part}]")
                    harness_seen.add(p)
    for ch in changes:
        for p in paths_of(ch):
            if p in harness_seen:
                continue
            if p == NONSOURCE_CONFIG_PATH:
                continue  # reported above by NONSOURCE_CONFIG_CHANGE_REQUIRES_REVIEW; not also "noted"
            if p in special:
                other.append(p)
            elif PurePosixPath(p).name == _CONTRACT_FILE:
                trust.append(p)
            elif _is_supported_source(p):
                continue
            elif _is_known_non_source(p, extra):
                continue
            elif _is_noted_only(p):
                noted.append(p)
            elif p.lower().endswith(_UNSUPPORTED_SOURCE_EXTENSIONS):
                lang.append(p)
            else:
                other.append(p)
    if trust:
        reasons.append(
            f"GATE_CONTRACT_FILE_CHANGED: not checked, the PR changes the file the gate trusts as its "
            f"specification {_summarise(trust)}; land contract changes on the base branch first"
        )
    if harness:
        reasons.append(
            "HARNESS_FILES_CHANGED: not checked, the PR changes files that control how the tests run "
            f"(conftest, pytest/tox/setup config, the test part of pyproject.toml/package.json, JS test configs, "
            f"sitecustomize, .pth, test-package __init__ and its testpaths parents, a root test.py, "
            f".github/workflows/*.yml, local action.yml, modules that shadow pytest, its dependencies, the standard "
            f"modules pytest imports or (from a test directory, whatever its name) a production module) "
            f"{_summarise(harness)}; mutants cannot be judged against a harness the PR itself rewrote"
        )
    if lang:
        reasons.append(f"UNSUPPORTED_LANGUAGE_SOURCE_CHANGES: not checked, no oracle for {_summarise(lang)}")
    if other:
        reasons.append(
            "UNRECOGNIZED_CHANGED_FILES: not checked, neither a supported source nor a known non-source "
            f"{_summarise(other)}. If they are documentation or data, list them under `non_source_paths` in "
            f"{NONSOURCE_CONFIG_PATH} on the base branch"
        )
    return tuple(reasons), tuple(sorted(set(noted)))


_TS_JS_EXTENSIONS = (".ts", ".tsx", ".mts", ".cts", ".js", ".jsx", ".mjs", ".cjs")
_DEFAULT_PYTEST_FILES = ('test_*.py', '*_test.py')


def matches_pytest_file(rel_path: str, patterns: tuple[str, ...], testpaths: tuple[str, ...] = ()) -> bool:
    path = PurePosixPath(rel_path)
    if testpaths and not any(
        fnmatchcase(candidate.as_posix(), pattern)
        for candidate in (path, *path.parents)
        for pattern in testpaths
    ):
        return False
    name = path.name
    return name.endswith('.py') and any(
        fnmatchcase(name, pattern) if '/' not in pattern else (
            fnmatchcase(rel_path, pattern) or fnmatchcase('/' + rel_path, '*/' + pattern)
        )
        for pattern in patterns
    )


def is_test_path(rel_path: str) -> bool:
    """Return True if `rel_path` matches common Python or TS/JS test path conventions."""
    pure = PurePosixPath(rel_path)
    parts = pure.parts
    name = pure.name
    lower_name = name.lower()
    if any(p in {"tests", "test", "__tests__"} for p in parts[:-1]):
        return True
    if name.endswith(".py"):
        return (
            name.startswith("test_")
            or name.endswith("_test.py")
            or name in {"test.py", "tests.py", "conftest.py"}
        )
    if lower_name.endswith(_TS_JS_EXTENSIONS):
        for ext in _TS_JS_EXTENSIONS:
            if lower_name.endswith(f".test{ext}") or lower_name.endswith(f".spec{ext}"):
                return True
        if lower_name.startswith("test."):
            return True
    return False


def _run_git(repo_dir: Path, args: list[str]) -> bytes:
    try:
        return subprocess.run(
            ["git", "-C", str(repo_dir), "--literal-pathspecs", *args],
            check=True, capture_output=True,
        ).stdout
    except (OSError, subprocess.SubprocessError) as exc:
        raise GitInputError('GIT_DIFF_UNAVAILABLE') from exc


def parse_git_path_changes(raw: bytes) -> tuple[GitPathChange, ...]:
    """Read Git's name-status -z stream without splitting or normalizing paths."""
    if not raw:
        return ()
    if not raw.endswith(b'\0'):
        raise GitInputError('GIT_DIFF_METADATA_INVALID: missing terminating NUL')
    fields = raw[:-1].split(b'\0')
    changes = []
    position = 0
    while position < len(fields):
        token = fields[position]
        row = len(changes) + 1
        if not _PATH_STATUS_RE.fullmatch(token) or (len(token) > 1 and int(token[1:]) > 100):
            raise GitInputError(f'GIT_DIFF_METADATA_INVALID: unsupported status in record {row}')
        status = chr(token[0])
        count = 2 if status in {'R', 'C'} else 1
        paths = fields[position + 1:position + 1 + count]
        if len(paths) != count or not all(paths):
            raise GitInputError(f'GIT_DIFF_METADATA_INVALID: missing path in record {row}')
        try:
            names = [path.decode('utf-8') for path in paths]
        except UnicodeDecodeError as exc:
            raise GitInputError(f'GIT_PATH_ENCODING_UNSUPPORTED: record {row}') from exc
        if any(PurePosixPath(name).is_absolute() or
               any(part in {'', '.', '..'} for part in name.split('/')) for name in names):
            raise GitInputError(f'GIT_DIFF_METADATA_INVALID: invalid path in record {row}')
        changes.append(GitPathChange(status, names[-1], names[0] if count == 2 else None))
        position += count + 1
    return tuple(changes)


def git_path_changes(repo_dir: Path, base: str, head: str) -> tuple[GitPathChange, ...]:
    return parse_git_path_changes(_run_git(
        repo_dir, ['diff', '--name-status', '-z', '--find-renames', '--find-copies', base, head, '--'],
    ))


def _source_text(raw: bytes, rel_path: str) -> str:
    try:
        text = raw.decode('utf-8')
    except UnicodeDecodeError as exc:
        raise GitInputError(f'GIT_SOURCE_ENCODING_UNSUPPORTED: {rel_path!r}') from exc
    if '\0' in text:
        raise GitInputError(f'GIT_SOURCE_ENCODING_UNSUPPORTED: {rel_path!r} contains NUL')
    return text


def git_show_file(repo_dir: Path, rev: str, rel_path: str) -> str | None:
    """Read a UTF-8 file from a git revision, returning None if absent."""
    proc = subprocess.run(
        ["git", "-C", str(repo_dir), "show", f"{rev}:{rel_path}"],
        capture_output=True,
    )
    if proc.returncode != 0:
        return None
    return _source_text(proc.stdout, rel_path)


def parse_unified_diff(diff_text: str) -> tuple[frozenset[int], tuple[str, ...], bool]:
    """Parse `git diff -U0` into added 1-based line numbers and removed lines."""
    added: set[int] = set()
    removed: list[str] = []
    has_deletions = False
    cur_new_line: int | None = None

    for raw in diff_text.split('\n'):
        m = _HUNK_HEADER_RE.match(raw)
        if m:
            cur_new_line = int(m.group(1))
            continue
        if cur_new_line is None:
            continue
        if raw.startswith("+"):
            added.add(cur_new_line)
            cur_new_line += 1
        elif raw.startswith("-"):
            has_deletions = True
            removed.append(raw[1:])
    return frozenset(added), tuple(removed), has_deletions


@dataclass(frozen=True)
class _PytestCollection:
    patterns: tuple[str, ...] | None = None
    paths: tuple[str, ...] = ()
    standard_names: bool = True
    issue: str | None = None


def _pytest_collection(repo: Path, revision: str) -> _PytestCollection:
    """Read reviewed collection settings with pytest.ini precedence."""
    def args(name: str) -> tuple[str, ...] | None:
        if name not in filters:
            return None
        value = filters[name]
        if isinstance(value, str):
            return tuple(shlex.split(value))
        if isinstance(value, list) and all(isinstance(item, str) for item in value):
            return tuple(value)
        raise ValueError(f'invalid {name}')

    filters: dict = {}
    try:
        for name in ('pytest.ini', '.pytest.ini'):
            raw = git_show_file(repo, revision, name)
            if raw is None:
                continue
            config = configparser.ConfigParser(interpolation=None)
            config.read_string(raw)
            if name == 'pytest.ini' or config.has_section('pytest'):
                filters = dict(config['pytest']) if config.has_section('pytest') else {}
                break
        else:
            raw = git_show_file(repo, revision, 'pyproject.toml')
            if raw is not None:
                pytest_config = tomllib.loads(raw).get('tool', {}).get('pytest', {})
                filters = pytest_config.get('ini_options', {})
        if not isinstance(filters, dict):
            raise ValueError('invalid pytest settings table')
        paths = tuple(PurePosixPath(path) for path in args('testpaths') or ())
        if any(path.is_absolute() or '..' in path.parts for path in paths):
            raise ValueError('testpaths must stay within the repository')
        standard_names = (
            args('python_functions') in (None, ('test',))
            and args('python_classes') in (None, ('Test',))
        )
        return _PytestCollection(args('python_files'), tuple(path.as_posix() for path in paths), standard_names)
    except (configparser.Error, UnicodeError, ValueError, AttributeError):
        return _PytestCollection(issue='PYTEST_COLLECTION_AMBIGUOUS: invalid base pytest settings')


_FUNCTIONS = (ast.FunctionDef, ast.AsyncFunctionDef)
_COMPREHENSIONS = (ast.ListComp, ast.SetComp, ast.DictComp, ast.GeneratorExp)


def _configured_test_role(
    repo: Path, base_ref: str, head_ref: str, rel_path: str, old_path: str, status: str,
    collection: _PytestCollection, *, conventional: bool = False,
) -> bool | None:
    """Use an explicit collection location and source role for nonstandard test paths.

    None means the source role cannot be established with the supported rules.
    """
    patterns = collection.patterns if collection.patterns is not None else _DEFAULT_PYTEST_FILES
    if not (collection.paths or conventional) or not matches_pytest_file(rel_path, patterns, collection.paths):
        return False
    if not collection.standard_names:
        return None

    found = False
    unsupported_role = False
    unreadable = False
    revisions = [(base_ref, old_path)] if status != 'A' else []
    if status != 'D':
        revisions.append((head_ref, rel_path))
    for revision, path in revisions:
        if not matches_pytest_file(path, patterns, collection.paths):
            continue
        try:
            source = git_show_file(repo, revision, path)
            if source is None:
                unreadable = True
                continue
            tree = ast.parse(source, filename=path)
        except (SyntaxError, UnicodeError):
            unreadable = True
            continue
        functions = list(tree.body)
        for item in tree.body:
            if isinstance(item, ast.ClassDef) and (
                item.name.startswith('Test')
                or any(isinstance(base, ast.Name) and base.id == 'TestCase'
                       or isinstance(base, ast.Attribute) and base.attr == 'TestCase' for base in item.bases)
            ):
                functions.extend(item.body)
                # A collectible subclass can inherit methods absent from this file.
                # The local soundness checker only inspects declared test bodies.
                unsupported_role |= bool(item.bases or item.keywords)
        names = [item.name for item in functions if isinstance(item, _FUNCTIONS)]
        found |= any(name.startswith('test_') for name in names)
        unsupported_role |= any(name.startswith('test') and not name.startswith('test_') for name in names)
    if unsupported_role:
        return None
    if found:
        # A repository-wide or wildcard path is insufficient to classify a source file as a test.
        if not conventional and not any(path != '.' and not any(c in path for c in '*?[')
                                        and matches_pytest_file(rel_path, patterns, (path,))
                                        for path in collection.paths):
            return None
        return True
    return None if unreadable else False


def ast_scopes_for_lines(
    rel_path: str,
    source: str,
    target_lines: frozenset[int],
    *,
    is_fallback_callee: bool = False,
) -> list[ChangedScope]:
    """Map changed line numbers to minimal enclosing AST functions or top blocks."""
    if not target_lines or not source.strip():
        return []
    try:
        tree = ast.parse(source, filename=rel_path)
    except SyntaxError:
        return []

    scopes: dict[tuple[str, int, int], set[int]] = {}

    def _walk(node: ast.AST, prefix: str) -> None:
        for child in ast.iter_child_nodes(node):
            if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)):
                name = f"{prefix}.{child.name}" if prefix else child.name
                start = child.lineno
                end = getattr(child, "end_lineno", start)
                overlap = {ln for ln in target_lines if start <= ln <= end}
                # Prefer innermost nested function if a nested def contains the change.
                nested_hit = any(
                    isinstance(sub, (ast.FunctionDef, ast.AsyncFunctionDef))
                    and sub is not child
                    and any(
                        sub.lineno <= ln <= getattr(sub, "end_lineno", sub.lineno)
                        for ln in overlap
                    )
                    for sub in ast.walk(child)
                )
                if overlap and not nested_hit:
                    scopes.setdefault((name, start, end), set()).update(overlap)
                else:
                    if overlap:
                        # Changed lines of THIS function that are not inside a nested def still belong to it;
                        # a nested `def _(): pass` must not make the outer change disappear.
                        nested = [
                            (sub.lineno, getattr(sub, "end_lineno", sub.lineno))
                            for sub in ast.walk(child)
                            if isinstance(sub, (ast.FunctionDef, ast.AsyncFunctionDef)) and sub is not child
                        ]
                        outer = {ln for ln in overlap if not any(a <= ln <= b for a, b in nested)}
                        if outer:
                            scopes.setdefault((name, start, end), set()).update(outer)
                    _walk(child, name)
            elif isinstance(child, ast.ClassDef):
                cname = f"{prefix}.{child.name}" if prefix else child.name
                _walk(child, cname)
            else:
                # if/for/while/with/try/match bodies: a def there is a scope too (the nested_hit / outer logic above
                # already removed its lines from the enclosing function, so not descending here lost them)
                _walk(child, prefix)

    _walk(tree, "")

    # Capture module-level lines not belonging to any matched function/method.
    covered = {ln for lines in scopes.values() for ln in lines}
    uncovered = target_lines - covered
    if uncovered:
        for stmt in tree.body:
            if isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                continue
            start = stmt.lineno
            end = getattr(stmt, "end_lineno", start)
            overlap = {ln for ln in uncovered if start <= ln <= end}
            if overlap:
                scopes.setdefault(("<module>", start, end), set()).update(overlap)

    return [
        ChangedScope(
            rel_path=rel_path,
            scope_name=name,
            start_line=start,
            end_line=end,
            diff_lines=frozenset(lines),
            is_fallback_callee=is_fallback_callee,
        )
        for (name, start, end), lines in sorted(scopes.items(), key=lambda item: item[0][1])
    ]


def ambiguous_module_reason(module: str, paths: list[str]) -> str:
    return f"AMBIGUOUS_MODULE: {module} ({', '.join(sorted(paths))})"


def python_module_name(rel_path: str) -> str:
    """Name a source file in the analyzer's root and src layouts."""
    parts = PurePosixPath(rel_path).with_suffix('').parts
    if parts and parts[0] == 'src':
        parts = parts[1:]
    if parts and parts[-1] == '__init__':
        parts = parts[:-1]
    return '.'.join(parts)


def python_module_paths(module: str) -> tuple[str, ...]:
    stem = module.replace('.', '/')
    return (f'{stem}.py', f'src/{stem}.py', f'{stem}/__init__.py', f'src/{stem}/__init__.py')


def _resolve_module_to_relpath(repo_dir: Path, head_ref: str, module: str, issues: list[str]) -> str | None:
    """Resolve a static module only when the head tree has one matching source path."""
    paths = [path for path in python_module_paths(module) if git_show_file(repo_dir, head_ref, path) is not None]
    if len(paths) > 1:
        issues.append(ambiguous_module_reason(module, paths))
    return paths[0] if len(paths) == 1 else None


def _scope_nodes(statements: Iterable[ast.AST]) -> Iterator[ast.AST]:
    """Walk a single lexical body without attributing calls inside separate scopes."""
    for node in statements:
        yield node
        if not isinstance(node, (*_FUNCTIONS, ast.ClassDef, ast.Lambda, *_COMPREHENSIONS)):
            yield from _scope_nodes(ast.iter_child_nodes(node))


def _call_sites(
    nodes: Iterable[ast.AST], shadowed: frozenset[str] = frozenset(),
) -> Iterator[tuple[ast.Call, frozenset[str]]]:
    for node in nodes:
        if isinstance(node, ast.Call):
            yield node, shadowed
        elif isinstance(node, _COMPREHENSIONS):
            first, *rest = node.generators
            # Python evaluates the first iterable in the enclosing scope.
            yield from _call_sites(_scope_nodes((first.iter,)), shadowed)
            # All iteration targets are local to the comprehension, including
            # targets in later clauses that are still unbound at an earlier use.
            local_names = frozenset(
                part.id for generator in node.generators for part in ast.walk(generator.target)
                if isinstance(part, ast.Name) and isinstance(part.ctx, ast.Store)
            )
            inside = list(first.ifs)
            for generator in rest:
                inside.append(generator.iter)
                inside.extend(generator.ifs)
            inside.extend((node.key, node.value) if isinstance(node, ast.DictComp) else (node.elt,))
            yield from _call_sites(_scope_nodes(inside), shadowed | local_names)


def _static_import_calls(
    statements: list[ast.stmt],
    inherited: dict[tuple[str, ...], tuple[str, str | None]] | None = None,
    parameters: Iterable[str] = (),
) -> Iterator[tuple[str, str]]:
    """Yield exact direct-import calls, skipping rebound or unsupported names."""
    nodes = list(_scope_nodes(statements))
    direct_imports = {node for node in statements if isinstance(node, (ast.Import, ast.ImportFrom))}
    bindings: dict[tuple[str, ...], tuple[str, str | None]] = {}
    namespaces: dict[str, tuple[str, str | None]] = {}
    first_binding_line: dict[tuple[str, ...], int] = {}
    hidden = set(parameters)
    for node in nodes:
        if isinstance(node, ast.Name) and isinstance(node.ctx, (ast.Store, ast.Del)):
            hidden.add(node.id)
        elif isinstance(node, _COMPREHENSIONS):
            # Assignment expressions can rebind a name in the enclosing scope.
            hidden.update(part.target.id for part in ast.walk(node)
                          if isinstance(part, ast.NamedExpr) and isinstance(part.target, ast.Name))
        elif isinstance(node, (*_FUNCTIONS, ast.ClassDef)):
            hidden.add(node.name)
        elif isinstance(node, (ast.Global, ast.Nonlocal)):
            hidden.update(node.names)
        elif isinstance(node, (ast.ExceptHandler, ast.MatchAs, ast.MatchStar)) and node.name:
            hidden.add(node.name)
        elif isinstance(node, ast.MatchMapping) and node.rest:
            hidden.add(node.rest)
        elif isinstance(node, (ast.Import, ast.ImportFrom)):
            for alias in node.names:
                if alias.name == '*':
                    return
                if isinstance(node, ast.Import):
                    qualifier = tuple(alias.name.split('.')) if alias.asname is None else (alias.asname,)
                    target = (alias.name, None)
                    namespace = (alias.name if alias.asname else qualifier[0], None)
                else:
                    qualifier = (alias.asname or alias.name,)
                    target = (node.module or '', alias.name) if not node.level else ('', alias.name)
                    namespace = target
                if node not in direct_imports or not target[0] or namespaces.get(qualifier[0], namespace) != namespace:
                    hidden.add(qualifier[0])
                else:
                    namespaces[qualifier[0]] = namespace
                    bindings[qualifier] = target
                    first_binding_line.setdefault(qualifier, node.lineno)
    rebound = hidden | {key[0] for key in bindings}
    active = {key: value for key, value in (inherited or {}).items() if key[0] not in rebound}
    active.update((key, value) for key, value in bindings.items() if key[0] not in hidden)

    for node, shadowed in _call_sites(nodes):
        receiver = node.func
        suffix = []
        while isinstance(receiver, ast.Attribute):
            suffix.append(receiver.attr)
            receiver = receiver.value
        if not isinstance(receiver, ast.Name) or receiver.id in shadowed:
            continue
        qualifier = (receiver.id, *reversed(suffix))
        key = qualifier if len(qualifier) == 1 else qualifier[:-1]
        if node.lineno <= first_binding_line.get(key, 0):
            continue
        module, symbol = active.get(key, (None, None))
        if len(qualifier) == 1:
            if module and symbol:
                yield module, symbol
        elif module:
            yield (f'{module}.{symbol}' if symbol else module), qualifier[-1]

    children = [item for item in statements if isinstance(item, _FUNCTIONS)]
    for item in statements:
        if isinstance(item, ast.ClassDef):
            children.extend(method for method in item.body if isinstance(method, _FUNCTIONS))
    for child in children:
        arguments = [node.arg for node in ast.iter_child_nodes(child.args) if isinstance(node, ast.arg)]
        yield from _static_import_calls(child.body, active, arguments)


def resolve_callee_scopes_from_tests(
    repo_dir: Path,
    head_ref: str,
    test_files: tuple[FileDiffSummary, ...],
    *,
    issues: list[str] | None = None,
) -> tuple[ChangedScope, ...]:
    """Resolve static calls in changed tests to the named functions in the head tree."""
    wanted: dict[str, set[str]] = {}
    issues = [] if issues is None else issues
    test_paths = {test.rel_path for test in test_files}
    for test in test_files:
        if test.status == 'D':
            continue
        source = git_show_file(repo_dir, head_ref, test.rel_path)
        if not source:
            continue
        try:
            tree = ast.parse(source, filename=test.rel_path)
        except SyntaxError:
            continue
        for module, symbol in _static_import_calls(tree.body):
            wanted.setdefault(module, set()).add(symbol)

    scopes: list[ChangedScope] = []
    for module, names in sorted(wanted.items()):
        path = _resolve_module_to_relpath(repo_dir, head_ref, module, issues)
        if path is None or path in test_paths or is_test_path(path):
            continue
        source = git_show_file(repo_dir, head_ref, path)
        if not source:
            continue
        try:
            tree = ast.parse(source, filename=path)
        except SyntaxError:
            continue
        lines = frozenset(
            line for item in tree.body if isinstance(item, (*_FUNCTIONS, ast.ClassDef)) and item.name in names
            for line in range(item.lineno, item.end_lineno + 1)
        )
        scopes.extend(ast_scopes_for_lines(path, source, lines, is_fallback_callee=True))
    return tuple(sorted(scopes, key=lambda scope: (scope.rel_path, scope.start_line)))


def _is_supported_source(rel_path: str) -> bool:
    parts = PurePosixPath(rel_path).parts
    if parts and parts[0] in {"fixtures", "testdata", "__fixtures__"}:
        return False
    lower = rel_path.lower()
    if lower.endswith(".py"):
        return True
    if lower.endswith(".d.ts"):
        return False
    return lower.endswith(_TS_JS_EXTENSIONS)


def _source_changes(
    repo: Path, base: str, head: str, changes: Iterable[GitPathChange],
    collection: _PytestCollection, issues: list[str],
) -> Iterator[tuple[GitPathChange, bool]]:
    """Project Git records into source/test changes under the reviewed base collection rules."""
    patterns = collection.patterns if collection.patterns is not None else _DEFAULT_PYTEST_FILES

    def test_role(change: GitPathChange, *, check_body: bool = False) -> bool | None:
        path = change.rel_path
        conventional = is_test_path(path)
        if path.endswith('.py'):
            if collection.issue:
                issues.append(collection.issue)
            if PurePosixPath(path).name == 'conftest.py':
                return True
            if path == 'test.py' and not collection.paths and collection.patterns is None:
                return True  # The runner also supports the standalone test script.
            if not matches_pytest_file(path, patterns, collection.paths):
                return False
            if conventional and not check_body:
                return True
        elif conventional:
            return True
        status = 'A' if change.status == 'C' else change.status
        role = _configured_test_role(repo, base, head, path, path, status, collection,
                                     conventional=conventional)
        if role is None:
            issues.append(f'PYTEST_COLLECTION_AMBIGUOUS: cannot establish test role for {path}')
        return role

    for change in changes:
        new_source = _is_supported_source(change.rel_path)
        if change.status == 'R' and change.old_rel_path is not None:
            old_source = _is_supported_source(change.old_rel_path)
            removed = GitPathChange('D', change.old_rel_path)
            added = GitPathChange('A', change.rel_path, change.old_rel_path)
            old_role = test_role(removed, check_body=True) if old_source else False
            new_role = test_role(added, check_body=True) if new_source else False
            if old_role is None or new_role is None:
                continue
            if old_source != new_source or old_role != new_role:
                if old_source:
                    yield removed, old_role
                if new_source:
                    yield added, new_role
            elif new_source:
                yield change, new_role
        elif new_source:
            role = test_role(change)
            if role is not None:
                yield change, role


def _file_diff(
    repo: Path, base: str, head: str, change: GitPathChange,
) -> tuple[FileDiffSummary, str | None]:
    path = change.rel_path
    old_path = change.old_rel_path if change.status == 'R' and change.old_rel_path is not None else path
    # An unchanged rename can contain unsupported bytes without any textual hunks.
    if change.status not in {'A', 'C'} and git_show_file(repo, base, old_path) is None:
        raise GitInputError(f'GIT_SOURCE_UNAVAILABLE: {old_path!r} at base')
    source = None if change.status == 'D' else git_show_file(repo, head, path)
    if change.status != 'D' and source is None:
        raise GitInputError(f'GIT_SOURCE_UNAVAILABLE: {path!r} at head')

    flags = ['diff', '--unified=0', '--no-ext-diff', '--no-textconv', '--text']
    if change.status == 'R':
        argv = [*flags, f'{base}:{old_path}', f'{head}:{path}']
    else:
        # Copy destinations introduce source at a new path and get addition hunks.
        argv = [*flags, '--no-renames', base, head, '--', path]
    added, removed, has_deletions = parse_unified_diff(_source_text(_run_git(repo, argv), path))
    return FileDiffSummary(path, change.status, added, removed, has_deletions, change.old_rel_path), source


def _path_matches_glob(rel_path: str, pattern: str) -> bool:
    """Match a POSIX repo-relative path against a monorepo include/exclude glob."""
    norm = _strip_leading_dot_slash(pattern)
    if not norm:
        return False
    if norm.endswith("/**"):
        prefix = norm[:-3].rstrip("/")
        return rel_path == prefix or rel_path.startswith(prefix + "/")
    if norm.endswith("/"):
        prefix = norm.rstrip("/")
        return rel_path.startswith(prefix + "/")
    if "/" not in norm:
        return fnmatchcase(PurePosixPath(rel_path).name, norm) or fnmatchcase(rel_path, norm)
    if fnmatchcase(rel_path, norm):
        return True
    if "**" in norm:
        return PurePosixPath(rel_path).match(norm)
    return False


def _filter_path_changes(
    changes: tuple[GitPathChange, ...],
    include_paths: tuple[str, ...] = (),
    exclude_paths: tuple[str, ...] = (),
) -> tuple[GitPathChange, ...]:
    """Filter git path changes by optional monorepo include/exclude globs."""
    if not include_paths and not exclude_paths:
        return changes
    filtered: list[GitPathChange] = []
    for ch in changes:
        candidates = (ch.rel_path, ch.old_rel_path) if ch.old_rel_path else (ch.rel_path,)
        if include_paths and not any(
            _path_matches_glob(cand, pat) for cand in candidates for pat in include_paths
        ):
            continue
        if exclude_paths and all(
            any(_path_matches_glob(cand, pat) for pat in exclude_paths)
            for cand in candidates
        ):
            continue
        filtered.append(ch)
    return tuple(filtered)


def extract_diff_scope(
    repo_dir: Path,
    base_ref: str,
    head_ref: str,
    *,
    include_paths: tuple[str, ...] = (),
    exclude_paths: tuple[str, ...] = (),
) -> DiffScope:
    """Extract production and test diff slices from `base_ref..head_ref`."""
    all_changes = git_path_changes(repo_dir, base_ref, head_ref)
    changes = _filter_path_changes(
        all_changes,
        include_paths=include_paths,
        exclude_paths=exclude_paths,
    )
    prod_files: list[FileDiffSummary] = []
    test_files: list[FileDiffSummary] = []
    collection = _pytest_collection(repo_dir, base_ref)
    issues: list[str] = []
    head_sources = {}

    for change, test_path in _source_changes(repo_dir, base_ref, head_ref, changes, collection, issues):
        summary, source = _file_diff(repo_dir, base_ref, head_ref, change)
        rel_path = summary.rel_path
        if source is not None:
            head_sources[rel_path] = source
        if test_path:
            test_files.append(summary)
        else:
            prod_files.append(summary)

    prod_scopes: list[ChangedScope] = []
    for pf in prod_files:
        if pf.status == "D" or not pf.added_lines or not pf.rel_path.endswith(".py"):
            continue
        src = head_sources.get(pf.rel_path)
        if src:
            prod_scopes.extend(ast_scopes_for_lines(pf.rel_path, src, pf.added_lines))

    py_tests = tuple(tf for tf in test_files if tf.rel_path.endswith(".py"))
    callee_scopes: tuple[ChangedScope, ...] = ()
    if not prod_scopes and py_tests:
        callee_scopes = resolve_callee_scopes_from_tests(
            repo_dir, head_ref, py_tests, issues=issues,
        )

    unchecked = unchecked_change_reasons(repo_dir, base_ref, head_ref, changes, all_changes, collection.paths,
                                         collection.patterns)
    return DiffScope(
        base_ref=base_ref,
        head_ref=head_ref,
        prod_files=tuple(prod_files),
        test_files=tuple(test_files),
        prod_scopes=tuple(prod_scopes),
        callee_fallback_scopes=callee_scopes,
        pytest_python_files=collection.patterns,
        pytest_testpaths=collection.paths,
        issues=tuple(dict.fromkeys(issues)),
        unchecked_reasons=unchecked[0],
        unjudged_files=unchecked[1],
    )
