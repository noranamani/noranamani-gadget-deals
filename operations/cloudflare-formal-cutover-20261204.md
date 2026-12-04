# Cloudflare 正式公開・旧 Pages 転送への段階移行
2026-12-04: 所有者が Cloudflare への一本化、旧 Pages の無期限転送維持を承認。

この PR は正式公開用の生成・検証処理のみを準備する。config/cloudflare-publication.json は preview のまま。旧 Pages、Windows タスク、API登録、note投稿、台帳を変更しない。

1. 初回実データ preview と広告表示を確認し、公開監査の全ファイル照合を確認する。
2. W49 の実 note 公開と新URLを確認。楽天ウェブサービス側の登録条件も確認。
3. 前日までの preview receipt と全公開ファイルの検証成功を確認後、mode を production に変更。次の新しい鮮度検証済み日次世代でのみ適用する。canonical/OG/JSON-LD/sitemap/robots を Cloudflare の URL に変換。既存の site.json は変更しない。
4. Cloudflare の全ファイル公開検証と、GA4/無料ツール/広告の動作を確認。Search Console の新 URL-prefix プロパティに所有権を設定し、新 sitemap を送信する。
5. Windows が参照する publication_receipt、日次監視、無料ツール監視、日曜の素材保存と Pages デプロイの依存を切り離し、Cloudflare の実公開 receipt を利用できるようにする。旧 Pages を無効にしない。旧公開ファイルの全 URL を個別に対応付け、転送先の存在を確認する。feed.json 等の非HTML利用者への影響も確認。
6. 旧 Pages を独立した転送用 artifact に切替。即時 meta refresh と手動リンク、必要ならクエリ/フラグメント保持。旧コンテンツの毎日デプロイを止めるが、日次データ取得・note素材生成・新サイト公開は継続。旧 URL の公開検証と新サイト検証に成功するまで切替しない。転送は無期限維持。

この変更で 5/6 はまだ実行しない。正式公開に失敗した場合は旧 Pages を残し、次回実行で回復する。旧コンテンツを削除する前にロールバック可能な公開済み artifact を確保する。
