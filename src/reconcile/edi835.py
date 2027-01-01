"""Reader for ASC X12 835 remittance files.

Only the segments needed for payment reconciliation are interpreted. Patient
segments (NM1, N3, N4, REF) are skipped, so names and member numbers never
reach the common schema.
"""
from dataclasses import replace
from datetime import date, datetime
from pathlib import Path

from .money import to_cents, to_text
from .payers import PayerDirectory
from .records import Adjustment, Claim, Remittance

ISA_LENGTH = 106


class EdiError(ValueError):
    pass


def split_segments(text: str) -> list[list[str]]:
    """The ISA segment has a fixed length, so its positions reveal the delimiters."""
    text = text.lstrip("\ufeff \r\n\t")
    if not text.startswith("ISA") or len(text) < ISA_LENGTH:
        raise EdiError("file does not start with a complete ISA segment")
    element, terminator = text[3], text[105]
    segments = []
    for raw in text.split(terminator):
        raw = raw.strip("\r\n")
        if raw.strip():
            segments.append([part.strip() for part in raw.split(element)])
    return segments


def parse_date(text: str) -> date:
    try:
        return datetime.strptime(text, "%Y%m%d").date()
    except ValueError as error:
        raise EdiError(f"invalid date {text!r}") from error


def _element(segment: list[str], index: int) -> str:
    return segment[index] if index < len(segment) else ""


def _amount(segment: list[str], index: int) -> int:
    return to_cents(_element(segment, index) or "0")


class _TransactionReader:
    """Collects one ST..SE transaction, which describes one payment."""

    def __init__(self, envelope: str, payers: PayerDirectory):
        self.envelope = envelope
        self.payers = payers
        self.remittance: Remittance | None = None
        self.claim: Claim | None = None
        self.service_start = 0
        self.control = ""
        self.segments = 0

    def read(self, segment: list[str]) -> None:
        self.segments += 1
        handler = getattr(self, f"_read_{segment[0].lower()}", None)
        if handler:
            handler(segment)

    def _payment(self) -> Remittance:
        if self.remittance is None:
            raise EdiError(f"transaction {self.control}: payment header (BPR) is missing")
        return self.remittance

    def _claim(self) -> Claim:
        if self.claim is None:
            raise EdiError(f"transaction {self.control}: service data before the first claim (CLP)")
        return self.claim

    def _read_st(self, segment):
        if _element(segment, 1) != "835":
            raise EdiError(f"expected an 835 transaction, found {_element(segment, 1)!r}")
        self.control = _element(segment, 2)

    def _read_bpr(self, segment):
        amount = _amount(segment, 2)
        if _element(segment, 3) == "D":
            amount = -amount
        self.remittance = Remittance(
            remit_id="", payer="", trace="", amount=amount, paid_on=parse_date(_element(segment, 16)))

    def _read_trn(self, segment):
        self._payment().trace = _element(segment, 2)

    def _read_n1(self, segment):
        if _element(segment, 1) == "PR":
            payment = self._payment()
            payment.payer = self.payers.resolve(_element(segment, 2))
            payment.remit_id = f"{payment.payer}-{self.envelope}-{self.control}"

    def _read_clp(self, segment):
        self.claim = Claim(_element(segment, 1), _amount(segment, 3), _amount(segment, 4))
        self.service_start = 0
        self._payment().claims.append(self.claim)

    def _read_moa(self, segment):
        self._claim().remarks = tuple(code for code in segment[3:8] if code)

    def _read_svc(self, _segment):
        self.service_start = len(self._claim().adjustments)

    def _read_cas(self, segment):
        """Reason, amount and quantity repeat up to six times after the group code."""
        for start in range(2, len(segment), 3):
            if segment[start]:
                self._claim().adjustments.append(
                    Adjustment(segment[1], segment[start], _amount(segment, start + 1)))

    def _read_lq(self, segment):
        """A remark code applies to the adjustments of the service line before it."""
        if _element(segment, 1) != "HE":
            return
        adjustments = self._claim().adjustments
        for index in range(self.service_start, len(adjustments)):
            old = adjustments[index]
            adjustments[index] = replace(old, remarks=(*old.remarks, _element(segment, 2)))

    def _read_plb(self, segment):
        for start in range(3, len(segment), 2):
            if segment[start]:
                self._payment().provider_adjustments.append(_amount(segment, start + 1))

    def finish(self, segment: list[str]) -> Remittance:
        remittance = self._payment()
        if not remittance.remit_id:
            raise EdiError(f"transaction {self.control}: payer name is missing")
        if _element(segment, 1) != str(self.segments):
            remittance.warnings.append(
                f"segment count is {self.segments}, trailer says {_element(segment, 1)}")
        remittance.warnings.extend(_balance_warnings(remittance))
        return remittance


def _balance_warnings(remittance: Remittance) -> list[str]:
    """Apply the 835 balancing rules at claim and payment level."""
    warnings = []
    for claim in remittance.claims:
        expected = claim.charge - sum(a.amount for a in claim.adjustments)
        if expected != claim.paid:
            warnings.append(
                f"claim {claim.claim_id}: charge less adjustments is {to_text(expected)}, "
                f"paid is {to_text(claim.paid)}")
    expected = (sum(c.paid for c in remittance.claims)
                - sum(remittance.provider_adjustments))
    if expected != remittance.amount:
        warnings.append(
            f"claims less provider adjustments are {to_text(expected)}, "
            f"payment is {to_text(remittance.amount)}")
    return warnings


def parse_835(text: str, payers: PayerDirectory) -> list[Remittance]:
    remittances: list[Remittance] = []
    interchange = group = ""
    reader: _TransactionReader | None = None
    for segment in split_segments(text):
        tag = segment[0]
        if tag == "ISA":
            interchange = _element(segment, 13).lstrip("0")
        elif tag == "GS":
            group = _element(segment, 6)
        elif tag == "ST":
            if reader:
                raise EdiError(f"transaction {reader.control} has no SE trailer")
            reader = _TransactionReader(f"{interchange}-{group}", payers)
        if reader:
            reader.read(segment)
            if tag == "SE":
                remittances.append(reader.finish(segment))
                reader = None
    if reader:
        raise EdiError(f"transaction {reader.control} has no SE trailer")
    return remittances


def read_folder(folder: Path, payers: PayerDirectory) -> list[Remittance]:
    remittances: dict[str, Remittance] = {}
    for path in sorted(Path(folder).glob("*.835")):
        for remittance in parse_835(path.read_text(encoding="utf-8"), payers):
            if remittance.remit_id in remittances:
                raise EdiError(f"{path.name}: {remittance.remit_id} was already imported")
            remittances[remittance.remit_id] = remittance
    if not remittances:
        raise EdiError(f"no remittances found in {folder}, expected files ending in .835")
    return list(remittances.values())
