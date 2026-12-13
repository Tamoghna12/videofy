"""
video_templates.presets - Lazy preset registry for rapid CLI startup.
"""

from __future__ import annotations

from collections.abc import Iterator, Mapping
from importlib import import_module
from typing import Callable


_PRESET_MODULES = (
    "insta_catchy_reel",
    "cinematic_landscape",
    "cinematic_portrait_reel",
    "talking_head_reel",
    "photo_trendy_reel",
    "lifestyle_vlog",
    "fast_cuts_short",
)


class _LazyPresetRegistry(Mapping[str, Callable]):
    """Dictionary-compatible lazy preset loader; keeps CLI startup sub-second."""

    def __init__(self, names: tuple[str, ...]):
        self._names = names
        self._loaded: dict[str, Callable] = {}

    def __getitem__(self, key: str) -> Callable:
        if key not in self._names:
            raise KeyError(key)
        if key not in self._loaded:
            module = import_module(f"{__name__}.{key}")
            self._loaded[key] = module.render
        return self._loaded[key]

    def __iter__(self) -> Iterator[str]:
        return iter(self._names)

    def __len__(self) -> int:
        return len(self._names)

    def __contains__(self, key: object) -> bool:
        return key in self._names


PRESETS: Mapping[str, Callable] = _LazyPresetRegistry(_PRESET_MODULES)

__all__ = [*_PRESET_MODULES, "PRESETS"]


def __getattr__(name: str):
    if name in _PRESET_MODULES:
        module = import_module(f"{__name__}.{name}")
        globals()[name] = module
        return module
    raise AttributeError(name)
