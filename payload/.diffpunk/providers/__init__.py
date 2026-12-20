"""Pluggable CLI provider adapter registry with selective custom-adapter loading."""
from __future__ import annotations

import importlib.util
from collections.abc import Iterable
from pathlib import Path
from typing import Any

import local_state
from providers import antigravity, claude, codex
from providers.base import ProviderAdapter, ProviderInvocation, ProviderResult

BUILTIN_NAMES = frozenset({'codex', 'antigravity', 'claude'})
LEGACY_SHADOWED_FILES = frozenset({'claude.py'})

__all__ = [
    'BUILTIN_NAMES',
    'ProviderAdapter',
    'ProviderInvocation',
    'ProviderRegistry',
    'ProviderResult',
    'load_registry',
]


class ProviderRegistry:
    """Registry of built-in and optional project-local provider adapters."""

    def __init__(
        self,
        adapters: dict[str, ProviderAdapter],
        *,
        warnings: Iterable[str] = (),
    ) -> None:
        self._adapters = dict(adapters)
        self._cli_cache: dict[str, str] = {}
        self.warnings: tuple[str, ...] = tuple(warnings)

    def names(self) -> tuple[str, ...]:
        return tuple(self._adapters)

    def has(self, name: str) -> bool:
        return name in self._adapters

    def get(self, name: str) -> ProviderAdapter:
        try:
            return self._adapters[name]
        except KeyError as exc:
            raise local_state.Block(f'Unknown provider: {name}') from exc

    def supported_efforts(self, name: str) -> frozenset[str]:
        return self.get(name).supported_efforts

    def check_cli(self, name: str, *, use_cache: bool = True) -> str:
        if use_cache and name in self._cli_cache:
            return self._cli_cache[name]
        version = self.get(name).check_cli()
        self._cli_cache[name] = version
        return version

    def describe(self) -> list[dict[str, Any]]:
        result: list[dict[str, Any]] = []
        for name, adapter in self._adapters.items():
            result.append({
                'name': name,
                'executable': adapter.executable,
                'supported_efforts': sorted(adapter.supported_efforts),
                'source': 'built-in' if name in BUILTIN_NAMES else 'custom',
            })
        return result


def _validate_adapter(adapter: Any, source: str) -> ProviderAdapter:
    name = getattr(adapter, 'name', None)
    executable = getattr(adapter, 'executable', None)
    efforts = getattr(adapter, 'supported_efforts', None)
    if not isinstance(name, str) or not local_state.IDENTIFIER_RE.fullmatch(name):
        raise ValueError(f'Invalid provider adapter name in {source}')
    if not isinstance(executable, str) or not executable.strip():
        raise ValueError(f'Invalid provider executable in {source}')
    if not isinstance(efforts, (set, frozenset)) or any(
        not isinstance(item, str) or not local_state.TOKEN_RE.fullmatch(item) for item in efforts
    ):
        raise ValueError(f'Invalid supported_efforts in {source}')
    for attr in ('check_cli', 'build_invocation', 'parse_response', 'review_prompt_addendum'):
        if not callable(getattr(adapter, attr, None)):
            raise ValueError(f'Provider adapter {name} missing callable {attr}')
    return adapter


def _load_single_adapter_file(entry: Path) -> ProviderAdapter:
    info = entry.lstat()
    if not local_state.regular(info):
        raise ValueError(f'Unsafe custom provider file: {entry.name}')
    spec = importlib.util.spec_from_file_location(
        f'diffpunk_custom_provider_{entry.stem}',
        entry,
    )
    if spec is None or spec.loader is None:
        raise ValueError(f'Cannot load custom provider module: {entry.name}')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    factory = getattr(module, 'get_adapter', None)
    if not callable(factory):
        raise ValueError(f'Custom provider {entry.name} must define get_adapter()')
    return _validate_adapter(factory(), entry.name)


def _candidate_files_for_name(custom_dir: Path, name: str) -> list[Path]:
    if not local_state.IDENTIFIER_RE.fullmatch(name):
        return []
    candidates = [custom_dir / f'{name}.py']
    underscored = custom_dir / f'{name.replace("-", "_")}.py'
    if underscored not in candidates:
        candidates.append(underscored)
    return [path for path in candidates if path.exists() or path.is_symlink()]


def _load_custom_adapters(
    custom_dir: Path,
    *,
    only_names: Iterable[str] | None = None,
    warnings: list[str] | None = None,
) -> dict[str, ProviderAdapter]:
    if not custom_dir.exists():
        return {}
    local_state.checked_directory(custom_dir)
    loaded: dict[str, ProviderAdapter] = {}

    if only_names is not None:
        requested = sorted({name for name in only_names if name})
        for name in requested:
            matches = _candidate_files_for_name(custom_dir, name)
            if len(matches) > 1:
                raise ValueError(f'Ambiguous custom provider files for: {name}')
            if not matches:
                continue
            adapter = _load_single_adapter_file(matches[0])
            if adapter.name != name:
                raise ValueError(
                    f'Custom provider file {matches[0].name} declared name {adapter.name!r}, '
                    f'expected {name!r}'
                )
            loaded[adapter.name] = adapter
        return loaded

    for entry in sorted(custom_dir.iterdir()):
        if entry.name.startswith('_') or entry.suffix != '.py':
            continue
        if entry.name in LEGACY_SHADOWED_FILES:
            if warnings is not None:
                stem = entry.stem
                warnings.append(
                    f"Legacy .diffpunk/providers/custom/{entry.name} is ignored because "
                    f"'{stem}' is now a built-in provider; you may remove the custom file."
                )
            continue
        adapter = _load_single_adapter_file(entry)
        if adapter.name in loaded:
            raise ValueError(f'Duplicate custom provider name: {adapter.name}')
        loaded[adapter.name] = adapter
    return loaded


def load_registry(
    base_dir: Path | None = None,
    *,
    include_custom: bool = True,
    custom_names: Iterable[str] | None = None,
) -> ProviderRegistry:
    """Load built-in adapters plus either all custom adapters or only specific requested names."""
    adapters: dict[str, ProviderAdapter] = {
        'codex': _validate_adapter(codex.get_adapter(), 'providers/codex.py'),
        'antigravity': _validate_adapter(antigravity.get_adapter(), 'providers/antigravity.py'),
        'claude': _validate_adapter(claude.get_adapter(), 'providers/claude.py'),
    }
    load_warnings: list[str] = []
    if include_custom or custom_names is not None:
        package_dir = (
            (base_dir / 'providers') if base_dir is not None else Path(__file__).resolve().parent
        )
        selected = None if (include_custom and custom_names is None) else (custom_names or ())
        for name, adapter in _load_custom_adapters(
            package_dir / 'custom',
            only_names=selected,
            warnings=load_warnings,
        ).items():
            if name in adapters:
                raise ValueError(f'Custom provider cannot override built-in provider: {name}')
            adapters[name] = adapter
    return ProviderRegistry(adapters, warnings=load_warnings)
