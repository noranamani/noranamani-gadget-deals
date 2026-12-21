"""Intent vocabulary and reviewed references. No prices, ad HTML or unpublished copy."""
from dataclasses import dataclass
from datetime import date, timedelta
import re
import unicodedata

SITE = "https://noranamani-gadget-deals.pages.dev"
RSS = "https://trends.google.com/trending/rss?geo=JP"
SEARCH = "https://search.google.com/search-console/performance/search-analytics"
TOOLS = {"sim-optimizer", "charger-planner", "product-selector"}
RISK = re.compile(
    r"発火|発熱|過熱|熱[いく]|膨[張ら]|膨れ|火災|焦げ|異臭|感電|分解|短絡|絶縁|水没|"
    r"リコール|初期化|フォーマット|消去|削除|データ.{0,3}(消|失)|復元|破損|改造|"
    r"車載|走行|運転|車内|停車|安全装置|レジストリ|ファームウェア|bios|回避|無効化|"
    r"初期状態|リセット|アンインストール|バッテリ|膨脹|高温|電気事故|recall|reset|erase|overheat"
)


def normalize(value):
    return re.sub(r"\s+", " ", unicodedata.normalize("NFKC", value).casefold()).strip()


SYMPTOMS = {
    "通信障害": r"通信障害|回線障害|通信不通|サービス障害|ネットワーク障害",
    "映像": r"映ら|映像.{0,6}(?:ない|出ず)|画面.{0,5}(?:出な|真っ暗)|no signal",
    "接続": r"つながら|繋がら|接続でき|ペアリングでき|認識しな",
    "充電": r"充電.{0,5}(でき|遅い|しな|止ま)|給電.{0,3}(不足|しな)",
    "断続": r"途切|切れる|不安定|音飛び|止まる|固まる",
    "費用": r"節約|料金|安く|見直|通信費|スマホ代",
    "設定": r"設定方法|設定.{0,3}わから|使い方|設定でき",
    "選定": r"比較|違い|後悔|選び|互換|対応機種|相性|非対応",
}


def symptoms(value):
    label = normalize(value)
    return [name for name, pattern in SYMPTOMS.items() if re.search(pattern, label)]


@dataclass(frozen=True)
class Topic:
    category: str
    intent: str
    # A product mention alone is not evidence of the problem.
    subject: str
    problem: str
    routes: tuple[str, ...]
    stop: str = ""
    refs: tuple[str, ...] = ()


TOPICS = {
    "android-usb": Topic("usb-c-cable", "AndroidからPCへの写真転送と充電専用ケーブルの見分け方",
        r"(?:android|アンドロイド)(?!\s*auto)(?=.*(?:usb|ケーブル|windows|パソコン|pc))",
        r"写真.{0,14}(?:出ない|見えない|表示されない|転送でき|取り込め)|usb.{0,10}(?:転送でき|充電だけ)",
        ("category-usb-c-cable", "product-selector"), refs=("transfer", "data-cable", "ports")),
    "hub-display": Topic("usb-c-hub", "USB-Cハブの映像切り分け",
        r"usb[ -]?(?:type[ -]?)?c|type[ -]?c|ドッ(?:ク|キング)|(?:usb|hdmi)ハブ",
        r"映ら|映像.{0,6}(?:ない|出ず|不安定)|画面.{0,4}(?:出な|真っ暗)|hdmi.{0,5}(?:認識|出ない|反応)|no signal",
        ("category-usb-c-hub", "product-selector"), refs=("dock", "display", "ports")),
    "family-data": Topic("mobile-router", "月単位と30日単位の通信費を家族の回線ごとに比較",
        r"楽天モバイル|rakuten最強|povo",
        r"料金|月額|比較|家族|何gb|使い切|違い|30日|有効期限|利用停止",
        ("sim-optimizer", "comparison-mobile-router-simfree"),
        refs=("usage", "rakuten", "povo", "period")),
    "mobile-budget": Topic("mobile-router", "月の通信費を減らす",
        r"格安sim|スマホ代|通信費|携帯代|デュアルsim|テザリング",
        r"高い|下げ|安く|費用|料金|見直|節約|乗り換|選び|比較",
        ("sim-optimizer", "category-mobile-router"), "既存の家族向け診断を改善"),
    "power-split": Topic("usb-charger", "複数台と必要W数",
        r"(?:45|65|100)\s*w|usb.{0,3}充電|充電器|usb[ -]?pd", r"選び|違い|何w|足り|同時|比較|遅い",
        ("charger-planner", "comparison-usb-charger-65w", "comparison-usb-charger-100w"),
        "既存の出力計算・比較を更新"),
    "laptop-power": Topic("usb-c-cable", "ノートPCの充電とケーブル",
        r"ノート(?:pc|パソコン)|usb[ -]?c|type[ -]?c", r"給電|充電.{0,4}(?:でき|遅|しな|止ま)|規格|相性",
        ("category-usb-c-cable", "charger-planner"), "給電・安全性を人が確認", ("ports",)),
    "in-car": Topic("carplay-android-auto", "車載接続と互換性",
        r"android ?auto|carplay|ai ?box|車載|ドラレコ|車用|カーナビ", r"接続|途切|相性|設定|繋が|つなが|比較|対応|違い",
        ("comparison-wireless-carplay", "category-carplay-android-auto"),
        "車載安全を人が確認", ("auto",)),
    "wireless": Topic("wireless-charger", "非接触充電の停止",
        r"(?<![a-z])qi2?(?![a-z])|ワイヤレス充電|magsafe", r"途切|止ま|遅い|できない|不安定|熱い",
        ("comparison-wireless-qi2",), "温度・安全性を人が確認"),
    "storage": Topic("microsd", "カードを認識しない",
        r"(?:micro ?)?sd(?:カード| card)|microsd|マイクロsd", r"認識|読め|対応|エラー|消え",
        ("category-microsd",), "データ保護を人が確認"),
    "earbuds": Topic("candidate", "通話中の音切れ・会議での聞こえ方",
        r"ワイヤレスイヤ[ホフ]ン|airpods|イヤホン|ヘッドセット|earfun|soundcore",
        r"途切|聞こえ|ノイズ|通話|選び|会議|比較|使え|切れ", (), "分類追加前に需要・手持ち検証を審査"),
    "portable": Topic("power-bank", "モバイルバッテリーの選定と注意事項",
        r"モバイルバッテリー|パワーバンク|power ?bank", r"機内|選び|充電|容量|比較|違い|対応",
        ("category-power-bank",), "電池の安全性を人が確認"),
    "move-in": Topic("candidate", "新生活の在宅作業・机まわり",
        r"新生活|新入学|テレワーク|オンライン会議|在宅勤務", r"必要|何を|選び|足り|比較|不安定|予算",
        ("product-selector", "charger-planner"), "1〜2月に再評価。既存テーマとの重複確認"),
}
# Restrict inferred model labels. Never retain an arbitrary headline, query or identifier.
MODELS = re.compile(
    r"(?<![a-z0-9])(?:iphone ?[1-9]\d?(?: pro max| pro| plus| air|e)?|"
    r"pixel ?[1-9]\d?(?: pro xl| pro|a)?|galaxy s\d{2}(?: ultra)?|"
    r"airpods(?: pro)?(?: [1-9])?|macbook (?:pro|air)|ipad(?: pro| air| mini)?|"
    r"dst-050bpbk|bsh4u100c1p(?:sv)?|povo2\.0|rakuten最強プラン)(?![a-z0-9])"
)


def classify(value):
    label = normalize(value)
    if re.search(SYMPTOMS["通信障害"], label):
        # An outage is not evidence of a plan's cost or a reason to recommend switching.
        return None, False, True, sorted(set(MODELS.findall(label)))
    topics = [key for key, t in TOPICS.items() if re.search(t.subject, label)]
    topics.sort(key=lambda k: k not in {"in-car", "wireless", "storage"})
    problems = [key for key in topics if re.search(TOPICS[key].problem, label)]
    # Use a single primary intent to prevent adding one query to multiple demand scores.
    return (problems or topics or [None])[0], bool(problems), bool(RISK.search(label)), sorted(set(MODELS.findall(label)))


@dataclass(frozen=True)
class Reference:
    title: str
    url: str
    role: str
    reviewed: date
    days: int

    @property
    def until(self):
        return self.reviewed + timedelta(days=self.days)

    def valid(self, today):
        return self.reviewed <= today < self.until


# Manually read official material. Only factual pointers for private review, no extraction rights inferred.
CHECKED = date(2026, 12, 18)
SOURCES = {
    "transfer": Reference("Google｜Android とパソコン間のファイル転送",
        "https://support.google.com/android/answer/9064445?hl=ja", "OSサポート", date(2026, 12, 21), 14),
    "data-cable": Reference("エレコム｜U2C-CC30NBK2 の対応転送速度と端子",
        "https://www.elecom.co.jp/products/U2C-CC30NBK2.html", "仕様", date(2026, 12, 21), 30),
    "dock": Reference("エレコム｜DST-050BPBK の映像出力条件",
        "https://www.elecom.co.jp/products/DST-050BPBK.html", "仕様", CHECKED, 30),
    "display": Reference("Microsoft｜Windows の外部モニター接続",
        "https://support.microsoft.com/ja-jp/windows/hardware/display-graphics/troubleshoot-external-monitor-connections-in-windows",
        "OSサポート", CHECKED, 30),
    "ports": Reference("Microsoft｜Windows の USB-C の問題",
        "https://support.microsoft.com/ja-jp/windows/hardware/usb/fix-usb-c-problems-in-windows",
        "OSサポート", CHECKED, 30),
    "usage": Reference("楽天モバイル｜請求対象になったデータ利用量の見方",
        "https://network.mobile.rakuten.co.jp/faq/detail/10001109/", "公式FAQ", CHECKED, 7),
    "rakuten": Reference("楽天モバイル｜Rakuten最強プランの適用条件",
        "https://network.mobile.rakuten.co.jp/fee/saikyo-plan/", "公式条件", CHECKED, 7),
    "povo": Reference("povo2.0｜通話＋データの仕様と利用停止条件",
        "https://povo.jp/spec/detail/", "公式条件", CHECKED, 7),
    "period": Reference("povo2.0｜データ追加3GBの有効期間",
        "https://povo.jp/topping-list/detail/3G_30d/", "公式条件", CHECKED, 7),
    "auto": Reference("Google｜Android Auto の接続", "https://support.google.com/androidauto/answer/6348190?hl=ja",
        "OSサポート", CHECKED, 14),
}

# No inference of display compatibility from a charging/data announcement.
ANNOUNCEMENTS = (
    ("usb-c-hub", "BSH4U100C1P", "2026-12-02", "4ポートと給電の発表。映像対応の証拠には使わない",
     "https://www.buffalo.jp/press/detail/20261202-02.html"),
    ("usb-c-hub", "5in1 / 6in1", "2026-11-25", "HDMI付きドックの発表。個別の互換性は要確認",
     "https://www.elecom.co.jp/news/new/20261125-01/"),
)

# Narrow applicability of each official reference. A matched symptom is not a diagnosis.
# Only link labels and original decision criteria, never copies of support content.
POINTERS = {
    "transfer": ("Android 14以降・本人のPC", "USBの使用目的", "ロック解除後にファイル転送を選べるか確認"),
    "data-cable": ("U2C-CC30NBK2・USB-C同士", "データ対応", "出力と転送速度の欄を区別。映像端子の互換性は別に確認"),
    "dock": ("DST-050BPBK", "端子の映像方式", "PC側に必要な方式を確認。別型番へ一般化しない"),
    "display": ("Windows 11・外部画面1台", "表示先と接続経路", "表示先を確認し、手持ちの機器で経路を一つずつ比較"),
    "ports": ("Windows 11・USB-C", "端子の機能差", "PC型番と端子の位置で仕様を確認。端子の形だけで決めない"),
    "usage": ("my 楽天モバイル", "請求対象の通信量", "利用明細で対象月ごとの使用量を確認"),
    "rakuten": ("Rakuten最強プラン・音声", "利用量に応じた料金", "普段と多い月に分けて料金帯と割引を照合"),
    "povo": ("povo2.0・通話＋データ", "維持条件", "直近180日の扱いと例外を公式条件で確認"),
    "period": ("povo2.0・データ追加3GB", "暦月と有効期間の差", "購入完了と満了、残量、自動購入を照合"),
    "auto": ("Android Auto", "車両側の対応", "安全審査待ち。自動で手順を提示しない"),
}
