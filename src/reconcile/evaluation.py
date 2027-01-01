"""Compares matching output with a reference set.

Precision and recall are counted on remittance-deposit pairs. Automatic links and
suggestions are reported separately, because a person still decides on suggestions.
"""
import json
from collections import Counter
from dataclasses import asdict, dataclass
from pathlib import Path

from .bank import read_deposits
from .edi835 import read_folder
from .matching import MatchConfig, match
from .payers import PayerDirectory
from .records import MatchResult


@dataclass
class MatchScore:
    auto_proposed: int = 0
    auto_correct: int = 0
    proposed: int = 0
    correct: int = 0
    reference: int = 0
    records: int = 0
    records_routed: int = 0
    unmatched: int = 0
    unmatched_queued: int = 0
    queued: int = 0
    kind_correct: int = 0
    suggestions: int = 0
    suggestions_correct: int = 0

    def add(self, other: "MatchScore") -> None:
        for name, value in asdict(other).items():
            setattr(self, name, getattr(self, name) + value)

    def rates(self) -> dict[str, float]:
        def share(part, whole):
            return round(part / whole, 4) if whole else 0.0
        return {
            "auto_precision": share(self.auto_correct, self.auto_proposed),
            "auto_recall": share(self.auto_correct, self.reference),
            "precision_with_suggestions": share(self.correct, self.proposed),
            "recall_with_suggestions": share(self.correct, self.reference),
            "suggestions_fully_correct": share(self.suggestions_correct, self.suggestions),
            "records_routed": share(self.records_routed, self.records),
            "true_exceptions_queued": share(self.unmatched_queued, self.unmatched),
            "queued_are_true_exceptions": share(self.unmatched_queued, self.queued),
            "exception_kind_correct": share(self.kind_correct, self.unmatched),
        }


def score(result: MatchResult, reference: dict, records: int) -> MatchScore:
    """`records` counts everything that needs a place, so zero payments are left out."""
    truth = {(r, d) for link in reference["links"]
             for r in link["remittances"] for d in link["deposits"]}
    truth_links = {(frozenset(link["remittances"]), frozenset(link["deposits"]))
                   for link in reference["links"]}
    auto = set().union(*(link.pairs() for link in result.links if link.status == "auto"))
    proposed = set().union(*(link.pairs() for link in result.links))
    suggested = [link for link in result.links if link.status == "suggested"]
    queued = {(item.side, item.record_id): item.kind for item in result.exceptions}
    expected = {("remittance", key): kind for key, kind in reference["remittance_exceptions"].items()}
    expected |= {("deposit", key): kind for key, kind in reference["deposit_exceptions"].items()}

    placed = Counter(list(queued))
    for link in result.links:
        placed.update(("remittance", key) for key in link.remit_ids)
        placed.update(("deposit", key) for key in link.deposit_ids)
    return MatchScore(
        auto_proposed=len(auto), auto_correct=len(auto & truth),
        proposed=len(proposed), correct=len(proposed & truth), reference=len(truth),
        records=records, records_routed=sum(1 for times in placed.values() if times == 1),
        unmatched=len(expected), unmatched_queued=len(set(expected) & set(queued)),
        queued=len(queued), kind_correct=sum(1 for key, kind in expected.items() if queued.get(key) == kind),
        suggestions=len(suggested),
        suggestions_correct=sum(
            (frozenset(link.remit_ids), frozenset(link.deposit_ids)) in truth_links
            for link in suggested),
    )


def load_month(folder: Path, payers: PayerDirectory):
    folder = Path(folder)
    return read_folder(folder, payers), read_deposits(folder / "bank.csv", payers)


def evaluate_month(folder: Path, payers: PayerDirectory,
                   config: MatchConfig | None = None) -> MatchScore:
    remittances, deposits = load_month(folder, payers)
    result = match(remittances, deposits, config)
    reference = json.loads((Path(folder) / "reference.json").read_text(encoding="utf-8"))
    return score(result, reference, sum(r.amount != 0 for r in remittances) + len(deposits))
