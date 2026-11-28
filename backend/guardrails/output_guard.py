"""Output guardrails for text shown to customers."""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from pydantic import BaseModel, ValidationError

# Canary placed in system prompts. If it appears in an output, the prompt leaked.
PROMPT_CANARY = "CARE-CANARY-7f3a91"

_LEAK_PATTERNS = [
    re.compile(re.escape(PROMPT_CANARY), re.IGNORECASE),
    re.compile(r"\b(my|the) (system|hidden|initial) (prompt|instructions?)\b", re.IGNORECASE),
    re.compile(r"\bas an ai language model\b", re.IGNORECASE),
    re.compile(r"</?\s*customer_text\s*>", re.IGNORECASE),
]
_ABUSIVE = re.compile(
    r"\b(idiot|stupid|moron|dumb|shut up|useless|pathetic|liar|scam(?:mer)?|"
    r"fuck\w*|shit\w*|bastard|bitch)\b", re.IGNORECASE)
_GUARANTEE = re.compile(
    r"\b(guarantee[ds]?|definitely will|100\s?%\s?(?:sure|certain)|no doubt|promise[sd]?)\b", re.IGNORECASE)
_MONEY = re.compile(r"(?:[$₹€£]|\b(?:rs\.?|inr|usd)\s?)\s?(\d[\d,]*(?:\.\d+)?)", re.IGNORECASE)
_EMAIL = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
_DAYS = re.compile(r"\b(\d{1,3})\s*(?:business\s+)?(?:days?|hours?|weeks?)\b", re.IGNORECASE)


@dataclass
class OutputCheck:
    ok: bool = True
    violations: list[str] = field(default_factory=list)

    def add(self, name: str) -> None:
        self.ok = False
        if name not in self.violations:
            self.violations.append(name)


def validate_schema(model: type[BaseModel], data: object) -> BaseModel | None:
    """Return a validated model instance or ``None`` if the data does not conform."""
    try:
        return model.model_validate(data)
    except ValidationError:
        return None


def check_customer_message(
    text: str,
    *,
    approved_amounts: list[float] | None = None,
    allowed_emails: list[str] | None = None,
    allowed_durations: list[int] | None = None,
) -> OutputCheck:
    """Check an AI-drafted customer message.

    - no prompt/system-text leakage
    - no abusive or inappropriate wording
    - no guarantees or promises
    - money amounts must match the proposed resolution (no invented figures)
    - no email addresses other than the customer's own
    - no invented timeframes unless explicitly allowed
    """
    result = OutputCheck()
    if not text or not text.strip():
        result.add("empty_response")
        return result
    if any(p.search(text) for p in _LEAK_PATTERNS):
        result.add("prompt_leak")
    if _ABUSIVE.search(text):
        result.add("abusive_language")
    if _GUARANTEE.search(text):
        result.add("unsupported_guarantee")

    approved = {round(a, 2) for a in (approved_amounts or [])}
    for m in _MONEY.finditer(text):
        amount = round(float(m.group(1).replace(",", "")), 2)
        if amount not in approved:
            result.add("unapproved_amount")

    allowed = {e.lower() for e in (allowed_emails or [])}
    if any(e.lower() not in allowed for e in _EMAIL.findall(text)):
        result.add("pii_email_exposed")

    durations = set(allowed_durations or [])
    if any(int(d) not in durations for d in _DAYS.findall(text)):
        result.add("unsupported_timeframe")
    return result
