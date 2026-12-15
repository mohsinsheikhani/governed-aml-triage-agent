"""Request and response bodies. The draft models mirror the agent's draft, field for field."""
from typing import Literal

from pydantic import BaseModel


class Finding(BaseModel):
    statement: str
    evidence_ids: list[str]


class Draft(BaseModel):
    summary: str
    evidence_for_concern: list[Finding]
    evidence_for_ordinary_explanation: list[Finding]
    missing_information: list[str]
    policy_basis: list[Finding]
    recommendation: Literal["close", "escalate"]
    rationale: str


class Usage(BaseModel):
    model: str
    input_tokens: int
    output_tokens: int


class Action(BaseModel):
    tool: str
    tier: str
    outcome: str   # done, denied or pending_approval
    details: dict


class Triage(BaseModel):
    draft_id: int
    alert_id: str
    investigator_id: str | None
    created_at: str
    draft: Draft
    unknown_citations: list[str]
    usage: Usage
    actions: list[Action] = []
    actions_skipped: str | None = None
    workflow_id: str | None = None
    state: str | None = None   # the workflow's state: done, or waiting_for_approval for a close


class ApprovalRequest(BaseModel):
    approval_id: str   # your own ID for this decision: sending it again changes nothing
    decision: str      # approve or reject
    comment: str = ""
