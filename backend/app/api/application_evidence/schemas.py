from typing import Annotated, Self

from pydantic import (
    AwareDatetime,
    BaseModel,
    Field,
    HttpUrl,
    computed_field,
    field_validator,
    model_validator,
)

MIN_SCORED = 5
EvidenceId = Annotated[str, Field(min_length=1, max_length=64)]
EvidenceLabel = Annotated[str, Field(min_length=1, max_length=128)]
QuestionText = Annotated[str, Field(min_length=1, max_length=512)]


class EvidenceItem(BaseModel):
    id: EvidenceId
    claim: str = Field(min_length=1, max_length=1024)
    source_title: str = Field(min_length=1, max_length=256)
    source_url: HttpUrl | None = Field(max_length=2048)
    excerpt: str | None = Field(max_length=2048)
    verified: bool


class EvidenceSummary(BaseModel):
    summary: str = Field(min_length=1, max_length=2048)
    evidence_ids: list[EvidenceId] = Field(min_length=1, max_length=100)


class BriefText(BaseModel):
    """One plain-language sentence group of the reviewer brief."""

    text: str = Field(min_length=1, max_length=2048)
    evidence_ids: list[EvidenceId] = Field(max_length=100)


class ApplicantBrief(BaseModel):
    """Reviewer brief. A null part means the producer had nothing to say."""

    who: BriefText | None = None
    plans: BriefText | None = None
    done: BriefText | None = None
    missing: BriefText | None = None


class EvidenceQuestion(BaseModel):
    key: EvidenceId
    group: EvidenceLabel
    question: QuestionText
    score: float | None = Field(strict=True, ge=0, le=10)
    rationale: str | None = Field(max_length=1024)
    evidence_ids: list[EvidenceId] = Field(max_length=100)

    @field_validator("score")
    @classmethod
    def validate_precision(cls, value: float | None) -> float | None:
        if value is not None and value != round(value, 1):
            raise ValueError("Scores must have at most one decimal place")
        return value


class ApplicationEvidenceReport(BaseModel):
    """Stored report. Producer-supplied aggregates are ignored."""

    organization: EvidenceSummary | None
    plans: EvidenceSummary | None
    items: list[EvidenceItem] = Field(max_length=100)
    questions: list[EvidenceQuestion] = Field(max_length=40)
    follow_ups: list[QuestionText] = Field(max_length=20)
    rubric_version: EvidenceLabel
    generated_at: AwareDatetime
    evidence_model: EvidenceLabel
    scoring_model: EvidenceLabel
    brief: ApplicantBrief | None = None

    @model_validator(mode="after")
    def validate_citations(self) -> Self:
        sources = {item.id: item.verified for item in self.items}
        if len(sources) != len(self.items):
            raise ValueError("Evidence IDs must be unique")
        for summary in (self.organization, self.plans):
            if summary and not all(ref in sources for ref in summary.evidence_ids):
                raise ValueError("Unknown summary citation")
        if self.brief:
            for name in ("who", "plans", "done", "missing"):
                part = getattr(self.brief, name)
                if not part:
                    continue
                if not all(ref in sources for ref in part.evidence_ids):
                    raise ValueError("Unknown brief citation")
                if name != "missing" and not part.evidence_ids:
                    raise ValueError("Brief statements need evidence")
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


class EvidenceOverall(BaseModel):
    score: float | None
    scored_count: int
    question_count: int
    min_scored: int


class ApplicationEvidencePublic(ApplicationEvidenceReport):
    @computed_field
    @property
    def overall(self) -> EvidenceOverall:
        """Mean of scored questions, with coverage even below the threshold."""
        scored_count = total_tenths = 0
        for question in self.questions:
            if question.score is not None:
                scored_count += 1
                total_tenths += round(question.score * 10)

        score = None
        if scored_count >= MIN_SCORED:
            # Inputs have at most one decimal. Round half up in integer tenths
            # so binary floating-point error cannot change a tie.
            mean_tenths = (total_tenths + scored_count // 2) // scored_count
            score = mean_tenths / 10
        return EvidenceOverall(
            score=score,
            scored_count=scored_count,
            question_count=len(self.questions),
            min_scored=MIN_SCORED,
        )
