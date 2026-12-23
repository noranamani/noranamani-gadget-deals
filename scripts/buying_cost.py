"""Observations for a small category pilot. No network or publication side effects."""
from datetime import date, datetime, timedelta, timezone
from statistics import median
import re
from unicodedata import normalize

from affiliate_quality import SIZE, WATTS, merchant_promotion_claim, recommendable


# Deliberately keep the selector, comparisons, guide text and other categories unchanged.
PILOT = {
    "usb-c-hub": "例　手持ちの映像ケーブルが使えない場合は、新しいケーブルの代金も足します。",
    "usb-charger": "例　必要な出力に対応するケーブルが別売りなら、その代金も足します。",
    "microsd": "例　同じ容量・規格にそろえ、必要ならカードリーダーの代金も足します。",
}
MIN_OBSERVATIONS = 7
WINDOW = 30
CHOICES = re.compile(r"選べる|選択可|から選|より選|タイプ選択|サイズ選択|[0-9]\s*種(?:類)?から")
PORTS = re.compile(r"(?<!\d)(\d{1,2})\s*[- ]?in\s*[- ]?1(?!\d)", re.I)
# Extra caution in this one-item calculator only. The merchant's card stays intact.
CONDITIONS = re.compile(
    r"感謝祭|特価|半額|数量限定|期間中限定|(?<![a-z])sale(?![a-z])|"
    r"(?:ポイント|P)\s*\d+\s*倍|\d\s*(?:%|円)\s*(?:OFF|オフ|引き?)|"
    r"\d+\s*(?:個|点|台|枚|本)(?:目|以上で|購入で)", re.I)


def title_hint(category, name):
    """Only literal, unambiguous numeric labels, never a compatibility claim."""
    text = normalize("NFKC", name).lower()
    if category == "microsd":
        tags = {n + unit.upper() for n, unit in SIZE.findall(text)}
    elif category == "usb-charger":
        tags = {n + "W" for n in WATTS.findall(text)}
    elif category == "usb-c-hub":
        tags = {n + "in1" for n in PORTS.findall(text)}
    else:
        return ""
    return next(iter(tags)) if len(tags) == 1 else ""


def observed_prices(item, history, collected, now):
    """Use UTC collection keys, never a rounded JST label or the current price as a prior."""
    if (not isinstance(history, dict) or not isinstance(item, dict)
            or not isinstance(now, datetime) or now.tzinfo is None
            or not isinstance(item.get("categoryId"), str)
            or item.get("categoryId") not in PILOT
            or type(item.get("price")) is not int or not 0 < item["price"] <= 99999999
            or not isinstance(item.get("code"), str) or not item["code"].strip()
            or not isinstance(item.get("name"), str) or not item["name"].strip()
            or not recommendable(item, now) or merchant_promotion_claim(item)):
        return ()
    title = normalize("NFKC", item["name"])
    if CHOICES.search(title) or CONDITIONS.search(title) or len(set(PORTS.findall(title))) > 1:
        return ()
    try:
        stamp = datetime.fromisoformat(str(collected).replace("Z", "+00:00"))
        if stamp.tzinfo is None or not timedelta(0) <= now-stamp < timedelta(days=1):
            return ()
        day = stamp.astimezone(timezone.utc).date()
        start = day - timedelta(days=WINDOW)
        rows = history.get(item["code"])
        if (type(rows) is not list or len(rows) <= MIN_OBSERVATIONS
                or type(item.get("historySamples")) is not int or len(rows) != item["historySamples"]):
            return ()
        prior = []
        previous = None
        for row in rows:
            if (type(row) is not dict or type(row.get("date")) is not str
                    or type(row.get("price")) is not int or not 0 < row["price"] <= 99999999):
                return ()
            key = date.fromisoformat(row["date"])
            if str(key) != row["date"] or key > day or (previous and key <= previous):
                return ()
            previous = key
            if start <= key < day:
                prior.append(row["price"])
        # The source median uses 30 observations; our question uses 30 calendar days.
        baseline = [row["price"] for row in rows[-31:-1]]
        if (previous != day or rows[-1]["price"] != item["price"]
                or len(prior) < MIN_OBSERVATIONS
                or type(item.get("previousMin")) is not int or item["previousMin"] != min(baseline)
                or type(item.get("baselinePrice")) is not int or item["baselinePrice"] != round(median(baseline))):
            return ()
        return tuple(prior)
    except (ValueError, OverflowError, TypeError):
        return ()


def summary(item, prior):
    price = item["price"]
    lower = sum(p < price for p in prior)
    lo, hi = min(prior), max(prior)
    if price == lo == hi:
        detail = f"全{len(prior)}回とも今回と同じ{price:,}円でした。"
    else:
        difference = (f"今回のほうが{lo-price:,}円低い" if price < lo else
                      f"今回はそれより{price-lo:,}円高い" if price > lo else "今回は同額")
        detail = f"記録の下限は{lo:,}円。{difference}です。"
    reviews = item.get("reviewCount")
    if type(reviews) is not int or reviews < 5:
        detail += " レビューが少ないため、仕様や返品条件も確認してください。"
    hint = title_hint(item["categoryId"], item["name"])
    return (f'<details class="cost-history"><summary data-cost-label="{hint}">'
            f'今回より安い記録は{len(prior)}回中{lower}回</summary>'
            f'<p>{detail}</p><p>今回を除く直近30日間の同一商品コードの表示価格。'
            '記録のない日、送料や割引は含みません。将来の値動きは分かりません。</p></details>')


def observations(category, ordered, history, collected, now):
    if category not in PILOT:
        return {}
    counts = {}
    for item in ordered:
        code = item.get("code")
        if isinstance(code, str):
            counts[code] = counts.get(code, 0) + 1
    result = {}
    for index, item in enumerate(ordered):
        if (item.get("categoryId") != category or not isinstance(item.get("code"), str)
                or counts[item["code"]] != 1):
            continue
        prior = observed_prices(item, history, collected, now)
        if prior:
            result[index] = summary(item, prior)
    return result


STYLE = """
.cost-history{margin:.55rem 0;font-size:.9rem;line-height:1.65;color:#39495e}
.cost-history summary{cursor:pointer;font-weight:700;color:#115986;padding:.4rem 0}
.cost-history p{margin:.3rem 0}
.cost-history button{padding:8px 11px;font:inherit;font-weight:700;color:#105481;background:#f3f9ff;
border:1px solid #9eb8ce;border-radius:9px;min-height:44px;cursor:pointer;margin:5px 6px 0 0}
.cost-history button:focus-visible{outline:3px solid #105caa;outline-offset:2px}
#buying-cost{background:white;border:1px solid var(--line,#d0dae4);border-radius:16px;
padding:clamp(14px,2.5vw,24px);margin:0 0 20px;overflow-wrap:anywhere;min-width:0}
#buying-cost[hidden],#buying-cost [hidden]{display:none}
#buying-cost>summary{min-height:44px;padding:6px 0;cursor:pointer;color:#104e73;font-weight:800;
font-size:1.12rem;line-height:1.65;scroll-margin-top:155px}
#buying-cost:not([open]){background:#f0f7fc;padding-block:12px;border-color:#b6d4e8}
#buying-cost>summary span{display:block;font-weight:500;font-size:.9rem;color:#36556a}
#buying-cost p{font-size:.93rem;line-height:1.65;margin:.4rem 0}
#buying-cost .cost-hint{font-size:.85rem;color:#486075}
.cost-grid{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:12px;margin:16px 0}
.cost-grid fieldset{border:1px solid #cfdeed;border-radius:13px;background:#f6faff;min-width:0;padding:10px 14px 14px;margin:0}
.cost-grid legend{color:#124977;font-weight:800;padding:0 4px}
#buying-cost label{display:block;font-weight:700;font-size:.9rem;margin:.4rem 0}
#buying-cost :is(select,input,button){border-radius:10px;min-height:44px;font:inherit;font-size:16px}
#buying-cost :is(select,input){box-sizing:border-box;display:block;width:100%;min-width:0;max-width:100%;
margin:.25rem 0 0;padding:8px;border:1px solid #8ba6bd;background:white;color:#172a39;font-weight:400}
#buying-cost input[aria-invalid=true]{border:2px solid #ab2b0b}
#buying-cost button{cursor:pointer;background:white;color:#125080;border:1px solid #94aec2;padding:7px 12px;font-weight:700}
#buying-cost button:hover{background:#e6f2fb}
#buying-cost .cost-quote{font-weight:700;color:#0a544c}
#buying-cost .cost-choice{font-size:.83rem;overflow-wrap:anywhere;line-height:1.6}
#buying-cost .cost-bottom{display:flex;align-items:end;gap:12px;flex-wrap:wrap}
.cost-bottom label{max-width:100%;flex:1 1 12rem}
#buying-cost .cost-bottom label{margin:0}
#cost-verdict{margin-top:16px;line-height:1.7;font-weight:700;background:#eaf7f4;border-left:4px solid #127868;
border-radius:4px 10px 10px 4px;color:#0c514c;padding:12px 14px}
#cost-verdict[data-error]{background:#fff3e5;color:#753917;border-left-color:#bf5721}
#buying-cost :focus-visible,.cost-history summary:focus-visible{outline:3px solid #105caa;outline-offset:3px}
#buying-cost,#buying-cost :is(input,select,button),.cost-history summary{scroll-margin-top:100px}
@media(max-width:900px){#buying-cost,#buying-cost :is(input,select,button),.cost-history summary{scroll-margin-top:155px}}
@media(max-width:640px){.cost-grid{grid-template-columns:minmax(0,1fr)}}
"""


def panel(category):
    fields = "".join(f'''<fieldset><legend>候補 {key}</legend>
      <label>{key} の商品<select id="cost-{key}-pick"><option value="">商品を選ぶ</option></select></label>
      <p id="cost-{key}-name" class="cost-choice"></p>
      <p id="cost-{key}-record" class="cost-hint"></p>
      <label>{key} の送料＋別売品（円）<input id="cost-{key}-extra" type="text" inputmode="numeric" autocomplete="off" placeholder="不要なら 0"></label>
      <p id="cost-{key}-sum" class="cost-quote"></p>
      <button type="button" id="cost-{key}-locate" hidden>{key} の掲載欄を見る</button>
    </fieldset>''' for key in ("A", "B"))
    return f'''<details id="buying-cost" hidden>
    <summary>送料と別売品を足すと、どちらが安い？<span>2商品の総額・予算との差・過去の価格を比較</span></summary>
    <p>{PILOT[category]}</p>
    <p class="cost-hint">商品名の数字は目印です。同じ表記でも仕様を確かめてください。2つ選ぶと、送料と別売品の差がいくらで逆転するか分かります。追加額が分かった側から入力し、不要なら0円にします。</p>
    <div class="cost-grid">{fields}</div>
    <div class="cost-bottom"><label>1案あたりの予算（任意・円）<input id="cost-budget" type="text" inputmode="numeric" autocomplete="off"></label>
    <button type="button" id="cost-clear">入力を消す</button></div>
    <div id="cost-verdict" role="status" aria-live="polite" aria-atomic="true"></div>
    <p class="cost-hint">取得時の表示価格に入力額を足した概算です。ポイントやクーポンは含みません。適合・在庫・注文総額は販売先で確認してください。</p>
    <p class="cost-hint">今回を除く直近30日間に7回以上記録がある商品が対象です。複数購入や期間限定などの表示がある商品は一部除いています。入力額は保存も送信もしません。</p>
    <p class="cost-hint">広告・PR｜楽天市場の商品を含みます。</p>
    </details><script>{SCRIPT}</script>'''


SCRIPT = r"""(() => {
  "use strict";
  const yen = n => n.toLocaleString("ja-JP") + "円";
  function amount(value) {
    const s = value.trim().replace(/[０-９]/g, c => String.fromCharCode(c.charCodeAt(0) - 65248))
                          .replace(/，/g, ",");
    if (s === "") return null;
    if (!/^(?:[0-9]{1,8}|[0-9]{1,3}(?:,[0-9]{3}){1,2})$/.test(s)) return NaN;
    const n = Number(s.replace(/,/g, ""));
    return n <= 99999999 ? n : NaN;
  }
  function compare(a, b, limit) {
    const gap = Math.abs(a - b);
    const key = a < b ? "A" : "B";
    const low = Math.min(a, b), high = Math.max(a, b);
    let s = gap ? key + " が " + yen(gap) + "安くなります。" : "合計は同額です。";
    if (limit === null) return s;
    if (limit < low) return s + "どちらも予算を超え、少なくとも" + yen(low - limit) + "足りません。";
    if (limit < high) return s + "予算内は " + key + " だけです。";
    return s + "どちらも予算内です。";
  }
  function gapBeforeExtras(a, b, limit) {
    const gap = Math.abs(a - b);
    const [low, high] = a < b ? ["A", "B"] : ["B", "A"];
    let s = gap === 0 ? "商品代は同額です。送料と別売品の差が、そのまま合計の差になります。" :
      "商品代は " + low + " が" + yen(gap) + "安いです。" +
      low + " の送料と別売品の合計が " + high + " より" + yen(gap) + "高いと総額は同じ、" +
      yen(gap + 1) + "以上高いと " + high + " のほうが安くなります。";
    if (limit === null) return s;
    if (limit < Math.min(a, b)) return s + "どちらも商品代だけで予算を超えます。";
    const room = (key, n) => n > limit ? key + " は商品代で予算を超えます。" :
      n === limit ? key + " は追加費用がなければ予算どおりです。" :
      key + " は追加" + yen(limit - n) + "まで予算内です。";
    return s + room("A", a) + room("B", b);
  }
  function threshold(key, price, other, limit) {
    const peer = key === "A" ? "B" : "A";
    const gap = other - price;
    let s = gap < 0 ? key + " は商品代だけで " + peer + " の合計を" + yen(-gap) + "上回ります。" :
      key + " の送料と別売品の合計が" + yen(gap) + "なら " + peer + " と同額です。" +
      (gap > 0 ? yen(gap - 1) + "までなら " + key + " のほうが安くなります。" : "");
    if (limit !== null && limit < other) {
      s += limit < price ? key + " も商品代だけで予算を超えます。" :
        "予算内に収めるには " + key + " の追加額を" + yen(limit - price) + "以下にします。";
    }
    return s + "実際の追加額は販売先で確認してください。";
  }
  function caution(a, b) {
    if (!a || !b || a === b) return "";
    return "商品名の表記が異なります（A は" + a + "、B は" + b + "）。必要な仕様を両方が満たすか確認してください。";
  }
  if (typeof document === "undefined") {
    if (typeof module !== "undefined") module.exports = {amount, compare, gapBeforeExtras, threshold, caution};
    return;
  }
  function init() {
    const get = id => document.getElementById("cost-" + id);
    const panel = document.getElementById("buying-cost");
    const grid = document.getElementById("category-products");
    if (!grid || !panel) return;
    const entries = [];
    for (const card of grid.querySelectorAll(".product-card")) {
      const record = card.querySelector(".cost-history summary");
      const title = card.querySelector(".product-title-link");
      const shop = card.querySelector(".shop");
      const price = Number(card.dataset.price);
      if (!record || !title || !shop || card.dataset.variant !== "0" ||
          !Number.isSafeInteger(price) || price <= 0 || price > 99999999) continue;
      entries.push({record, title: title.textContent, shop: shop.textContent, price});
    }
    if (entries.length < 2) return;
    const sides = ["A","B"].map(key => {
      const field = name => get(key + "-" + name);
      const pick = field("pick");
      entries.forEach((row, index) => {
        const option = document.createElement("option");
        option.value = String(index);
        const hint = row.record.dataset.costLabel;
        option.textContent = (index + 1) + ". " + (hint ? hint + "｜" : "") +
          yen(row.price) + "｜" + row.shop + "｜" + row.title;
        pick.appendChild(option);
      });
      const chosen = () => pick.value === "" ? null : entries[Number(pick.value)];
      const extra = field("extra");
      const locate = field("locate");
      locate.addEventListener("click", () => {
        const row = chosen();
        if (!row) return;
        row.record.parentElement.open = true;
        row.record.focus({preventScroll:true});
        row.record.scrollIntoView({block:"center"});
      });
      pick.addEventListener("change", () => { extra.value = ""; render(); });
      return {key, field, pick, extra, chosen, locate};
    });
    // The captured entries are stable even if the user reorders the visible grid.
    for (const [index, row] of entries.entries()) {
      for (const side of sides) {
        const choose = document.createElement("button");
        choose.type = "button";
        choose.textContent = side.key + " に選ぶ";
        choose.addEventListener("click", () => {
          panel.open = true;
          if (side.chosen() !== row) {
            side.pick.value = String(index);
            side.extra.value = "";
            render();
          }
          side.extra.focus({preventScroll:true});
          side.extra.scrollIntoView({block:"center"});
        });
        row.record.parentElement.appendChild(choose);
      }
    }
    let counted = false;
    function parse(field) {
      const value = amount(field.value);
      field.setAttribute("aria-invalid", String(Number.isNaN(value)));
      return value;
    }
    function render(event) {
      const limit = parse(get("budget"));
      const out = get("verdict");
      const choices = sides.map(side => {
        const row = side.chosen();
        const cost = parse(side.extra);
        const total = row && cost !== null && Number.isFinite(cost) ? row.price + cost : null;
        side.locate.hidden = !row;
        side.field("name").textContent = row ? row.title : "";
        side.field("record").textContent = row ? row.record.textContent : "";
        side.field("sum").textContent = total === null ? "" :
          side.key + " 合計 " + yen(total) + (Number.isFinite(limit) ?
          (total > limit ? "（" + yen(total-limit) + "超過）" : "（残り" + yen(limit-total) + "）") : "");
        return {row, cost, total};
      });
      const [a, b] = choices;
      const invalid = [a.cost, b.cost, limit].some(Number.isNaN);
      const same = a.row && a.row === b.row;
      out.toggleAttribute("data-error", Boolean(invalid || same));
      if (invalid) out.textContent = "金額は0〜99,999,999円の整数で入力してください。";
      else if (same) out.textContent = "同じ商品が選ばれています。もう一方を変更してください。";
      else if (!a.row || !b.row) out.textContent = "比較したい2つの商品を選んでください。";
      else {
        const note = caution(a.row.record.dataset.costLabel, b.row.record.dataset.costLabel);
        if (a.total === null || b.total === null) {
          out.textContent = note + (a.total === b.total ? gapBeforeExtras(a.row.price, b.row.price, limit) :
            a.total === null ? threshold("A", a.row.price, b.total, limit) :
            threshold("B", b.row.price, a.total, limit));
          return;
        }
        out.textContent = note + "A " + yen(a.total) + " ／ B " + yen(b.total) + "。 " + compare(a.total, b.total, limit);
        if (!counted && event && event.isTrusted && typeof window.gtag === "function") {
          counted = true;
          try { window.gtag("event", "buying_cost_compared"); } catch (_) {}
        }
      }
    }
    panel.addEventListener("input", event => {
      if (event.target.tagName === "INPUT" && !event.isComposing) render(event);
    });
    panel.addEventListener("compositionend", render);
    get("clear").addEventListener("click", () => {
      for (const side of sides) { side.pick.value = ""; side.extra.value = ""; }
      get("budget").value = "";
      render();
      sides[0].pick.focus();
    });
    render();
    panel.hidden = false;
    function openLinked() {
      if (window.location.hash === "#buying-cost") panel.open = true;
    }
    openLinked();
    window.addEventListener("hashchange", openLinked);
  }
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", init);
  else init();
})();"""
