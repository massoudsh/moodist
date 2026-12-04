"""کاتالوگ فروشگاه و پیشنهاد محصول بر پایهٔ شکاف کمد.

این لایه عمداً از دیتابیس جدا است: ``StoreAdapter`` یک قرارداد است و پیاده‌سازی
فعلی (``LocalCatalogAdapter``) از فایل seed می‌خواند. اتصال به فروشگاه واقعی فقط
نیازمند یک adapter جدید است، بدون تغییر در endpointها.
"""

import json
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Protocol

from app.models import TasteProfile, WardrobeItem
from app.planning import color_palette
from app.styling import CATEGORY_FAMILIES, get_family

DATA_PATH = Path(__file__).parent / "data" / "catalog.json"


@dataclass(frozen=True)
class CatalogProduct:
    id: str
    title: str
    store: str
    url: str
    price: float
    category: str
    color: str
    style: str
    season: str
    in_stock: bool


@dataclass(frozen=True)
class ProductSuggestion:
    product: CatalogProduct
    reason: str
    score: float


class StoreAdapter(Protocol):
    def search(
        self,
        categories: set[str] | None = None,
        max_price: float | None = None,
        season: str | None = None,
        limit: int = 20,
    ) -> list[CatalogProduct]: ...


class LocalCatalogAdapter:
    """کاتالوگ seed برای توسعه و تست؛ در production با adapter فروشگاه جایگزین می‌شود."""

    def __init__(self, products: list[CatalogProduct]) -> None:
        self._products = products

    def search(
        self,
        categories: set[str] | None = None,
        max_price: float | None = None,
        season: str | None = None,
        limit: int = 20,
    ) -> list[CatalogProduct]:
        results = []
        for product in self._products:
            if categories is not None and product.category not in categories:
                continue
            if max_price is not None and product.price > max_price:
                continue
            if season is not None and product.season not in ("all", season):
                continue
            results.append(product)
        results.sort(key=lambda product: (not product.in_stock, product.price))
        return results[:limit]


@lru_cache(maxsize=1)
def load_catalog() -> LocalCatalogAdapter:
    payload = json.loads(DATA_PATH.read_text(encoding="utf-8"))
    products = [
        CatalogProduct(
            id=row["id"],
            title=row["title"],
            store=row["store"],
            url=row["url"],
            price=float(row["price"]),
            category=row["category"],
            color=row["color"],
            style=row["style"],
            season=row.get("season", "all"),
            in_stock=bool(row.get("in_stock", True)),
        )
        for row in payload["products"]
    ]
    return LocalCatalogAdapter(products)


def _gap_categories(wardrobe: list[WardrobeItem]) -> dict[str, str]:
    """دسته‌هایی که کمد در آن‌ها خالی است، همراه دلیل شکاف."""
    gaps: dict[str, str] = {}
    for family in CATEGORY_FAMILIES:
        present = any(
            get_family(item.category) == family
            for item in wardrobe
            if not item.archived
        )
        if present:
            continue
        for category in CATEGORY_FAMILIES[family]:
            gaps[category] = f"دستهٔ {family} در کمدت خالی است"
    return gaps


def recommend_products(
    wardrobe: list[WardrobeItem],
    taste: TasteProfile | None = None,
    limit: int = 10,
    adapter: StoreAdapter | None = None,
) -> list[ProductSuggestion]:
    adapter = adapter or load_catalog()
    limit = max(1, min(limit, 30))

    palette = color_palette(wardrobe)
    preferred_colors = set(palette.neutrals) | set(palette.dominant)
    if taste and taste.preferred_colors:
        preferred_colors |= {color.lower() for color in taste.preferred_colors}
    max_price = taste.budget_max if taste and taste.budget_max else None

    gaps = _gap_categories(wardrobe)
    gap_families = {
        family
        for family, categories in CATEGORY_FAMILIES.items()
        if any(category in gaps for category in categories)
    }
    candidates = adapter.search(
        categories=set(gaps) if gaps else None,
        max_price=max_price,
        limit=50,
    )
    if not candidates:
        # هیچ شکافی نبود: مکمل‌های هم‌رنگ با کمد پیشنهاد بده
        candidates = adapter.search(max_price=max_price, limit=50)

    suggestions: list[ProductSuggestion] = []
    for product in candidates:
        score = 0.0
        reasons: list[str] = []

        if product.category in gaps:
            score += 0.6
            reasons.append(gaps[product.category])
        elif get_family(product.category) in gap_families:
            score += 0.4
            reasons.append("این دسته در کمدت کم است")

        if product.color in preferred_colors:
            score += 0.25
            reasons.append(f"رنگ {product.color} با پالت کمدت هم‌خوان است")

        if max_price is not None:
            score += 0.15
            reasons.append("داخل بودجهٔ تعیین‌شدهٔ توست")

        if product.in_stock:
            score += 0.05
        else:
            reasons.append("فعلاً ناموجود است")

        if not reasons:
            reasons.append("مکمل کمد فعلی‌ات")
        suggestions.append(
            ProductSuggestion(
                product=product, reason="؛ ".join(reasons), score=round(score, 2)
            )
        )

    suggestions.sort(key=lambda item: (-item.score, item.product.price))
    return suggestions[:limit]
