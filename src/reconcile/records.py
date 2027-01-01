"""Common schema shared by the parsers, the matching engine and the reports."""
import re
from dataclasses import dataclass, field
from datetime import date


@dataclass(frozen=True)
class Adjustment:
    group: str
    reason: str
    amount: int
    remarks: tuple[str, ...] = ()


@dataclass
class Claim:
    claim_id: str
    charge: int
    paid: int
    adjustments: list[Adjustment] = field(default_factory=list)
    remarks: tuple[str, ...] = ()


@dataclass
class Remittance:
    remit_id: str
    payer: str
    trace: str
    amount: int
    paid_on: date
    claims: list[Claim] = field(default_factory=list)
    provider_adjustments: list[int] = field(default_factory=list)  # positive lowers the payment
    warnings: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class Deposit:
    deposit_id: str
    payer: str | None
    trace: str
    amount: int
    posted_on: date
    description: str = ""


@dataclass
class Link:
    """A proposed or accepted connection between remittances and deposits."""
    remit_ids: tuple[str, ...]
    deposit_ids: tuple[str, ...]
    rule: str
    status: str  # auto, suggested, confirmed
    confidence: float
    explanation: str

    def pairs(self) -> set[tuple[str, str]]:
        return {(r, d) for r in self.remit_ids for d in self.deposit_ids}


@dataclass(frozen=True)
class ExceptionItem:
    side: str  # remittance or deposit
    record_id: str
    kind: str
    explanation: str


@dataclass
class MatchResult:
    links: list[Link]
    exceptions: list[ExceptionItem]


def normalise_trace(trace: str) -> str:
    return re.sub(r"[^A-Z0-9]", "", trace.upper()).lstrip("0")
