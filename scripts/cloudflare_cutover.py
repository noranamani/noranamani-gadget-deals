"""Promote the verified public snapshot, then prepare legacy HTML redirects.

Migration copies the actual release, never collects data or marks a daily receipt.
"""
from __future__ import annotations
import argparse
import json
import re
import shutil
import time
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

import cloudflare_preview as cf
from check_live_tools import inspect_site, inspect_current_snapshot, fetch_public
from git_pipeline import valid_sha
from pipeline_common import PipelineError, load_json, timestamp, write_json

def real_status(site):
    status = load_json(site / "release-status.json")
    names = cf.paths_in(site)
    if (set(status) != {"schemaVersion", "mode", "sourceCommit", "collectedAt", "productsSha256"}
            or status["schemaVersion"] != 1 or status["mode"] not in {"preview", "production"}
            or not valid_sha(status["sourceCommit"])
            or not re.fullmatch(r"[0-9a-f]{64}", status["productsSha256"])
            or not cf.REQUIRED <= names
            or load_json(site / "feed.json").get("updatedAt") != status["collectedAt"]):
        raise PipelineError("CUTOVER_REAL_GENERATION_REQUIRED")
    timestamp(status["collectedAt"])
    return status

def promote(site, output):
    status = real_status(site)
    if status["mode"] != "preview" or output.exists():
        raise PipelineError("CUTOVER_PREVIEW_REQUIRED")
    names = cf.paths_in(site)
    shutil.copytree(site, output)
    cf.apply_production_seo(output, names)
    (output / "_headers").write_bytes(cf.PRODUCTION_HEADERS.encode("utf-8"))
    write_json(output / "release-status.json", {**status, "mode": "production"})

def verify_production(root, site):
    status = real_status(site)
    if status["mode"] != "production":
        raise PipelineError("CUTOVER_PRODUCTION_REQUIRED")
    # All files and noindex have already been checked against the actual
    # deployment by cloudflare_preview.py verify. Check real user-facing URLs.
    get = lambda name: fetch_public(name, site_url=cf.SITE)
    mid = load_json(root / "config/analytics.json")["ga4_measurement_id"]
    result = inspect_site(get, mid, site_url=cf.SITE)
    result.update(inspect_current_snapshot(get, status["collectedAt"], site_url=cf.SITE))
    for name, code in result.items():
        print("CUTOVER_LIVE_CHECK:", name, code)
    if any(code != "READY" for code in result.values()):
        raise PipelineError("CUTOVER_SITE_NOT_READY")
    print("CUTOVER_PRODUCTION_VERIFIED: published snapshot, not a new daily receipt")

def activate(root):
    cfg = cf.config(root)
    if not cfg["enabled"]:
        raise PipelineError("CUTOVER_DISABLED")
    write_json(root / "config/cloudflare-publication.json", {**cfg, "mode": "production"})

def redirect(name):
    url = cf.canonical_url(name)
    return ('<!doctype html><html lang="ja"><head><meta charset="utf-8">'
            '<meta name="viewport" content="width=device-width,initial-scale=1">'
            '<title>ガジェット比較サイトは移転しました</title>'
            '<link rel="canonical" href="' + url + '">'
            '<script>location.replace(' + json.dumps(url) + '+location.search+location.hash);</script>'
            '<meta http-equiv="refresh" content="0; url=' + url + '"></head>'
            '<body><h1>サイトは移転しました</h1><p><a href="' + url +
            '">新しいページはこちら</a></p></body></html>\n')

def redirects(site, output):
    status = real_status(site)
    if status["mode"] != "production" or output.exists():
        raise PipelineError("CUTOVER_PRODUCTION_REQUIRED")
    names = sorted(n for n in cf.paths_in(site) if n.endswith(".html"))
    output.mkdir(parents=True)
    for name in names:
        (output / name).write_text(redirect(name), encoding="utf-8")
    (output / ".nojekyll").write_bytes(b"")
    (output / "robots.txt").write_text("User-agent: *\nAllow: /\nSitemap: " + cf.LEGACY + "/sitemap.xml\n", encoding="utf-8")
    (output / "sitemap.xml").write_text('<?xml version="1.0" encoding="UTF-8"?>\n'
        '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">' +
        "".join("<url><loc>" + cf.LEGACY + "/" + n + "</loc></url>" for n in names) + "</urlset>\n", encoding="utf-8")
    # A static host cannot redirect JSON. Retain the real last timestamp and
    # point API consumers to the new feed; do not represent the snapshot as fresh.
    feed = load_json(site / "feed.json")
    write_json(output / "feed.json", {**feed, "movedTo": cf.SITE + "/feed.json"})
    print("LEGACY_REDIRECTS_PREPARED:", len(names))

def verify_legacy(site):
    names = sorted(n for n in cf.paths_in(site) if n.endswith(".html"))
    for attempt in range(5):
        try:
            for name in names:
                url = cf.LEGACY + ("/" if name == "index.html" else "/" + name)
                req = urllib.request.Request(url, headers={"Cache-Control":"no-cache", "User-Agent":"gadget-legacy-redirect-check/1"})
                with urllib.request.urlopen(req, timeout=12) as response:
                    if response.status != 200 or response.read(10000).decode("utf-8") != redirect(name):
                        raise PipelineError("LEGACY_REDIRECT_NOT_VISIBLE")
            print("LEGACY_REDIRECTS_VERIFIED:", len(names))
            return
        except (OSError, ValueError, PipelineError):
            if attempt == 4:
                raise
            time.sleep(15)

def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("mode", choices=["promote","verify-production","activate","redirects","verify-legacy"])
    p.add_argument("--root", type=Path, default=Path.cwd())
    p.add_argument("--site", type=Path)
    p.add_argument("--output", type=Path)
    a=p.parse_args()
    if a.mode=="promote": promote(a.site,a.output)
    elif a.mode=="verify-production": verify_production(a.root,a.site)
    elif a.mode=="activate": activate(a.root)
    elif a.mode=="redirects": redirects(a.site,a.output)
    else: verify_legacy(a.site)
if __name__ == "__main__":
    main()
