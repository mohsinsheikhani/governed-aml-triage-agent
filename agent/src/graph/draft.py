"""The only step that calls the LLM: turn the evidence into a draft recommendation."""
import json
from typing import Literal

from anthropic import Anthropic, transform_schema
from langfuse import get_client
from pydantic import BaseModel, Field

from src.config import Settings
from src.privacy.pseudonyms import Pseudonyms
from src.services.evidence import QUERIES


class Finding(BaseModel):
    statement: str = Field(description="One fact or conclusion, in one or two sentences")
    evidence_ids: list[str] = Field(description="IDs of the records or policy sections that show it, copied exactly")


class Draft(BaseModel):
    summary: str = Field(description="What happened and why it was flagged, in three to five sentences")
    evidence_for_concern: list[Finding]
    evidence_for_ordinary_explanation: list[Finding]
    missing_information: list[str] = Field(description="What is needed to decide but is not on file. Empty if nothing is")
    policy_basis: list[Finding] = Field(description="The policy sections that decide the recommendation, and how they apply")
    recommendation: Literal["close", "escalate"]
    rationale: str = Field(description="Why this recommendation follows, in two to four sentences")


SYSTEM = """You help a level 1 investigator at Sadafa Bank, a bank in the UAE, review a transaction monitoring alert. \
You write a draft. The investigator reads it, checks it against the records and decides.

You are given the alert, the bank's records about the customer, and the policy sections that apply. Each has an ID. \
Work only from these, and apply the bank's policies as written. An alert is a reason to look, not proof of wrongdoing, \
so weigh the ordinary explanation as seriously as the concern.

Cite the IDs that show each finding. For a long series of transactions, cite the few that matter most or the totals record. \
If something is not on file, say so under missing information instead of assuming it. \
The records do not state anyone's gender, so use names, roles or "they" for the customer and for other people. \
Names and account numbers appear as placeholders such as [PERSON-1] or [IBAN-2]. The same placeholder always means the same \
person or account. Use the placeholders as they are when you refer to someone.

The sums are already done for you. To say how far activity is from what was expected, quote the ratios in the COMPARISON record \
and name what they compare with: expected activity and declared income are different figures. \
Do not work out ratios, percentages or totals yourself. Where none is given, state the amounts.

Reading the totals records:
- COMPARISON-<account>: actual activity in the 30 days ending with the alert window, against the monthly figures in the KYC profile
- MONTHLY-<account>: [month, direction, channel, number of transactions, total AED]
- COUNTERPARTIES-<account>: [name, direction, first date, last date, months active, number of transactions, smallest AED, largest AED, total AED]
The last two cover the account's full history on file. "transaction" records cover only the alert window and the few days after it."""


# Identifiers the draft never needs. They are not sent at all, so they cannot leak.
# Names and accounts are sent as fixed placeholders (src/privacy/pseudonyms.py), and LiteLLM's Presidio guardrail checks the rest.
NOT_SENT = {"id_number", "phone", "address", "name_ar"}


def _without_unneeded(item):
    data = item["data"]
    return {**item, "data": {k: v for k, v in data.items() if k not in NOT_SENT}} if isinstance(data, dict) else item


def user_message(alert, evidence, policies, pseudonyms):
    items = [_without_unneeded(i) for i in [{"id": alert["alert_id"], "type": "alert", "data": alert}, *evidence, *policies]]
    records = pseudonyms.mask(items, "\n".join(json.dumps(i, ensure_ascii=False) for i in items))
    empty = [kind for kind in QUERIES if kind not in {e["type"] for e in evidence}]
    return (f"<records>\n{records}\n</records>\n\n"
            f"Record types the bank searched for this customer and found none of: {', '.join(empty) or 'none'}. "
            f"That is a result, not missing information.\n\nDraft the triage for alert {alert['alert_id']}.")


def write_draft(alert, evidence, policies):
    """Returns the draft and a note of which model wrote it and the tokens used."""
    # The gateway, not the provider. No retries: one alert gets one draft call, and a failure goes to a person.
    client = Anthropic(base_url=Settings.LITELLM_URL, api_key=Settings.LITELLM_API_KEY, max_retries=0)
    pseudonyms = Pseudonyms()
    messages = [{"role": "user", "content": user_message(alert, evidence, policies, pseudonyms)}]
    with get_client().start_as_current_observation(
        as_type="generation", name="write_draft", model=Settings.DRAFT_MODEL,
        input={"system": SYSTEM, "messages": messages},
    ) as generation:
        # create, not parse: parse reads the JSON before we can see why the model stopped,
        # so a draft cut off at max_tokens would surface as a JSON error instead of the reason.
        response = client.messages.create(
            model=Settings.DRAFT_MODEL,
            max_tokens=20000,
            thinking={"type": "adaptive"},
            # medium, not the default high: at high one draft sometimes thought past 16,000 tokens.
            output_config={"effort": "medium", "format": {"type": "json_schema", "schema": transform_schema(Draft)}},
            system=SYSTEM,
            messages=messages,
        )
        draft = None
        if response.stop_reason == "end_turn":
            draft = Draft.model_validate_json(next(b.text for b in response.content if b.type == "text"))
        generation.update(
            output=draft.model_dump() if draft else None,
            usage_details={"input": response.usage.input_tokens, "output": response.usage.output_tokens},
        )
    if draft is None:
        raise RuntimeError(f"no usable draft: the model stopped with {response.stop_reason}")
    usage = {"model": Settings.DRAFT_MODEL, "input_tokens": response.usage.input_tokens, "output_tokens": response.usage.output_tokens}
    return pseudonyms.restore(draft.model_dump()), usage
