"""Matches remittances to bank deposits in three steps.

1. Trace number: both records carry the same reassociation trace and equal totals.
2. Unique keys: payer and amount are equal, dates are close and only one pair fits.
3. Scored suggestions: single and grouped candidates that a person must confirm.

Steps 1 and 2 are accepted automatically. Anything left over becomes an exception.
"""
import re
from calendar import monthrange
from collections import Counter, defaultdict
from collections.abc import Collection
from dataclasses import dataclass
from datetime import date, timedelta
from difflib import SequenceMatcher
from itertools import combinations

from .money import to_text
from .records import Deposit, ExceptionItem, Link, MatchResult, Remittance


@dataclass(frozen=True)
class MatchConfig:
    days_before: int = 1        # a deposit may be posted slightly before the remittance date
    days_after: int = 5
    unique_key_days: int = 3    # date gap allowed when payer and amount fit only one pair
    group_limit: int = 4        # largest number of records joined in one suggestion
    group_spread: int = 3       # days between the first and last record of a group
    pool_limit: int = 18        # cap on candidates per group search
    minimum_trace_similarity: float = 0.75
    amount_weight: float = 0.5
    date_weight: float = 0.3
    trace_weight: float = 0.2
    group_penalty: float = 0.03
    rival_margin: float = 0.05  # a rival this close marks the suggestion as ambiguous
    rival_factor: float = 0.85


def normalise_trace(trace: str) -> str:
    return re.sub(r"[^A-Z0-9]", "", trace.upper()).lstrip("0")


@dataclass(frozen=True)
class _Candidate:
    remits: tuple[Remittance, ...]
    deposits: tuple[Deposit, ...]
    confidence: float
    explanation: str

    def keys(self) -> frozenset[str]:
        return frozenset([f"r:{r.remit_id}" for r in self.remits]
                         + [f"d:{d.deposit_id}" for d in self.deposits])


class Matcher:
    def __init__(self, remittances: list[Remittance], deposits: list[Deposit],
                 config: MatchConfig | None = None):
        self.config = config or MatchConfig()
        # No deposit is expected for a remittance that pays nothing.
        self.remits = {r.remit_id: r for r in remittances if r.amount != 0}
        self.deposits = {d.deposit_id: d for d in deposits}
        self.links: list[Link] = []
        self.exceptions: list[ExceptionItem] = []

    def run(self) -> MatchResult:
        self._match_trace()
        self._match_unique_keys()
        return self.suggest()

    def suggest(self, rejected: Collection[frozenset[str]] = ()) -> MatchResult:
        """Run only step 3, leaving out combinations a person has already rejected."""
        for candidate in self._ranked(rejected):
            self._accept_suggestion(*candidate)
        self._route_leftovers()
        return MatchResult(self.links, self.exceptions)

    def _accept(self, remits, deposits, rule, status, confidence, explanation) -> None:
        self.links.append(Link(
            tuple(r.remit_id for r in remits), tuple(d.deposit_id for d in deposits),
            rule, status, round(confidence, 3), explanation))
        for remittance in remits:
            del self.remits[remittance.remit_id]
        for deposit in deposits:
            del self.deposits[deposit.deposit_id]

    # Step 1

    def _match_trace(self) -> None:
        remits, deposits = defaultdict(list), defaultdict(list)
        for remittance in self.remits.values():
            remits[(remittance.payer, normalise_trace(remittance.trace))].append(remittance)
        for deposit in self.deposits.values():
            deposits[(deposit.payer, normalise_trace(deposit.trace))].append(deposit)
        for key in sorted(set(remits) & set(deposits)):
            if not key[1]:
                continue
            paid = sum(r.amount for r in remits[key])
            received = sum(d.amount for d in deposits[key])
            if paid == received:
                self._accept(remits[key], deposits[key], "trace", "auto", 1.0,
                             "same trace number and total")
                continue
            reason = (f"same trace number, but the remittance is {to_text(paid)} "
                      f"and the deposit is {to_text(received)}")
            for remittance in remits[key]:
                del self.remits[remittance.remit_id]
                self.exceptions.append(ExceptionItem(
                    "remittance", remittance.remit_id, "amount_mismatch", reason))
            for deposit in deposits[key]:
                del self.deposits[deposit.deposit_id]
                self.exceptions.append(ExceptionItem(
                    "deposit", deposit.deposit_id, "amount_mismatch", reason))

    # Step 2

    def _match_unique_keys(self) -> None:
        fits = [
            (remittance, deposit)
            for deposit in self.deposits.values() for remittance in self.remits.values()
            if deposit.amount == remittance.amount and self._could_match(remittance, deposit)
        ]
        remit_uses = Counter(remittance.remit_id for remittance, _ in fits)
        deposit_uses = Counter(deposit.deposit_id for _, deposit in fits)
        for remittance, deposit in fits:
            unique = remit_uses[remittance.remit_id] == deposit_uses[deposit.deposit_id] == 1
            days = (deposit.posted_on - remittance.paid_on).days
            if unique and not normalise_trace(deposit.trace) and 0 <= days <= self.config.unique_key_days:
                self._accept([remittance], [deposit], "unique_keys", "auto", 0.95,
                             "payer and amount are equal and no other record fits")

    # Step 3

    def _could_match(self, remittance: Remittance, deposit: Deposit) -> bool:
        days = (deposit.posted_on - remittance.paid_on).days
        return (remittance.payer == deposit.payer
                and -self.config.days_before <= days <= self.config.days_after
                and self._trace_score(remittance, deposit) is not None)

    def _trace_score(self, remittance: Remittance, deposit: Deposit) -> float | None:
        """Similarity of the trace numbers, 0.5 if one is missing, None if they disagree."""
        left, right = normalise_trace(remittance.trace), normalise_trace(deposit.trace)
        if not left or not right:
            return 0.5
        similarity = SequenceMatcher(None, left, right, autojunk=False).ratio()
        return similarity if similarity >= self.config.minimum_trace_similarity else None

    def _candidate(self, remits, deposits) -> _Candidate:
        scores = [self._trace_score(r, d) for r in remits for d in deposits]
        config = self.config
        days = max(abs((d.posted_on - r.paid_on).days) for r in remits for d in deposits)
        date_score = max(0.0, 1 - days / (config.days_after + 1))
        extra = len(remits) + len(deposits) - 2
        confidence = (config.amount_weight + config.date_weight * date_score
                      + config.trace_weight * min(scores) - config.group_penalty * extra)
        shape = "amounts are equal"
        if extra:
            shape = (f"{len(remits)} remittances add up to one deposit" if len(remits) > 1
                     else f"{len(deposits)} deposits add up to one remittance")
        trace = "similar trace number" if min(scores) != 0.5 else "no trace number to compare"
        return _Candidate(tuple(remits), tuple(deposits), confidence,
                          f"{shape}, {days} day(s) apart, {trace}")

    def _groups(self, pool: list, target: int, day, centre: date) -> list[tuple]:
        """Combinations of two or more records whose amounts add up to the target."""
        nearest = sorted(pool, key=lambda item: abs((day(item) - centre).days))[:self.config.pool_limit]
        nearest.sort(key=day)
        return [
            group for size in range(2, self.config.group_limit + 1)
            for group in combinations(nearest, size)
            if sum(item.amount for item in group) == target
            and (day(group[-1]) - day(group[0])).days <= self.config.group_spread
        ]

    def _candidates(self) -> list[_Candidate]:
        found = []
        remits, deposits = list(self.remits.values()), list(self.deposits.values())
        for deposit in deposits:
            pool = [r for r in remits if self._could_match(r, deposit)]
            singles = [(r,) for r in pool if r.amount == deposit.amount]
            groups = self._groups(pool, deposit.amount, lambda r: r.paid_on, deposit.posted_on)
            found += [self._candidate(group, (deposit,)) for group in singles + groups]
        for remittance in remits:
            pool = [d for d in deposits if self._could_match(remittance, d)]
            groups = self._groups(pool, remittance.amount, lambda d: d.posted_on, remittance.paid_on)
            found += [self._candidate((remittance,), group) for group in groups]
        return found

    def _ranked(self, rejected: Collection[frozenset[str]]) -> list[tuple[_Candidate, list[_Candidate]]]:
        """Candidates from best to worst, each with the rivals that fit almost as well."""
        candidates = [c for c in self._candidates() if c.keys() not in rejected]
        candidates.sort(key=lambda c: (-c.confidence, sorted(c.keys())))
        return [
            (candidate, [other for other in candidates
                         if other is not candidate and candidate.keys() & other.keys()
                         and candidate.confidence - other.confidence <= self.config.rival_margin])
            for candidate in candidates
        ]

    def _accept_suggestion(self, candidate: _Candidate, rivals: list[_Candidate]) -> None:
        if any(r.remit_id not in self.remits for r in candidate.remits) or any(
                d.deposit_id not in self.deposits for d in candidate.deposits):
            return
        confidence, explanation = candidate.confidence, candidate.explanation
        if rivals:
            confidence *= self.config.rival_factor
            others = sorted(set().union(*(rival.keys() for rival in rivals)) - candidate.keys())
            explanation += f"; could also involve {', '.join(key[2:] for key in others[:3])}"
        self._accept(candidate.remits, candidate.deposits, "scored", "suggested", confidence, explanation)

    # Leftovers

    def _route_leftovers(self) -> None:
        for remittance in self.remits.values():
            day = remittance.paid_on
            month_end = date(day.year, day.month, monthrange(day.year, day.month)[1])
            if day + timedelta(days=self.config.days_after) > month_end:
                kind, reason = "timing_difference", "paid near month end, deposit expected next month"
            else:
                kind, reason = "missing_deposit", "no deposit found within the date window"
            self.exceptions.append(ExceptionItem("remittance", remittance.remit_id, kind, reason))
        for deposit in self.deposits.values():
            if deposit.payer:
                kind, reason = "missing_remittance", "payer deposit without a remittance"
            else:
                kind, reason = "not_a_payer_deposit", "description matches no known payer"
            self.exceptions.append(ExceptionItem("deposit", deposit.deposit_id, kind, reason))


def match(remittances: list[Remittance], deposits: list[Deposit],
          config: MatchConfig | None = None) -> MatchResult:
    return Matcher(remittances, deposits, config).run()
