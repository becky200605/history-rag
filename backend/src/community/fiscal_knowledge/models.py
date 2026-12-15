"""Typed model outputs and published fiscal-history records."""

from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

Code = Annotated[str, StringConstraints(pattern=r"^[a-z][a-z0-9_]{0,63}$")]
Text = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=2000)]
Nonempty = Annotated[list[Text], Field(min_length=1)]
QualifierKey = Literal["time", "time_basis", "region", "unit", "value", "coverage", "coverage_months", "comparison_limit", "sequence"]


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ConceptType(StrictModel):
    id: Code
    label: Text
    definition: Text
    parent_id: Code | None = None
    evidence: Nonempty


class RelationType(StrictModel):
    id: Code
    label: Text
    definition: Text
    domain: Code
    range: Code
    required_qualifiers: list[QualifierKey] = Field(default_factory=list)
    evidence: Nonempty


class ContextualAlias(StrictModel):
    label: Text
    evidence: Nonempty


class Term(StrictModel):
    id: Code
    type_id: Code
    label: Text
    definition: Text
    aliases: list[Text] = Field(default_factory=list)
    contextual_aliases: list[ContextualAlias] = Field(default_factory=list)
    scope_note: Text
    identity_period: Text | None = None
    identity_region: Text | None = None
    evidence: Nonempty


class Ontology(StrictModel):
    concepts: Annotated[list[ConceptType], Field(min_length=1)]
    relations: Annotated[list[RelationType], Field(min_length=1)]
    terms: list[Term] = Field(default_factory=list)

    @model_validator(mode="after")
    def validate_references(self):
        for entries in (self.concepts, self.relations, self.terms):
            if len({entry.id for entry in entries}) != len(entries):
                raise ValueError("Duplicate ontology ID")
        parents = {concept.id: concept.parent_id for concept in self.concepts}
        for parent in parents.values():
            if parent is not None and parent not in parents:
                raise ValueError("Unknown parent type")
        for node in parents:
            seen = set()
            while node is not None:
                if node in seen:
                    raise ValueError("Concept hierarchy contains a cycle")
                seen.add(node)
                node = parents[node]
        for relation in self.relations:
            if relation.domain not in parents or relation.range not in parents:
                raise ValueError("Unknown relation domain or range")
        if any(term.type_id not in parents for term in self.terms):
            raise ValueError("Unknown term type")
        return self

    def accepts(self, actual: str, expected: str) -> bool:
        parents = {concept.id: concept.parent_id for concept in self.concepts}
        while actual in parents:
            if actual == expected:
                return True
            actual = parents[actual]
        return False


class Extension(StrictModel):
    concepts: list[ConceptType] = Field(default_factory=list)
    relations: list[RelationType] = Field(default_factory=list)
    terms: list[Term] = Field(default_factory=list)

    def apply(self, base: Ontology) -> Ontology:
        if not (self.concepts or self.relations):
            raise ValueError("An extension must add a concept or a relation")
        return Ontology(
            concepts=base.concepts + self.concepts,
            relations=base.relations + self.relations,
            terms=base.terms + self.terms,
        )


class EntityDraft(StrictModel):
    label: Text
    type_id: Code
    term_id: Code | None = None
    identity_period: Text | None = None
    identity_region: Text | None = None


class Qualifiers(StrictModel):
    time: Text | None = None
    time_basis: Literal["reported_event", "promulgation", "reported_coverage", "rule_context"] | None = None
    region: Text | None = None
    value: Text | None = None
    unit: Text | None = None
    coverage: Text | None = None
    coverage_months: int | None = Field(default=None, ge=1, le=12)
    comparison_limit: Text | None = None
    sequence: int | None = Field(default=None, ge=1)


class FactDraft(StrictModel):
    subject: EntityDraft
    predicate_id: Code
    object: EntityDraft
    qualifiers: Qualifiers
    assertion_kind: Literal["historical_account", "legal_rule", "statistical_observation"]
    evidence: Nonempty


class FactBatch(StrictModel):
    facts: Annotated[list[FactDraft], Field(max_length=20)]


class Annotation(StrictModel):
    status: Literal["approved", "rejected"]
    reason: Text


class PublishRequest(StrictModel):
    base_release_id: str | None = None
    candidate_ids: Annotated[list[str], Field(min_length=1, max_length=50)]
