"""Triage and deterministic claim checks. No state in this module authorizes publication."""
from dataclasses import asdict
from datetime import date
from difflib import SequenceMatcher
from hashlib import sha256
import json
import re
from urllib.parse import urlsplit

from .signals import recent_hits
from .topics import RISK, SOURCES, TOOLS, TOPICS, classify, normalize

# SHA-256 of approved *inputs for a draft only*, including source, date, scope and route metadata.
# The actual writing material stays in a private workspace. No CLI option trusts a new digest.
INPUTS = {
    "android-usb": "dca3c95ecc7edf931d262038fa783c80b56e02ac57ad66e085df594fbc20c1c9",
    "family-data": "c74e14a864caa9e45a0ce9c69aee9b3717d24e12bba8e981c080f48a66d2a022",
    "hub-display": "4d062be804862983507c74474e5de17ce02127f4aa5a107160304d3bf1d5f1ba",
}
FIELDS = {"title", "note_title", "scope", "version", "lead", "why", "example",
          "first", "steps", "support", "skip", "buy", "links", "note_tip"}
FORBIDDEN = re.compile(
    r"(?:https?|ftp|javascript|file|data):|www\.|(?:\.jp|\.com|\.net)\b|@|[<>#\[\]{}\\*|]|"
    r"アフィリエイト|広告リンク|クーポン|[0-9,]+\s*円|[¥￥$]|"
    r"最安|世界初|絶対|必ず直|確実に|100%|断然|本日|最新|実測|実機|使ってみ|"
    r"私[のはがも]|購入した|試した|愛用|体験談|検証済|確認済|ランキング|"
    r"(.{2,16})\1\1|[!！?？。、]{3,}|(?:todo|tbd|xxx|仮置き|要記入)"
)
SCOPES = {
    "android-usb": ("Android 14", "Windows 11", "U2C-CC30NBK2"),
    "hub-display": ("DST-050BPBK", "Windows 11", "HDMI"),
    "family-data": ("Rakuten最強プラン", "povo2.0", "通話"),
}


def fingerprint(key, card):
    t = TOPICS[key]
    payload = {"key": key, "topic": asdict(t), "sources": {i: asdict(SOURCES[i]) for i in t.refs}, "card": card}
    return sha256(json.dumps(payload, ensure_ascii=False, sort_keys=True, default=str,
                             separators=(",", ":")).encode()).hexdigest()


def prose(text):
    if not isinstance(text, str) or not 4 <= len(text.strip()) <= 240 or text.strip() != text:
        raise ValueError("text-length")
    if any(not c.isprintable() for c in text):
        raise ValueError("control-character")
    value = normalize(text)
    if RISK.search(value) or FORBIDDEN.search(value):
        raise ValueError("manual-review")


def valid_sources(topic, today):
    return _documented(topic, today) and all(SOURCES[k].valid(today) for k in topic.refs)


def _documented(topic, today):
    # Identity and origin of past evidence are checked even for an archive audit.
    if not topic.refs or len(set(topic.refs)) != len(topic.refs):
        return False
    seen = set()
    for key in topic.refs:
        ref = SOURCES.get(key)
        if not ref or ref.reviewed > today or ref.until <= ref.reviewed or ref.role not in {"仕様", "公式FAQ", "公式条件", "OSサポート"}:
            return False
        url = urlsplit(ref.url)
        if (url.scheme != "https" or url.netloc not in {"www.elecom.co.jp", "support.microsoft.com",
                "support.google.com", "network.mobile.rakuten.co.jp", "povo.jp"}
                or not url.path or (url.netloc, url.path) in seen):
            return False
        seen.add((url.netloc, url.path))
    return True


def validate(key, card, titles, today):
    if not valid_sources(TOPICS[key], today):
        raise ValueError("evidence-required")
    _check_record(key, card, titles, today)


def _check_record(key, card, titles, today):
    topic = TOPICS[key]
    if topic.stop or key not in SCOPES or not _documented(topic, today):
        raise ValueError("evidence-required")
    if not isinstance(card, dict) or set(card) != FIELDS:
        raise ValueError("fields")
    for field in FIELDS - {"steps", "links"}:
        prose(card[field])
    if any(token not in card["scope"] + card["version"] for token in SCOPES[key]):
        raise ValueError("scope")
    for title in (card["title"], card["note_title"]):
        if not (12 <= len(title) <= 62 and classify(title)[:2] == (key, True)):
            raise ValueError("intent")
        for existing in titles.values():
            label = normalize(existing.split("|")[0])
            if (classify(label)[:2] == (key, True) or
                    SequenceMatcher(None, normalize(title), label).ratio() >= .78):
                raise ValueError("same-intent")
    if "guide-" + key in titles or not set(topic.routes) <= titles.keys():
        raise ValueError("route")
    if not isinstance(card["links"], list) or len(card["links"]) != len(topic.routes):
        raise ValueError("link-caption")
    for text in card["links"]:
        prose(text)
    if not isinstance(card["steps"], list) or not 3 <= len(card["steps"]) <= 6:
        raise ValueError("decision-tree")
    used, questions = set(), set()
    for row in card["steps"]:
        if not isinstance(row, list) or len(row) != 5 or row[-1] not in topic.refs:
            raise ValueError("unmapped-claim")
        for text in row[:-1]:
            prose(text)
        if normalize(row[0]) in questions or row[2] == row[3]:
            raise ValueError("repeat-step")
        questions.add(normalize(row[0]))
        used.add(row[-1])
    if used != set(topic.refs):
        raise ValueError("unused-evidence")
    if fingerprint(key, card) != INPUTS.get(key):
        raise ValueError("unreviewed-input")


def rank(now, feed, queries, cards, titles, prior, manual=()):
    """A score orders the review queue. It is neither a prediction nor a publishing permission."""
    hits = recent_hits(feed, now)
    today = now.date()
    recent = queries and 0 < (today - date.fromisoformat(queries["end"])).days <= 14
    result = []
    for key, t in TOPICS.items():
        reasons = [t.stop] if t.stop else []
        evidence = valid_sources(t, today)
        if not evidence:
            reasons.append("根拠未登録・期限外")
        row = queries["topics"].get(key) if recent else None
        observed = [h for h in hits if h["topic"] == key]
        if (key in manual or any(h["risk"] for h in observed) or (recent and key in queries["manual"])):
            reasons.append("今回の関連語に安全審査が必要")
        published = "guide-" + key in titles
        if published:
            reasons.append("公開済み。再生成せず掲載内容を照合")
        elif key in prior:
            reasons.append("下書き作成済み。改訂審査へ")
        if not set(t.routes) <= titles.keys():
            reasons.append("案内先不足")
        ready = False
        if not published and key in cards and not t.stop:
            try:
                validate(key, cards[key], titles, today)
                ready = True
            except (ValueError, TypeError, KeyError):
                reasons.append("入力・根拠・重複・照合を再審査")
        elif not published and not t.stop:
            reasons.append("非公開の根拠カードなし")
        # One capped signal per channel, even when articles or queries are repeated.
        problem = bool(row and row["problemImpressions"])
        trend = any(h["problem"] for h in observed)
        if key == "android-usb" and not (problem or trend):
            reasons.append("公式資料だけでは作成せず、検索またはトレンドで具体的な悩みを確認")
        support = evidence and any(SOURCES[r].role in {"OSサポート", "公式FAQ"} for r in t.refs)
        demand = (8 if support else 0) + (14 if problem else 0) + (8 if trend else 0)
        domains = {urlsplit(SOURCES[r].url).netloc for r in t.refs} if evidence else set()
        reliability = (15 + 10 * (len(domains) >= 2) + 5 * ready) if evidence else 0
        routes = set(t.routes) & titles.keys()
        fit = 10 * bool(routes & TOOLS) + 10 * bool(routes - TOOLS)
        original = 0 if not ready else 10 + 5 * (len(cards[key]["steps"]) >= 4) + 5 * (
            cards[key]["skip"] != cards[key]["buy"] and cards[key]["note_tip"] != cards[key]["lead"])
        parts = [demand, reliability, fit, original]
        if not published and (sum(parts) < 75 or not demand or original < 15):
            reasons.append("調査または独自の判断材料が不足")
        result.append({"topic": key, "intent": t.intent, "category": t.category, "score": sum(parts),
                       "parts": parts, "reasons": reasons, "gsc": row,
                       "trend": "関連する悩み" if trend else ("製品分野" if observed else None),
                       "refs": list(t.refs), "routes": list(t.routes), "eligible": not reasons})
    return sorted(result, key=lambda r: (not r["eligible"], -r["score"], r["topic"]))
