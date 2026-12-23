"""Optional one-line comparison. Nominal duration never determines a purchase count."""

STYLE = """
#sim-year{margin:0 0 18px;border:1px solid #88bcb5;border-radius:15px;background:#fff;color:#1c3749;overflow-wrap:anywhere;scroll-margin-top:150px}
#sim-year summary{padding:14px 16px;line-height:1.65;font-size:1.02rem;cursor:pointer;color:#075e56;font-weight:800}
#sim-year summary small{display:block;font-weight:500;color:#355366}
#sim-year summary:focus-visible{outline:3px solid #1264a3;outline-offset:-4px;border-radius:14px}
#sim-year .yr-body{padding:0 16px 16px;max-width:57rem}
#sim-year [hidden],#sim-year .yr-grid[hidden]{display:none}
#sim-year p{margin:.4rem 0 .75rem;line-height:1.65}
#sim-year .yr-grid{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:10px 16px}
#sim-year .sim-field{font-size:.92rem;justify-content:space-between}
#sim-year small{font-size:.86rem;line-height:1.6;color:#355366}
#sim-year input{font:inherit;font-size:16px;min-height:44px;scroll-margin-top:160px}
#sim-year .yr-switch{display:flex;gap:8px;align-items:center;min-height:46px;cursor:pointer;font-weight:650}
#sim-year .yr-switch input{width:20px;min-height:20px;height:20px;flex:none;accent-color:#075e56}
#sim-year .yr-optional{margin:10px 0;border-block:1px solid #d3e5e3}
#sim-year .yr-optional .yr-grid{margin-bottom:12px}
#sim-year .yr-answer{background:#edf8f5;border-radius:12px;padding:14px;margin-bottom:12px}
#sim-year .yr-answer strong{display:block;color:#07564e;font-size:1.08rem;line-height:1.6;font-variant-numeric:tabular-nums}
#sim-year .yr-answer p{margin:.4rem 0 0}
#sim-year .yr-answer[data-state="error"] strong{color:#922515}
#sim-year .sim-reset{min-height:44px}
@media (max-width:575px){#sim-year .yr-grid{grid-template-columns:1fr}#sim-year .yr-body{padding-inline:12px}}
"""


def field(key, title, hint):
    return (f'<label class="sim-field" for="yr-{key}"><span>{title}</span>'
            f'<input type="text" id="yr-{key}" inputmode="numeric" autocomplete="off"'
            f' placeholder="{hint}"></label>')


PANEL = (
    '<details id="sim-year"><summary>月額制と30日などの日数制、年に何回買うと逆転？'
    '<small>1回線の試算。まずは月額と1回分の金額だけで比べられます。</small></summary>'
    '<noscript>この比較にはJavaScriptが必要です。</noscript>'
    '<div class="yr-body" id="yr-body" hidden>'
    '<p>同じ1年間、同じ使い方で足りる2案を比べます。金額は割引後の税込みで入力してください。'
    '下の家族向け診断とは別に計算します。</p>'
    '<div class="yr-grid">'
    + field('base', '月額制　普段の月額（円）', '月々の料金')
    + field('unit', '日数制　1回の購入額（円）', '同じ金額で買い足す場合')
    + field('count', '日数制　年間の購入予定（回・任意）', '分からなければ空欄')
    + field('keep', '今の契約を続ける年額（円・任意）', '同じ範囲の1年分')
    + '</div><div class="yr-optional">'
    '<label class="yr-switch"><input type="checkbox" id="yr-vary" aria-controls="yr-peak">'
    '月額制で通信量の多い月だけ料金が変わる</label>'
    '<div class="yr-grid" id="yr-peak" hidden>'
    + field('high', '多い月の月額（円）', '差額ではなくその月の全額')
    + field('months', '多い月の数（か月）', '1〜12')
    + '</div><label class="yr-switch"><input type="checkbox" id="yr-more" aria-controls="yr-costs">'
    '初期費用・通話料・残る家族の割引減も加える</label>'
    '<div class="yr-grid" id="yr-costs" hidden>'
    + field('fixed', '月額制の別費用（年額・円）', '不要なら0')
    + field('extra', '日数制の別費用（年額・円）', '不要なら0')
    + '</div></div>'
    '<div class="yr-answer" id="yr-answer" role="status" aria-atomic="true">'
    '<strong id="yr-title">月額と1回分の金額を入力してください。</strong>'
    '<p id="yr-total"></p><p id="yr-current"></p><small id="yr-scope"></small></div>'
    '<p><small>30日分を年12回とは決めず、購入日、有効期限、早く使い切った場合の再購入、'
    '自動更新や回線の維持条件を公式情報で確認してください。購入回数はご自身の予定で試算します。'
    '入力を送信・保存しません。</small></p>'
    '<button id="yr-clear" type="button" class="sim-reset">この比較を消去</button>'
    '</div></details>'
)

SCRIPT = r"""
(function () {
  "use strict";
  function read(raw, label, min, max, optional) {
    var t = String(raw == null ? "" : raw).trim().replace(/[０-９]/g, function (digit) {
      return String.fromCharCode(digit.charCodeAt(0) - 65248);
    }).replace(/，/g, ",");
    if (!t) {
      if (optional) return null;
      throw new Error(label + "を入力してください。");
    }
    if (!/^(?:[0-9]+|[0-9]{1,3}(?:,[0-9]{3})+)$/.test(t)) {
      throw new Error(label + "は整数で入力してください。");
    }
    var number = Number(t.replace(/,/g, ""));
    if (number < min || number > max) {
      throw new Error(label + "は" + min + "〜" + max.toLocaleString("ja-JP") + "で入力してください。");
    }
    return number;
  }
  function annual(v) {
    var base = read(v.base, "普段の月額", 0, 10000000);
    var unit = read(v.unit, "日数制の1回の購入額", 1, 10000000);
    var count = read(v.count, "年間の購入予定", 1, 999, true);
    var keep = read(v.keep, "今の契約の年額", 0, 100000000, true);
    var high = v.vary ? read(v.high, "多い月の月額", 0, 10000000) : 0;
    var months = v.vary ? read(v.months, "多い月の数", 1, 12) : 0;
    var fixed = v.more ? read(v.fixed, "月額制の別費用", 0, 100000000) : 0;
    var extra = v.more ? read(v.extra, "日数制の別費用", 0, 100000000) : 0;
    var monthly = base * (12 - months) + high * months + fixed;
    var limit = Math.max(0, Math.floor((monthly - extra) / unit));
    return {monthly:monthly, topup:count === null ? null : unit * count + extra,
      keep:keep, count:count, limit:limit, at:limit * unit + extra, next:(limit + 1) * unit + extra};
  }
  if (typeof module !== "undefined" && module.exports) module.exports.annual = annual;
  if (typeof document === "undefined") return;
  function el(key) { return document.getElementById("yr-" + key); }
  if (!el("body")) return;
  function yen(n) { return n.toLocaleString("ja-JP") + "円"; }
  function diff(cost, other) {
    if (cost === other) return "同額";
    return yen(Math.abs(cost - other)) + (cost < other ? "安い" : "高い");
  }
  function render(title, total, current, note, state) {
    el("title").textContent = title;
    el("total").textContent = total;
    el("current").textContent = current;
    el("scope").textContent = note;
    el("answer").dataset.state = state;
  }
  var fields = ["base","unit","count","keep","high","months","fixed","extra"];
  function update() {
    var v = {vary:el("vary").checked, more:el("more").checked};
    el("peak").hidden = !v.vary;
    el("costs").hidden = !v.more;
    fields.forEach(function (k) { v[k] = el(k).value; });
    if (!v.base.trim() && !v.unit.trim()) {
      render("月額と1回分の金額を入力してください。", "", "", "", "empty");
      return;
    }
    try {
      var a = annual(v);
      var threshold = a.limit ? "日数制が月額制を超えないのは年" + a.limit.toLocaleString("ja-JP") +
        "回まで。" + (a.limit + 1).toLocaleString("ja-JP") + "回目で上回ります。" :
        "日数制は1回目から月額制の年額を上回ります。";
      var totals = "月額制は年" + yen(a.monthly) + "。";
      if (a.topup === null) {
        totals += "日数制は" + (a.limit ? a.limit.toLocaleString("ja-JP") + "回で" + yen(a.at) + "、" : "") +
          (a.limit + 1).toLocaleString("ja-JP") + "回で" + yen(a.next) + "です。";
      } else {
        totals += "日数制は年" + a.count + "回で" + yen(a.topup) +
          "。月額制と比べて" + diff(a.topup, a.monthly) + "です。";
      }
      var current = a.keep === null ? "" : "今の契約（年" + yen(a.keep) + "）と比べると、月額制は" +
        diff(a.monthly, a.keep) + (a.topup === null ? "です。日数制は予定回数を入れると比べられます。" :
        "、日数制は" + diff(a.topup, a.keep) + "です。");
      render(threshold, totals, current, (v.vary ? "多い月の料金を反映。" : "月額は12か月同額。") +
        (v.more ? "2案の別費用込み。" : "初期費用などの別費用を含みません。") +
        "容量・通話・対応エリアもそろえて比較してください。", "ready");
    } catch (err) {
      render(err.message, "", "", "", "error");
    }
  }
  fields.forEach(function (k) { el(k).addEventListener("input", update); });
  ["vary","more"].forEach(function (k) { el(k).addEventListener("change", update); });
  el("clear").addEventListener("click", function () {
    fields.forEach(function (k) { el(k).value = ""; });
    el("vary").checked = el("more").checked = false;
    update();
    el("base").focus();
  });
  update();
  el("body").hidden = false;
}());
"""
