"""Fixed placeholders for the prompt. Real names and accounts never reach the model.

Uses the same field rules as the Langfuse masking (masking.py). Each real value gets one placeholder for the
whole prompt, so the model can still tell people apart: one person is [PERSON-2] in every record they appear in.
The draft comes back with placeholders, and `restore` puts the real values back for the investigator.

LiteLLM's Presidio guardrail runs after this as a safety net, for names in free text that no field told us about.
"""
import re

from src.privacy.masking import LABEL, PATTERNS

KIND = {"<PERSON>": "PERSON", "<IBAN>": "IBAN", "<ACCOUNT>": "ACCOUNT"}
PATTERN_KIND = {"<IBAN>": "IBAN", "[REDACTED]": "ID"}
TOKEN = re.compile(r"\[(?:PERSON|IBAN|ACCOUNT|ID)-\d+\]")


class Pseudonyms:
    def __init__(self):
        self.token_of = {}    # real value -> placeholder
        self.real_of = {}     # placeholder -> real value

    def _token(self, real, kind):
        if real not in self.token_of:
            n = sum(t.startswith(f"[{kind}-") for t in self.real_of) + 1
            self.token_of[real] = token = f"[{kind}-{n}]"
            self.real_of[token] = real
        return self.token_of[real]

    def _collect(self, value):
        """Gives a placeholder to every value held in a field that masking.py marks as a name or account."""
        if isinstance(value, dict):
            if value.get("type") == "related_party" and isinstance(name := value.get("data", {}).get("name"), str):
                self._token(name, "PERSON")
            if value.get("type") == "counterparty_totals" and isinstance(value.get("data"), list):
                for row in value["data"]:   # [name, direction, ...]: the name has no key of its own
                    if isinstance(row, list) and row and isinstance(row[0], str):
                        self._token(row[0], "PERSON")
            for k, v in value.items():
                if k in LABEL and isinstance(v, str) and v:
                    self._token(v, KIND[LABEL[k]])
                else:
                    self._collect(v)
        elif isinstance(value, list):
            for v in value:
                self._collect(v)

    def mask(self, items, text):
        """Replaces every collected value wherever it appears in the text, then the ID patterns."""
        self._collect(items)
        for real in sorted(self.token_of, key=len, reverse=True):
            text = re.sub(rf"(?<!\w){re.escape(real)}(?!\w)", self.token_of[real], text)
        for pattern, label in PATTERNS:
            text = pattern.sub(lambda m: self._token(m.group(), PATTERN_KIND[label]), text)
        return text

    def restore(self, value):
        """Puts the real values back into the draft."""
        if isinstance(value, dict):
            return {k: self.restore(v) for k, v in value.items()}
        if isinstance(value, list):
            return [self.restore(v) for v in value]
        if isinstance(value, str):
            return TOKEN.sub(lambda m: self.real_of.get(m.group(), m.group()), value)
        return value
