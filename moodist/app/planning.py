"""کپسول فصلی، تحلیل پالت رنگ و ممیزی کمد.

منطق محلی و قطعی، بدون وابستگی به سرویس خارجی. این سه قابلیت از رقبای
ایرانی (جالباسی، چی‌بپوشم) و بین‌المللی (Cladwell, Whering, Acloset, Stylebook)
گرفته شده‌اند: کپسول ~۳۳ قطعه‌ای، «پالت رنگ کمدت»، و گزارش «چی را بپوشم/چه را نگه ندارم».
"""

from collections import Counter
from dataclasses import dataclass, field

from app.models import WardrobeItem
from app.styling import CATEGORY_FAMILIES, get_family
from app.vision import _NAMED_COLORS

NEUTRAL_COLORS = frozenset({"black", "white", "gray", "navy", "beige", "brown"})
FAMILY_ORDER = ("top", "bottom", "outerwear", "shoes")
MAX_ITEMS_PER_FAMILY = 3


def _fits_season(item: WardrobeItem, season: str | None) -> bool:
    if season is None:
        return True
    return (item.season or "all").lower() in ("all", season)


def _is_neutral(color: str) -> bool:
    return color in NEUTRAL_COLORS


@dataclass
class CapsulePiece:
    item: WardrobeItem
    role: str  # "neutral" | "accent"


@dataclass
class Capsule:
    season: str | None
    size: int
    pieces: list[CapsulePiece] = field(default_factory=list)
    missing_families: list[str] = field(default_factory=list)
    combinations: int = 0
    notes: list[str] = field(default_factory=list)


def build_capsule(
    wardrobe: list[WardrobeItem], season: str | None = None, size: int = 12
) -> Capsule:
    """کپسول فصلی: قطعه‌های خنثی به‌عنوان پایه و قطعه‌های رنگی برای تنوع."""
    size = max(6, min(size, 30))
    available = [
        item for item in wardrobe if not item.archived and _fits_season(item, season)
    ]

    by_family: dict[str, list[WardrobeItem]] = {family: [] for family in FAMILY_ORDER}
    for item in available:
        family = get_family(item.category)
        if family is not None:
            by_family[family].append(item)

    # هر خانواده: خنثی‌ها اول (پایهٔ کپسول)، بعد پرکاربردترین‌ها
    for family in FAMILY_ORDER:
        by_family[family].sort(
            key=lambda item: (not _is_neutral(item.dominant_color), -(item.times_worn or 0))
        )

    picks: list[WardrobeItem] = []
    per_family: dict[str, int] = {family: 0 for family in FAMILY_ORDER}

    # چرخشی انتخاب کن تا کپسول متعادل بماند
    while len(picks) < size:
        added = False
        for family in FAMILY_ORDER:
            if len(picks) >= size:
                break
            if per_family[family] >= MAX_ITEMS_PER_FAMILY:
                continue
            index = per_family[family]
            if index < len(by_family[family]):
                picks.append(by_family[family][index])
                per_family[family] += 1
                added = True
        if not added:
            break

    missing = [family for family in FAMILY_ORDER if not by_family[family]]

    combinations = 1
    for family in FAMILY_ORDER:
        if per_family[family]:
            combinations *= per_family[family]

    notes: list[str] = []
    if missing:
        notes.append("این دسته‌ها در کپسول خالی‌اند: " + "، ".join(missing))
    neutral_count = sum(1 for item in picks if _is_neutral(item.dominant_color))
    if picks and neutral_count * 2 < len(picks):
        notes.append("سهم رنگ‌های خنثی کم است؛ یکی دو قطعهٔ پایهٔ خنثی اضافه کن")
    if season:
        notes.append(f"کپسول فقط قطعه‌های مناسب فصل {season} را شامل می‌شود")
    notes.append(f"{len(picks)} قطعه تا {combinations} ترکیب متفاوت می‌سازد")

    return Capsule(
        season=season,
        size=size,
        pieces=[
            CapsulePiece(item=item, role="neutral" if _is_neutral(item.dominant_color) else "accent")
            for item in picks
        ],
        missing_families=missing,
        combinations=combinations,
        notes=notes,
    )


@dataclass
class ColorPalette:
    total_items: int
    coverage: dict[str, int] = field(default_factory=dict)
    dominant: list[str] = field(default_factory=list)
    neutrals: list[str] = field(default_factory=list)
    accents: list[str] = field(default_factory=list)
    missing_roles: list[str] = field(default_factory=list)
    recommendations: list[str] = field(default_factory=list)


def color_palette(wardrobe: list[WardrobeItem]) -> ColorPalette:
    active = [item for item in wardrobe if not item.archived]
    counts = Counter(item.dominant_color for item in active if item.dominant_color != "unknown")
    ordered = [color for color, _ in counts.most_common()]
    neutrals = [color for color in ordered if _is_neutral(color)]
    accents = [color for color in ordered if not _is_neutral(color)]

    missing: list[str] = []
    recommendations: list[str] = []
    if active and not neutrals:
        missing.append("neutral")
        recommendations.append("یک قطعهٔ پایهٔ خنثی (مشکی، سفید، خاکستری یا سرمه‌ای) اضافه کن")
    if active and len(accents) < 2:
        missing.append("accent")
        recommendations.append("یک رنگ لهجهٔ دوم اضافه کن تا ست‌هایت متنوع‌تر شوند")
    if not active:
        recommendations.append("هنوز آیتمی در کمدت نیست؛ برای تحلیل پالت چند عکس اضافه کن")
    if neutrals and accents:
        recommendations.append(
            f"پایهٔ کمدت {neutrals[0]} است؛ لهجهٔ {accents[0]} را برای ست‌های جسورتر نگه دار"
        )

    return ColorPalette(
        total_items=len(active),
        coverage=dict(counts),
        dominant=ordered[:3],
        neutrals=neutrals,
        accents=accents,
        missing_roles=missing,
        recommendations=recommendations,
    )


@dataclass
class DuplicateGroup:
    category: str
    dominant_color: str
    item_ids: list[int]


@dataclass
class ClosetAudit:
    total_items: int
    active_items: int
    archived_items: int
    never_worn_count: int
    never_worn_value: float
    duplicates: list[DuplicateGroup] = field(default_factory=list)
    overrepresented: list[tuple[str, int]] = field(default_factory=list)
    suggestions: list[str] = field(default_factory=list)


def closet_audit(wardrobe: list[WardrobeItem]) -> ClosetAudit:
    active = [item for item in wardrobe if not item.archived]
    archived = [item for item in wardrobe if item.archived]
    never_worn = [item for item in active if not item.times_worn]

    grouped: dict[tuple[str, str], list[int]] = {}
    for item in active:
        grouped.setdefault((item.category, item.dominant_color), []).append(item.id)
    duplicates = [
        DuplicateGroup(category=category, dominant_color=color, item_ids=ids)
        for (category, color), ids in grouped.items()
        if len(ids) > 1
    ]

    family_counts = Counter(
        family
        for item in active
        if (family := get_family(item.category)) is not None
    )
    overrepresented = [
        (family, count)
        for family, count in family_counts.most_common()
        if count > MAX_ITEMS_PER_FAMILY
    ]

    suggestions: list[str] = []
    if duplicates:
        suggestions.append(
            f"{len(duplicates)} گروه تکراری (همان دسته و همان رنگ) داری؛ یکی از هر گروه را کنار بگذار"
        )
    valuable_unworn = sorted(
        (item for item in never_worn if item.purchase_price),
        key=lambda item: item.purchase_price,
        reverse=True,
    )[:3]
    for item in valuable_unworn:
        suggestions.append(
            f"{item.category} {item.dominant_color} هیچ‌وقت پوشیده نشده و "
            f"{item.purchase_price:.0f} هزینه داشته؛ بفروش یا اهدا کن"
        )
    for family, count in overrepresented:
        suggestions.append(f"{count} قطعه در دستهٔ {family} داری؛ برای تنوع دسته‌های دیگر را ببین")
    if not suggestions:
        suggestions.append("کمدت متعادل است؛ چیز اضافه‌ای برای حذف پیدا نشد")

    return ClosetAudit(
        total_items=len(wardrobe),
        active_items=len(active),
        archived_items=len(archived),
        never_worn_count=len(never_worn),
        never_worn_value=round(
            sum(item.purchase_price or 0 for item in never_worn), 2
        ),
        duplicates=duplicates,
        overrepresented=overrepresented,
        suggestions=suggestions,
    )


__all__ = [
    "CATEGORY_FAMILIES",
    "NEUTRAL_COLORS",
    "_NAMED_COLORS",
    "Capsule",
    "CapsulePiece",
    "ClosetAudit",
    "ColorPalette",
    "DuplicateGroup",
    "build_capsule",
    "closet_audit",
    "color_palette",
]
