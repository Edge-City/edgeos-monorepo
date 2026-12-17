from typing import Self

from pydantic import (
    AwareDatetime,
    BaseModel,
    Field,
    HttpUrl,
    field_validator,
    model_validator,
)


class EvidenceItem(BaseModel):
    id: str = Field(min_length=1)
    claim: str = Field(min_length=1)
    source_title: str = Field(min_length=1)
    source_url: HttpUrl | None
    excerpt: str | None
    verified: bool


class EvidenceSummary(BaseModel):
    summary: str = Field(min_length=1)
    evidence_ids: list[str] = Field(min_length=1)


class EvidenceQuestion(BaseModel):
    key: str
    group: str
    question: str
    score: float | None = Field(strict=True, ge=0, le=10)
    rationale: str | None
    evidence_ids: list[str]

    @field_validator("score")
    @classmethod
    def validate_precision(cls, value: float | None) -> float | None:
        if value is not None and value != round(value, 1):
            raise ValueError("Scores must have at most one decimal place")
        return value


class ApplicationEvidencePublic(BaseModel):
    organization: EvidenceSummary | None
    plans: EvidenceSummary | None
    items: list[EvidenceItem]
    questions: list[EvidenceQuestion]
    follow_ups: list[str]
    rubric_version: str
    generated_at: AwareDatetime
    evidence_model: str
    scoring_model: str

    @model_validator(mode="after")
    def validate_citations(self) -> Self:
        sources = {item.id: item.verified for item in self.items}
        if len(sources) != len(self.items):
            raise ValueError("Evidence IDs must be unique")
        for summary in (self.organization, self.plans):
            if summary and not all(ref in sources for ref in summary.evidence_ids):
                raise ValueError("Unknown summary citation")
        if len({q.key for q in self.questions}) != len(self.questions):
            raise ValueError("Question keys must be unique")
        for question in self.questions:
            refs = question.evidence_ids
            if not all(ref in sources for ref in refs):
                raise ValueError("Unknown question citation")
            if question.score is not None and (
                not refs or not all(sources[ref] for ref in refs)
            ):
                raise ValueError("Scores require verified evidence")
        return self
