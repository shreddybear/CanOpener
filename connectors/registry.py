from __future__ import annotations

import importlib
import pathlib

import connectors as _pkg
from connectors.base import ConnectorBase, SourceSpec


def _discover() -> dict[str, type[ConnectorBase]]:
    found: dict[str, type[ConnectorBase]] = {}
    path = pathlib.Path(__file__).parent
    # scan both shapes: in a frozen bundle the on-disk files can be .py
    # copies shipped as data (packaging/canopener.spec) or .pyc
    seen: set[str] = set()
    for f in sorted(set(path.glob("*.py")) | set(path.glob("*.pyc"))):
        stem = f.name.rsplit(".", 1)[0]
        if stem in seen or stem.startswith(("base", "registry", "__")):
            continue
        seen.add(stem)
        try:
            mod = importlib.import_module(f"connectors.{stem}")
        except Exception:
            continue
        for name in dir(mod):
            obj = getattr(mod, name)
            if isinstance(obj, type) and issubclass(obj, ConnectorBase) and obj is not ConnectorBase:
                spec = getattr(obj, "SPEC", None)
                if isinstance(spec, SourceSpec):
                    found[spec.source_id] = obj
    return found


REGISTRY = _discover()


def get_connector(source_id: str, **kwargs) -> ConnectorBase:
    if source_id not in REGISTRY:
        raise SystemExit(f"unknown source '{source_id}'. known: {', '.join(sorted(REGISTRY))}")
    return REGISTRY[source_id](**kwargs)


def list_sources() -> list[str]:
    return sorted(REGISTRY)
