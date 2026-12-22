"""Interactive, read-only gadget selection from the validated current snapshot.

Displays only items for which a single currently comparable product price is
available. Does not infer technical specifications or any market-wide minimum.
"""
import html
import re
from affiliate_quality import displayable, recommendable, variant_price_uncertain

MAX_PER_CATEGORY = 8

SELECTOR_STYLE = r"""
.selector-guides [hidden]{display:none}
.selector-guides a{display:inline-flex;align-items:center;min-height:44px;padding:8px 11px;margin:4px 6px 0 0;
background:var(--soft,#eef5fb);color:#10598f;font-size:.92rem;font-weight:700;border-radius:9px;overflow-wrap:anywhere}
.selector-guides a:focus-visible{outline:2px solid var(--accent,#1264a3)}
.selector-guides p{font-size:.9rem;margin:14px 0 0;line-height:1.65}
@media(max-width:900px){
  .selector-panel,.selector-panel :is(a,input,select,button){scroll-margin-top:148px}
}
.selector-controls {display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:12px;align-items:end}
.selector-panel {background:var(--card,#fff);border:1px solid var(--line,#ddd);border-radius:17px;padding:19px;margin:18px 0}
.selector-panel h2 {margin:0 0 10px}
.selector-field {min-width:0;display:flex;flex-direction:column;gap:5px;font-size:.88rem;font-weight:700}
.selector-field input,.selector-field select {background:#fff;color:var(--ink,#152739);font:inherit;border:1px solid #9fb3c3;border-radius:9px;padding:10px;min-width:0;width:100%}
.selector-field input:focus-visible,.selector-field select:focus-visible,.selector-reset:focus-visible {outline:3px solid var(--accent,#2563eb);outline-offset:2px}
.selector-hint {font-size:.85rem;color:var(--muted)}
.selector-results {display:flex;justify-content:space-between;align-items:center;gap:12px;flex-wrap:wrap}
.selector-count {font-weight:850;color:#126a97}
.selector-reset {font:inherit;background:white;color:var(--accent,#2563eb);border:1px solid #98b4c9;padding:8px 15px;border-radius:9px;cursor:pointer;font-weight:750}
.selector-grid {display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,260px),1fr));gap:16px}
.selector-item {min-width:0;scroll-margin-block:150px 24px}
.selector-item:focus {outline:3px solid #0b7568;outline-offset:3px;border-radius:15px}
.selector-pair {margin:14px 0;padding:14px;background:#f0f8f6;border:1px solid #cadee0;border-radius:14px;color:#123448}
.selector-pair h3 {font-size:1rem;margin:0 0 .55rem}
.selector-pair [hidden],.selector-pair[hidden] {display:none!important}
.selector-pair-grid {display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,220px),1fr));gap:10px}
.selector-pair button {background:white;color:#064c67;text-align:left;padding:12px;font:inherit;font-size:.9rem;
  border:1px solid #9fbab8;cursor:pointer;min-height:44px;line-height:1.55;border-radius:10px;overflow-wrap:anywhere}
.selector-pair button:hover {border-color:#0b7568}
.selector-pair button:focus-visible {outline:3px solid #0b7568;outline-offset:1px}
.selector-pair b {display:block;font-weight:800;font-size:1.12rem;letter-spacing:.01em;font-variant-numeric:tabular-nums}
.selector-pair p {font-size:.86rem;line-height:1.65;margin:.65rem 0 0}
.selector-item .product-card {height:100%}
.selector-item[hidden] {display:none!important}
.selector-empty {background:var(--card,#fff);border:1px solid var(--line,#ddd);border-radius:12px;padding:20px}
.selector-disclaimer {margin:0 0 16px;font-size:.86rem;color:var(--muted)}
@media(max-width:1000px){.selector-controls {grid-template-columns:repeat(2,minmax(0,1fr))}}
@media(max-width:520px){.selector-controls {grid-template-columns:minmax(0,1fr)}.selector-panel{padding:15px}}
"""

SELECTOR_JS = r"""
/* Filtering stays on device. A value-free GA4 use event is optional. */
(function () {
  "use strict";
  var ALLOWED = ["score","price","reviews","drop"];
  function choose(items, filters) {
    if (!Array.isArray(items)) throw new Error("商品一覧が不正です");
    var price = filters.maxPrice;
    if (price !== null && (!Number.isInteger(price) || price < 0 || price > 10000000)) {
      throw new Error("予算上限は0〜1,000万円の整数で入力してください。");
    }
    var reviewFloor = Number(filters.minReviews || 0);
    if (![0,10,50,100].includes(reviewFloor)) {
      throw new Error("レビュー件数の条件が不正です。");
    }
    var sort = ALLOWED.includes(filters.order) ? filters.order : "score";
    return items.filter(function (item) {
      return (filters.category === "all" || item.category === filters.category) &&
        item.price > 0 && (price === null || item.price <= price) &&
        item.reviews >= reviewFloor;
    }).sort(function (a,b) {
      var d=0;
      if (sort==="price") d=a.price-b.price;
      else if (sort==="reviews") d=b.reviews-a.reviews;
      else if (sort==="drop") d=b.drop-a.drop;
      else d=b.score-a.score;
      return d || a.index-b.index;
    });
  }
  function compareVisible(chosen, category) {
    if (!category || category==="all" || !chosen.length ||
        chosen.some(function(r){return r.category!==category;})) return [];
    var low=chosen.slice().sort(function(a,b){return a.price-b.price || b.reviews-a.reviews || a.index-b.index;})[0];
    var many=chosen.slice().sort(function(a,b){return b.reviews-a.reviews || a.price-b.price || a.index-b.index;})[0];
    return many===low ? [low] : [low,many];
  }
  if (typeof module!=="undefined" && module.exports) {
    module.exports.choose=choose;
    module.exports.compareVisible=compareVisible;
  }
  if (typeof document==="undefined") return;
  function get(id){return document.getElementById(id);}
  var usageReported = false;
  function trackUsage() {
    if (usageReported) return;
    usageReported = true;
    // Do not send filters, prices, item IDs, search terms or category values.
    if (typeof window === "undefined" || typeof window.gtag !== "function") return;
    try { window.gtag("event", "product_selector_used"); } catch (_) {}
  }
  function init() {
    var grid=get("selector-grid");
    if (!grid) return;
    var cards=Array.prototype.slice.call(grid.querySelectorAll(".selector-item"));
    var items=cards.map(function (element,index) {
      var product=element.querySelector(".product-card");
      return {element:element,index:index,category:element.dataset.category,
        price:Number(product.dataset.price),reviews:Number(product.dataset.reviews),
        score:Number(product.dataset.score),drop:Number(product.dataset.drop)};
    });
    // Only categories that actually have eligible cards. Never transfer form values.
    function applyShortcut() {
      if (!window.location) return false;
      var hash=window.location.hash;
      if (hash!=="#from-planner" && !hash.startsWith("#pick-")) return false;
      var pick=hash==="#from-planner" ? "usb-charger" :
        (/^#pick-[a-z0-9-]+$/.test(hash) ? hash.slice(6) : "");
      var available=pick && items.some(function(row){return row.category===pick;});
      get("selector-category").value=available ? pick : "all";
      return true;
    }
    applyShortcut();
    if (typeof window.addEventListener==="function") {
      window.addEventListener("hashchange",function(){if (applyShortcut()) update();});
    }
    var pair=[];
    ["low","many"].forEach(function(key,i){
      var button=get("selector-see-"+key);
      if (button) button.addEventListener("click",function(){
        var row=pair[i];
        if (row && !row.element.hidden) {
          row.element.focus({preventScroll:true});
          row.element.scrollIntoView({block:"start",behavior:"instant"});
        }
      });
    });
    function showPair(chosen,category){
      var panel=get("selector-pair");
      if (!panel) return;
      pair=compareVisible(chosen,category);
      panel.hidden=pair.length===0;
      if (!pair.length) return;
      get("selector-see-many").hidden=pair.length<2;
      pair.forEach(function(row,i){
        var key=i?"many":"low";
        get("selector-value-"+key).textContent=row.price.toLocaleString("ja-JP")+"円 ・ "+row.reviews.toLocaleString("ja-JP")+"件";
        get("selector-shipping-"+key).textContent=row.element.dataset.included==="yes"?"送料無料の表示":"送料を要確認";
      });
      get("selector-difference").textContent=pair.length===2
        ? "レビュー件数が多い方の表示価格は "+(pair[1].price-pair[0].price).toLocaleString("ja-JP")+"円高くなります。"
        : chosen.length===1?"この条件で表示できる候補は1件です。":"表示価格が低い候補は、レビュー件数も最多です。";
    }
    function update() {
      var raw=get("selector-price").value.trim();
      var filters={category:get("selector-category").value,
        maxPrice:get("selector-price").validity && get("selector-price").validity.badInput ? NaN :
          raw===""?null:Number(raw),
        minReviews:Number(get("selector-reviews").value),
        order:get("selector-order").value};
      var guides=get("selector-guides");
      if (guides && guides.children) {
        Array.prototype.forEach.call(guides.children,function(section){
          section.hidden=section.dataset.group!==filters.category;
        });
      }
      try {
        var chosen=choose(items,filters);
        showPair(chosen,filters.category);
        cards.forEach(function (c){c.hidden=true;});
        chosen.forEach(function (row){row.element.hidden=false;grid.appendChild(row.element);});
        get("selector-count").textContent=chosen.length+"件を表示中（掲載候補"+items.length+"件）";
        get("selector-empty").hidden=chosen.length!==0;
      } catch(e) {
        showPair([],"all");
        cards.forEach(function(c){c.hidden=true;});
        get("selector-empty").hidden=false;
        get("selector-count").textContent=e.message;
      }
    }
    ["selector-category","selector-price","selector-reviews","selector-order"].forEach(function(id){
      get(id).addEventListener("change",function(){trackUsage();update();});
      get(id).addEventListener("input",function(){trackUsage();update();});
    });
    get("selector-reset").addEventListener("click",function(){
      trackUsage();
      get("selector-category").value="all";get("selector-price").value="";
      get("selector-reviews").value="0";get("selector-order").value="score";update();
    });
    update();
  }
  if(document.readyState==="loading")document.addEventListener("DOMContentLoaded",init);
  else init();
}());
"""


def _safe(v):
    return html.escape(str(v or ""), quote=True)


def selected_products(products, now):
    """Select at most eight reliable, distinct offers per existing category."""
    seen = set()
    selected = []
    for category in products.get("categories", []):
        label = str(category.get("name") or "")
        cat_id = str(category.get("id") or "")
        if not cat_id or not label:
            continue
        unique = {}
        for item in category.get("items", []):
            code = str(item.get("code") or "")
            if (not code or not displayable(item) or not recommendable(item, now)
                    or variant_price_uncertain(item)):
                continue
            if code not in unique or float(item.get("score") or 0) > float(unique[code].get("score") or 0):
                unique[code] = item
        ordered = sorted(unique.values(), key=lambda x: (
            -float(x.get("score") or 0), -int(x.get("reviewCount") or 0),
            int(x.get("price") or 0), str(x.get("code") or "")))
        available = [i for i in ordered if i["code"] not in seen and int(i.get("price") or 0) > 0]
        if not available:
            continue
        # A score-only shortlist could show no match for an affordable product.
        # Retain the lowest display price for each offered review threshold,
        # plus the most-reviewed option. Fill free slots in original score order.
        by_cost = sorted(available, key=lambda i: (int(i["price"]), -int(i.get("reviewCount") or 0)))
        keep = {max(by_cost, key=lambda i: int(i.get("reviewCount") or 0))["code"]}
        for minimum in (0, 10, 50, 100):
            entry = next((i for i in by_cost if int(i.get("reviewCount") or 0) >= minimum), None)
            if entry:
                keep.add(entry["code"])
        for item in available:
            if len(keep) >= MAX_PER_CATEGORY:
                break
            keep.add(item["code"])
        for item in available:
            if item["code"] in keep:
                selected.append((cat_id, label, item))
                seen.add(item["code"])
    return selected


def category_guides(categories, comparisons):
    """Use the same activated comparison set as the generator, never future slugs."""
    if comparisons is None:
        return "", ""
    targets = []
    blocks = []
    for key, label in categories:
        if not re.fullmatch(r"[a-z0-9-]+", key):
            continue
        targets.append(f'<span id="pick-{key}" hidden></span>')
        links = [f'<a data-guide="category" href="category-{key}.html">{_safe(label)}の一覧へ</a>']
        for spec in comparisons:
            slug = spec.get("id", "")
            if (spec.get("parentCategory") == key and re.fullmatch(r"[a-z0-9-]+", slug)
                    and spec.get("name")):
                links.append(f'<a data-guide="comparison" href="comparison-{slug}.html">'
                             f'{_safe(spec["name"])}を比較</a>')
        blocks.append(f'<div data-group="{key}" hidden><p>予算・件数を外してさらに比較</p>'
                      + "".join(links) + '</div>')
    return "".join(targets), ('<div id="selector-guides" class="selector-guides">' +
                              "".join(blocks) + '</div>' if blocks else "")


def selector_page(products, now, card_renderer, *, comparisons=None):
    rows = selected_products(products, now)
    categories = []
    for cat_id, name, _ in rows:
        if cat_id not in [x[0] for x in categories]:
            categories.append((cat_id, name))
    targets, guides = category_guides(categories, comparisons)
    options = "".join(
        f'<option value="{_safe(cat_id)}">{_safe(name)}</option>'
        for cat_id, name in categories
    )
    cards = "".join(
        f'<div class="selector-item" data-category="{_safe(cat_id)}" tabindex="-1" '
        f'data-included="{"yes" if item.get("postageIncluded") else "check"}">'
        + card_renderer(item, sort_order=index, placement="selector")
        + "</div>"
        for index, (cat_id, _name, item) in enumerate(rows)
    )
    return (
        '<nav class="breadcrumb" aria-label="パンくず"><a href="index.html">ホーム</a>'
        '<span>›</span><span>ガジェット選定</span></nav>'
        '<section class="hero compact"><p class="eyebrow">無料ツール / 条件で探す</p>'
        '<h1>ガジェット選定・価格比較ツール</h1>'
        '<p>予算とレビュー件数で商品を絞り込み、価格・比較スコア・値下がり率を見比べられます。</p>'
        '<p>カテゴリを選ぶと、予算内で表示価格が低い商品とレビュー件数が多い商品を比べられます。</p>'
        '<p class="selector-disclaimer">楽天市場APIから収集した掲載商品のうち、'
        f'条件を確認できる候補を各カテゴリ最大{MAX_PER_CATEGORY}件表示します。'
        'レビュー件数の各条件で表示価格が低い商品と件数が多い商品を含め、残りは比較スコア順で選びます。'
        '当サイト内での比較であり市場全体の最安値ではありません。'
        '商品仕様・クーポン条件・表示価格・送料は、購入前に販売ページで確認してください。'
        'このページには楽天アフィリエイトリンクが含まれます。</p></section>'
        f'{targets}<section class="selector-panel" aria-labelledby="selector-title"><h2 id="selector-title">絞り込み条件</h2>'
        '<div class="selector-controls">'
        '<label class="selector-field" for="selector-category">カテゴリ'
        '<select id="selector-category"><option value="all">すべて</option>' + options + '</select></label>'
        '<label class="selector-field" for="selector-price">予算上限（税込・円）'
        '<input id="selector-price" type="number" min="0" max="10000000" step="1" '
        'inputmode="numeric" placeholder="上限なし"></label>'
        '<label class="selector-field" for="selector-reviews">最低レビュー件数'
        '<select id="selector-reviews"><option value="0">指定なし</option>'
        '<option value="10">10件以上</option><option value="50">50件以上</option>'
        '<option value="100">100件以上</option></select></label>'
        '<label class="selector-field" for="selector-order">並び順'
        '<select id="selector-order"><option value="score">比較スコアが高い順</option>'
        '<option value="price">価格が安い順</option><option value="reviews">レビュー件数順</option>'
        '<option value="drop">保存価格履歴の値下がり率順</option></select></label>'
        '</div><p class="selector-hint">絞り込み条件はこの端末内で処理し、送信・保存しません。'
        'カテゴリや製品の機能・性能は商品名だけから推測しません。</p>'
        '<div class="selector-results"><p id="selector-count" class="selector-count" '
        'role="status" aria-live="polite">候補を読み込み中</p>'
        '<button id="selector-reset" class="selector-reset" type="button">条件を初期化</button></div>'
        '<section class="selector-pair" id="selector-pair" hidden aria-labelledby="selector-pair-title">'
        '<h3 id="selector-pair-title">絞り込んだ候補を一覧内で見比べる</h3>'
        '<div class="selector-pair-grid">'
        '<button id="selector-see-low" type="button">表示価格が低い候補を見る ↓'
        '<b id="selector-value-low"></b><span id="selector-shipping-low"></span></button>'
        '<button id="selector-see-many" type="button">レビュー件数が多い候補を見る ↓'
        '<b id="selector-value-many"></b><span id="selector-shipping-many"></span></button></div>'
        '<p id="selector-difference" role="status"></p>'
        '<p>取得時の掲載価格で比べています。送料や選んだ仕様で総額が変わります。'
        'レビュー件数は品質や機器との相性を保証しません。</p></section>'
        f'{guides}</section>'
        '<div id="selector-grid" class="selector-grid">'
        + cards + '</div>'
        '<p id="selector-empty" class="selector-empty" hidden>条件に一致する比較候補がありません。'
        '価格の上限やレビュー件数を変更してみてください。</p>'
        '<script>' + SELECTOR_JS + '</script>'
    )
