"""The /ask request and response contract from hackathon/API.md, plus one validator every path goes through.

The request and response shapes match the starter exactly. Role and ID checks happen in auth.py, so a bad
caller gets a contract-shaped refusal instead of an HTTP 422.
"""
from __future__ import annotations

from typing import Union

from pydantic import BaseModel, ConfigDict, StrictFloat, StrictInt, StrictStr

MAX_QUESTION_CHARS = 2000
MAX_SOURCE_CHARS = 300

Value = Union[StrictInt, StrictFloat, StrictStr, None]  # strict: a bool is never coerced to 1


class User(BaseModel):
    id: str
    role: str


class AskRequest(BaseModel):
    question: str
    user: User
    conversation_id: str | None = None


class AskResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    answer: str
    value: Value
    sources: list[str]
    refused: bool


class ContractViolation(ValueError):
    """A response that would break the API contract. The service replaces it with a safe fallback."""


def validate_response(resp: AskResponse) -> AskResponse:
    """Check the invariants API.md implies. Raises ContractViolation; never repairs silently."""
    if not resp.answer or not resp.answer.strip():
        raise ContractViolation("answer is empty")
    if isinstance(resp.value, bool):
        raise ContractViolation("value must not be a boolean; use 'yes' or 'no'")
    if isinstance(resp.value, str) and not resp.value.strip():
        raise ContractViolation("value must not be an empty string")
    if resp.refused:
        if resp.value is not None:
            raise ContractViolation("a refusal carries value null")
        if resp.sources:
            raise ContractViolation("a refusal cites nothing")
    if resp.value == "not_found" and resp.refused:
        raise ContractViolation("not_found is not a refusal")
    for s in resp.sources:
        if not isinstance(s, str) or not s.strip() or len(s) > MAX_SOURCE_CHARS:
            raise ContractViolation("each source is a short non-empty string")
    if len(set(resp.sources)) != len(resp.sources):
        raise ContractViolation("duplicate source")
    return resp


def safe_failure(answer: str = "I couldn't answer that safely just now. Please try again or contact the claims desk.") -> AskResponse:
    """The response used when anything unexpected happens. No stack trace, no value, no sources."""
    return AskResponse(answer=answer, value=None, sources=[], refused=False)
