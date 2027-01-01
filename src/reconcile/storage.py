"""SQLite storage for one month: imported records, matching state and the audit log."""
import sqlite3
from contextlib import closing
from datetime import date, datetime, timezone
from pathlib import Path

from .classification import AdjustmentCase
from .invoice import Invoice, build_invoice
from .matching import Matcher
from .records import Deposit, ExceptionItem, Link, MatchResult, Remittance

SCHEMA = """
CREATE TABLE setting (name TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE remittance (
    remit_id TEXT PRIMARY KEY, payer TEXT NOT NULL, trace TEXT NOT NULL,
    amount INTEGER NOT NULL, paid_on TEXT NOT NULL, warnings TEXT NOT NULL);
CREATE TABLE deposit (
    deposit_id TEXT PRIMARY KEY, payer TEXT, trace TEXT NOT NULL,
    amount INTEGER NOT NULL, posted_on TEXT NOT NULL, description TEXT NOT NULL);
CREATE TABLE link (
    link_id INTEGER PRIMARY KEY, rule TEXT NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('auto', 'suggested', 'confirmed', 'rejected')),
    confidence REAL NOT NULL, explanation TEXT NOT NULL);
CREATE TABLE link_member (
    link_id INTEGER NOT NULL REFERENCES link, side TEXT NOT NULL CHECK (side IN ('remittance', 'deposit')),
    record_id TEXT NOT NULL, PRIMARY KEY (link_id, side, record_id));
CREATE TABLE exception_item (
    side TEXT NOT NULL CHECK (side IN ('remittance', 'deposit')), record_id TEXT NOT NULL,
    kind TEXT NOT NULL, explanation TEXT NOT NULL, note TEXT NOT NULL DEFAULT '',
    PRIMARY KEY (side, record_id));
CREATE TABLE follow_up (
    follow_up_id INTEGER PRIMARY KEY, remit_id TEXT NOT NULL REFERENCES remittance, claim_id TEXT NOT NULL,
    group_code TEXT NOT NULL, reason_code TEXT NOT NULL, remark_codes TEXT NOT NULL,
    amount INTEGER NOT NULL, category TEXT NOT NULL, detail TEXT NOT NULL);
CREATE TABLE audit_log (
    entry_id INTEGER PRIMARY KEY, recorded_at TEXT NOT NULL, action TEXT NOT NULL, detail TEXT NOT NULL);
"""

NOT_FOLLOWED_UP = {"no_action", "patient_balance"}


class MonthStore:
    def __init__(self, path: Path):
        self._db = sqlite3.connect(path)
        self._db.row_factory = sqlite3.Row
        self._db.execute("PRAGMA foreign_keys = ON")

    def close(self) -> None:
        self._db.close()

    @classmethod
    def create(cls, path: Path, period: str, fee_rate: str, remittances: list[Remittance],
               deposits: list[Deposit], result: MatchResult, classifier) -> None:
        """Import one month. An existing file holds decisions, so it is never overwritten."""
        path = Path(path)
        if path.exists():
            raise FileExistsError(f"{path} already exists")
        path.parent.mkdir(parents=True, exist_ok=True)
        try:
            with closing(cls(path)) as store, store._db:
                store._db.executescript(SCHEMA)
                store._fill(period, fee_rate, remittances, deposits, result, classifier)
        except Exception:
            path.unlink(missing_ok=True)
            raise

    def _fill(self, period, fee_rate, remittances, deposits, result, classifier) -> None:
        db = self._db
        db.executemany("INSERT INTO setting VALUES (?, ?)", [("period", period), ("fee_rate", fee_rate)])
        db.executemany("INSERT INTO remittance VALUES (?, ?, ?, ?, ?, ?)", [
            (r.remit_id, r.payer, r.trace, r.amount, r.paid_on.isoformat(), "; ".join(r.warnings))
            for r in remittances])
        db.executemany("INSERT INTO deposit VALUES (?, ?, ?, ?, ?, ?)", [
            (d.deposit_id, d.payer, d.trace, d.amount, d.posted_on.isoformat(), d.description)
            for d in deposits])
        self._save(result)
        self._classify(remittances, classifier)
        self._log("import", f"{len(remittances)} remittances, {len(deposits)} deposits, "
                            f"{len(result.links)} links, {len(result.exceptions)} exceptions")

    def _save(self, result: MatchResult) -> None:
        for link in result.links:
            link_id = self._db.execute(
                "INSERT INTO link (rule, status, confidence, explanation) VALUES (?, ?, ?, ?)",
                (link.rule, link.status, link.confidence, link.explanation)).lastrowid
            members = [(link_id, "remittance", key) for key in link.remit_ids]
            members += [(link_id, "deposit", key) for key in link.deposit_ids]
            self._db.executemany("INSERT INTO link_member VALUES (?, ?, ?)", members)
        self._db.executemany(
            "INSERT INTO exception_item (side, record_id, kind, explanation) VALUES (?, ?, ?, ?)",
            [(e.side, e.record_id, e.kind, e.explanation) for e in result.exceptions])

    def _classify(self, remittances, classifier) -> None:
        answers = {}
        for remittance in remittances:
            for claim in remittance.claims:
                for item in claim.adjustments:
                    case = AdjustmentCase(item.group, item.reason, item.remarks + claim.remarks)
                    if case not in answers:
                        answers[case] = classifier.classify(case)
                    if answers[case].category not in NOT_FOLLOWED_UP:
                        self._db.execute(
                            "INSERT INTO follow_up (remit_id, claim_id, group_code, reason_code, remark_codes, "
                            "amount, category, detail) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                            (remittance.remit_id, claim.claim_id, item.group, item.reason,
                             " ".join(case.remarks), item.amount, answers[case].category, answers[case].detail))

    def _log(self, action: str, detail: str) -> None:
        self._db.execute("INSERT INTO audit_log (recorded_at, action, detail) VALUES (?, ?, ?)",
                         (datetime.now(timezone.utc).isoformat(timespec="seconds"), action, detail))

    # Reading

    def setting(self, name: str) -> str:
        return self._db.execute("SELECT value FROM setting WHERE name = ?", (name,)).fetchone()["value"]

    def remittances(self) -> list[Remittance]:
        return [Remittance(row["remit_id"], row["payer"], row["trace"], row["amount"],
                           date.fromisoformat(row["paid_on"]),
                           warnings=[row["warnings"]] if row["warnings"] else [])
                for row in self._db.execute("SELECT * FROM remittance ORDER BY paid_on, remit_id")]

    def deposits(self) -> list[Deposit]:
        return [Deposit(row["deposit_id"], row["payer"], row["trace"], row["amount"],
                        date.fromisoformat(row["posted_on"]), row["description"])
                for row in self._db.execute("SELECT * FROM deposit ORDER BY posted_on, deposit_id")]

    def links(self) -> dict[int, Link]:
        """Links that are still in force, by id. Rejected suggestions are left out."""
        members: dict[tuple[int, str], list[str]] = {}
        for row in self._db.execute("SELECT * FROM link_member ORDER BY record_id"):
            members.setdefault((row["link_id"], row["side"]), []).append(row["record_id"])
        return {
            row["link_id"]: Link(
                tuple(members[row["link_id"], "remittance"]), tuple(members[row["link_id"], "deposit"]),
                row["rule"], row["status"], row["confidence"], row["explanation"])
            for row in self._db.execute(
                "SELECT * FROM link WHERE status <> 'rejected' ORDER BY confidence, link_id")}

    def exceptions(self) -> list[sqlite3.Row]:
        return self._db.execute("SELECT * FROM exception_item ORDER BY kind, side, record_id").fetchall()

    def follow_ups(self) -> list[sqlite3.Row]:
        return self._db.execute("SELECT * FROM follow_up ORDER BY category, follow_up_id").fetchall()

    def audit_log(self) -> list[sqlite3.Row]:
        return self._db.execute("SELECT * FROM audit_log ORDER BY entry_id DESC").fetchall()

    def invoice(self) -> Invoice:
        exceptions = [ExceptionItem(row["side"], row["record_id"], row["kind"], row["explanation"])
                      for row in self.exceptions()]
        return build_invoice(self.remittances(), self.deposits(), list(self.links().values()),
                             exceptions, self.setting("fee_rate"))

    # Decisions

    def decide(self, link_id: int, accept: bool) -> None:
        """Confirm or reject a suggestion. After a rejection the open records are matched again."""
        status = "confirmed" if accept else "rejected"
        with self._db:
            changed = self._db.execute(
                "UPDATE link SET status = ? WHERE link_id = ? AND status = 'suggested'", (status, link_id))
            if changed.rowcount != 1:
                raise LookupError(f"link {link_id} is not an open suggestion")
            if not accept:
                self._suggest_again(link_id)
            self._log(status, f"link {link_id}")

    def _suggest_again(self, rejected_id: int) -> None:
        rejected: dict[int, set[str]] = {}
        for row in self._db.execute(
                "SELECT link_id, side, record_id FROM link_member JOIN link USING (link_id) "
                "WHERE status = 'rejected'"):
            rejected.setdefault(row["link_id"], set()).add(f"{row['side'][0]}:{row['record_id']}")
        queue = [row for row in self.exceptions() if row["kind"] != "amount_mismatch"]
        notes = [(row["note"], row["side"], row["record_id"]) for row in queue if row["note"]]
        pool = rejected[rejected_id] | {f"{row['side'][0]}:{row['record_id']}" for row in queue}

        self._db.execute("DELETE FROM exception_item WHERE kind <> 'amount_mismatch'")
        self._save(Matcher(
            [r for r in self.remittances() if f"r:{r.remit_id}" in pool],
            [d for d in self.deposits() if f"d:{d.deposit_id}" in pool],
        ).suggest([frozenset(keys) for keys in rejected.values()]))
        self._db.executemany(
            "UPDATE exception_item SET note = ? WHERE side = ? AND record_id = ?", notes)

    def add_note(self, side: str, record_id: str, note: str) -> None:
        with self._db:
            changed = self._db.execute(
                "UPDATE exception_item SET note = ? WHERE side = ? AND record_id = ?", (note, side, record_id))
            if changed.rowcount != 1:
                raise LookupError(f"no exception for {side} {record_id}")
            self._log("note", f"{side} {record_id}: {note}")
