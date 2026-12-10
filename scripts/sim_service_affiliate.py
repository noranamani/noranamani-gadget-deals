"""Owner-issued Rakuten Mobile URL-generated text link, Cloudflare production only.

Do not synthesize or edit provider HTML. Keep the independent product audit
before this separately validated insertion. No service calls or credentials.
"""
from __future__ import annotations

import base64
import html
import json
import re
from urllib.parse import parse_qs, urlsplit

from pipeline_common import PipelineError, load_json

START = '<!-- cf-sim-service-affiliate-start -->'
END = '<!-- cf-sim-service-affiliate-end -->'
CONFIG = "config/sim-service-affiliate.json"
TARGET = "https://network.mobile.rakuten.co.jp/"
# Recognize only a plain, single text anchor as issued by URL link creation.
# Other official formats require explicit review, not relaxed HTML validation.
LINK = re.compile(
    r'<a href="([^"<>\r\n]+)" target="_blank"'
    r'(?: rel="nofollow sponsored noopener")? style="word-wrap:break-word;">'
    r'([^<>\r\n]{1,300})</a>'
)
DISCLOSURE = (
    '<p>通信費診断ページには、楽天モバイルの広告（PR）が掲載される場合があります。'
    '紹介経由の契約で運営者が報酬を受け取る場合があります。'
    '診断の計算や順位には広告の有無や報酬を反映しません。'
    '広告リンクを利用者がクリックした際、GA4に専用のクリックイベントを送信する場合があります。'
    '入力した通信量、料金、回線数、診断結果、リンクURLはこのイベントに含めません。</p>'
)
SCRIPT = """(function () {
  const slot = document.getElementById("sim-service-affiliate");
  if (!slot || slot.dataset.tracked === "1") return;
  slot.dataset.tracked = "1";
  slot.addEventListener("click", function (event) {
    if (!event.isTrusted || !event.target.closest("a") ||
        typeof window.gtag !== "function") return;
    try {
      window.gtag("event", "sim_service_click", {
        link_target: "rakuten_mobile", link_placement: "sim-optimizer",
        transport_type: "beacon"
      });
    } catch (_) {}
  });
})();"""


def validate(cfg):
    if (not isinstance(cfg, dict) or set(cfg) != {"enabled", "source_html"}
            or type(cfg["enabled"]) is not bool):
        raise PipelineError("SIM_SERVICE_CONFIG_INVALID")
    source = cfg["source_html"]
    if not cfg["enabled"]:
        if source is not None:
            raise PipelineError("SIM_SERVICE_DISABLED_CONFIG_INVALID")
        return cfg
    match = LINK.fullmatch(source) if isinstance(source, str) and len(source) <= 4096 else None
    if not match:
        raise PipelineError("SIM_SERVICE_OFFICIAL_HTML_REQUIRED")
    try:
        raw = html.unescape(match[1])
        u = urlsplit(raw)
        if (u.scheme != "https" or u.netloc != "hb.afl.rakuten.co.jp"
                or u.fragment or not re.fullmatch(r"/hgc/[0-9a-f]{8}(?:\.[0-9a-f]{8}){3}/", u.path)):
            raise ValueError()
        q = parse_qs(u.query, strict_parsing=True, keep_blank_values=True)
        if set(q) != {"pc", "link_type", "ut"} or any(len(v) != 1 for v in q.values()):
            raise ValueError()
        if q["pc"][0] not in (TARGET, TARGET.rstrip("/")) or q["link_type"] != ["text"]:
            raise ValueError()
        payload = json.loads(base64.b64decode(q["ut"][0], validate=True))
        if not isinstance(payload, dict) or payload.get("page") != "url" or payload.get("type") != "text":
            raise ValueError()
        if not html.unescape(match[2]).strip():
            raise ValueError()
    except (ValueError, TypeError, KeyError, UnicodeError):
        raise PipelineError("SIM_SERVICE_LINK_INVALID") from None
    return cfg


def block(cfg):
    validate(cfg)
    if not cfg["enabled"]:
        return ""
    return (
        START + '<section id="sim-service-affiliate" class="sim-related guide-box" '
        'aria-labelledby="sim-service-affiliate-title">'
        '<h2 id="sim-service-affiliate-title">乗り換え候補の公式情報を確認する</h2>'
        '<p class="sim-muted">広告・PR｜楽天モバイル</p>'
        '<p>楽天モバイルを比較候補にする場合は、公式の料金・対応エリア・端末・通話条件を確認し、'
        '診断に入力してください。この広告は診断結果に基づくおすすめではありません。'
        '紹介経由の契約で運営者が報酬を受け取る場合があります。</p>'
        '<div style="overflow-wrap:anywhere">' + cfg["source_html"] + '</div>'
        '<script>' + SCRIPT + '</script></section>' + END
    )


def apply(root, output):
    cfg = validate(load_json(root / CONFIG))
    if not cfg["enabled"]:
        return
    page, privacy = output / "sim-optimizer.html", output / "privacy.html"
    original = page.read_bytes().decode("utf-8")
    policy = privacy.read_bytes().decode("utf-8")
    # Insert after the entire input/result section, outside sticky results.
    anchor = '</aside></section>'
    if (original.count(anchor) != 1 or 'id="sim-tool"' not in original
            or 'id="sim-best"' not in original or START in original or END in original
            or "sim-service-affiliate" in original or DISCLOSURE in policy
            or policy.count("<h2>データについて</h2>") != 1):
        raise PipelineError("SIM_SERVICE_PAGE_STRUCTURE_INVALID")
    pos = original.index(anchor) + len(anchor)
    rendered = block(cfg)
    updated = original[:pos] + rendered + original[pos:]
    if (updated.count(rendered) != 1 or updated.count(cfg["source_html"]) != 1
            or updated.replace(rendered, "", 1) != original):
        raise PipelineError("SIM_SERVICE_ORIGINAL_HTML_MISMATCH")
    page.write_bytes(updated.encode("utf-8"))
    privacy.write_bytes(policy.replace("<h2>データについて</h2>",
        DISCLOSURE + "<h2>データについて</h2>", 1).encode("utf-8"))
