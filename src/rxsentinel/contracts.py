"""Load and check the source data contracts in ``contracts/sources.yml``."""

from __future__ import annotations

from dataclasses import dataclass, field
from importlib import resources
from typing import Any

import yaml


class ContractError(ValueError):
    """A source file does not meet its contract."""


@dataclass(frozen=True)
class SourceContract:
    name: str
    title: str
    publisher: str
    grain: str
    discovery: dict[str, Any]
    years: list[int | str]
    keys: list[str]
    required_columns: list[str]
    pii_columns: list[str] = field(default_factory=list)

    def check_header(self, header: list[str]) -> list[str]:
        """Fail if a required column is missing; return the columns the contract does not list.

        Names are compared case-insensitively because CMS has changed letter case between releases.
        """
        present = {c.strip().lower() for c in header}
        missing = [c for c in self.required_columns if c.lower() not in present]
        if missing:
            raise ContractError(f"{self.name}: required column(s) missing from the source header: {missing}")
        known = {c.lower() for c in self.required_columns + self.pii_columns}
        return [c for c in header if c.strip().lower() not in known]


def load_contracts() -> dict[str, SourceContract]:
    text = resources.files("rxsentinel").joinpath("contracts/sources.yml").read_text(encoding="utf-8")
    raw = yaml.safe_load(text)
    if raw.get("version") != 1:
        raise ContractError(f"unsupported contracts version: {raw.get('version')!r}")
    out: dict[str, SourceContract] = {}
    for name, spec in raw["sources"].items():
        out[name] = SourceContract(name=name, **spec)
    return out
