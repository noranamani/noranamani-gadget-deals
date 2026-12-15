"""Show the actual price snapshot date, including on a frozen static site.

No price changes, network access, analytics, credentials or storage.
"""
from datetime import datetime, timedelta, timezone
from html import escape
import re

MARKER = '<main class="main-content">'
NOTICE_ID = 'price-freshness-notice'
PRICE_INDEX = frozenset({
    "index.html", "categories.html", "comparisons.html", "deals.html",
    "price-drops.html", "product-selector.html",
})
JST = timezone(timedelta(hours=9))
SCRIPT = """(() => {
  'use strict';
  const notice = document.getElementById('price-freshness-notice');
  const stamp = document.getElementById('price-freshness-time');
  const status = document.getElementById('price-freshness-status');
  if (!notice || !stamp || !status) return;
  const collected = Date.parse(stamp.dateTime);
  function refresh() {
    const age = Date.now() - collected;
    let message;
    if (!Number.isFinite(age) || age < 0) {
      message = '端末の時刻または取得日時を確認できません。最新価格は販売ページでご確認ください。';
    } else if (age >= 24 * 60 * 60 * 1000) {
      message = '価格情報の取得から24時間以上経過しています。値下がり・特価候補も取得時点の参考情報です。';
    } else {
      message = '表示している価格は取得時点の情報であり、リアルタイムの価格ではありません。';
    }
    if (status.textContent !== message) status.textContent = message;
  }
  refresh();
  window.addEventListener('pageshow', refresh);
  document.addEventListener('visibilitychange', refresh);
  window.setInterval(refresh, 60 * 1000);
})();"""


def is_price_page(filename):
    return filename in PRICE_INDEX or bool(re.fullmatch(
        r"(?:category|comparison)-[a-z0-9-]+\.html", filename or ""))


def notice_markup(updated_at):
    try:
        dt = datetime.fromisoformat(str(updated_at).replace("Z", "+00:00"))
        if dt.tzinfo is None:
            raise ValueError("timezone missing")
        dt = dt.astimezone(JST)
        stamp = (f'<time id="price-freshness-time" datetime="{escape(dt.isoformat(), quote=True)}">'
                 f'{dt.strftime("%Y/%m/%d %H:%M")}（日本時間）</time>')
    except (ValueError, TypeError, OverflowError):
        stamp = '<span>取得日時未確認</span>'
    # The static wording is always visible, even with JavaScript disabled.
    # A stale snapshot remains browsable; purchase links and tools still work.
    return (
        '<aside id="price-freshness-notice" aria-label="価格情報の取得時点" '
        'style="margin:16px 0 0;padding:12px 16px;border:1px solid #e6c77d;'
        'border-radius:12px;background:#fff9ea;color:#66440c;font-size:.9rem">'
        '<p style="margin:0 0 4px"><strong>価格データ取得日時：</strong>' + stamp + '</p>'
        '<p id="price-freshness-status" style="margin:0">表示は取得時点の参考情報です。'
        '更新されていない場合は過去の情報となります。</p>'
        '<p style="margin:4px 0 0">購入前に販売ページで最新価格・在庫・セール条件を必ずご確認ください。</p>'
        '</aside><script>' + SCRIPT + '</script>'
    )


def decorate(markup, filename, updated_at):
    if not is_price_page(filename):
        return markup
    if markup.count(MARKER) != 1 or NOTICE_ID in markup:
        raise ValueError("PRICE_NOTICE_MARKUP_MISMATCH")
    return markup.replace(MARKER, MARKER + notice_markup(updated_at), 1)
