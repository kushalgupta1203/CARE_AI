"""Pydantic schemas for structured LLM output."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

Category = Literal[
    "billing", "refund", "delivery", "product_defect", "warranty", "service_quality", "account",
    "other",
]
SeverityLabel = Literal["minor", "moderate", "major", "critical"]
PriorityLabel = Literal["low", "medium", "high", "critical"]
ActionLabel = Literal[
    "refund", "replacement", "repair", "credit", "apology", "information", "escalate"
]


class IntakeResult(BaseModel):
    complete: bool = Field(description="True if there is enough detail to investigate")
    missing_information: list[str] = Field(default_factory=list, max_length=6)
    summary: str = Field(max_length=400, description="Neutral one or two sentence summary")


class ClassificationResult(BaseModel):
    category: Category
    severity: SeverityLabel
    priority: PriorityLabel
    confidence: float = Field(ge=0, le=1)
    reasoning: str = Field(max_length=400)


class ResolutionProposal(BaseModel):
    action: ActionLabel
    summary: str = Field(min_length=1, max_length=600)
    refund_amount: float | None = Field(default=None, ge=0)
    confidence: float = Field(ge=0, le=1)
    policy_basis: str = Field(
        default="", max_length=400, description="Which cited policy supports this action"
    )


class Reflection(BaseModel):
    acceptable: bool = Field(description="True if the proposal is sound and policy-supported")
    critique: str = Field(max_length=500)
    revised: ResolutionProposal | None = Field(
        default=None, description="Improved proposal, only if the original is not acceptable"
    )


class ComplianceReview(BaseModel):
    compliant: bool
    concerns: list[str] = Field(default_factory=list, max_length=6)
    confidence: float = Field(ge=0, le=1)


class CustomerMessage(BaseModel):
    message: str = Field(min_length=1, max_length=1200)
