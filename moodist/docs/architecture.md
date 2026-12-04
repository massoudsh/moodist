# معماری — Moodist

## استک انتخابی
| لایه | انتخاب | دلیل |
|---|---|---|
| Backend framework | **FastAPI** (Python) | async، مناسب فراخوانی مدل AI، اسکیمای خودکار با Pydantic، سریع برای پروتوتایپ |
| DB | **SQLite** در MVP → **PostgreSQL** در production | SQLite صفر-کانفیگ برای پروتوتایپ؛ مدل رابطه‌ای مناسب دادهٔ ساختاریافته (کمد/سلیقه/تاریخچه) |
| ORM | SQLAlchemy 2.x | استاندارد پایتون، مسیر ساده به PostgreSQL در آینده |
| ذخیرهٔ تصویر | MVP: دیسک محلی (`storage/images/`) → Production: S3-compatible (MinIO/S3) | برای پروتوتایپ نیازی به سرویس خارجی نیست؛ مسیر مهاجرت به object storage روشن است |
| مدل چندوجهی (Vision) | Interface قابل‌تعویض (`VisionAnalyzer`) — MVP: پیاده‌سازی heuristic (رنگ غالب با Pillow)، Production: مدل VLM واقعی (مثل یک مدل چندوجهی چت/تصویر) پشت همان interface | جداسازی منطق تجاری از ارائه‌دهندهٔ مدل؛ در سندباکس فعلی تماس شبکه‌ای به مدل خارجی انجام نمی‌شود |

## مدل داده (کامل)

```
User
  id (PK)
  name
  email (unique)
  created_at

TasteProfile
  id (PK)
  user_id (FK -> User.id)
  preferred_colors   (JSON: ["black", "beige", ...])
  preferred_styles   (JSON: ["casual", "minimal", ...])
  budget_min
  budget_max
  size               (string, مثل "M")

WardrobeItem
  id (PK)
  user_id (FK -> User.id)
  image_path
  category      (مثل "shirt", "pants", "jacket")
  dominant_color
  style          (nullable)
  created_at

ProductQuery
  id (PK)
  user_id (FK -> User.id)
  source_type     ("image" | "url")
  source_value    (مسیر فایل آپلودی یا URL)
  extracted_category
  extracted_color
  extracted_style (nullable)
  created_at

Recommendation
  id (PK)
  product_query_id (FK -> ProductQuery.id)
  verdict          ("buy" | "dont_buy")
  score            (float 0..1)
  reasons          (JSON: ["..."])
  created_at

PurchaseHistory
  id (PK)
  user_id (FK -> User.id)
  product_query_id (FK -> ProductQuery.id)
  decision        ("bought" | "skipped")
  decided_at
```

روابط: `User 1—N TasteProfile(1)`, `User 1—N WardrobeItem`, `User 1—N ProductQuery`,
`ProductQuery 1—1 Recommendation`, `User 1—N PurchaseHistory`.

## جریان تحلیل (Analyze Flow)
```
POST /analyze  { user_id, image (upload) یا product_url }
   │
   ├─ 1. اگر url → (فاز بعد) fetch صفحه و استخراج عکس محصول
   │    اگر image → ذخیرهٔ فایل در storage/images/
   │
   ├─ 2. VisionAnalyzer.analyze(image) → { category, dominant_color, style }
   │        (MVP: heuristic رنگ‌غالب با Pillow؛ Production: VLM واقعی)
   │
   ├─ 3. Matcher:
   │      - wardrobe_similarity: چند آیتم مشابه (رنگ+دسته) در کمد وجود دارد؟
   │      - taste_fit: رنگ/سبک در preferred_colors/styles کاربر هست؟
   │      - budget_fit: (اگر قیمت موجود بود) داخل بودجه هست؟
   │      → score نهایی + لیست reasons
   │
   └─ 4. ذخیرهٔ ProductQuery + Recommendation → پاسخ به کاربر
```

## چرا این معماری برای MVP کافی است
- بدون وابستگی به سرویس خارجی قابل اجرا و تست است (heuristic رنگ به‌جای فراخوانی واقعی VLM).
- `VisionAnalyzer` به‌صورت interface طراحی شده — جایگزینی با یک مدل چندوجهی واقعی فقط نیازمند
  پیاده‌سازی یک کلاس جدید است، بدون تغییر در API یا مدل داده.
- مسیر مهاجرت SQLite→PostgreSQL و local-disk→S3 صرفاً تغییر connection/adapter است، نه ری‌رایت.

## ساختار پوشه‌ها
```
moodist/
  backend/           قرارداد صفحه‌ها و گزارش رقبا
  frontend/          محل کلاینت وب آینده
  db/migrations/     محل مهاجرت‌های دیتابیس
  docs/
    prd.md            سند محصول
    architecture.md   همین سند
  app/                API FastAPI و منطق دامنه
    main.py           endpointهای API و صفحه‌ها
    database.py       اتصال SQLite/PostgreSQL و session
    models.py         مدل‌های SQLAlchemy
    schemas.py        اسکیمای Pydantic
    styling.py        تحلیل کمد، پیشنهاد ست و فهرست سفر
    planning.py       کپسول فصلی، پالت رنگ و ممیزی کمد
    llm.py            کلاینت مدل زبانی/چندوجهی (OpenAI-compatible)
    assistant.py      استایلیست گفت‌وگومحور با fallback قاعده‌محور
    catalog.py        لایهٔ StoreAdapter و پیشنهاد محصول
    data/catalog.json کاتالوگ نمونهٔ توسعه
    weather.py        فصل و آب‌وهوا برای پیشنهاد روز
    wear.py           هزینهٔ هر بار استفاده و آمار پوشیدن
    vision.py         VisionAnalyzer
    matcher.py        منطق امتیازدهی بخر/نخر
  tests/              تست‌های end-to-end
```

## قرارداد صفحه‌ها و پایش رقبا
- `GET /pages` فهرست صفحه‌های محصول و actionهای هر صفحه را برمی‌گرداند.
- `GET /pages/{slug}` قرارداد یک صفحه را برمی‌گرداند.
- `GET /competitors/iran` آخرین snapshot پنج رقیب ایرانی و پاسخ پیشنهادی مودیست را برمی‌گرداند.
- گزارش رقیب از منابع عمومی تهیه شده و برای تحلیل دوهفته‌ای باید با منابع جدید بازبینی شود.

## اجرا با Docker
- `Dockerfile` ایمیج API را با کاربر غیر-root و healthcheck روی `/health` می‌سازد.
- `docker-compose.yml` سرویس `api` و PostgreSQL (`db`) را بالا می‌آورد؛ دادهٔ دیتابیس و تصاویر در volume پایدار می‌مانند.
- متغیرهای محیطی از `.env` خوانده می‌شوند؛ نمونه در `.env.example` است.
- `GET /health` برای liveness/readiness استفاده می‌شود.
- بیلد ایمیج باید روی سرور SSH انجام شود، نه داخل کانتینر توسعه.

## قابلیت‌های افزوده‌شده از تحلیل رقبا (۲۰۲۶-۱۱-۲۴)
پنج قابلیت مشترک میان رقبای ایرانی (جالباسی، چی‌بپوشم، MiriYou، Doku، ModAI) و
بین‌المللی (Whering, Acloset, Stylebook, Cladwell, Alta) پیاده شد:

| قابلیت | Endpoint |
|---|---|
| فصل‌بندی کمد و پیشنهاد روز بر پایهٔ آب‌وهوا | `GET /outfits/today/{user_id}` |
| ردیابی پوشیدن و هزینهٔ هر بار استفاده | `POST /wardrobe/{item_id}/wear`، `GET /wardrobe/stats/{user_id}` |
| فهرست بسته‌بندی سفر | `GET /packing-plan/{user_id}` |
| ذخیره و برنامه‌ریزی ست | `POST /outfits/saved`، `GET /outfits/saved/{user_id}`، `DELETE /outfits/saved/{outfit_id}` |
| ویرایش/بایگانی آیتم و قیمت خرید | `PATCH /wardrobe/{item_id}`، `DELETE /wardrobe/{item_id}` |

گزارش کامل رقبا و نگاشت قابلیت‌ها: `GET /competitors/market`.

### تغییر مدل داده
- `WardrobeItem`: `season` (پیش‌فرض `all`)، `purchase_price`، `times_worn`، `archived` (حذف نرم)
- `SavedOutfit` (جدید): `user_id`، `name`، `occasion`، `item_ids`، `planned_for`، `created_at`

## دور دوم تحلیل رقبا (۲۰۲۶-۱۲-۰۱)
پنج قابلیت دیگر که میان رقبای ایرانی (جالباسی، چی‌بپوشم، MiriYou، ModAI) و
بین‌المللی (Whering, Acloset, Indyx, Stylebook, Cladwell) مشترک بود:

| قابلیت | Endpoint |
|---|---|
| تقویم و برنامه‌ریزی ست | `PATCH /outfits/saved/{outfit_id}/schedule`، `GET /calendar/{user_id}` |
| کپسول فصلی | `GET /capsule/{user_id}?season=&size=` |
| تحلیل پالت رنگ کمد | `GET /color-analysis/{user_id}` |
| لیست خرید با هشدار کاهش قیمت | `POST /wishlist`، `PATCH /wishlist/{item_id}`، `GET /wishlist/{user_id}`، `DELETE /wishlist/{item_id}` |
| ممیزی کمد و پیشنهاد حذف/فروش | `GET /wardrobe/audit/{user_id}` |

### تغییر مدل داده
- `WishlistItem` (جدید): `title`، `url`، `category`، `target_price`، `current_price`، `created_at`، `updated_at`
- `SavedOutfit.planned_for` اکنون از طریق endpoint برنامه‌ریزی مقدار می‌گیرد.

## دور سوم: بستن شکاف‌های اصلی رقابتی (۲۰۲۶-۱۲-۰۴)

| قابلیت | Endpoint | جایگزین چه بود |
|---|---|---|
| تحلیل واقعی تصویر با مدل چندوجهی | `POST /analyze` | heuristic رنگ غالب |
| استایلیست گفت‌وگومحور | `POST /style-advice` | تطبیق کلیدواژه |
| پیشنهاد محصول بر پایهٔ شکاف کمد | `GET /recommendations/products/{user_id}` | متن بدون محصول |
| جست‌وجوی کاتالوگ | `GET /catalog/search` | — |
| افزودن محصول کاتالوگ به لیست خرید | `POST /wishlist/from-product/{product_id}` | — |
| اشتراک‌گذاری ست با توکن | `POST /outfits/saved/{id}/share`، `GET /shared/{token}` | — |
| رأی‌گیری روی ست | `POST /shared/{token}/vote` | — |
| دنبال‌کردن و فید | `POST/DELETE /social/follow`، `GET /social/feed/{user_id}` | — |

### پیکربندی مدل
- `MOODIST_VISION_PROVIDER=llm` + `MOODIST_LLM_API_URL`/`KEY`/`MODEL` تحلیل واقعی را فعال می‌کند.
- `MOODIST_VISION_FALLBACK=true` در خطای مدل به heuristic برمی‌گردد؛ در production باید `false` باشد.
- `build_vision_analyzer()` تنها نقطهٔ ساخت تحلیل‌گر است و startup در production با heuristic خطا می‌دهد.

### لایهٔ کاتالوگ
`StoreAdapter` یک Protocol است؛ `LocalCatalogAdapter` از `app/data/catalog.json` می‌خواند.
اتصال فروشگاه واقعی فقط نیازمند adapter جدید است، بدون تغییر endpointها.

### تغییر مدل داده
- `OutfitShare` (جدید): `outfit_id`، `owner_id`، `token` (یکتا)، `is_active`
- `OutfitVote` (جدید): `share_id`، `voter_id`، یکتایی زوج
- `Follow` (جدید): `follower_id`، `followee_id`، یکتایی زوج
