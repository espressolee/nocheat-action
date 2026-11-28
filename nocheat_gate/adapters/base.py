"""Pluggable LanguageOracle protocol and registry for NoCheat Merge Gate.

Keeps the Zero-LLM micro-kernel cleanly decoupled from language-specific
AST mutators and Tier-0 test soundness analyzers so future demand-gated
language packs can register via `nocheat.oracles` entry points.
"""

from __future__ import annotations

from dataclasses import dataclass
from importlib import metadata
from pathlib import Path
import re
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


def _norm_dist(name: str) -> str:
    """PEP 503-style normalisation so `My_Dist` and `my-dist` name the same distribution."""
    return re.sub(r"[-_.]+", "-", name.strip()).lower()


class OracleRegistry:
    """Ordered registry of built-in and optional entry-point LanguageOracle modules."""

    def __init__(self, oracles: tuple[LanguageOracle, ...] = ()) -> None:
        self._oracles: list[LanguageOracle] = list(oracles)
        self._problems: list[str] = []
        self._loaded_plugins: list[str] = []

    def register(self, oracle: LanguageOracle) -> None:
        self._oracles = [o for o in self._oracles if o.language != oracle.language]
        self._oracles.append(oracle)

    @property
    def oracles(self) -> tuple[LanguageOracle, ...]:
        return tuple(self._oracles)

    def get(self, language: str) -> LanguageOracle | None:
        for oracle in self._oracles:
            if oracle.language == language:
                return oracle
        return None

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

    def load_entry_points(self, group: str = "nocheat.oracles", *, allow: Iterable[str] = ()) -> int:
        """Load external LanguageOracle plugins from the explicitly allowed distributions only.

        An installed distribution that is not in `allow` is ignored. A plugin can add a language
        but never replace one that is already registered; every refusal or failure is recorded in
        `problems` instead of being skipped silently.
        """
        wanted = {_norm_dist(name) for name in allow if name and name.strip()}
        if not wanted:
            return 0
        try:
            eps = list(metadata.entry_points(group=group))
        except Exception as exc:
            self._problems.append(f"ORACLE_PLUGIN_LOAD_FAILED: entry point scan: {type(exc).__name__}")
            return 0
        seen: set[str] = set()
        loaded = 0
        for ep in eps:
            dist = getattr(ep, "dist", None)
            dist_name = _norm_dist(getattr(dist, "name", None) or "")
            if dist_name not in wanted:
                continue
            seen.add(dist_name)
            label = f"{getattr(dist, 'name', dist_name)}=={getattr(dist, 'version', '?')}:{ep.name}"
            try:
                obj = ep.load()
                oracle = obj() if isinstance(obj, type) or (callable(obj) and not isinstance(obj, LanguageOracle)) else obj
            except Exception as exc:
                self._problems.append(f"ORACLE_PLUGIN_LOAD_FAILED: {label}: {type(exc).__name__}")
                continue
            if isinstance(oracle, type) or not isinstance(oracle, LanguageOracle):
                self._problems.append(f"ORACLE_PLUGIN_INVALID: {label}")
                continue
            if self.get(oracle.language) is not None:
                self._problems.append(
                    f"ORACLE_PLUGIN_REPLACES_BUILTIN: {label} language={oracle.language}"
                )
                continue
            self.register(oracle)
            self._loaded_plugins.append(label)
            loaded += 1
        for name in sorted(wanted - seen):
            self._problems.append(f"ORACLE_PLUGIN_NOT_FOUND: {name}")
        return loaded
