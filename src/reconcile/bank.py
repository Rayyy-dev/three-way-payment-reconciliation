"""Reader for the client's bank deposit export (CSV).

Expected columns: deposit_id, date (YYYY-MM-DD), amount, description, trace.
"""
import csv
from datetime import date
from pathlib import Path

from .money import to_cents
from .payers import PayerDirectory
from .records import Deposit

COLUMNS = ("deposit_id", "date", "amount", "description", "trace")


def read_rows(path: Path) -> list[dict[str, str]]:
    with open(path, newline="", encoding="utf-8-sig") as handle:
        reader = csv.DictReader(handle)
        missing = [name for name in COLUMNS if name not in (reader.fieldnames or [])]
        if missing:
            raise ValueError(f"bank export is missing columns: {', '.join(missing)}")
        rows = []
        for row in reader:
            if any(row[name] is None for name in COLUMNS):
                raise ValueError(f"bank export line {reader.line_num} is incomplete")
            rows.append({name: row[name].strip() for name in COLUMNS})
        return rows


def read_deposits(path: Path, payers: PayerDirectory) -> list[Deposit]:
    deposits = [
        Deposit(row["deposit_id"], payers.find(row["description"]), row["trace"],
                to_cents(row["amount"]), date.fromisoformat(row["date"]), row["description"])
        for row in read_rows(path)
    ]
    if len({deposit.deposit_id for deposit in deposits}) != len(deposits):
        raise ValueError("bank export contains the same deposit_id more than once")
    return deposits
