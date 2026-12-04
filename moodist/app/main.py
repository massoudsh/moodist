"""Moodist — FastAPI MVP دستیار تصمیم خرید لباس.

اجرا: uvicorn app.main:app --reload --app-dir moodist
"""

import os
import secrets
import uuid
from datetime import date, timedelta
from io import BytesIO

from fastapi import Depends, FastAPI, File, Form, HTTPException, Query, UploadFile
from sqlalchemy import func
from PIL import Image, UnidentifiedImageError
from sqlalchemy.orm import Session

from app import config
from app.database import Base, engine, get_db
from app.matcher import decide
from app.models import (
    Follow,
    OutfitShare,
    OutfitVote,
    PurchaseHistory,
    ProductQuery,
    Recommendation,
    SavedOutfit,
    TasteProfile,
    User,
    WardrobeItem,
    WishlistItem,
)
from app.schemas import (
    ITEM_SEASON,
    CalendarOut,
    CapsuleOut,
    ClosetAuditOut,
    ColorPaletteOut,
    CalendarDayOut,
    FeedEntryOut,
    FollowIn,
    ProductRecommendationsOut,
    ShareOutfitIn,
    ShareOut,
    SharedOutfitOut,
    VoteIn,
    VoteOut,
    ScheduleOutfitIn,
    WishlistFromProductIn,
    WishlistItemIn,
    WishlistItemOut,
    WishlistItemUpdateIn,
    OCCASION,
    SEASON,
    OutfitOut,
    PackingPlanOut,
    PurchaseDecisionIn,
    RecommendationOut,
    SavedOutfitIn,
    SavedOutfitOut,
    StyleQuestionIn,
    TasteProfileIn,
    TasteProfileOut,
    UserCreate,
    UserOut,
    WardrobeAnalysisOut,
    WardrobeItemOut,
    WardrobeItemUpdateIn,
    WardrobeItemWearIn,
    WearStatsOut,
)
from app.planning import build_capsule, closet_audit, color_palette
from app.styling import (
    analyze_wardrobe,
    packing_plan,
    shopping_guidance,
    suggest_outfits,
)
from app.assistant import ask_stylist
from app.catalog import load_catalog, recommend_products
from app.vision import HeuristicVisionAnalyzer, build_vision_analyzer
from app.wear import wardrobe_stats
from app.weather import weather_for
from backend.competitors import get_competitor_report, get_iran_competitor_report
from backend.pages import get_page, page_list

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
STORAGE_DIR = config.LOCAL_STORAGE_DIR or os.path.join(BASE_DIR, "storage", "images")
os.makedirs(STORAGE_DIR, exist_ok=True)

if config.IS_PRODUCTION:
    config.validate_production_config()

Base.metadata.create_all(bind=engine)

app = FastAPI(title="Moodist API (MVP)")
vision_analyzer = build_vision_analyzer()

# در production نباید بی‌صدا روی تحلیل heuristic کار کنیم.
if config.IS_PRODUCTION and isinstance(vision_analyzer, HeuristicVisionAnalyzer):
    raise RuntimeError(
        "تحلیل تصویر heuristic در production مجاز نیست؛ MOODIST_VISION_PROVIDER=llm را تنظیم کنید"
    )


def _read_image(upload: UploadFile) -> tuple[bytes, str]:
    if upload.content_type not in config.ALLOWED_IMAGE_CONTENT_TYPES:
        raise HTTPException(415, "فرمت تصویر پشتیبانی نمی‌شود")

    data = upload.file.read(config.MAX_IMAGE_BYTES + 1)
    if not data:
        raise HTTPException(400, "تصویر خالی است")
    if len(data) > config.MAX_IMAGE_BYTES:
        raise HTTPException(413, "حجم تصویر بیش از حد مجاز است")

    try:
        with Image.open(BytesIO(data)) as image:
            image.verify()
        with Image.open(BytesIO(data)) as image:
            image_format = image.format
            width, height = image.size
    except (UnidentifiedImageError, OSError):
        raise HTTPException(400, "فایل تصویر معتبر نیست")

    if image_format not in config.ALLOWED_IMAGE_FORMATS:
        raise HTTPException(415, "فرمت تصویر پشتیبانی نمی‌شود")
    if width * height > config.MAX_IMAGE_PIXELS:
        raise HTTPException(413, "ابعاد تصویر بیش از حد مجاز است")
    return data, image_format.lower()


def _save_image(data: bytes, image_format: str) -> str:
    filename = f"{uuid.uuid4().hex}.{image_format}"
    path = os.path.join(STORAGE_DIR, filename)
    with open(path, "wb") as f:
        f.write(data)
    return path


@app.post("/users", response_model=UserOut)
def create_user(payload: UserCreate, db: Session = Depends(get_db)):
    if db.query(User).filter(User.email == payload.email).first():
        raise HTTPException(400, "این ایمیل قبلاً ثبت شده است")
    user = User(name=payload.name, email=payload.email)
    db.add(user)
    db.commit()
    db.refresh(user)
    return user


@app.post("/taste-profile", response_model=TasteProfileOut)
def upsert_taste_profile(payload: TasteProfileIn, db: Session = Depends(get_db)):
    user = db.get(User, payload.user_id)
    if not user:
        raise HTTPException(404, "کاربر پیدا نشد")

    profile = db.query(TasteProfile).filter(TasteProfile.user_id == payload.user_id).first()
    if profile is None:
        profile = TasteProfile(user_id=payload.user_id)
        db.add(profile)

    profile.preferred_colors = payload.preferred_colors
    profile.preferred_styles = payload.preferred_styles
    profile.budget_min = payload.budget_min
    profile.budget_max = payload.budget_max
    profile.size = payload.size
    db.commit()
    db.refresh(profile)
    return profile


@app.post("/wardrobe", response_model=WardrobeItemOut)
def add_wardrobe_item(
    user_id: int = Form(...),
    category: str = Form(...),
    image: UploadFile = File(...),
    season: ITEM_SEASON = Form("all"),
    purchase_price: float | None = Form(None),
    db: Session = Depends(get_db),
):
    user = db.get(User, user_id)
    if not user:
        raise HTTPException(404, "کاربر پیدا نشد")
    if purchase_price is not None and purchase_price < 0:
        raise HTTPException(422, "قیمت نمی‌تواند منفی باشد")

    data, image_format = _read_image(image)
    result = vision_analyzer.analyze(data, category_hint=category)
    image_path = _save_image(data, image_format)

    item = WardrobeItem(
        user_id=user_id,
        image_path=image_path,
        category=result.category,
        dominant_color=result.dominant_color,
        style=result.style,
        season=season,
        purchase_price=purchase_price,
    )
    db.add(item)
    db.commit()
    db.refresh(item)
    return item


@app.post("/analyze", response_model=RecommendationOut)
def analyze_product(
    user_id: int = Form(...),
    category: str = Form(...),
    image: UploadFile = File(...),
    price: float | None = Form(None),
    db: Session = Depends(get_db),
):
    """عکس لباس/محصول می‌گیرد، با کمد و سلیقهٔ کاربر مقایسه می‌کند و بخر/نخر برمی‌گرداند."""
    user = db.get(User, user_id)
    if not user:
        raise HTTPException(404, "کاربر پیدا نشد")

    data, image_format = _read_image(image)
    vision_result = vision_analyzer.analyze(data, category_hint=category)
    image_path = _save_image(data, image_format)

    query = ProductQuery(
        user_id=user_id,
        source_type="image",
        source_value=image_path,
        extracted_category=vision_result.category,
        extracted_color=vision_result.dominant_color,
        extracted_style=vision_result.style,
    )
    db.add(query)
    db.commit()
    db.refresh(query)

    wardrobe = db.query(WardrobeItem).filter(WardrobeItem.user_id == user_id).all()
    taste = db.query(TasteProfile).filter(TasteProfile.user_id == user_id).first()

    decision = decide(vision_result, wardrobe, taste, price=price)

    recommendation = Recommendation(
        product_query_id=query.id,
        verdict=decision.verdict,
        score=decision.score,
        reasons=decision.reasons,
    )
    db.add(recommendation)
    db.commit()
    db.refresh(recommendation)

    return RecommendationOut(
        product_query_id=query.id,
        verdict=recommendation.verdict,
        score=recommendation.score,
        reasons=recommendation.reasons,
        extracted_category=vision_result.category,
        extracted_color=vision_result.dominant_color,
        extracted_style=vision_result.style,
    )


@app.post("/purchase-history")
def record_purchase_decision(payload: PurchaseDecisionIn, db: Session = Depends(get_db)):
    query = db.get(ProductQuery, payload.product_query_id)
    if not query or query.user_id != payload.user_id:
        raise HTTPException(404, "درخواست تحلیل موردنظر پیدا نشد")

    history = PurchaseHistory(
        user_id=payload.user_id,
        product_query_id=payload.product_query_id,
        decision=payload.decision,
    )
    db.add(history)
    db.commit()
    return {"status": "ok"}


@app.get("/purchase-history/{user_id}")
def list_purchase_history(user_id: int, db: Session = Depends(get_db)):
    return (
        db.query(PurchaseHistory)
        .filter(PurchaseHistory.user_id == user_id)
        .order_by(PurchaseHistory.decided_at.desc())
        .all()
    )


def _user_wardrobe(
    db: Session, user_id: int, include_archived: bool = False
) -> list[WardrobeItem]:
    if not db.get(User, user_id):
        raise HTTPException(404, "کاربر پیدا نشد")
    query = db.query(WardrobeItem).filter(WardrobeItem.user_id == user_id)
    if not include_archived:
        query = query.filter(WardrobeItem.archived.is_(False))
    return query.all()


@app.get("/wardrobe/analysis/{user_id}", response_model=WardrobeAnalysisOut)
def wardrobe_analysis(user_id: int, db: Session = Depends(get_db)):
    return analyze_wardrobe(_user_wardrobe(db, user_id))


@app.get("/outfits/{user_id}", response_model=list[OutfitOut])
def outfits(
    user_id: int,
    occasion: OCCASION = "casual",
    season: SEASON | None = None,
    db: Session = Depends(get_db),
):
    return suggest_outfits(
        _user_wardrobe(db, user_id), occasion=occasion, season=season
    )


@app.get("/outfits/today/{user_id}")
def outfit_of_the_day(
    user_id: int,
    occasion: OCCASION = "casual",
    temperature_c: float | None = None,
    condition: str = "clear",
    db: Session = Depends(get_db),
):
    """پیشنهاد روز: ست متناسب با هوا و فصل."""
    wardrobe = _user_wardrobe(db, user_id)
    weather = weather_for(temperature_c=temperature_c, condition=condition)
    suggestions = suggest_outfits(
        wardrobe, occasion=occasion, limit=3, season=weather.season
    )
    return {
        "date": date.today().isoformat(),
        "weather": {
            "season": weather.season,
            "temperature_c": weather.temperature_c,
            "condition": weather.condition,
            "advice": weather.advice,
        },
        "outfits": suggestions,
    }


@app.get("/packing-plan/{user_id}", response_model=PackingPlanOut)
def get_packing_plan(
    user_id: int,
    days: int = 3,
    season: SEASON | None = None,
    db: Session = Depends(get_db),
):
    wardrobe = _user_wardrobe(db, user_id)
    plan = packing_plan(wardrobe, days=days, season=season)
    return PackingPlanOut(
        days=plan.days,
        season=plan.season,
        items=plan.items,
        missing_categories=plan.missing_categories,
        notes=plan.notes,
    )


@app.post("/style-advice")
def ask_style(payload: StyleQuestionIn, db: Session = Depends(get_db)):
    wardrobe = _user_wardrobe(db, payload.user_id)
    result = ask_stylist(wardrobe, payload.question)
    return {"answer": result.answer, "source": result.source}


@app.get("/shopping-guidance/{user_id}")
def get_shopping_guidance(user_id: int, db: Session = Depends(get_db)):
    return {"suggestions": shopping_guidance(_user_wardrobe(db, user_id))}


@app.patch("/wardrobe/{item_id}", response_model=WardrobeItemOut)
def update_wardrobe_item(
    item_id: int, payload: WardrobeItemUpdateIn, db: Session = Depends(get_db)
):
    item = db.get(WardrobeItem, item_id)
    if not item:
        raise HTTPException(404, "آیتم کمد پیدا نشد")
    if payload.purchase_price is not None and payload.purchase_price < 0:
        raise HTTPException(422, "قیمت نمی‌تواند منفی باشد")

    for field in ("category", "style", "season", "purchase_price"):
        value = getattr(payload, field)
        if value is not None:
            setattr(item, field, value)
    db.commit()
    db.refresh(item)
    return item


@app.delete("/wardrobe/{item_id}")
def archive_wardrobe_item(item_id: int, db: Session = Depends(get_db)):
    """آیتم را بایگانی می‌کند (حذف نرم) تا تاریخچه و آمار از دست نرود."""
    item = db.get(WardrobeItem, item_id)
    if not item:
        raise HTTPException(404, "آیتم کمد پیدا نشد")
    item.archived = True
    db.commit()
    return {"status": "archived"}


@app.post("/wardrobe/{item_id}/wear", response_model=WardrobeItemOut)
def record_wear(
    item_id: int, payload: WardrobeItemWearIn, db: Session = Depends(get_db)
):
    item = db.get(WardrobeItem, item_id)
    if not item:
        raise HTTPException(404, "آیتم کمد پیدا نشد")
    item.times_worn = (item.times_worn or 0) + payload.times
    db.commit()
    db.refresh(item)
    return item


@app.get("/wardrobe/stats/{user_id}", response_model=WearStatsOut)
def get_wear_stats(user_id: int, db: Session = Depends(get_db)):
    return wardrobe_stats(_user_wardrobe(db, user_id, include_archived=True))


@app.post("/outfits/saved", response_model=SavedOutfitOut)
def save_outfit(payload: SavedOutfitIn, db: Session = Depends(get_db)):
    if not db.get(User, payload.user_id):
        raise HTTPException(404, "کاربر پیدا نشد")

    owned = {
        item.id
        for item in db.query(WardrobeItem)
        .filter(
            WardrobeItem.user_id == payload.user_id,
            WardrobeItem.id.in_(payload.item_ids),
        )
        .all()
    }
    unknown = sorted(set(payload.item_ids) - owned)
    if unknown:
        raise HTTPException(404, f"آیتم کمد پیدا نشد: {unknown}")

    outfit = SavedOutfit(
        user_id=payload.user_id,
        name=payload.name,
        occasion=payload.occasion,
        item_ids=payload.item_ids,
        planned_for=payload.planned_for,
    )
    db.add(outfit)
    db.commit()
    db.refresh(outfit)
    return outfit


@app.get("/outfits/saved/{user_id}", response_model=list[SavedOutfitOut])
def list_saved_outfits(user_id: int, db: Session = Depends(get_db)):
    if not db.get(User, user_id):
        raise HTTPException(404, "کاربر پیدا نشد")
    return (
        db.query(SavedOutfit)
        .filter(SavedOutfit.user_id == user_id)
        .order_by(SavedOutfit.created_at.desc())
        .all()
    )


@app.delete("/outfits/saved/{outfit_id}")
def delete_saved_outfit(outfit_id: int, db: Session = Depends(get_db)):
    outfit = db.get(SavedOutfit, outfit_id)
    if not outfit:
        raise HTTPException(404, "ست ذخیره‌شده پیدا نشد")
    db.delete(outfit)
    db.commit()
    return {"status": "deleted"}


@app.get("/capsule/{user_id}", response_model=CapsuleOut)
def get_capsule(
    user_id: int,
    season: SEASON | None = None,
    size: int = Query(default=12, ge=6, le=30),
    db: Session = Depends(get_db),
):
    """کپسول فصلی: چند قطعه که بیشترین ترکیب را می‌سازند."""
    capsule = build_capsule(_user_wardrobe(db, user_id), season=season, size=size)
    return CapsuleOut(
        season=capsule.season,
        size=capsule.size,
        pieces=[
            {
                "id": piece.item.id,
                "category": piece.item.category,
                "dominant_color": piece.item.dominant_color,
                "role": piece.role,
            }
            for piece in capsule.pieces
        ],
        missing_families=capsule.missing_families,
        combinations=capsule.combinations,
        notes=capsule.notes,
    )


@app.get("/color-analysis/{user_id}", response_model=ColorPaletteOut)
def get_color_analysis(user_id: int, db: Session = Depends(get_db)):
    palette = color_palette(_user_wardrobe(db, user_id))
    return ColorPaletteOut(
        total_items=palette.total_items,
        coverage=palette.coverage,
        dominant=palette.dominant,
        neutrals=palette.neutrals,
        accents=palette.accents,
        missing_roles=palette.missing_roles,
        recommendations=palette.recommendations,
    )


@app.get("/wardrobe/audit/{user_id}", response_model=ClosetAuditOut)
def get_closet_audit(user_id: int, db: Session = Depends(get_db)):
    audit = closet_audit(_user_wardrobe(db, user_id, include_archived=True))
    return ClosetAuditOut(
        total_items=audit.total_items,
        active_items=audit.active_items,
        archived_items=audit.archived_items,
        never_worn_count=audit.never_worn_count,
        never_worn_value=audit.never_worn_value,
        duplicates=[
            {
                "category": group.category,
                "dominant_color": group.dominant_color,
                "item_ids": group.item_ids,
            }
            for group in audit.duplicates
        ],
        overrepresented=[
            {"family": family, "count": count}
            for family, count in audit.overrepresented
        ],
        suggestions=audit.suggestions,
    )


def _wishlist_out(item: WishlistItem, drop: float | None = None) -> WishlistItemOut:
    percent = (
        round(drop / (item.current_price + drop) * 100, 1)
        if drop and item.current_price is not None and (item.current_price + drop) > 0
        else None
    )
    return WishlistItemOut(
        id=item.id,
        user_id=item.user_id,
        title=item.title,
        url=item.url,
        category=item.category,
        target_price=item.target_price,
        current_price=item.current_price,
        created_at=item.created_at,
        updated_at=item.updated_at,
        price_drop=drop,
        price_drop_percent=percent,
        below_target=(
            item.target_price is not None
            and item.current_price is not None
            and item.current_price <= item.target_price
        ),
    )


@app.post("/wishlist", response_model=WishlistItemOut)
def add_wishlist_item(payload: WishlistItemIn, db: Session = Depends(get_db)):
    if not db.get(User, payload.user_id):
        raise HTTPException(404, "کاربر پیدا نشد")
    item = WishlistItem(**payload.model_dump())
    db.add(item)
    db.commit()
    db.refresh(item)
    return _wishlist_out(item)


@app.get("/wishlist/{user_id}", response_model=list[WishlistItemOut])
def list_wishlist(user_id: int, db: Session = Depends(get_db)):
    if not db.get(User, user_id):
        raise HTTPException(404, "کاربر پیدا نشد")
    items = (
        db.query(WishlistItem)
        .filter(WishlistItem.user_id == user_id)
        .order_by(WishlistItem.created_at.desc())
        .all()
    )
    return [_wishlist_out(item) for item in items]


@app.patch("/wishlist/{item_id}", response_model=WishlistItemOut)
def update_wishlist_item(
    item_id: int, payload: WishlistItemUpdateIn, db: Session = Depends(get_db)
):
    item = db.get(WishlistItem, item_id)
    if not item:
        raise HTTPException(404, "آیتم لیست خرید پیدا نشد")

    drop = None
    if payload.current_price is not None and item.current_price is not None:
        if payload.current_price < item.current_price:
            drop = round(item.current_price - payload.current_price, 2)

    for field in ("title", "url", "category", "target_price", "current_price"):
        value = getattr(payload, field)
        if value is not None:
            setattr(item, field, value)
    db.commit()
    db.refresh(item)
    return _wishlist_out(item, drop=drop)


@app.delete("/wishlist/{item_id}")
def delete_wishlist_item(item_id: int, db: Session = Depends(get_db)):
    item = db.get(WishlistItem, item_id)
    if not item:
        raise HTTPException(404, "آیتم لیست خرید پیدا نشد")
    db.delete(item)
    db.commit()
    return {"status": "deleted"}


@app.patch("/outfits/saved/{outfit_id}/schedule", response_model=SavedOutfitOut)
def schedule_outfit(
    outfit_id: int, payload: ScheduleOutfitIn, db: Session = Depends(get_db)
):
    outfit = db.get(SavedOutfit, outfit_id)
    if not outfit:
        raise HTTPException(404, "ست ذخیره‌شده پیدا نشد")
    outfit.planned_for = payload.planned_for
    db.commit()
    db.refresh(outfit)
    return outfit


@app.get("/calendar/{user_id}", response_model=CalendarOut)
def get_calendar(
    user_id: int,
    start: date | None = None,
    end: date | None = None,
    db: Session = Depends(get_db),
):
    """تقویم ست‌ها: ست‌های برنامه‌ریزی‌شده در بازهٔ تاریخ."""
    if not db.get(User, user_id):
        raise HTTPException(404, "کاربر پیدا نشد")
    start = start or date.today()
    end = end or (start + timedelta(days=13))
    if end < start:
        raise HTTPException(422, "تاریخ پایان نمی‌تواند قبل از شروع باشد")
    if (end - start).days > 366:
        raise HTTPException(422, "بازهٔ تقویم حداکثر یک سال است")

    outfits = (
        db.query(SavedOutfit)
        .filter(SavedOutfit.user_id == user_id)
        .order_by(SavedOutfit.planned_for.asc())
        .all()
    )
    by_day: dict[str, list[SavedOutfit]] = {}
    unscheduled = 0
    for outfit in outfits:
        if outfit.planned_for is None:
            unscheduled += 1
            continue
        day = outfit.planned_for.date()
        if start <= day <= end:
            by_day.setdefault(day.isoformat(), []).append(outfit)

    days = [
        CalendarDayOut(date=(start + timedelta(days=offset)).isoformat(),
                       outfits=by_day.get((start + timedelta(days=offset)).isoformat(), []))
        for offset in range((end - start).days + 1)
    ]
    return CalendarOut(
        start=start.isoformat(),
        end=end.isoformat(),
        days=days,
        unscheduled_count=unscheduled,
    )


CATALOG_NOTE = (
    "دادهٔ نمونه برای توسعه است؛ برای production یک StoreAdapter واقعی وصل کنید"
)


@app.get("/recommendations/products/{user_id}", response_model=ProductRecommendationsOut)
def recommend_catalog_products(
    user_id: int,
    limit: int = Query(default=10, ge=1, le=30),
    db: Session = Depends(get_db),
):
    """پیشنهاد محصول واقعی بر پایهٔ شکاف کمد و بودجهٔ کاربر."""
    wardrobe = _user_wardrobe(db, user_id)
    taste = db.query(TasteProfile).filter(TasteProfile.user_id == user_id).first()
    suggestions = recommend_products(wardrobe, taste, limit=limit)
    return ProductRecommendationsOut(
        user_id=user_id,
        count=len(suggestions),
        catalog_note=CATALOG_NOTE,
        products=[
            {
                "id": suggestion.product.id,
                "title": suggestion.product.title,
                "store": suggestion.product.store,
                "url": suggestion.product.url,
                "price": suggestion.product.price,
                "category": suggestion.product.category,
                "color": suggestion.product.color,
                "style": suggestion.product.style,
                "season": suggestion.product.season,
                "in_stock": suggestion.product.in_stock,
                "reason": suggestion.reason,
                "score": suggestion.score,
            }
            for suggestion in suggestions
        ],
    )


@app.get("/catalog/search")
def search_catalog(
    category: str | None = None,
    max_price: float | None = Query(default=None, ge=0),
    season: SEASON | None = None,
    limit: int = Query(default=20, ge=1, le=50),
):
    adapter = load_catalog()
    products = adapter.search(
        categories={category} if category else None,
        max_price=max_price,
        season=season,
        limit=limit,
    )
    return {
        "catalog_note": CATALOG_NOTE,
        "count": len(products),
        "products": [product.__dict__ for product in products],
    }


@app.post("/wishlist/from-product/{product_id}", response_model=WishlistItemOut)
def add_product_to_wishlist(
    product_id: str, payload: WishlistFromProductIn, db: Session = Depends(get_db)
):
    """محصول کاتالوگ را مستقیم به لیست خرید با ردیابی قیمت اضافه می‌کند."""
    if not db.get(User, payload.user_id):
        raise HTTPException(404, "کاربر پیدا نشد")
    product = next(
        (row for row in load_catalog().search(limit=500) if row.id == product_id), None
    )
    if product is None:
        raise HTTPException(404, "محصول در کاتالوگ پیدا نشد")

    item = WishlistItem(
        user_id=payload.user_id,
        title=product.title,
        url=product.url,
        category=product.category,
        target_price=payload.target_price,
        current_price=product.price,
    )
    db.add(item)
    db.commit()
    db.refresh(item)
    return _wishlist_out(item)


def _share_payload(
    db: Session, share: OutfitShare, outfit: SavedOutfit, owner: User | None
) -> dict:
    ids = list(outfit.item_ids or [])
    items = (
        db.query(WardrobeItem).filter(WardrobeItem.id.in_(ids)).all() if ids else []
    )
    vote_count = (
        db.query(func.count(OutfitVote.id))
        .filter(OutfitVote.share_id == share.id)
        .scalar()
        or 0
    )
    return {
        "token": share.token,
        "name": outfit.name,
        "occasion": outfit.occasion,
        "owner_name": (owner.name if owner else "کاربر"),
        "items": [
            {"category": item.category, "dominant_color": item.dominant_color}
            for item in items
        ],
        "vote_count": int(vote_count),
        "created_at": share.created_at,
    }


@app.post("/outfits/saved/{outfit_id}/share", response_model=ShareOut)
def share_outfit(
    outfit_id: int, payload: ShareOutfitIn, db: Session = Depends(get_db)
):
    outfit = db.get(SavedOutfit, outfit_id)
    if not outfit or outfit.user_id != payload.user_id:
        raise HTTPException(404, "ست ذخیره‌شده پیدا نشد")

    share = (
        db.query(OutfitShare)
        .filter(OutfitShare.outfit_id == outfit_id, OutfitShare.is_active.is_(True))
        .first()
    )
    if share is None:
        share = OutfitShare(
            outfit_id=outfit_id,
            owner_id=payload.user_id,
            token=secrets.token_urlsafe(16),
        )
        db.add(share)
        db.commit()
        db.refresh(share)
    return ShareOut(
        token=share.token,
        path=f"/shared/{share.token}",
        outfit_id=outfit_id,
        is_active=share.is_active,
    )


@app.delete("/outfits/saved/{outfit_id}/share")
def revoke_share(
    outfit_id: int, user_id: int = Query(...), db: Session = Depends(get_db)
):
    outfit = db.get(SavedOutfit, outfit_id)
    if not outfit or outfit.user_id != user_id:
        raise HTTPException(404, "ست ذخیره‌شده پیدا نشد")
    share = (
        db.query(OutfitShare)
        .filter(OutfitShare.outfit_id == outfit_id, OutfitShare.is_active.is_(True))
        .first()
    )
    if share is None:
        raise HTTPException(404, "این ست اشتراک‌گذاری نشده است")
    share.is_active = False
    db.commit()
    return {"status": "revoked"}


@app.get("/shared/{token}", response_model=SharedOutfitOut)
def view_shared_outfit(token: str, db: Session = Depends(get_db)):
    share = (
        db.query(OutfitShare)
        .filter(OutfitShare.token == token, OutfitShare.is_active.is_(True))
        .first()
    )
    if share is None:
        raise HTTPException(404, "ست اشتراک‌گذاری‌شده پیدا نشد")
    outfit = db.get(SavedOutfit, share.outfit_id)
    owner = db.get(User, share.owner_id)
    if outfit is None:
        raise HTTPException(404, "ست اشتراک‌گذاری‌شده پیدا نشد")
    return SharedOutfitOut(**_share_payload(db, share, outfit, owner))


@app.post("/shared/{token}/vote", response_model=VoteOut)
def vote_shared_outfit(token: str, payload: VoteIn, db: Session = Depends(get_db)):
    share = (
        db.query(OutfitShare)
        .filter(OutfitShare.token == token, OutfitShare.is_active.is_(True))
        .first()
    )
    if share is None:
        raise HTTPException(404, "ست اشتراک‌گذاری‌شده پیدا نشد")
    if not db.get(User, payload.user_id):
        raise HTTPException(404, "کاربر پیدا نشد")

    existing = (
        db.query(OutfitVote)
        .filter(
            OutfitVote.share_id == share.id, OutfitVote.voter_id == payload.user_id
        )
        .first()
    )
    if existing:
        db.delete(existing)
        voted = False
    else:
        db.add(OutfitVote(share_id=share.id, voter_id=payload.user_id))
        voted = True
    db.commit()

    count = (
        db.query(func.count(OutfitVote.id))
        .filter(OutfitVote.share_id == share.id)
        .scalar()
        or 0
    )
    return VoteOut(token=token, voted=voted, vote_count=int(count))


@app.post("/social/follow")
def follow_user(payload: FollowIn, db: Session = Depends(get_db)):
    if payload.follower_id == payload.followee_id:
        raise HTTPException(422, "کاربر نمی‌تواند خودش را دنبال کند")
    if not db.get(User, payload.follower_id) or not db.get(User, payload.followee_id):
        raise HTTPException(404, "کاربر پیدا نشد")

    exists = (
        db.query(Follow)
        .filter(
            Follow.follower_id == payload.follower_id,
            Follow.followee_id == payload.followee_id,
        )
        .first()
    )
    if exists is None:
        db.add(
            Follow(follower_id=payload.follower_id, followee_id=payload.followee_id)
        )
        db.commit()
    return {"status": "following"}


@app.delete("/social/follow")
def unfollow_user(
    follower_id: int = Query(...),
    followee_id: int = Query(...),
    db: Session = Depends(get_db),
):
    follow = (
        db.query(Follow)
        .filter(
            Follow.follower_id == follower_id, Follow.followee_id == followee_id
        )
        .first()
    )
    if follow is None:
        raise HTTPException(404, "این رابطهٔ دنبال‌کردن وجود ندارد")
    db.delete(follow)
    db.commit()
    return {"status": "unfollowed"}


@app.get("/social/feed/{user_id}", response_model=list[FeedEntryOut])
def social_feed(
    user_id: int,
    limit: int = Query(default=20, ge=1, le=50),
    db: Session = Depends(get_db),
):
    """ست‌های اشتراک‌گذاری‌شدهٔ کاربرانی که دنبال می‌کنی."""
    if not db.get(User, user_id):
        raise HTTPException(404, "کاربر پیدا نشد")
    followee_ids = [
        row.followee_id
        for row in db.query(Follow).filter(Follow.follower_id == user_id).all()
    ]
    if not followee_ids:
        return []

    shares = (
        db.query(OutfitShare)
        .filter(
            OutfitShare.owner_id.in_(followee_ids),
            OutfitShare.is_active.is_(True),
        )
        .order_by(OutfitShare.created_at.desc())
        .limit(limit)
        .all()
    )
    feed: list[FeedEntryOut] = []
    for share in shares:
        outfit = db.get(SavedOutfit, share.outfit_id)
        if outfit is None:
            continue
        owner = db.get(User, share.owner_id)
        feed.append(FeedEntryOut(**_share_payload(db, share, outfit, owner)))
    return feed


@app.get("/health")
def health():
    return {"status": "ok"}


@app.get("/pages")
def list_pages():
    return {"pages": page_list()}


@app.get("/pages/{slug}")
def page_definition(slug: str):
    page = get_page(slug)
    if page is None:
        raise HTTPException(404, "صفحه پیدا نشد")
    return page


@app.get("/competitors/iran")
def iran_competitor_report():
    return get_iran_competitor_report()


@app.get("/competitors/market")
def market_competitor_report():
    """پنج رقیب ایرانی و پنج رقیب بین‌المللی به‌همراه قابلیت‌های پیاده‌شده."""
    return get_competitor_report()
