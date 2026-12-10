"""Declarative mapping from a source's columns to ATLAS ontology properties."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator


class SourceMapping(BaseModel):
    model_config = ConfigDict(extra="forbid")

    kind: Literal["entity", "relationship", "document"]
    id_field: str = Field(max_length=128)  # the record's identifier within its source system
    # --- entities
    entity_type: str | None = None
    type_field: str | None = None  # per-row type (e.g. entity_kind); mapped through type_map
    type_map: dict[str, str] = Field(default_factory=dict)
    fields: dict[str, str] = Field(default_factory=dict)  # ontology property -> source column
    # Per-type override of `fields` (types differ in which properties they define, e.g. Company vs Organisation)
    fields_by_type: dict[str, dict[str, str]] = Field(default_factory=dict)
    compose: dict[str, list[str]] = Field(default_factory=dict)  # property -> columns joined with a space
    day_first: bool = True  # ambiguous dd/mm vs mm/dd dates
    # --- relationships
    rel_type: str | None = None
    rel_type_field: str | None = None
    source_ref_field: str | None = None
    target_ref_field: str | None = None
    valid_from_field: str | None = None
    valid_to_field: str | None = None
    recorded_at_field: str | None = None  # "when we learned it" for historical backfills; default = ingestion time
    property_fields: dict[str, str] = Field(default_factory=dict)
    claim_status_field: str | None = None
    # --- documents
    title_field: str | None = None
    text_field: str | None = None
    published_field: str | None = None

    @model_validator(mode="after")
    def _check(self) -> SourceMapping:
        if self.kind == "entity" and not (self.entity_type or self.type_field):
            raise ValueError("entity mappings need entity_type or type_field")
        if self.kind == "entity" and not (self.fields or self.compose):
            raise ValueError("entity mappings need at least one field")
        if self.kind == "relationship":
            if not (self.rel_type or self.rel_type_field):
                raise ValueError("relationship mappings need rel_type or rel_type_field")
            if not (self.source_ref_field and self.target_ref_field):
                raise ValueError("relationship mappings need source_ref_field and target_ref_field")
        if self.kind == "document" and not (self.title_field and self.text_field):
            raise ValueError("document mappings need title_field and text_field")
        return self
