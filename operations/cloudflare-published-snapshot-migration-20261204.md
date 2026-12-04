# 2026-12-04: 移行時だけ、公開済みの正常世代を再利用
所有者の方針変更：旧サイトの誘導は新サイトの動作確認後。翌日やnote・Search Consoleを待つことを移行の必須条件にしない。
- 旧Pagesの実公開成功run 47210880874 の immutable validated-publication artifact（15774779085、元コミット f3077bdeb762d10718f8f5478e24706611e704e7）を初回並行公開に利用。取得・編集・生成の時刻、hash、過去の公開証跡を維持。今朝の価格を現在の再取得価格とは表示しない。
- 元の時刻で既存artifact/collectionの検証を再実施し、現時点のaffiliate期限、公開先、元コミットとハッシュを確認。通常の3時間鮮度条件と日次receiptは変更しない。既に実データ公開済みなら置換しない。楽天API・旧Pages・Windows・noteへの書込なし。
- この1回限りのworkflowはmainに入った時に実行し、Cloudflareの公開ファイルを全照合する。旧サイトは誘導しない。検証後、正式SEOと旧転送を独立して切り替える。noteの実投稿・Search Consoleは独立して確認する。
