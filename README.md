# noranamani GADGET DEALS

楽天市場の商品比較・価格履歴・特価候補を掲載する静的サイトです。

正式公開先は [Cloudflare Pages](https://noranamani-gadget-deals.pages.dev/) です。2026-12-04の正式移行では31ファイルの実公開と旧26ページの転送を確認しました。GitHub Pagesは旧リンクの無期限転送用に保持し、旧サイトへの日次コンテンツ配信は停止しています。Windowsは引き続き商品取得・編集を担当します。

- 毎日06:10 JST: WindowsタスクからPythonを直接実行し、商品・価格履歴を同一世代で検証・反映。
- 毎日06:30 JST: 既存の編集タスクで日次コメントを更新。
- 日曜06:40 JST: 既存の編集タスクでnote編集JSONを更新。
- 毎日06:55 JST: Cloudflareの検証済みデータ公開（07:25、07:55、08:15の復旧枠あり）。日曜だけ別経路でnote生成物をmainに保存。

移行手順、認証、非公開設定、編集タスクの変更案、切り戻し、未検証項目は [Windows移行手順](operations/windows-migration.md) を参照してください。現行の公開先は config/cloudflare-publication.json の production 設定で管理します。

取得カテゴリはconfig/queries.jsonから動的に読みます。値下がり判定は保存履歴との比較で、市場全体の最安値を示しません。履歴を切り捨てず、欠測日の価格を作りません。商品にない仕様は推測しません。掲載リンクには楽天アフィリエイトを使用します。

標準ライブラリのみのPython 3.12とGitを使用します。API認証情報はWindows資格情報マネージャーから取得し、コード・ログ・Gitに保存しません。TLS検証は常に有効です。アフィリエイト帰属確認が済むまで本番反映を止めます。

オフライン検証:

```powershell
python -X utf8 -m unittest discover -s scripts -p "test_*.py" -v
```

旧Oracle用シェル3本は誤実行を防ぐため停止します。引数なしfetch_rakuten.pyも動作しません。復旧時に古い処理を無条件で再開しないでください。
