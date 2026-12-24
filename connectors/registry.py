from __future__ import annotations

import importlib
import pathlib

import connectors as _pkg
from connectors.base import ConnectorBase, SourceSpec


def _discover() -> dict[str, type[ConnectorBase]]:
    found: dict[str, type[ConnectorBase]] = {}
    path = pathlib.Path(__file__).parent
    for f in sorted(path.glob("*.py")):
        if f.name.startswith(("base", "registry", "__")):
            continue
        try:
            mod = importlib.import_module(f"connectors.{f.stem}")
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
