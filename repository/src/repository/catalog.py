"""Loading and validating the catalog (catalog.toml next to this module)."""
from __future__ import annotations

import tomllib
from importlib import resources
from pathlib import Path

from .model import METHODS, Tool

_FIELDS = {"description", "method", "package", "bin", "note", "service", "protected", "recommended",
           "classic", "url", "inject"}


class CatalogError(ValueError):
    pass


def load(path: str | Path | None = None) -> list[Tool]:
    """Return the tools in the order they are listed. Raises CatalogError on an invalid entry."""
    if path is None:
        text = resources.files(__package__).joinpath("catalog.toml").read_text(encoding="utf-8")
    else:
        text = Path(path).read_text(encoding="utf-8")
    return parse(text)


def parse(text: str) -> list[Tool]:
    try:
        data = tomllib.loads(text)
    except tomllib.TOMLDecodeError as e:
        raise CatalogError(f"invalid TOML: {e}") from e
    tools: list[Tool] = []
    seen: set[str] = set()
    for category, entries in data.items():
        if not isinstance(entries, dict):
            raise CatalogError(f"category '{category}' must be a table")
        for name, p in entries.items():
            if not isinstance(p, dict):
                raise CatalogError(f"'{name}' must be a table")
            if name in seen:
                raise CatalogError(f"'{name}' is listed twice")
            seen.add(name)
            unknown = set(p) - _FIELDS
            if unknown:
                raise CatalogError(f"'{name}': unknown fields {sorted(unknown)}")
            method = p.get("method", "")
            if method not in METHODS:
                raise CatalogError(f"'{name}': method '{method}' is not one of {METHODS}")
            if not p.get("description"):
                raise CatalogError(f"'{name}': missing description")
            if method != "manual" and not p.get("package"):
                raise CatalogError(f"'{name}': method '{method}' requires the package field")
            b = p.get("bin")
            if b is not None and not (isinstance(b, list) and all(isinstance(x, str) for x in b)):
                raise CatalogError(f"'{name}': bin must be a list of commands")
            if b == [] and method != "apt":
                raise CatalogError(f"'{name}': empty bin (check by package) is only valid for apt")
            tools.append(Tool(
                id=name, category=category, description=p["description"], method=method,
                package=p.get("package", ""), bin=None if b is None else tuple(b),
                note=p.get("note", ""), service=bool(p.get("service", False)),
                protected=bool(p.get("protected", False)), recommended=bool(p.get("recommended", False)),
                classic=bool(p.get("classic", False)), url=p.get("url", ""),
                inject=str(p.get("inject", ""))))
    return tools


def categories(tools: list[Tool]) -> list[str]:
    """Categories in order of first appearance."""
    return list(dict.fromkeys(t.category for t in tools))
