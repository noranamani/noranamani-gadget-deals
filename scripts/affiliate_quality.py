"""Read-only display quality gate for affiliate listings.

This is intentionally separate from the Windows collection and immutable price
history. Uncertain variants can be shown with warnings, but never ranked as
verified deals. API URLs are never built or modified here.
"""
from __future__ import annotations

import re
from unicodedata import normalize
from datetime import datetime, timezone, timedelta

from category_relevance import is_relevant

JST = timezone(timedelta(hours=9))
SIZE = re.compile(r"(?<![0-9.])([0-9]+(?:\.[0-9]+)?)\s*(gb|tb)(?![a-z0-9]|/s)", re.I)
WATTS = re.compile(r"(?<![0-9.])([0-9]{1,3}(?:\.[0-9]+)?)\s*w(?![a-z0-9])", re.I)
CAPACITY = re.compile(r"(?<![0-9.])([0-9]{3,6})\s*mah(?![a-z0-9])", re.I)
CHOICES = re.compile(r"容量選択|容量を選|タイプ選択|サイズ選択|選べる容量|各容量", re.I)
PROMOTION = re.compile(r"クーポン|セール|期間限定|本日限定|週末限定|ブラックフライデー|\d{1,2}/\d{1,2}\s*まで", re.I)


def variant_price_uncertain(item: dict) -> bool:
    """Multiple different specifications in a title do not prove a variant price."""
    category = str(item.get("categoryId") or "")
    title = normalize("NFKC", str(item.get("name") or "")).casefold()
    if category in ("microsd", "portable-ssd"):
        return bool(CHOICES.search(title) or len(set(SIZE.findall(title))) > 1)
    if category == "mobile-router":
        return bool(CHOICES.search(title) or (len(set(SIZE.findall(title))) > 1
                    and re.search("チャージ|プリペイド|ギガ付き|買い切り", title)))
    if category == "power-bank":
        return bool(CHOICES.search(title) or len(set(CAPACITY.findall(title))) > 1)
    if category in ("usb-charger", "car-charger"):
        return bool(CHOICES.search(title) or len(set(WATTS.findall(title))) > 1)
    return False


def _read_api_time(value) -> datetime | None:
    if value is None or str(value).strip() == "":
        return None
    try:
        # Rakuten Search API startTime/endTime are local listing timestamps.
        return datetime.strptime(str(value), "%Y-%m-%d %H:%M").replace(tzinfo=JST)
    except (TypeError, ValueError):
        raise ValueError("INVALID_LISTING_PERIOD") from None


def listing_period(item: dict, now: datetime) -> str:
    """Do not equate an API listing period with a guaranteed sale/coupon period."""
    if now.tzinfo is None:
        raise ValueError("NAIVE_CLOCK")
    try:
        start = _read_api_time(item.get("saleStart"))
        end = _read_api_time(item.get("saleEnd"))
    except ValueError:
        return "unverified"
    if start is not None and end is not None and end < start:
        return "unverified"
    clock = now.astimezone(JST)
    if start is not None and clock < start:
        return "upcoming"
    if end is not None and clock >= end:
        return "ended"
    return "active_or_unknown"


def displayable(item: dict) -> bool:
    """Conservative extra display-only category exclusions for ambiguous API titles.

    Never remove stored price observations or mutate the Windows collector:
    exclude a listing only when the title clearly describes a different product.
    """
    category = str(item.get("categoryId") or "")
    title = str(item.get("name") or "")
    if not is_relevant(category, title):
        return False
    normalized = normalize("NFKC", title).casefold()
    if category == "portable-ssd":
        accessory = re.search(r"(?:収納|キャリング|保護|専用)\s*ケース|ケース\s*(?:のみ|単品)|本体別売", normalized)
        bundle = re.search(r"ケース\s*(?:付属|付き|つき|同梱|セット)|(?:ssd|本体)\s*(?:付属|付き|同梱)", normalized)
        if accessory and not bundle:
            return False
    if category == "usb-c-hub":
        # Do not present a single conversion cable as a multi-port hub.
        cable = re.search(r"(?:ミラーリング|変換)\s*ケーブル", normalized)
        hub = re.search(r"ハブ|hub|ドック|ドッキング|dock|マルチポート|[2-9]\s*[- ]?in[- ]?1", normalized)
        if cable and not hub:
            return False
    if category == "wireless-charger":
        # Some merchants advertise an AC wall brick as "suitable for our Qi2
        # wireless charger".  Qi2 in the *reference* does not make this a
        # wireless charging pad. Preserve bundles that include a charger.
        header, sep, reference = title.partition("《")
        if (sep and re.search(r"ac(?:充電器|アダプタ[ー]?|アダプター)|コンセント充電器",
                              header, re.I)
                and not re.search(r"ワイヤレス充電|無線充電|qi2?|magsafe|マグセーフ",
                                  header, re.I)
                and re.search(r"当社.{0,90}(?:qi2?|ワイヤレス充電|magsafe)",
                              reference, re.I)):
            return False
    if category == "mobile-router":
        # A replacement shell or protective film is not a network device,
        # even if the title repeats "SIMフリールーター" as an SEO keyword.
        # Do not additionally hide explicit device bundles that pass the
        # existing collector filter; some other bundles are already excluded.
        if (re.search(r"専用.{0,55}(?:ケース|カバー|保護フィルム)", title, re.I)
                and not re.search(r"(?:ルーター|wi-?fi|端末)本体.{0,30}(?:付|付き|同梱|セット)",
                                  title, re.I)):
            return False
    return True


def recommendable(item: dict, now: datetime) -> bool:
    return (displayable(item) and not variant_price_uncertain(item)
            and listing_period(item, now) == "active_or_unknown")


def merchant_promotion_claim(item: dict) -> bool:
    return bool(PROMOTION.search(str(item.get("name") or "")))
