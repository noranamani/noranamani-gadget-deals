"""Static USB-C power planner. Only link to pages built in this release."""
from __future__ import annotations

TITLE = "USB-C充電器は何W必要？ 同時充電の出力計算"
DESCRIPTION = ("スマホやノートPCなど最大4台の必要出力を合計し、同時充電でのポート別の不足も確認。"
               "45Wと20Wの計算例から、65W・100Wクラスの選び方と注意点を紹介します。")
FILENAME = "charger-planner.html"

STYLE = """
.power{--sea:#006658;--mist:#ebf7f3;--edge:#cadbd8;max-width:960px;margin:24px auto 56px;color:#182f39;overflow-wrap:anywhere}
.power h1{font-size:clamp(1.55rem,3.6vw,2.5rem);line-height:1.35;letter-spacing:-.02em;margin:.35em 0}
.power h2{font-size:1.2rem;line-height:1.5;margin:0 0 10px}
.power p{margin:8px 0}.power .eyebrow{color:var(--sea);letter-spacing:.06em;font-size:.83rem}
.power section,.power aside{margin:0;padding:clamp(15px,3vw,26px);background:white;border:1px solid var(--edge);border-radius:17px}
.power .power-grid{display:grid;grid-template-columns:1.4fr 1fr;gap:16px;margin:22px 0;align-items:start}
.power .power-result{background:var(--mist);border-color:#afd8cb}
.power .power-kpi{display:block;font-weight:800;font-variant-numeric:tabular-nums;font-size:clamp(1.8rem,4.5vw,3.2rem);line-height:1.3;letter-spacing:-.02em;color:var(--sea)}
.power .power-note{color:#405960;font-size:.9rem}
.power .power-row{display:grid;grid-template-columns:4em 1fr 1fr;align-items:center;gap:10px;margin:10px 0}
.power .power-row label{font-size:.82rem;color:#405960;line-height:1.4}
.power input,.power select,.power button{font:inherit;font-size:1rem;border:1px solid #879c9a;border-radius:9px;min-height:46px;background:white;color:#172f36;padding:8px 10px;max-width:100%}
.power input{width:100%;margin-top:4px;font-variant-numeric:tabular-nums}
.power [aria-invalid=true]{border:2px solid #aa2b1c}
.power button,.power select{cursor:pointer}
.power .power-buttons{display:flex;flex-wrap:wrap;gap:8px;margin-top:14px}
.power button.primary{background:var(--sea);color:white;border-color:var(--sea);font-weight:700;flex:1}
.power button:hover{box-shadow:0 0 0 2px #86c5b5}
.power :focus-visible{outline:3px solid #154bad;outline-offset:3px}
.power a{text-decoration:underline;text-underline-offset:3px}.power .power-link{display:block;padding:11px 0;font-weight:700}
.power [hidden]{display:none}.power [role=alert]{color:#992616;font-weight:600}
.power .power-meter{height:12px;border-radius:6px;background:#ccdfdb;overflow:hidden;margin:14px 0}
.power .power-meter span{display:block;background:var(--sea);height:100%;width:0}
.power .power-line{padding-top:12px;border-top:1px solid #afd8cb;margin-top:14px}
.power #power-check.short{background:#fff1dc;color:#763707;border:1px solid #e2bc89;border-radius:9px;font-weight:700;padding:12px}
.power ul{padding-left:1.35em}.power li{margin:.5em 0}
.power .power-guide h2:not(:first-child){margin-top:1.4em}
.power [id]{scroll-margin-top:9rem}
@media(max-width:850px){.power .power-grid{grid-template-columns:minmax(0,1fr)}}
@media(max-width:440px){.power .power-row{grid-template-columns:2.8em minmax(0,1fr) minmax(0,1fr);gap:7px}.power .power-row label{font-size:.76rem}.power input{padding:8px}.power .power-buttons button{font-size:.92rem}}
"""

# Integer tenths keep decimal totals and whole-watt ceiling exact.
CALC = r"""
function watts(raw) {
  const s = raw.trim().normalize('NFKC');
  if (s === '') return null;
  if (!/^[0-9]{1,3}(?:\.[0-9])?$/.test(s)) return NaN;
  const value = Math.round(Number(s) * 10);
  return value >= 1 && value <= 2400 ? value : NaN;
}
function calculate(rows, margin) {
  if (![0,10,20,30].includes(margin)) return {error:'余裕率を選び直してください。',field:'power-margin'};
  let total = 0, count = 0, largest = 0, checked = 0;
  const gaps = [];
  for (let i=0; i<rows.length; i++) {
    const [need, port] = rows[i].map(watts);
    const n = i + 1;
    for (const [value, key] of [[need,'need'], [port,'port']]) {
      if (Number.isNaN(value)) return {field:key+n,error:n+'台目の'+(key==='need'?'必要出力':'ポート出力')+'は0.1〜240の数値を小数第1位までで入力してください。'};
    }
    if (need === null) {
      if (port !== null) return {field:'need'+n,error:n+'台目の必要出力も入力してください。'};
      continue;
    }
    count++;
    total += need;
    largest = Math.max(largest, need);
    if (port !== null) {
      checked++;
      if (port < need) gaps.push(n+'台目は'+(need-port)/10+'W不足');
    }
  }
  if (!count) return {field:'need1',error:'1台以上の必要出力を入力してください。'};
  return {count, checked, gaps, total:total/10, largest:largest/10,
          target:Math.ceil(total*(100+margin)/1000)};
}
"""

SCRIPT = CALC + """
const get = id => document.getElementById(id);
const indices = [1,2,3,4];
const inputs = indices.flatMap(i=>[get('need'+i),get('port'+i)]).concat(get('power-margin'));
const links = document.querySelectorAll('[data-watt-class]');
let measured = false;
function clearResult() {
  inputs.forEach(el=>el.removeAttribute('aria-invalid'));
  get('power-error').textContent='';
  get('power-output').hidden=true;
  get('power-start').hidden=false;
  links.forEach(el=>el.hidden=true);
}
function run() {
  clearResult();
  const rate = Number(get('power-margin').value);
  const result = calculate(indices.map(i=>[get('need'+i).value,get('port'+i).value]),rate);
  if (result.error) {
    get('power-error').textContent=result.error;
    get(result.field).setAttribute('aria-invalid','true');
    get(result.field).focus();
    return;
  }
  const {total, target, count, largest, checked, gaps} = result;
  get('power-total').textContent=total+' W';
  get('power-count').textContent=count+'台を同時に給電。最大の1台に'+largest+'W、少なくとも'+count+'ポートが必要です。';
  get('power-target').textContent=rate?'余裕を'+rate+'％取る場合の目安は'+target+'Wです（1W単位で切り上げ）。':'余裕率は0％です。合計出力と各ポートの配分を両方確認してください。';
  get('power-fill').style.width=(100*total/target)+'%';
  get('power-check').textContent=[
    ...gaps,
    checked && !gaps.length ? '照合した'+checked+'台は入力した配分の範囲内です。' : '',
    checked < count ? (count-checked)+'台の配分は未確認です。' : ''
  ].filter(Boolean).join(' ／ ');
  get('power-check').classList.toggle('short',gaps.length>0);
  links.forEach(el=>el.hidden=Number(el.dataset.wattClass)<target);
  get('power-start').hidden=true;
  get('power-output').hidden=false;
  get('power-result').focus({preventScroll:true});
  if (window.matchMedia('(max-width:850px)').matches)
    get('power-result').scrollIntoView({block:'start'});
  if (!measured && typeof window.gtag==='function') {
    measured=true;
    try { window.gtag("event", "charger_planner_used"); } catch {}
  }
}
function fill(values) {
  inputs.forEach((el,i)=>el.value=values[i]||'');
  get('power-margin').value='0';
  clearResult();
  get('need1').focus();
}
inputs.forEach(el=>{
  el.addEventListener('input',clearResult);
  el.addEventListener('change',clearResult);
  if (el.tagName==='INPUT') el.addEventListener('keydown',e=>{
    if (e.key==='Enter' && !e.isComposing) { e.preventDefault(); run(); }
  });
});
get('power-go').addEventListener('click',run);
get('power-example').addEventListener('click',()=>fill(['45','35','20','30']));
get('power-clear').addEventListener('click',()=>fill([]));
"""


def planner_page(categories: set[str], comparisons: set[str], *, charger_offers=False) -> str:
    rows = "".join(
        f'<div class="power-row" role="group" aria-label="{n}台目"><strong>{n}台目</strong>'
        f'<label for="need{n}">必要なW数<input id="need{n}" aria-label="{n}台目の必要出力（W）" '
        f'inputmode="decimal" autocomplete="off" maxlength="12" aria-describedby="power-help power-error"></label>'
        f'<label for="port{n}">配分W（任意）<input id="port{n}" aria-label="{n}台目の同時使用時のポート出力（W、任意）" '
        f'inputmode="decimal" autocomplete="off" maxlength="12" aria-describedby="power-help power-error"></label></div>'
        for n in range(1, 5)
    )
    choices = "".join(
        f'<a hidden class="power-link" data-guide="comparison" data-watt-class="{w}" href="comparison-usb-charger-{w}w.html">'
        f'{w}Wクラスの価格と条件を見る →</a>'
        for w in (65, 100) if f"usb-charger-{w}w" in comparisons
    )
    if "usb-charger" in categories:
        choices += '<a class="power-link" data-guide="category" href="category-usb-charger.html">USB-C充電器の一覧で比較する →</a>'
    if charger_offers and "usb-charger" in categories:
        choices += '<a class="power-link" data-guide="tool" href="product-selector.html#from-planner">USB-C充電器を予算とレビュー件数で絞る →</a>'
    else:
        choices += '<a class="power-link" data-guide="tool" href="product-selector.html">全カテゴリから予算とレビュー件数で絞る →</a>'
    return f"""
<article class="power">
 <p class="eyebrow">無料ツール　／　充電器選び</p>
 <h1>{TITLE}</h1>
 <p>同時に使う機器の出力を合計します。候補の充電器があれば、ポートごとに何W足りないかも確認できます。</p>
 <div class="power-grid">
  <section aria-labelledby="power-input-title">
   <h2 id="power-input-title">一緒に充電する機器</h2>
   <p id="power-help" class="power-note">端末の説明書などで確認した必要出力を入力します。配分欄には、使うポートの組み合わせでの出力を記入してください。未使用の行は空欄のままで構いません。</p>
   {rows}
   <p><label for="power-margin">合計に加える余裕　</label><select id="power-margin">
    <option value="0">なし</option><option value="10">10％</option>
    <option value="20">20％</option><option value="30">30％</option></select></p>
   <p id="power-error" role="alert"></p>
   <div class="power-buttons">
    <button id="power-go" class="primary" type="button">計算する</button>
    <button id="power-example" type="button">例を入れる</button>
    <button id="power-clear" type="button">リセット</button>
   </div>
   <p class="power-note">計算はこの端末内で完結します。入力値は送信・保存しません。計算機能の初回利用だけを集計します。</p>
   <noscript>計算にはJavaScriptが必要です。下の計算例もご覧ください。</noscript>
  </section>
  <aside id="power-result" class="power-result" tabindex="-1" aria-labelledby="power-result-title">
   <h2 id="power-result-title">同時充電の合計</h2>
   <div aria-live="polite" aria-atomic="true">
    <p id="power-start">数字を入れて「計算する」を押すと、合計と配分の確認結果がここに表示されます。</p>
    <div id="power-output" hidden>
     <strong id="power-total" class="power-kpi"></strong>
     <div class="power-meter" aria-hidden="true"><span id="power-fill"></span></div>
     <p id="power-count"></p><p id="power-target"></p>
     <p id="power-check" class="power-line"></p>
    </div>
   </div>
   <p class="power-line"><strong>購入前に確認</strong></p>
   <p class="power-note">次の比較ページは公称出力を探す入口です。商品名だけでは、ポート別の配分や端末との相性は分かりません。</p>
   {choices}
  </aside>
 </div>
 <section class="power-guide">
  <h2>45Wのパソコンと20Wのスマホなら、65Wで足りる？</h2>
  <p>必要出力の合計は45＋20＝65Wです。例えば、同時使用時に45Wと20Wを出せる組み合わせなら入力した条件を満たします。35Wと30Wに分かれる場合は、合計が同じでもパソコン側が10W不足します。</p>
  <p>10％の余裕を選ぶと65×1.1＝71.5W。1W単位で切り上げた目安は72Wです。100Wクラスを選ぶ場合も、同時使用時に必要な配分になるかを確認してください。余裕率は任意で、規格上の必須条件ではありません。</p>
  <h2>商品ページで確かめる3項目</h2>
  <ul><li>端末が要求する給電規格や電圧と、ケーブルの対応出力。</li>
   <li>1ポートだけ使った場合の最大出力と、複数ポート使用時の合計出力。</li>
   <li>使うポートの組み合わせ別の配分表。共有ポートの合計を各欄に重複して入れないでください。</li></ul>
  <p class="power-note">1台につき0.1〜240W、小数第1位までの概算です。実際の充電速度、互換性、機器の動作は保証しません。端末と充電器の取扱説明書を優先してください。</p>
  <p class="power-note">参考にしたメーカーの説明　<a href="https://qa.elecom.co.jp/faq_detail.html?id=11336" rel="noreferrer">エレコムの複数ポート給電配分</a>・<a href="https://support.apple.com/ja-jp/111805" rel="noreferrer">AppleのデュアルUSB-Cポート使用例</a></p>
 </section>
</article>
<script>(()=>{{'use strict';{SCRIPT}}})();</script>"""
