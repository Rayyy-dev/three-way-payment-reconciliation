"""Removes identifiers from real 835 files and bank exports before any testing.

Each output segment is rebuilt from the few values that reconciliation needs, and
each value must have the expected form. Everything else is dropped. Trace and claim
numbers become keyed tokens, and every date moves by the same hidden number of weeks.

Shifted dates are still dates. HHS Safe Harbor removes date elements smaller than
a year, so the output is pseudonymised data for local testing. It must not be
described as Safe Harbor data and must stay in the private folder.
"""
import csv
import hashlib
import hmac
import re
import secrets
from datetime import datetime, timedelta
from pathlib import Path

from .bank import COLUMNS, read_rows
from .edi835 import split_segments
from .matching import normalise_trace
from .money import to_cents, to_text
from .payers import PayerDirectory

CODE = re.compile(r"[A-Z0-9]{0,3}")
REMARK = re.compile(r"[A-Z]{1,2}[0-9]{1,4}")
PROCEDURE = re.compile(r"([A-Z]{2})[^A-Z0-9]([A-Z0-9]{5})(?![A-Z0-9])")


class Pseudonymiser:
    def __init__(self, key: bytes, payers: PayerDirectory):
        self._key = key
        self._payers = payers
        weeks = 4 + int.from_bytes(self._digest("date shift")[:2], "big") % 100
        self._shift = timedelta(weeks=-weeks)

    def _digest(self, text: str) -> bytes:
        return hmac.new(self._key, text.encode(), hashlib.sha256).digest()

    def token(self, kind: str, value: str) -> str:
        cleaned = normalise_trace(value)
        return self._digest(f"{kind}:{cleaned}").hex()[:12].upper() if cleaned else ""

    def shift(self, text: str, pattern: str) -> str:
        return (datetime.strptime(text, pattern) + self._shift).strftime(pattern)

    def _segment(self, segment: list[str]) -> str | None:
        s = segment + [""] * (21 - len(segment))

        def code(index: int) -> str:
            if not CODE.fullmatch(s[index]):
                raise ValueError("unexpected code")
            return s[index]

        def amount(index: int) -> str:
            return to_text(to_cents(s[index])) if s[index] else ""

        match s[0]:
            case "BPR":
                return f"BPR*{code(1)}*{amount(2)}*{code(3)}*{code(4)}{'*' * 12}{self.shift(s[16], '%Y%m%d')}"
            case "TRN":
                return f"TRN*1*{self.token('trace', s[2])}"
            case "N1" if s[1] == "PR":
                return f"N1*PR*{self._payers.resolve(s[2])}"
            case "CLP":
                return f"CLP*{self.token('claim', s[1])}*{code(2)}*{amount(3)}*{amount(4)}*{amount(5)}"
            case "MOA":
                return "*".join(["MOA", "", "", *(r for r in s[3:8] if REMARK.fullmatch(r))])
            case "SVC":
                found = PROCEDURE.match(s[1])
                return f"SVC*{':'.join(found.groups()) if found else ''}*{amount(2)}*{amount(3)}"
            case "CAS":
                triplets = (f"{code(i)}*{amount(i + 1)}*" for i in range(2, 20, 3) if s[i])
                return f"CAS*{code(1)}*{'*'.join(triplets)}"
            case "LQ" if s[1] == "HE" and REMARK.fullmatch(s[2]):
                return f"LQ*HE*{s[2]}"
            case "PLB":
                pairs = (f"{CODE.match(s[i])[0]}*{amount(i + 1)}" for i in range(3, 15, 2) if s[i])
                return f"PLB*PROVIDER**{'*'.join(pairs)}"
        return None

    def edi(self, text: str, number: int) -> str:
        """Rebuild one file. `number` replaces its original control numbers."""
        output = [f"ISA*00*{'':10}*00*{'':10}*ZZ*{'PAYER':15}*ZZ*{'PROVIDER':15}*000101*0000*^*00501"
                  f"*{number:09d}*0*T*:", "GS*HP*PAYER*PROVIDER*20000101*0000*1*X*005010X221A1"]
        transactions, start = 0, 0
        for segment in split_segments(text):
            if segment[0] == "ST":
                transactions += 1
                start = len(output)
                output.append(f"ST*835*{transactions:04d}")
            elif segment[0] == "SE":
                output.append(f"SE*{len(output) - start + 1}*{transactions:04d}")
            else:
                try:
                    line = self._segment(segment)
                except ValueError:
                    # The value itself may identify a patient, so it is not repeated here.
                    raise ValueError(f"file {number}: {segment[0]} segment has an unexpected value") from None
                if line:
                    output.append(line.rstrip("*"))
        output += [f"GE*{transactions}*1", f"IEA*1*{number:09d}"]
        return "~\n".join(output) + "~\n"

    def bank(self, source: Path, target: Path) -> None:
        rows = []
        for number, row in enumerate(read_rows(source), start=1):
            try:
                rows.append({
                    "deposit_id": f"D{number:04d}", "date": self.shift(row["date"], "%Y-%m-%d"),
                    "amount": to_text(to_cents(row["amount"])),
                    "description": self._payers.find(row["description"]) or "other deposit",
                    "trace": self.token("trace", row["trace"]),
                })
            except ValueError:
                raise ValueError(f"bank export row {number} has an unexpected date or amount") from None
        with open(target, "w", newline="", encoding="utf-8") as handle:
            writer = csv.DictWriter(handle, COLUMNS)
            writer.writeheader()
            writer.writerows(rows)


def load_or_create_key(path: Path) -> bytes:
    path = Path(path)
    if path.exists():
        return bytes.fromhex(path.read_text().strip())
    path.parent.mkdir(parents=True, exist_ok=True)
    key = secrets.token_bytes(32)
    path.write_text(key.hex())
    return key


def deidentify_folder(source: Path, target: Path, key_path: Path, payers: PayerDirectory) -> int:
    source, target = Path(source), Path(target)
    if source.resolve() == target.resolve():
        raise ValueError("source and target folders must differ")
    worker = Pseudonymiser(load_or_create_key(key_path), payers)
    target.mkdir(parents=True, exist_ok=True)
    files = sorted(p for p in source.iterdir() if p.suffix.lower() in {".835", ".dat"})
    for number, path in enumerate(files, start=1):
        # File names often carry account numbers, so they are replaced as well.
        result = worker.edi(path.read_text(encoding="utf-8", errors="replace"), number)
        (target / f"remittance_{number:03d}.835").write_text(result, encoding="utf-8")
    bank = source / "bank.csv"
    if bank.exists():
        worker.bank(bank, target / "bank.csv")
    return len(files)
