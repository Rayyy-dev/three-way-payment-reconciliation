"""Command line entry point."""
import argparse
import json
import sys
import tempfile
from datetime import datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path

from .classification import ModelClassifier, RuleClassifier, evaluate, load_cases
from .deidentify import deidentify_folder
from .evaluation import MatchScore, evaluate_month, load_month
from .matching import MatchConfig, match
from .payers import PayerDirectory
from .storage import MonthStore
from .synthetic import generate_month

MATCHING_RULES = {
    "same day only": MatchConfig(unique_key_days=0),
    "up to three days": MatchConfig(unique_key_days=3),
}


def _period(text: str) -> tuple[int, int]:
    try:
        moment = datetime.strptime(text, "%Y-%m")
    except ValueError as error:
        raise argparse.ArgumentTypeError("use the form YYYY-MM") from error
    return moment.year, moment.month


def _fee_rate(text: str) -> str:
    try:
        valid = 0 <= Decimal(text) <= 100
    except InvalidOperation:
        valid = False
    if not valid:
        raise argparse.ArgumentTypeError("use a percentage from 0 to 100, for example 6")
    return text


def _seeds(text: str) -> range:
    first, _, last = text.partition("-")
    return range(int(first), int(last or first) + 1)


def _classifier(args):
    return ModelClassifier.from_environment(args.prompt) if args.prompt else RuleClassifier()


def _print(report: dict) -> None:
    print(json.dumps(report, indent=2))


def generate(args) -> None:
    generate_month(args.folder, *args.period, args.seed)


def deidentify(args) -> None:
    count = deidentify_folder(args.source, args.target, args.key, PayerDirectory.load(args.payers))
    print(f"{count} remittance files written to {args.target}")


def import_month(args) -> None:
    remittances, deposits = load_month(args.folder, PayerDirectory.load(args.payers))
    outside = [d for d in deposits if (d.posted_on.year, d.posted_on.month) != args.period]
    if outside:
        raise ValueError(f"{len(outside)} deposits fall outside the period, first one on {outside[0].posted_on}")
    result = match(remittances, deposits)
    MonthStore.create(args.database, "{}-{:02d}".format(*args.period), args.fee_rate,
                      remittances, deposits, result, _classifier(args))
    suggested = sum(link.status == "suggested" for link in result.links)
    print(f"{len(result.links) - suggested} links accepted, {suggested} to confirm, "
          f"{len(result.exceptions)} exceptions")


def evaluate_matching(args) -> None:
    payers = PayerDirectory.load(args.payers)
    totals = {name: MatchScore() for name in MATCHING_RULES}
    with tempfile.TemporaryDirectory() as folder:
        for seed in args.seeds:
            month = Path(folder) / str(seed)
            generate_month(month, *args.period, seed)
            for name, config in MATCHING_RULES.items():
                totals[name].add(evaluate_month(month, payers, config))
    _print({"data": "synthetic", "months": len(args.seeds), "seeds": [args.seeds[0], args.seeds[-1]],
            "rules": {name: {**total.rates(), "counts": vars(total)} for name, total in totals.items()}})


def evaluate_classifier(args) -> None:
    _print(evaluate(_classifier(args), load_cases(args.labels, args.split)))


def serve(args) -> None:
    from .web import create_app
    create_app(args.database).run(host="127.0.0.1", port=args.port)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="reconcile", description=__doc__)
    commands = parser.add_subparsers(required=True)

    def command(name: str, action, help_text: str) -> argparse.ArgumentParser:
        sub = commands.add_parser(name, help=help_text)
        sub.set_defaults(action=action)
        return sub

    def payers_option(sub) -> None:
        sub.add_argument("--payers", type=Path, default=Path("data/payers.json"))

    sub = command("generate", generate, "create a synthetic month")
    sub.add_argument("folder", type=Path)
    sub.add_argument("--period", type=_period, required=True)
    sub.add_argument("--seed", type=int, required=True)

    sub = command("deidentify", deidentify, "remove identifiers from real files, on this computer only")
    sub.add_argument("source", type=Path)
    sub.add_argument("target", type=Path)
    sub.add_argument("--key", type=Path, default=Path("private/key.txt"))
    payers_option(sub)

    sub = command("import", import_month, "match one month and store it for review")
    sub.add_argument("folder", type=Path)
    sub.add_argument("database", type=Path)
    sub.add_argument("--period", type=_period, required=True)
    sub.add_argument("--fee-rate", type=_fee_rate, required=True, help="percentage of collections")
    sub.add_argument("--prompt", type=Path, help="use the language model with this prompt")
    payers_option(sub)

    sub = command("evaluate-matching", evaluate_matching, "score the matching rules on synthetic months")
    sub.add_argument("--period", type=_period, default=(2026, 11))
    sub.add_argument("--seeds", type=_seeds, required=True, help="for example 101-130")
    payers_option(sub)

    sub = command("evaluate-classifier", evaluate_classifier, "score the rules or a prompt")
    sub.add_argument("--labels", type=Path, default=Path("data/labels/adjustments.jsonl"))
    sub.add_argument("--split", choices=("development", "test"), required=True)
    sub.add_argument("--prompt", type=Path, help="use the language model with this prompt")

    sub = command("serve", serve, "open the review page on this computer")
    sub.add_argument("database", type=Path)
    sub.add_argument("--port", type=int, default=5000)
    return parser


def main() -> int:
    args = build_parser().parse_args()
    try:
        args.action(args)
    except (OSError, RuntimeError, ValueError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 1
    return 0
