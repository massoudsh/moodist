"""استایلیست گفت‌وگومحور.

سؤال کاربر را با خلاصهٔ واقعی کمدش به مدل زبانی می‌دهد. اگر مدل پیکربندی نشده یا
خطا بدهد، به پاسخ قاعده‌محور ``style_advice`` برمی‌گردد تا endpoint همیشه پاسخ دهد.
"""

from dataclasses import dataclass

from app.llm import LlmClient, LlmError
from app.models import WardrobeItem
from app.styling import analyze_wardrobe, style_advice

SYSTEM_PROMPT = (
    "You are a personal fashion stylist for the Iranian market. Answer in Persian, "
    "concisely (at most four sentences). Ground every claim in the wardrobe summary "
    "you are given; never invent items the user does not own. Prices are in tomans. "
    "If the wardrobe is empty, say so and suggest adding a few items."
)


@dataclass
class AssistantAnswer:
    answer: str
    source: str  # "llm" | "heuristic"


def wardrobe_summary(wardrobe: list[WardrobeItem]) -> str:
    active = [item for item in wardrobe if not item.archived]
    if not active:
        return "The wardrobe is empty."
    analysis = analyze_wardrobe(active)
    lines = [
        f"Total active items: {analysis.total_items}",
        "Items by category: "
        + ", ".join(f"{name} {count}" for name, count in analysis.categories.items()),
        "Dominant colours: " + (", ".join(analysis.dominant_colors) or "none recorded"),
        "Missing categories: " + (", ".join(analysis.missing_categories) or "none"),
    ]
    for item in active[:25]:
        price = f", paid {item.purchase_price:.0f}" if item.purchase_price else ""
        worn = f", worn {item.times_worn} times" if item.times_worn else ", never worn"
        lines.append(
            f"- {item.category} / {item.dominant_color}"
            f" / season {item.season or 'all'}{price}{worn}"
        )
    return "\n".join(lines)


def ask_stylist(
    wardrobe: list[WardrobeItem], question: str, client: LlmClient | None = None
) -> AssistantAnswer:
    client = client or LlmClient()
    if client.configured:
        prompt = (
            f"Wardrobe summary:\n{wardrobe_summary(wardrobe)}\n\n"
            f"User question: {question.strip()}"
        )
        try:
            return AssistantAnswer(
                answer=client.chat(SYSTEM_PROMPT, prompt), source="llm"
            )
        except LlmError:
            pass
    return AssistantAnswer(answer=style_advice(wardrobe, question), source="heuristic")
