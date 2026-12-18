"""Cloudflare-only Rakuten campaign slot; preserve owner-supplied HTML verbatim.

Separate from the product-link audit. No credential, API access, ad network
request or test click occurs at build/validation time.
"""
from __future__ import annotations

import base64
import json
import re
from urllib.parse import parse_qs, urlsplit

from pipeline_common import PipelineError, load_json
from price_freshness import MARKER, NOTICE_ID, notice_markup

# Accept the specific two-tag official image-link format only. No arbitrary
# attributes, active content, scripts, extra links or changed provider markup.
CODE = re.compile(
    r'<a href="(https://hb\.afl\.rakuten\.co\.jp/hsc/([0-9a-f]{8}(?:\.[0-9a-f]{8}){3})/\?link_type=pict&ut=([A-Za-z0-9%+/=]+))"'
    r' target="_blank" rel="nofollow sponsored noopener" style="word-wrap:break-word;">'
    r'<img src="(https://hbb\.afl\.rakuten\.co\.jp/hsb/\2/\?me_id=1&me_adv_id=([0-9]+)&t=pict)"'
    r' border="0" style="margin:2px" alt="" title=""></a>'
)
START = '<!-- cf-rakuten-campaign-start -->'
END = '<!-- cf-rakuten-campaign-end -->'
DISCLOSURE = (
    '<p>Cloudflare版のトップページでは楽天アフィリエイトの公式キャンペーン広告（PR）を'
    '表示します。広告画像は楽天の配信サーバーから読み込まれ、閲覧時のIPアドレス等の'
    '通信情報が楽天に送信される場合があります。楽天の広告・Cookie等の取り扱いについては'
    '<a href="https://privacy.rakuten.co.jp/" target="_blank" rel="noopener noreferrer">'
    '楽天のプライバシーポリシー</a>をご確認ください。'
    '広告クリック時はGA4にバナーサイズを送信する場合があります。'
    'サイト独自の広告イベントにはリンクURLや入力情報を含めません。</p>'
)
SCRIPT = """(function () {
  const slot = document.getElementById("rakuten-campaign-slot");
  if (!slot || slot.dataset.mounted === "1") return;
  const parent = slot.parentElement;
  const available = parent.clientWidth;
  const size = available >= 480 ? "468x60" : available >= 246 ? "234x60" : "";
  if (!size) return;
  const template = document.getElementById("rakuten-campaign-" + size);
  const body = document.getElementById("rakuten-campaign-body");
  if (!template || !body) return;
  // Template contents are inert: only the selected official banner is mounted.
  // Never rewrite an a/img attribute or reload a banner on viewport resize.
  body.appendChild(template.content.cloneNode(true));
  slot.dataset.mounted = "1";
  slot.hidden = false;
  const minimum = size === "468x60" ? 480 : 246;
  window.addEventListener("resize", function () {
    slot.hidden = parent.clientWidth < minimum;
  }, {passive: true});
  body.addEventListener("click", function (event) {
    if (!event.target.closest("a") || typeof window.gtag !== "function") return;
    try {
      window.gtag("event", "rakuten_banner_click", {
        banner_size: size, link_target: "rakuten", transport_type: "beacon"
      });
    } catch (_) { /* Advertising navigation must never depend on analytics. */ }
  });
})();"""


def validate(cfg):
    if (not isinstance(cfg, dict) or set(cfg) != {"enabled", "468x60", "234x60"}
            or type(cfg["enabled"]) is not bool):
        raise PipelineError("CF_CAMPAIGN_CONFIG_INVALID")
    if not cfg["enabled"]:
        if cfg["468x60"] is not None or cfg["234x60"] is not None:
            raise PipelineError("CF_CAMPAIGN_DISABLED_CONFIG_INVALID")
        return cfg
    for size in ("468x60", "234x60"):
        html = cfg[size]
        match = CODE.fullmatch(html) if isinstance(html, str) and len(html) < 4096 else None
        if not match:
            raise PipelineError("CF_CAMPAIGN_HTML_INVALID")
        try:
            query = parse_qs(urlsplit(match.group(1)).query, strict_parsing=True)
            payload = json.loads(base64.b64decode(query["ut"][0], validate=True))
            if (set(query) != {"link_type", "ut"} or query["link_type"] != ["pict"]
                    or len(query["ut"]) != 1 or payload["page"] != "shop"
                    or payload["type"] != "pict" or str(payload["ban"]) != match.group(5)):
                raise ValueError()
        except (ValueError, TypeError, KeyError, IndexError):
            raise PipelineError("CF_CAMPAIGN_LINK_PAIR_INVALID") from None
    if cfg["468x60"] == cfg["234x60"]:
        raise PipelineError("CF_CAMPAIGN_SIZES_DUPLICATE")
    return cfg


def read_config(root):
    return validate(load_json(root / "config/rakuten-campaign-banners.json"))


def block(cfg):
    validate(cfg)
    if not cfg["enabled"]:
        return ""
    return (
        START + '<section id="rakuten-campaign-slot" hidden aria-label="楽天市場の広告" '
        'style="margin:0 0 28px;text-align:center;">'
        '<p style="margin:0 0 6px;color:var(--muted);font-size:.8rem;">広告・PR｜楽天市場のキャンペーン</p>'
        '<div id="rakuten-campaign-body" style="min-height:64px;"></div>'
        '<template id="rakuten-campaign-468x60">' + cfg["468x60"] + '</template>'
        '<template id="rakuten-campaign-234x60">' + cfg["234x60"] + '</template>'
        '<script>' + SCRIPT + '</script></section>' + END
    )


def apply(root, output):
    cfg = read_config(root)
    if not cfg["enabled"]:
        return
    home, privacy = output / "index.html", output / "privacy.html"
    original = home.read_bytes().decode("utf-8")
    policy = privacy.read_bytes().decode("utf-8")
    # The current builder inserts a timestamp and its script ahead of the
    # hero. Reconstruct the exact notice from this bundle's audited products.
    # Never skip an arbitrary block to find a more convenient insertion point.
    notice = ""
    if NOTICE_ID in original:
        products = load_json(root / "data/products.json")
        stamp = products.get("updatedAt") if isinstance(products, dict) else None
        notice = notice_markup(stamp)
        if '<time id="price-freshness-time"' not in notice or original.count(f'id="{NOTICE_ID}"') != 1:
            raise PipelineError("CF_CAMPAIGN_PAGE_STRUCTURE_INVALID")
        # apply_production_seo writes native newlines. Accept only a complete
        # LF or CRLF version and leave the input bytes untouched.
        if MARKER + notice not in original:
            notice = notice.replace("\n", "\r\n")
    hero = '<section class="hero">'
    marker = MARKER + notice + hero
    if (original.count(MARKER) != 1 or original.count(hero) != 1 or original.count(marker) != 1
            or START in original or END in original
            or "rakuten-campaign-slot" in original or DISCLOSURE in policy
            or policy.count("<h2>データについて</h2>") != 1):
        raise PipelineError("CF_CAMPAIGN_PAGE_STRUCTURE_INVALID")
    begin = original.index(marker) + len(marker)
    pos = original.find("</section>", begin)
    if pos == -1 or "<section" in original[begin:pos] or "</main>" in original[begin:pos]:
        raise PipelineError("CF_CAMPAIGN_PAGE_STRUCTURE_INVALID")
    pos += len("</section>")
    rendered = block(cfg)
    updated = original[:pos] + rendered + original[pos:]
    # This preserves every existing affiliate link, price, GA4 tag, and
    # canonical from the already audited bundle. Only the new section differs.
    if updated.count(rendered) != 1 or updated.replace(rendered, "", 1) != original:
        raise PipelineError("CF_CAMPAIGN_PRODUCT_MARKUP_CHANGED")
    for size in ("468x60", "234x60"):
        if updated.count(cfg[size]) != 1:
            raise PipelineError("CF_CAMPAIGN_ORIGINAL_HTML_MISMATCH")
    home.write_bytes(updated.encode("utf-8"))
    privacy.write_bytes(policy.replace("<h2>データについて</h2>",
        DISCLOSURE + "<h2>データについて</h2>", 1).encode("utf-8"))
