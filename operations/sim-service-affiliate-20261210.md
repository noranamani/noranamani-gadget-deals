# 格安SIM診断の楽天モバイル広告準備（2026-12-10）

現行の診断は利用者入力による候補A/Bの中立的な初年度費用計算。サービス名・料金・適合性を自動推定しない。診断の下に独立したPR枠のみ追加する。初期設定は disabled/null であり広告未掲載。Cloudflare本番の既存の検証済み日次バンドルにだけ反映し、旧Pages、プレビュー、診断式、商品価格・URL、Windows/API/定時処理、noteを変更しない。

## 所有者によるリンク発行（1回）
- 公式の報酬条件とリンク素材: https://affiliate.rakuten.co.jp/group/mobile/ および https://affiliate.rakuten.co.jp/guideline/rule/
- 楽天アフィリエイトにログインし、「URLからリンク作成」で https://network.mobile.rakuten.co.jp/ を入力して「テキストのみ」を選択。該当サービスの公式素材であること、公開先 https://noranamani-gadget-deals.pages.dev/ が登録済みであることを確認。
- 発行されたHTML全体を提供する。公式生成の文字列を加工・抽出しない。アカウント情報や認証情報は共有しない。
- 実素材を審査後、config/sim-service-affiliate.json の enabled/source_html をレビュー付きPRで更新する。検証対象外の形式は公開せず別途審査。素材が未発行なら広告は表示しない。
- CI成功後も当日公開済みの商品スナップショットは書き換えず、次の正常な日次Cloudflare公開で適用する。実ページと公式原文の一致、プライバシー説明、広告表示、GA4タグを読み取りで照合。実広告をクリックしない。公開ページの診断入力は外部に送らない。
- sim_service_click はクリックであり成果や売上ではない。報酬は楽天の公式成果レポートで確認。実際のGA4週次取得・収益計測は別途確認。広告停止時は enabled=false/source_html=null をレビューして次の正常公開へ。

費用0円。公式HTMLの検証と保存のテストは合成ID/fixtureのみ。報酬単価や契約成立は保証しない。
