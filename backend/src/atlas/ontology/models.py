"""Ontology definition models (pure Pydantic; no DB dependency)."""

from __future__ import annotations

import re
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

PropType = Literal["string", "number", "integer", "boolean", "date", "datetime", "string_list"]
SEMVER = re.compile(r"^\d+\.\d+\.\d+$")


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class PropertyDef(_Strict):
    name: str = Field(pattern=r"^[a-z][a-z0-9_]*$")
    type: PropType = "string"
    required: bool = False
    description: str = ""
    minimum: float | None = None
    maximum: float | None = None


class EntityTypeDef(_Strict):
    name: str = Field(pattern=r"^[A-Z][A-Za-z]*$")
    description: str = ""
    parent: str | None = None  # subtype relation used for relationship domain/range checks
    properties: tuple[PropertyDef, ...] = ()

    @property
    def required(self) -> list[str]:
        return [p.name for p in self.properties if p.required]


class RelationshipTypeDef(_Strict):
    name: str = Field(pattern=r"^[A-Z][A-Z_]*$")
    description: str = ""
    source_types: tuple[str, ...]  # "*" = any
    target_types: tuple[str, ...]
    directed: bool = True
    temporal: bool = True
    properties: tuple[PropertyDef, ...] = ()


class Ontology(_Strict):
    version: str
    changelog: str = ""
    entity_types: tuple[EntityTypeDef, ...]
    relationship_types: tuple[RelationshipTypeDef, ...]

    @model_validator(mode="after")
    def _check_integrity(self) -> Ontology:
        if not SEMVER.match(self.version):
            raise ValueError(f"version {self.version!r} is not semver (MAJOR.MINOR.PATCH)")
        names = [e.name for e in self.entity_types]
        if len(set(names)) != len(names):
            raise ValueError("duplicate entity type names")
        rnames = [r.name for r in self.relationship_types]
        if len(set(rnames)) != len(rnames):
            raise ValueError("duplicate relationship type names")
        known = set(names)
        for e in self.entity_types:
            if e.parent is not None and e.parent not in known:
                raise ValueError(f"entity type {e.name}: unknown parent {e.parent}")
            if e.parent == e.name:
                raise ValueError(f"entity type {e.name}: cannot be its own parent")
        for r in self.relationship_types:
            for t in (*r.source_types, *r.target_types):
                if t != "*" and t not in known:
                    raise ValueError(f"relationship {r.name}: unknown entity type {t}")
        # cycle check on parent chain
        parents = {e.name: e.parent for e in self.entity_types}
        for n in parents:
            seen: set[str] = set()
            cur: str | None = n
            while cur is not None:
                if cur in seen:
                    raise ValueError(f"cyclic parent chain at {n}")
                seen.add(cur)
                cur = parents[cur]
        return self

    def entity_type(self, name: str) -> EntityTypeDef | None:
        return next((e for e in self.entity_types if e.name == name), None)

    def relationship_type(self, name: str) -> RelationshipTypeDef | None:
        return next((r for r in self.relationship_types if r.name == name), None)

    def ancestors(self, name: str) -> list[str]:
        """The type itself followed by its ancestors (most specific first)."""
        out: list[str] = []
        cur: str | None = name
        while cur is not None:
            out.append(cur)
            t = self.entity_type(cur)
            cur = t.parent if t else None
        return out
