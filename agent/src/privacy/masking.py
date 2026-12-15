"""Masking for Langfuse traces. Traces must never store raw identifiers.

Every span passes through mask_spans just before it leaves the process, including spans we did not
create ourselves (LangGraph steps, the Anthropic client). The field rules:
- fields the agent does not need are replaced with [REDACTED]
- names and account numbers are replaced with a label such as <PERSON>
- every value removed this way is also removed wherever else it appears in the span: free text, the draft
- patterns catch the dataset's identifiers in free text that no field told us about
The same rules give the prompt its placeholders (pseudonyms.py).
"""
import json
import re

from langfuse.types import MaskOtelSpansResult, OtelSpanPatch

REDACT = {"id_number", "phone", "address", "birth_or_incorporation_date", "name_ar"}
LABEL = {"name_en": "<PERSON>", "counterparty_name": "<PERSON>",
         "iban": "<IBAN>", "counterparty_account": "<ACCOUNT>"}
PATTERNS = [
    (re.compile(r"\bAE\d{2}\s?\d{3}(?:\s?\d){16}\b"), "<IBAN>"),
    (re.compile(r"\b784-\d{4}-\d{7}-\d\b"), "[REDACTED]"),            # Emirates ID
    (re.compile(r"\+971[\s\d-]{8,13}\d"), "[REDACTED]"),               # UAE phone
    (re.compile(r"\bTL-\d{6}\b"), "[REDACTED]"),                       # trade licence
]


def _mask_fields(value, found):
    """Masks known fields and records each real value removed, with its replacement."""
    if isinstance(value, dict):
        out = {}
        party = value.get("type") == "related_party"   # "name" alone also names rules, so only here
        for k, v in value.items():
            replacement = "[REDACTED]" if k in REDACT else LABEL.get(k)
            if k == "data" and party and isinstance(v, dict) and isinstance(v.get("name"), str):
                found[v["name"]] = "<PERSON>"
                v = {**v, "name": "<PERSON>"}
            if replacement and isinstance(v, str) and v:
                found[v] = replacement
                if replacement == "<PERSON>" and len(first := v.split()[0]) >= 3:
                    found.setdefault(first, replacement)   # the draft may say "Kavita" alone
                out[k] = replacement
            else:
                out[k] = _mask_fields(v, found)
        # COUNTERPARTIES rows are [name, direction, ...]: the name has no key of its own
        if value.get("type") == "counterparty_totals" and isinstance(out.get("data"), list):
            for row in out["data"]:
                if isinstance(row, list) and row and isinstance(row[0], str):
                    found[row[0]], row[0] = "<PERSON>", "<PERSON>"
        return out
    if isinstance(value, list):
        return [_mask_fields(v, found) for v in value]
    if isinstance(value, str):
        return _mask_text(value, found)
    return value


def _mask_text(text, found):
    """A string may itself hold JSON, or lines of JSON (the prompt's records)."""
    try:
        parsed = json.loads(text)
        if isinstance(parsed, (dict, list)):
            return json.dumps(_mask_fields(parsed, found), ensure_ascii=False)
    except ValueError:
        pass
    if "\n" in text:
        return "\n".join(_mask_text(line, found) for line in text.split("\n"))
    return text


def _scrub(text, found):
    """Removes every value already found, wherever it appears, then applies the patterns."""
    for real in sorted(found, key=len, reverse=True):
        text = text.replace(real, found[real])
    for pattern, replacement in PATTERNS:
        text = pattern.sub(replacement, text)
    return text


def mask_spans(*, params):
    """Langfuse calls this with every batch of spans just before export. Returns patches for the changed attributes."""
    patches = {}
    for identifier, span in params.spans.items():
        found = {}
        masked = {k: _mask_text(v, found) for k, v in span.attributes.items() if isinstance(v, str)}
        scrubbed = {k: _scrub(v, found) for k, v in masked.items()}
        changed = {k: v for k, v in scrubbed.items() if v != span.attributes[k]}
        if changed:
            patches[identifier] = OtelSpanPatch(set_attributes=changed)
    return MaskOtelSpansResult(span_patches=patches)

