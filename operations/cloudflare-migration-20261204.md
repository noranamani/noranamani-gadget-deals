# Cloudflare Pages並行公開・楽天広告導入（2026-12-04）
目的：無料枠内で広告・収益化に適した正式公開先へ段階移行する。既存のWindows 06:10取得、06:30編集、日曜note、価格履歴、API登録IP、認証情報、GitHub Pagesは変更しない。mainのconfig/site.jsonは収集世代のSHAと結び付いているので変更しない。

## 初期プロジェクト設定（所有者のCloudflare操作）
Workers & Pages > Pages > Gitリポジトリに接続。GitHub Appの許可対象に noranamani/noranamani-gadget-deals を追加。
- Project name: noranamani-gadget-deals（利用可能な場合）
- Production branch: cloudflare-release（mainではない）
- Framework preset: None
- Build command: 空欄（ビルド不要）
- Build output directory: site
- Root directory: 空欄
- Preview deployments: None（無効）
- Freeのまま。広告やAnalyticsはまだ追加しない。
このブランチの初期版は広告・商品リンクなしの準備ページだけ。実URLを確認する。想定URLと異なる場合は先にconfig・検証先をレビューして修正する。旧サイトを停止しない。

## 楽天と初期公開
新URLを楽天アフィリエイトのサイト情報に登録し、楽天ウェブサービスのアプリ登録条件を確認する。Affiliate ID/Access Key/トークンはチャット・GitHubに貼らない。登録とURLが確認できてから config/cloudflare-publication.json の affiliateSiteRegistered,enabled を両方 true にする。初期状態は両方false。楽天APIの取得・認証・期限を変更しない。

独立したCloudflare release workflowは当日06:50以降、3時間鮮度・商品/履歴/設定/編集のハッシュ・affiliate確認期限を既存publication_pipelineで検証し、同一の生成済みサイトbundleのみをcopyする。mainに商品/編集/noteを書き込まない。releaseブランチのみ非force push。同日同世代は再commitせず公開検証だけ。日曜note commitなどでmainが進んだ場合は既存ガードで停止し、次の定期起動で回復。初回実データ反映は鮮度条件を満たす次の実行。過去データを現在扱いにしない。公開先はnoindex、canonicalとsitemapは旧URL維持。Cloudflareは静的ファイルだけを配信。全HTML・feed・CSSをGETして元のbytesとnoindexを照合する。Cloudflare Web Analyticsの自動挿入等のHTML変換は初回検証まで有効にしない。ダッシュボードで最新commitのデプロイ完了も確認。GitHub Appがbotによるpushを受け付けるかは実環境で検証する。

## 次段階（未実施）
- 並行運用と実際の公開検証が通ったら、Cloudflare用canonical、OG、WebApplication JSON-LD、sitemap、robotsを整合させる。既存のnoteリンク、GA4ホスト別計測、Search Console登録も検証する。旧公開先に新サイトの案内/canonicalを設定し、安定確認後に旧側の収益化サイト配信を止める。Windows側site_configハッシュを無条件で書き換えない。
- 楽天アフィリエイト管理画面で公式の自動更新バナー（イチオシ企画等）を選び、正規のHTML素材を確認。元の商品リンク・画像・ID・成果報酬帰属を変更しない。提供素材を加工・推測せず、広告枠外のPR表記、適切な開示、外部スクリプト・Cookie等を確認する。未確認の広告コードは挿入しない。まず1枠でGA4の既存 affiliate_click と成果報酬レポートを比較する。AdSenseは後から追加申請。
- 12/16 00:00 JSTの既存affiliate確認期限は別途本人確認。移行を理由に延長しない。

## テスト
python -X utf8 -m unittest discover -s scripts -p "test_*.py" -v
初期プロジェクト作成後、Cloudflare gadget preview release の workflow_dispatch verify_only=true で準備ページの全ファイルとnoindexを読取検証する。承認前の実データ公開なし。

## 2026-12-04 登録確認
所有者のCloudflareデプロイ成功画面と楽天アフィリエイトの運営サイト一覧により、想定した新URLおよび新旧両URLの登録を確認した。previewのenabledとaffiliateSiteRegisteredをtrueにする。楽天ウェブサービスUIの11/24公式告知では管理画面はメンテナンス中、登録済みAPIは通常利用可能、次回案内は12/15まで。今回もAPI利用元・認証・既存アプリを変えず、既存サービスの静的出力を登録済みの新URLでnoindex並行公開する。アプリ情報の閲覧・更新、正式URL切替、既存affiliate確認期限の再確認は別段階。設定変更のmain pushは公開済みsetup/releaseの読取検証のみ実施し、時刻・鮮度・既存署名条件を緩めない。新規データ反映は06:55以降の定期処理。公式バナー未提供のため広告は未導入。

## 楽天公式キャンペーン広告（2026-12-04）
所有者提供の468×60、234×60の発行済みHTMLを config/rakuten-campaign-banners.json に原文のまま保存。正式な広告タグの属性・URL・サイズを一切変更しない。Cloudflare専用の検証済みbundleコピーに限り、トップのヒーロー直後に「広告・PR」と明記した1枠を挿入する。templateの内容は不活性で、初回の実コンテンツ幅に収まる1種類のみ展開する。極端に狭い画面は非表示、リサイズで自動再読込しない。提供元により企画が切り替わる。既存商品リンクの厳格な監査は変更せず、別の許可された広告タグとしてHTML形式・HTTPSホスト・対となるID・広告番号を照合。旧Pages/準備ページ/ツール/比較/カテゴリには追加しない。プライバシーポリシーへ画像配信・GA4のrakuten_banner_click（サイズのみ）を追記。テストはDOMスタブ・ローカルfixture・公開ファイル照合のみ。広告先へのテストクリックはしない。止める場合は設定を enabled=false、両サイズnullに変更し、次の検証済みリリースで反映。初回実データ公開と同時に広告を有効にする。規約: https://affiliate.rakuten.co.jp/guideline/rule/ 、自動更新: https://affiliate.rakuten.co.jp/guides/link/
