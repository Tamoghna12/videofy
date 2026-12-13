"""Videofy Studio UI — Local Dark Cinema NLE web studio built on FastAPI."""

from __future__ import annotations

from importlib import import_module

__all__ = ["create_app", "serve_studio"]


def __getattr__(name: str):
    if name in ("create_app", "serve_studio"):
        mod = import_module(".server", __name__)
        val = getattr(mod, name)
        globals()[name] = val
        return val
    raise AttributeError(name)
