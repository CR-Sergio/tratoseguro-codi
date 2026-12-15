"""The stored shape of a per-sale contract and of a signature's evidence. Source: docs/design/contracts.md.
model.py re-exports these so the codec finds them there. `templates.draft` is the only constructor of Contract."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Literal

if TYPE_CHECKING:
    from trato.domain.model import Party

Category = Literal["ELECTRONICS", "TICKETS", "BICYCLES", "GENERAL"]
SignedTemplate = Literal["ELECTRONICS", "TICKETS", "BICYCLES", "GENERAL", "LEGACY"]


@dataclass(frozen=True, slots=True)
class Contract:
    category: Category
    version: int
    fields: tuple[tuple[str, str | int], ...]  # parsed, in template order, defaults filled, absent optionals left out
    summary: str
    clauses: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class SignEvidence:
    agreed: bool  # the body said "Leí el trato y estoy de acuerdo" was ticked
    name: str | None  # what the signer typed
    ip: str
    user_agent: str  # first 300 characters
    account_id: str | None  # the session's account when no party token matched


@dataclass(frozen=True, slots=True)
class RecordSignature:
    """In-transaction effect: written as DEAL#<id> SIG#<party>, put only if absent."""

    party: Party
    terms_hash: str
    template: SignedTemplate
    version: int  # 0 for LEGACY
    evidence: SignEvidence
    at: int


def canonical(c: Contract) -> dict[str, object]:
    """What the terms hash seals of a contract: every value and the exact text both parties read."""
    return {
        "category": c.category,
        "version": c.version,
        "fields": dict(c.fields),
        "summary": c.summary,
        "clauses": list(c.clauses),
    }
