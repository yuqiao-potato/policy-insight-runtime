from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field, model_validator

from policy_runtime.runtime.router.contracts import (
    AnswerMode,
    BoundaryCandidate,
    DecisionType,
    PolicyEventSubtype,
    RouterSensitivity,
    RouterUserGoal,
    ResolvedDomain,
    TimeScope,
)


class MasterRouterResult(BaseModel):
    model_config = ConfigDict(extra="forbid")

    decision_type: DecisionType
    resolved_domain: ResolvedDomain
    answer_mode: AnswerMode
    boundary_candidate: BoundaryCandidate
    data_surface: str
    policy_subtype: PolicyEventSubtype | None = None
    user_goal: RouterUserGoal = "unsupported_or_unclear"
    sensitivity: RouterSensitivity = "public_safe"
    needs_clarification: bool = False
    focus_terms: list[str] = Field(default_factory=list)
    country_scope: list[str] = Field(default_factory=list)
    time_scope: TimeScope = "none"
    reason_short: str
    confidence: float

    @model_validator(mode="after")
    def validate_answer_mode(self) -> "MasterRouterResult":
        if self.decision_type == "evidence_answer":
            if self.answer_mode == "none":
                raise ValueError("evidence_answer requires non-none answer_mode")
        elif self.answer_mode != "none":
            raise ValueError("non-evidence decision types must use answer_mode='none'")
        return self
