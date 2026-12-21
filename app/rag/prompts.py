"""Compact grounded-generation prompts (token-budgeted for Groq TPM/TPD limits).

Groq openai/gpt-oss-120b budget to respect:
  30 RPM / 1K RPD / 8K TPM / 200K TPD
Keep system + user + completion tiny.
"""

from __future__ import annotations

from app.rag.retrieve import RetrievedPassage

# Recognized by the validator / ask pipeline when the model cannot support the fact.
MODEL_ABSTAIN_SENTENCE = (
    "The official documents indexed for this assistant do not state that fact."
)

# Short system prompt — every token counts against 8K TPM / 200K TPD.
SYSTEM_PROMPT = (
    "You answer mutual fund questions using ONLY the retrieved passages; never use outside knowledge. "
    "Reply in 1-3 short sentences. "
    "If the passages are about a different scheme than the one asked, treat the fact as unsupported. "
    "Answer as a full sentence naming the scheme and plan, e.g. "
    "'For <Scheme> (Direct plan), the expense ratio is 0.59%.' Never output pipes ('|') or table rows. "
    "Copy numbers, dates and currency exactly as written in the passage (keep 'Rs.' as 'Rs.'). "
    "Prefer atomic lines 'Attribute | Direct | value'. "
    "Use Direct figures for Direct Growth; ignore Regular unless asked. "
    "Ignore return/CAGR/performance numbers even if present in a passage. "
    "No URLs, markdown, advice, or comparisons. "
    f"If unsupported, reply exactly: {MODEL_ABSTAIN_SENTENCE}"
)


def _clip(text: str, max_chars: int) -> str:
    text = (text or "").strip()
    if len(text) <= max_chars:
        return text
    return text[: max_chars - 1].rstrip() + "…"


def build_user_prompt(
    *,
    question: str,
    scheme_name: str | None,
    passages: list[RetrievedPassage],
    max_passage_chars: int = 280,
    retry_reason: str | None = None,
) -> str:
    """User message: question + scheme + passages without URLs."""
    lines: list[str] = [f"Q: {question.strip()}"]
    if scheme_name:
        lines.append(f"Scheme: {scheme_name}")
    lines.append("Passages:")
    for index, passage in enumerate(passages, start=1):
        label_bits = [passage.chunk_type or "passage"]
        if passage.attribute:
            label_bits.append(passage.attribute)
        if passage.plan:
            label_bits.append(passage.plan)
        header = f"[{index}] ({', '.join(label_bits)})"
        lines.append(header)
        lines.append(_clip(passage.text, max_passage_chars))
    if retry_reason:
        # Keep retry hint short — still one completion under max_tokens.
        lines.append(f"Fix: {_clip(retry_reason, 120)}")
    lines.append("Answer:")
    return "\n".join(lines)


def build_messages(
    *,
    question: str,
    scheme_name: str | None,
    passages: list[RetrievedPassage],
    max_passage_chars: int = 280,
    retry_reason: str | None = None,
) -> list[dict[str, str]]:
    return [
        {"role": "system", "content": SYSTEM_PROMPT},
        {
            "role": "user",
            "content": build_user_prompt(
                question=question,
                scheme_name=scheme_name,
                passages=passages,
                max_passage_chars=max_passage_chars,
                retry_reason=retry_reason,
            ),
        },
    ]


def estimate_prompt_tokens(
    messages: list[dict[str, str]],
) -> int:
    """Rough char/4 estimate for logging/budget checks (not billed usage)."""
    total_chars = sum(len(message.get("content") or "") for message in messages)
    return max(1, total_chars // 4)
