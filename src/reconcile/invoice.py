"""Monthly invoice. The fee is charged only on deposits that are matched and accepted."""
from dataclasses import dataclass

from .money import percentage
from .records import Deposit, ExceptionItem, Link, Remittance

ACCEPTED = {"auto", "confirmed"}


@dataclass
class InvoiceLine:
    posted_on: str
    payer: str
    deposit_id: str
    remittances: str
    amount: int


@dataclass
class Invoice:
    lines: list[InvoiceLine]
    collected: int
    fee_rate: str
    fee: int
    remitted: int
    deposited: int
    awaiting_confirmation: int
    open_remittances: dict[str, int]
    open_deposits: dict[str, int]

    @property
    def unexplained(self) -> int:
        """Gap between both totals that is not covered by a listed item. Must be zero."""
        remittance_side = self.remitted - sum(self.open_remittances.values())
        deposit_side = self.deposited - sum(self.open_deposits.values())
        return remittance_side - deposit_side


def _totals_by_kind(exceptions: list[ExceptionItem], side: str, amounts: dict[str, int]) -> dict[str, int]:
    totals: dict[str, int] = {}
    for item in exceptions:
        if item.side == side:
            totals[item.kind] = totals.get(item.kind, 0) + amounts[item.record_id]
    return dict(sorted(totals.items()))


def build_invoice(remittances: list[Remittance], deposits: list[Deposit], links: list[Link],
                  exceptions: list[ExceptionItem], fee_rate: str) -> Invoice:
    by_id = {deposit.deposit_id: deposit for deposit in deposits}
    lines, waiting = [], 0
    for link in links:
        for deposit_id in link.deposit_ids:
            deposit = by_id[deposit_id]
            if link.status not in ACCEPTED:
                waiting += deposit.amount
                continue
            lines.append(InvoiceLine(deposit.posted_on.isoformat(), deposit.payer or "", deposit_id,
                                     ", ".join(link.remit_ids), deposit.amount))
    lines.sort(key=lambda line: (line.posted_on, line.deposit_id))
    collected = sum(line.amount for line in lines)
    return Invoice(
        lines=lines, collected=collected, fee_rate=fee_rate, fee=percentage(collected, fee_rate),
        remitted=sum(r.amount for r in remittances), deposited=sum(d.amount for d in deposits),
        awaiting_confirmation=waiting,
        open_remittances=_totals_by_kind(
            exceptions, "remittance", {r.remit_id: r.amount for r in remittances}),
        open_deposits=_totals_by_kind(
            exceptions, "deposit", {d.deposit_id: d.amount for d in deposits}),
    )
