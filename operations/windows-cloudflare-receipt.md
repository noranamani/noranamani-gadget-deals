# Windowsから確認するCloudflare正式公開

## 2026-12-04 JST の調査

依頼は正式移行用の実装・オフライン検証・PRまで。調査時のmainは `20c1794ae8a17ef5101ce9c662a2c8abb58f6f09`。#38〜#41はマージ済み。#42はレビュー中（検証対象 `8d9892dd509c50399c762d84eb9f2b12a8d1138a`）。#42が正式向けcanonical・robots・全ページ検査を提供する。今回の差分は同PRのファイルを編集しない。

|本番で確認した項目|結果|
|---|---|
|Windows通常・復旧|両方有効。通常06:10、復旧06:15から10分間隔で2時間、ログオン2分後にも復旧。ログオン中のみ、IgnoreNew、75分。両方の実行先とcode-sourceは `21c694a2cda2905c28c4c91504bb7ab904fee874`。|
|12/4の実行|商品取得・日次編集・サイト生成は成功。通常実行は06:50にGitHubのworkflow一覧GETで `PUBLICATION_STATE_UNAVAILABLE`、終了1。06:55の復旧が公開済みを照合、08:15の最終復旧の終了値は0。日次状態は完了。[旧サイトの成功記録](https://github.com/noranamani/noranamani-gadget-deals/actions/runs/47210880874)|
|公開先|旧トップは社内プロキシからHTTP 200、更新表示あり。Cloudflareのrelease-statusへのGETは同経路でHTTP 403。403の発行元は未特定。releaseブランチのstatusはsetup。既存Actionsで公開ファイル読取照合成功、実商品リリースのステップはskip。[Cloudflare初期検証](https://github.com/noranamani/noranamani-gadget-deals/actions/runs/47249545631)|
|楽天・note|暫定継続の読取確認は12/15末JSTまで有効。既存の収集・保存・API回数・帰属確認を維持。#41でW49以降の新規素材に新URLを使用。note-cloudの手順は準備ページ・通信エラー時に予約前に停止。今回の実投稿は対象外。[note-cloud運用記録](https://github.com/noranamani/noranamani-note-cloud/blob/main/docs/note-cloudflare-link-cutover-20261204.md)|

## 運用モードと証跡

唯一の選択元は `config/cloudflare-publication.json`。 `config/site.json` は収集時のハッシュに含まれるので、この移行で書き換えない。

|設定|正式判定|公開処理|
|---|---|---|
|enabled=false、mode=preview|従来のGitHub Pages|Cloudflare商品リリースは停止|
|enabled=true、mode=preview|従来のGitHub Pages|Cloudflareは独立して並行公開、noindex|
|enabled=true、mode=production、登録確認済み|Cloudflareの当日実配信|独立Actionsがreleaseブランチを通常push。旧日次workflowの商品デプロイとWindowsのdispatchを抑止。旧URLの転送は別管理|

- 旧経路は `github_publication.py` と `publication_gate.py` の実際のPublish Pagesステップを使用。正式モードではこの判定を通らない。日次06:50のActionsと編集push用の補完処理にも同じ選択を適用する。
- Windowsの06:10収集、06:30編集、日曜06:40編集、06:50からのサイト・素材検証は継続。商品/履歴/編集の鮮度、取得日時、商品ハッシュ、実時刻、排他とGit競合停止を維持する。
- 正式モードの書込元はCloudflare release workflowの既存スケジュール（06:55、07:25、07:55、08:15）。検証した全ファイルのSHA-256とwriter実行IDを静的サイト外の `windows-release-receipt.json` に保存し、生成物と一緒に一度だけ通常push。writerはその証跡のSHA-256をActionsのステップ名に記録する。
- Actionsが正規URLをHTTPSでGET。リダイレクト、非200、過大応答を拒否し、全HTML・CSS・公開JSON・sitemap等を検証済みファイルとバイト照合する。正式SEO、比較ページ集合、無料ツールの操作要素・GA4、feed・ホームの表示時刻、robotsを確認。検査前後に世代と鮮度を再確認し、同じ証跡を指す `Cloudflare live` ステップで成否を記録する。
- WindowsはGitHubだけを読む。対象日のwriterの証跡と同一ハッシュの最新の実HTTP検査が両方成功し、releaseの先端・商品ハッシュ・取得日時・元コミットが整合した時だけ、既存の日次状態へ確認したrun IDと証跡のSHA-256を記録する。日曜にnoteだけが進んだ場合は同一履歴上の限定パス差分を許容。その他の差異は停止する。
- 日曜素材は既存のActionsと独立復旧がmainへ保存する。Windowsは当週素材のファイルと来歴を確認する。Cloudflareのrun IDをnote保存に流用しない。サイト失敗でもローカルの検証済み素材は保持し、素材失敗でも日次公開判定は継続する。noteの投稿台帳・既存記事は対象外。

## 障害・復旧

|状況|動作と復旧|
|---|---|
|PC再起動・ログオフ|通常ユーザーのログオン復帰後、既存復旧タスクが同日の状態を再読。取得枠を失った日は過去価格を補完しない。|
|GH通信障害・Git競合|既存GETの上限・時間枠内で再確認。世代変更・書込み結果不明時は停止。状態・dispatch記録を保全する。|
|Cloudflare遅延・前日・setup・同日競合|当日の正式世代だけを採用。Windowsの取得待ちは最大12分で読取のみ。HTTP伝播はActionsで限定再照合し、次の既存復旧枠でも同一世代に対するpushを重ねない。|
|比較・ツール・広告・出力異常|生成時検証と公開後の全ファイル照合。writer成功だけではWindowsの公開成功記録を作らない。|
|note失敗・楽天帰属期限切れ|note側の独立処理・台帳を維持。期限切れの収集・公開条件は元のまま停止。本人による帰属再確認が必要。|

## 切替と切り戻し

1. 先に#42と本PRの両方をレビュー。取り込んだ最終SHAをWindowsで全回帰・読取検証する。設定はpreviewを保持。
2. **切替前にバックアップ**。正常時のタスク2件のXML、固定コードとcode-source、私有設定、実行状態、mainとreleaseのSHAを同期外の保護領域に保存し、別領域で復元とハッシュを確認する。既存の固定版配置手順で通常・復旧の両方を同じ新SHAへ向ける。タスクのトリガーや資格情報には変更不要。
3. 当日の正規データによる並行公開を確認。比較・ツール・広告・解析、楽天側の登録・期限、新note素材と独立した投稿結果、正式SEO・外部登録の条件を所有者が確認する。未確認ならpreviewを維持する。
4. 承認後の新しい商品世代から既存設定をproductionに変更する。同一世代のモード変更、準備ページからの直接切替は#42で拒否する。初回はwriterとlive検査のrun ID、Windowsの状態、公開サイトを照合。その後に別作業で旧URLの全パスの転送を確認する。
5. 障害時は旧公開内容・state・価格履歴・note台帳を保持。必要なら承認のうえ元のpreview設定を通常コミットで戻し、次の正規世代で旧PagesのPublish Pagesと実サイトを確認する。転送を既に導入していれば旧サイト側の転送設定も復元する。固定版の問題は保管したコード参照と両タスクのXMLをセットで戻す。古い価格の強制再公開、状態初期化やforce pushは復旧手段に含めない。

実機の本番切替・転送・ロールバックは未実施。検証にはDドライブの一時領域、モック、Git原本を使用。公開料金プランやサービス契約への変更はない。無料枠の残量、将来のActions開始時刻、実機のログオン継続、広告の成果、noteの実投稿はこの検証の対象外。回帰件数・CI・最新コミットは本PRの作業記録を参照。
