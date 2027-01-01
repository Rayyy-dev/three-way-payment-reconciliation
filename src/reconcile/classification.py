"""Sorts claim adjustments into follow-up categories.

The rule table is the baseline and the default. The language model is optional and
receives only codes and the payer's remark text, never claim or patient data.
Any answer that fails validation becomes `manual_review`.
"""
import json
import os
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path

CATEGORIES = (
    "no_action", "patient_balance", "missing_information", "supporting_documents",
    "authorization", "coverage", "timely_filing", "duplicate", "manual_review",
)
FALLBACK = "manual_review"
RETRY_SECONDS = (5, 20, 60)

REASON_CATEGORY = {
    "45": "no_action", "23": "no_action", "253": "no_action",
    "1": "patient_balance", "2": "patient_balance", "3": "patient_balance",
    "4": "missing_information", "11": "missing_information", "16": "missing_information",
    "50": "supporting_documents", "150": "supporting_documents", "151": "supporting_documents",
    "173": "supporting_documents", "176": "supporting_documents", "252": "supporting_documents",
    "197": "authorization", "198": "authorization",
    "22": "coverage", "26": "coverage", "27": "coverage", "31": "coverage", "96": "coverage",
    "109": "coverage", "119": "coverage", "140": "coverage", "204": "coverage",
    "29": "timely_filing", "18": "duplicate",
}

# These reasons are general, so an accompanying remark code can say more.
GENERAL_REASONS = {"16", "96"}
REMARK_CATEGORY = {"M60": "supporting_documents", "N706": "supporting_documents", "MA04": "coverage"}


@dataclass(frozen=True)
class AdjustmentCase:
    group: str
    reason: str
    remarks: tuple[str, ...] = ()
    note: str = ""


@dataclass(frozen=True)
class Classification:
    category: str
    valid: bool = True
    detail: str = ""


class RuleClassifier:
    name = "rules"

    def classify(self, case: AdjustmentCase) -> Classification:
        for remark in case.remarks:
            if case.reason in GENERAL_REASONS and remark in REMARK_CATEGORY:
                return Classification(REMARK_CATEGORY[remark], detail=f"remark {remark}")
        return Classification(REASON_CATEGORY.get(case.reason, FALLBACK), detail=f"reason {case.reason}")


def parse_answer(text: str) -> Classification:
    """Accept only an object with exactly `category` and `justification`."""
    try:
        answer = json.loads(text)
    except ValueError:
        return Classification(FALLBACK, False, "answer is not JSON")
    if not isinstance(answer, dict) or set(answer) != {"category", "justification"}:
        return Classification(FALLBACK, False, "answer has the wrong fields")
    if answer["category"] not in CATEGORIES or not isinstance(answer["justification"], str):
        return Classification(FALLBACK, False, "answer has an unknown category")
    return Classification(answer["category"], True, answer["justification"])


class ModelClassifier:
    """Calls any service that follows the chat completions format."""

    def __init__(self, prompt_path: Path, url: str, key: str, model: str, timeout: int = 30):
        self.prompt = Path(prompt_path).read_text(encoding="utf-8")
        self.name = f"{model}, {Path(prompt_path).stem}"
        self._url, self._key, self._model, self._timeout = url, key, model, timeout

    @classmethod
    def from_environment(cls, prompt_path: Path) -> "ModelClassifier":
        names = ("LLM_API_URL", "LLM_API_KEY", "LLM_MODEL")
        missing = [name for name in names if not os.environ.get(name)]
        if missing:
            raise RuntimeError(f"set {', '.join(missing)} to use the language model")
        return cls(prompt_path, *(os.environ[name] for name in names))

    def classify(self, case: AdjustmentCase) -> Classification:
        content = json.dumps({"group_code": case.group, "reason_code": case.reason,
                              "remark_codes": list(case.remarks), "remark_text": case.note})
        body = {"model": self._model, "temperature": 0, "messages": [
            {"role": "system", "content": self.prompt}, {"role": "user", "content": content}]}
        request = urllib.request.Request(
            self._url, json.dumps(body).encode(),
            {"Content-Type": "application/json", "Authorization": f"Bearer {self._key}"})
        try:
            reply = self._send(request)
            return parse_answer(reply["choices"][0]["message"]["content"])
        except (KeyError, IndexError, TypeError, ValueError):
            return Classification(FALLBACK, False, "reply has an unexpected structure")

    def _send(self, request: urllib.request.Request) -> dict:
        """Wait and try again when the service is busy or its rate limit is reached."""
        for wait in (*RETRY_SECONDS, None):
            try:
                with urllib.request.urlopen(request, timeout=self._timeout) as response:
                    return json.load(response)
            except urllib.error.HTTPError as error:
                if error.code not in (429, 503) or wait is None:
                    raise
                time.sleep(wait)


def load_cases(path: Path, split: str) -> list[dict]:
    lines = Path(path).read_text(encoding="utf-8").splitlines()
    return [case for case in map(json.loads, filter(None, lines)) if case["split"] == split]


def evaluate(classifier, cases: list[dict]) -> dict:
    answers = []
    for case in cases:
        answer = classifier.classify(AdjustmentCase(
            case["group"], case["reason"], tuple(case["remarks"]), case["note"]))
        answers.append({"id": case["id"], "kind": case["kind"], "expected": case["label"],
                        "answer": answer.category, "valid": answer.valid})
    scores = []
    for category in sorted({a["expected"] for a in answers} | {a["answer"] for a in answers}):
        hits = sum(a["expected"] == a["answer"] == category for a in answers)
        total = sum(a["expected"] == category for a in answers) + sum(a["answer"] == category for a in answers)
        scores.append(2 * hits / total)
    kinds = sorted({a["kind"] for a in answers})
    return {
        "classifier": classifier.name, "cases": len(answers),
        "accuracy": round(sum(a["expected"] == a["answer"] for a in answers) / len(answers), 4),
        "macro_f1": round(sum(scores) / len(scores), 4),
        "valid_answers": round(sum(a["valid"] for a in answers) / len(answers), 4),
        "correct_by_kind": {
            kind: f"{sum(a['expected'] == a['answer'] for a in answers if a['kind'] == kind)}"
                  f"/{sum(a['kind'] == kind for a in answers)}" for kind in kinds},
        "errors": [a for a in answers if a["expected"] != a["answer"]],
    }
