"""Immutable version descriptor."""

from dataclasses import dataclass


@dataclass(frozen=True)
class Version:
    id: int | None
    meta: dict
    blocks: dict
    operation: str = "open"
