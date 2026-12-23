"""Reserved standalone asset for Pages. Keep out of articles, the sitemap, and events."""

NAME = "404.html"
PROBE = "/site-check/missing-page"
CONTENT = """<!doctype html>
<html lang="ja"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="robots" content="noindex,follow">
<meta name="description" content="お探しのページが見つかりません。noranamani GADGET DEALSの案内から探し直してください。">
<title>ページが見つかりません｜noranamani GADGET DEALS</title>
<style>
*{box-sizing:border-box}
body{margin:0;background:#f6f8f9;color:#243949;font:1rem/1.75 system-ui,sans-serif;overflow-wrap:anywhere}
main{max-width:38rem;margin:clamp(1rem,10vh,6rem) auto;padding:clamp(1.2rem,5vw,2.5rem);background:white;border-top:5px solid #243f67;border-radius:12px}
p{margin:.8rem 0}strong{color:#284c80}small{display:inline-block;background:#e7effa;color:#284c80;padding:.14em .75em;border-radius:1.2em;font-weight:700;letter-spacing:.06em}
h1{line-height:1.5;font-size:clamp(1.28rem,4.8vw,1.85rem);margin:1rem 0}
nav{display:grid;gap:.65rem;margin-top:1.4rem}
a{display:block;padding:.7rem .9rem;color:#284c80;font-weight:700;border:1px solid #284c80;text-decoration:none;border-radius:.7rem}a:first-child{background:#243f67;color:white}
a:focus-visible{outline:3px solid #aa4d12;outline-offset:3px}a:hover{text-decoration:underline;text-underline-offset:.2em}
</style></head>
<body><main><p><strong>noranamani GADGET DEALS</strong></p><small>404</small>
<h1>ページが見つかりません</h1>
<p>URLが違うか、ページが移動した可能性があります。用途から商品を選ぶか、カテゴリから探し直せます。</p>
<nav aria-label="探し直す"><a href="/product-selector">用途から商品を選ぶ</a><a href="/categories">カテゴリ一覧を見る</a><a href="/">トップに戻る</a></nav>
</main></body></html>
""".encode("utf-8")
