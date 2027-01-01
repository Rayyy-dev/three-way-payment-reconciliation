"""Payer names differ between remittances and bank statements, so both map to one key."""
import json
import re
from pathlib import Path


def _simplify(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", text.lower()).strip()


class PayerDirectory:
    def __init__(self, aliases: dict[str, list[str]]):
        self._lookup = {
            _simplify(name): key for key, names in aliases.items() for name in [key, *names]
        }
        # Longest alias first, so a specific name wins over a shorter one inside it.
        self._ordered = sorted(self._lookup, key=len, reverse=True)

    @classmethod
    def load(cls, path: Path) -> "PayerDirectory":
        return cls(json.loads(Path(path).read_text(encoding="utf-8")))

    def find(self, text: str) -> str | None:
        simplified = f" {_simplify(text)} "
        for alias in self._ordered:
            if f" {alias} " in simplified:
                return self._lookup[alias]
        return None

    def resolve(self, name: str) -> str:
        key = self.find(name)
        if key is None:
            raise ValueError(f"payer {name!r} is missing from the payer directory")
        return key
