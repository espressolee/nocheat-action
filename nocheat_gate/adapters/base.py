"""Pluggable LanguageOracle protocol and registry for NoCheat Merge Gate.

Keeps the Zero-LLM micro-kernel cleanly decoupled from language-specific
AST mutators and Tier-0 test soundness analyzers so future demand-gated
language packs can register via `nocheat.oracles` entry points.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from importlib import metadata
from pathlib import Path
import re
import sys
import unicodedata
from typing import Iterable
from typing import Any, Protocol, runtime_checkable

from ..diff_scope import ChangedScope, DiffScope
from ..mutator import LiteralGuardHit, MutantCandidate
from ..tier0_syntax import Tier0Finding


@dataclass(frozen=True)
class TestExecutionPlan:
    """Language-specific test runner selection and concrete target list."""

    language: str
    runner_id: str
    targets: tuple[str, ...]
    issues: tuple[str, ...] = ()


@dataclass(frozen=True)
class LanguageAnalysisResult:
    """Normalized diff-scoped mutation, guard, and Tier-0 findings from one oracle."""

    language: str
    prod_scopes: tuple[ChangedScope, ...] = ()
    callee_fallback_scopes: tuple[ChangedScope, ...] = ()
    mutants: tuple[MutantCandidate, ...] = ()
    literal_guards: tuple[LiteralGuardHit, ...] = ()
    tier0_findings: tuple[Tier0Finding, ...] = ()
    test_degraded: bool = False
    # Set by the registry, never trusted from the oracle: "builtin" or "plugin:<dist>==<ver>:<ep>".
    origin: str = "builtin"


@runtime_checkable
class LanguageOracle(Protocol):
    """Contract implemented by each built-in or plugin language verification module."""

    language: str
    supported_extensions: tuple[str, ...]

    def matches_path(self, rel_path: str) -> bool: ...

    def analyze_diff(
        self,
        repo_dir: Path,
        base_ref: str,
        head_ref: str,
        scope: DiffScope,
    ) -> LanguageAnalysisResult: ...


@runtime_checkable
class LanguagePack(LanguageOracle, Protocol):
    """Full v2 multi-language pack encapsulating analysis, workspace prep, discovery, and execution."""

    def prepare_workspace(self, host_repo_dir: Path, isolated_worktree: Path) -> None: ...

    def discover_tests(
        self,
        isolated_worktree: Path,
        scope: DiffScope,
        analysis: LanguageAnalysisResult,
        *,
        test_cmd: tuple[str, ...] | None = None,
    ) -> TestExecutionPlan: ...

    def run_tests(
        self,
        isolated_worktree: Path,
        plan: TestExecutionPlan,
        *,
        timeout_s: float = 5.0,
        test_cmd: tuple[str, ...] | None = None,
    ) -> Any: ...


def _norm_lang(language: str) -> str:
    """Language keys compare after NFKC, whitespace strip and case folding."""
    return unicodedata.normalize("NFKC", str(language)).strip().casefold()


def _norm_dist(name: str) -> str:
    """PEP 503-style normalisation so `My_Dist` and `my-dist` name the same distribution."""
    return re.sub(r"[-_.]+", "-", name.strip()).lower()


class OracleRegistry:
    """Ordered registry of built-in and optional entry-point LanguageOracle modules."""

    def __init__(self, oracles: tuple[LanguageOracle, ...] = ()) -> None:
        self._oracles: list[LanguageOracle] = list(oracles)
        self._problems: list[str] = []
        self._loaded_plugins: list[str] = []
        # Oracles passed to the constructor are the built-ins: their language keys are protected
        # and their classes are fingerprinted so plugin code that patches them is detected.
        self._builtin_ids: set[int] = {id(o) for o in oracles}
        self._builtin_langs: set[str] = {_norm_lang(o.language) for o in oracles}
        self._fingerprints = self._fingerprint()
        self._plugin_labels: dict[int, str] = {}

    def _fingerprint(self) -> tuple[tuple[type, dict], ...]:
        return tuple((type(o), dict(vars(type(o)))) for o in self._oracles if id(o) in self._builtin_ids)

    def _builtin_tampered(self) -> bool:
        return any(dict(vars(cls)) != snap for cls, snap in self._fingerprints)

    def has_language(self, language: str) -> bool:
        key = _norm_lang(language)
        return any(_norm_lang(o.language) == key for o in self._oracles)

    def register(self, oracle: LanguageOracle, *, replace_builtin: bool = False) -> None:
        """Add an oracle. A built-in language is replaced only with an explicit `replace_builtin=True`."""
        key = _norm_lang(oracle.language)
        if key in self._builtin_langs and not replace_builtin:
            raise ValueError(f"refusing to replace built-in oracle language {oracle.language!r}")
        self._oracles = [o for o in self._oracles if _norm_lang(o.language) != key]
        self._oracles.append(oracle)
        if replace_builtin:
            self._builtin_ids.add(id(oracle))
            self._builtin_langs.add(key)
            self._fingerprints = self._fingerprint()

    @property
    def oracles(self) -> tuple[LanguageOracle, ...]:
        return tuple(self._oracles)

    def get(self, language: str) -> LanguageOracle | None:
        for oracle in self._oracles:
            if oracle.language == language:
                return oracle
        return None

    def analyze_all_checked(
        self,
        repo_dir: Path,
        base_ref: str,
        head_ref: str,
        scope: DiffScope,
    ) -> tuple[tuple[LanguageAnalysisResult, ...], tuple[str, ...]]:
        """Like `analyze_all`, but one oracle's failure never discards another oracle's result.

        Built-in oracles run first (registration order). Every result is bound to the oracle that
        produced it: its `origin` is stamped here, and a result whose `language` differs from its
        oracle's is dropped. Failures come back as reason strings; the caller can only add them to
        the final verdict, never use them to replace a built-in finding.
        """
        from .ts_js import TsRuntimeUnavailable

        changed_paths = tuple(f.rel_path for f in (*scope.prod_files, *scope.test_files))
        results: list[LanguageAnalysisResult] = []
        failures: list[str] = []
        for oracle in self._oracles:
            builtin = id(oracle) in self._builtin_ids
            who = "builtin" if builtin else self._plugin_labels.get(id(oracle), "plugin")
            try:
                language = str(oracle.language)
                if not any(oracle.matches_path(p) for p in changed_paths):
                    continue
                res = oracle.analyze_diff(repo_dir, base_ref, head_ref, scope)
            except TsRuntimeUnavailable as exc:
                failures.append(str(exc))
                continue
            except Exception as exc:
                failures.append(f"ORACLE_ANALYSIS_FAILED: {who}: {type(exc).__name__}")
                continue
            if not isinstance(res, LanguageAnalysisResult):
                failures.append(f"ORACLE_ANALYSIS_FAILED: {who}: invalid result")
                continue
            if res.language != language:
                failures.append(
                    f"ORACLE_RESULT_LANGUAGE_MISMATCH: {who} language={language!r} returned {res.language!r}"
                )
                continue
            results.append(replace(res, origin="builtin" if builtin else f"plugin:{who}"))
        return tuple(results), tuple(failures)

    def analyze_all(
        self,
        repo_dir: Path,
        base_ref: str,
        head_ref: str,
        scope: DiffScope,
    ) -> tuple[LanguageAnalysisResult, ...]:
        """Run every registered oracle whose extensions overlap the PR diff."""
        changed_paths = tuple(
            f.rel_path for f in (*scope.prod_files, *scope.test_files)
        )
        results: list[LanguageAnalysisResult] = []
        for oracle in self._oracles:
            if not any(oracle.matches_path(p) for p in changed_paths):
                continue
            results.append(oracle.analyze_diff(repo_dir, base_ref, head_ref, scope))
        return tuple(results)

    @property
    def problems(self) -> tuple[str, ...]:
        """Plugin load failures and refused replacements; any entry makes the gate ABSTAIN."""
        return tuple(self._problems)

    @property
    def loaded_plugins(self) -> tuple[str, ...]:
        """`dist==version:entry-point` for every external oracle that was registered."""
        return tuple(self._loaded_plugins)

    def load_entry_points(
        self, group: str = "nocheat.oracles", *, allow: Iterable[str] = (), untrusted_roots: Iterable[Path] = ()
    ) -> int:
        """Load external LanguageOracle plugins from the explicitly allowed distributions only.

        An installed distribution that is not in `allow` is ignored. A plugin can add a language
        but never replace one that is already registered; every refusal or failure is recorded in
        `problems` instead of being skipped silently. Anything under `untrusted_roots` (the PR's checkout) is
        not a place plugins are installed: those entries are dropped from `sys.path` while plugins are
        discovered and loaded, so a `.dist-info` or module committed by the PR is never used (entries inside a
        `site-packages` / `dist-packages` directory stay trusted, even inside a virtualenv in the checkout).
        """
        wanted = {_norm_dist(name) for name in allow if name and name.strip()}
        if not wanted:
            return 0
        roots = [Path(r).resolve() for r in untrusted_roots]
        saved_path = list(sys.path)
        if roots:
            def untrusted(entry: str) -> bool:
                p = Path(entry or ".").resolve()
                if p.name in {"site-packages", "dist-packages"}:
                    return False
                return any(p == r or r in p.parents for r in roots)
            sys.path[:] = [e for e in sys.path if not untrusted(e)]
        try:
            return self._load_entry_points_from_path(group, wanted)
        finally:
            sys.path[:] = saved_path

    def _load_entry_points_from_path(self, group: str, wanted: set[str]) -> int:
        try:
            eps = list(metadata.entry_points(group=group))
        except Exception as exc:
            self._problems.append(f"ORACLE_PLUGIN_LOAD_FAILED: entry point scan: {type(exc).__name__}")
            return 0
        seen: set[str] = set()
        loaded = 0
        for ep in eps:
            try:
                dist = getattr(ep, "dist", None)
                dist_name = _norm_dist(getattr(dist, "name", None) or "")
                if dist_name not in wanted:
                    continue
                seen.add(dist_name)
                label = f"{getattr(dist, 'name', dist_name)}=={getattr(dist, 'version', '?')}:{ep.name}"
            except Exception as exc:
                self._problems.append(f"ORACLE_PLUGIN_LOAD_FAILED: entry point metadata: {type(exc).__name__}")
                continue
            try:
                # An allowed plugin executes arbitrary code in this process from here on; the
                # fingerprint check after the loop is a tripwire, not a sandbox.
                obj = ep.load()
                oracle = obj() if isinstance(obj, type) or (callable(obj) and not isinstance(obj, LanguageOracle)) else obj
            except Exception as exc:
                self._problems.append(f"ORACLE_PLUGIN_LOAD_FAILED: {label}: {type(exc).__name__}")
                continue
            if isinstance(oracle, type) or not isinstance(oracle, LanguageOracle):
                self._problems.append(f"ORACLE_PLUGIN_INVALID: {label}")
                continue
            try:
                clash = self.has_language(oracle.language)
            except Exception as exc:
                self._problems.append(f"ORACLE_PLUGIN_INVALID: {label}: {type(exc).__name__}")
                continue
            if clash:
                self._problems.append(
                    f"ORACLE_PLUGIN_REPLACES_BUILTIN: {label} language={oracle.language!r}"
                )
                continue
            self.register(oracle)
            self._plugin_labels[id(oracle)] = label
            self._loaded_plugins.append(label)
            loaded += 1
        for name in sorted(wanted - seen):
            self._problems.append(f"ORACLE_PLUGIN_NOT_FOUND: {name}")
        if self._builtin_tampered():
            self._problems.append("ORACLE_PLUGIN_TAMPERED_BUILTIN: a built-in oracle class changed while plugins loaded")
        return loaded
