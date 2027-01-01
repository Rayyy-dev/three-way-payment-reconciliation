"""Builds one synthetic month of remittances and bank deposits with a known answer.

Every company, claim and amount is invented. The shares in `SHARES` are design
assumptions chosen to exercise each matching situation. They are not measured
from a real supplier.
"""
import csv
import json
import random
from calendar import monthrange
from dataclasses import dataclass
from datetime import date, timedelta
from pathlib import Path

from .money import to_text

PAYERS = {
    "hudson_crest": ("Hudson Crest Health Plan", "HUDSON CREST HP HCCLAIMPMT", "ACH"),
    "empire_lakes": ("Empire Lakes Insurance", "EMPIRE LAKES INS HCCLAIMPMT", "ACH"),
    "mohawk_mutual": ("Mohawk Mutual Health", "MOHAWK MUTUAL EDI PAYMNT", "ACH"),
    "catskill_care": ("Catskill Care Network", "CATSKILL CARE NTWK HCCLAIMPMT", "ACH"),
    "statewide_choice": ("Statewide Choice Benefits", "STATEWIDE CHOICE CLAIMS", "ACH"),
    "liberty_ridge": ("Liberty Ridge Health", "REMOTE DEPOSIT LIBERTY RIDGE HLTH", "CHK"),
}

# procedure code, billed charge, allowed amount (cents)
ITEMS = [
    ("E1390", 24500, 8740), ("E0431", 6200, 1725), ("E1392", 31000, 11250),
    ("E0601", 14000, 4310), ("A7030", 21000, 9865), ("A7034", 15500, 6420),
    ("A7037", 5200, 2135), ("A4604", 9800, 3890), ("E0562", 32000, 15675),
]

PAYMENTS = 90
SHARES = {
    "clean": 56, "trace_missing": 8, "trace_missing_late": 8, "trace_damaged": 5,
    "bulk": 9, "split": 3, "next_month": 4, "never_arrived": 2, "short_paid": 2, "zero_pay": 3,
}

DENIALS = [("CO", "16", "MA130"), ("CO", "197", ""), ("CO", "50", "N115"), ("CO", "29", ""),
           ("CO", "252", "N706"), ("OA", "18", ""), ("CO", "22", "MA04"), ("PR", "27", "")]


@dataclass
class _Payment:
    remit_id: str
    payer: str
    trace: str
    paid_on: date
    amount: int
    body: list[str]


class MonthGenerator:
    def __init__(self, year: int, month: int, seed: int):
        self.random = random.Random(f"{year}-{month}-{seed}")
        self.first = date(year, month, 1)
        self.last = date(year, month, monthrange(year, month)[1])
        self.files: dict[str, list[_Payment]] = {payer: [] for payer in PAYERS}
        self.deposits: list[dict] = []
        self.links: list[dict] = []
        self.remit_exceptions: dict[str, str] = {}
        self.deposit_exceptions: dict[str, str] = {}
        self._claim_number = 0

    # Remittance side

    def _workday(self, day: date, step: int = 0) -> date:
        while day.weekday() > 4:
            day += timedelta(days=1)
        for _ in range(step):
            day += timedelta(days=1)
            while day.weekday() > 4:
                day += timedelta(days=1)
        return day

    def _random_day(self, latest_offset: int = 6) -> date:
        """A working day early enough that the deposit still lands in the month."""
        while True:
            day = self.first + timedelta(days=self.random.randrange(self.last.day - latest_offset))
            if day.weekday() < 5:
                return day

    def _claim(self, denied: bool) -> tuple[list[str], int]:
        self._claim_number += 1
        lines, charge_total, paid_total = [], 0, 0
        for code, charge, allowed in self.random.sample(ITEMS, self.random.choice([1, 1, 1, 2])):
            charge_total += charge
            if denied:
                group, reason, remark = self.random.choice(DENIALS)
                lines += [f"SVC*HC:{code}*{to_text(charge)}*0**1",
                          f"CAS*{group}*{reason}*{to_text(charge)}"]
                if remark:
                    lines.append(f"LQ*HE*{remark}")
                continue
            share = allowed * self.random.choice([0, 0, 0, 10, 20]) // 100
            paid = allowed - share
            paid_total += paid
            lines += [f"SVC*HC:{code}*{to_text(charge)}*{to_text(paid)}**1",
                      f"CAS*CO*45*{to_text(charge - allowed)}"]
            if share:
                lines.append(f"CAS*PR*2*{to_text(share)}")
        status = "4" if denied else "1"
        header = (f"CLP*SYN{self._claim_number:05d}*{status}*{to_text(charge_total)}*"
                  f"{to_text(paid_total)}**12")
        return [header, *lines], paid_total

    def _payment(self, payer: str, day: date, zero: bool = False) -> _Payment:
        body, total = [], 0
        for index in range(self.random.choice([1, 1, 1, 2, 2, 3, 4])):
            lines, paid = self._claim(denied=zero or (index > 0 and self.random.random() < 0.25))
            body += [f"LX*{index + 1}", *lines]
            total += paid
        if not zero and total > 9000 and self.random.random() < 0.08:
            recovered = self.random.choice([1725, 2135, 4310])
            body.append(f"PLB*PROVIDER*{day:%Y}1231*WO:SYN*{to_text(recovered)}")
            total -= recovered
        number = len(self.files[payer]) + 1
        interchange = f"{list(PAYERS).index(payer) + 1}{self.first:%y%m}"
        trace = "" if zero else f"{self.random.randrange(10**9, 10**10)}"
        payment = _Payment(f"{payer}-{interchange}-1-{number:04d}", payer, trace, day, total, body)
        self.files[payer].append(payment)
        return payment

    def _render(self, payer: str) -> str:
        name, _, method = PAYERS[payer]
        payments = self.files[payer]
        control = payments[0].remit_id.split("-")[1].zfill(9)
        stamp = self.last
        lines = [
            f"ISA*00*{'':10}*00*{'':10}*ZZ*{'PAYER':15}*ZZ*{'PROVIDER':15}*{stamp:%y%m%d}*0000*^"
            f"*00501*{control}*0*T*:",
            f"GS*HP*PAYER*PROVIDER*{stamp:%Y%m%d}*0000*1*X*005010X221A1",
        ]
        for payment in payments:
            kind = "NON" if payment.amount == 0 else method
            segments = [
                f"ST*835*{payment.remit_id[-4:]}",
                f"BPR*{'H' if kind == 'NON' else 'I'}*{to_text(payment.amount)}*C*{kind}"
                f"{'*' * 12}{payment.paid_on:%Y%m%d}",
                f"TRN*1*{payment.trace or 'NOPAYMENT'}", f"N1*PR*{name}", "N1*PE*NORTHLINE MEDICAL SUPPLY",
                *(line for line in payment.body if not line.startswith("PLB")),
                *(line for line in payment.body if line.startswith("PLB")),
            ]
            segments.append(f"SE*{len(segments) + 1}*{payment.remit_id[-4:]}")
            lines += segments
        return "~\n".join([*lines, f"GE*{len(payments)}*1", f"IEA*1*{control}"]) + "~\n"

    # Bank side

    def _deposit(self, payer: str | None, day: date, amount: int, trace: str = "",
                 description: str = "") -> str:
        key = f"B{len(self.deposits) + 1:04d}"
        self.deposits.append({
            "deposit_id": key, "date": day.isoformat(), "amount": to_text(amount),
            "description": description or PAYERS[payer][1], "trace": trace})
        return key

    def _link(self, payments: list[_Payment], deposits: list[str], situation: str) -> None:
        self.links.append({"remittances": [p.remit_id for p in payments],
                           "deposits": deposits, "situation": situation})

    def _damage(self, trace: str) -> str:
        if self.random.random() < 0.5:
            return trace[:-self.random.choice([2, 3])]
        spot = self.random.randrange(len(trace) - 1)
        return trace[:spot] + trace[spot + 1] + trace[spot] + trace[spot + 2:]

    def _add(self, situation: str) -> None:
        payer = self.random.choice(list(PAYERS))
        day = self._random_day()
        if situation == "zero_pay":
            self._payment(payer, day, zero=True)
            return
        if situation == "bulk":
            payments = [self._payment(payer, day) for _ in range(self.random.choice([2, 3, 4]))]
            total = sum(p.amount for p in payments)
            arrived = self._workday(day, self.random.choice([0, 1, 2]))
            self._link(payments, [self._deposit(payer, arrived, total)], situation)
            return
        if situation == "next_month":
            day = self._workday(self.last - timedelta(days=self.random.choice([0, 1, 2])))
            if day > self.last:
                day = self._workday(self.last - timedelta(days=4))
            self.remit_exceptions[self._payment(payer, day).remit_id] = "timing_difference"
            return
        payment = self._payment(payer, day)
        if situation == "never_arrived":
            self.remit_exceptions[payment.remit_id] = "missing_deposit"
        elif situation == "short_paid":
            short = self.random.choice([1500, 2500, 3500])
            deposit = self._deposit(payer, day, payment.amount - min(short, payment.amount // 2),
                                    payment.trace)
            self.remit_exceptions[payment.remit_id] = "amount_mismatch"
            self.deposit_exceptions[deposit] = "amount_mismatch"
        elif situation == "split":
            part = payment.amount * self.random.choice([30, 40, 60]) // 100
            deposits = [self._deposit(payer, self._workday(day, step), amount)
                        for step, amount in ((0, part), (1, payment.amount - part))]
            self._link([payment], deposits, situation)
        else:
            late = self.random.choice([1, 2, 3])
            step = {"clean": self.random.choice([0, 0, 1, 2]), "trace_missing": 0}.get(situation, late)
            trace = {"clean": payment.trace, "trace_damaged": self._damage(payment.trace)}.get(situation, "")
            deposit = self._deposit(payer, self._workday(day, step), payment.amount, trace)
            self._link([payment], [deposit], situation)

    def build(self) -> None:
        situations = [name for name, share in SHARES.items()
                      for _ in range(max(1, round(PAYMENTS * share / 100)))]
        self.random.shuffle(situations)
        for situation in situations:
            self._add(situation)
        for _ in range(3):
            payer = self.random.choice(list(PAYERS))
            amount = self.random.choice(ITEMS)[2]
            trace = f"{self.random.randrange(10**9, 10**10)}"
            self.deposit_exceptions[self._deposit(payer, self._random_day(), amount, trace)] = "missing_remittance"
        for label in ("COUNTER DEPOSIT", "CARD SETTLEMENT", "CARD SETTLEMENT"):
            amount = self.random.randrange(2000, 30000)
            key = self._deposit(None, self._random_day(), amount, description=label)
            self.deposit_exceptions[key] = "not_a_payer_deposit"

    def write(self, folder: Path) -> None:
        folder = Path(folder)
        folder.mkdir(parents=True, exist_ok=True)
        for payer, payments in self.files.items():
            if payments:
                (folder / f"{payer}.835").write_text(self._render(payer), encoding="utf-8", newline="\n")
        with open(folder / "bank.csv", "w", newline="", encoding="utf-8") as handle:
            writer = csv.DictWriter(handle, ["deposit_id", "date", "amount", "description", "trace"],
                                    lineterminator="\n")
            writer.writeheader()
            writer.writerows(sorted(self.deposits, key=lambda row: (row["date"], row["deposit_id"])))
        reference = {
            "links": self.links,
            "remittance_exceptions": self.remit_exceptions,
            "deposit_exceptions": self.deposit_exceptions,
        }
        (folder / "reference.json").write_text(json.dumps(reference, indent=2), encoding="utf-8", newline="\n")


def generate_month(folder: Path, year: int, month: int, seed: int) -> None:
    generator = MonthGenerator(year, month, seed)
    generator.build()
    generator.write(folder)
