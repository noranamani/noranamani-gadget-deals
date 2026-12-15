"""One-time owner-authorized notice-only maintenance of the existing snapshot.
No new product generation, price or affiliate data, analytics, config or receipt writes.
"""
import hashlib
import json
import os
from pathlib import Path
import subprocess
from datetime import datetime
import cloudflare_preview as cf
from price_freshness import decorate, is_price_page, notice_markup, JST, MARKER

ROOT = Path.cwd()
RELEASE = Path(os.environ["NOTICE_RELEASE_CHECKOUT"])
SITE = RELEASE / "site"
BASE = "3797d48afc5e670c37c7bee50c5b5181bfeb7503"
MAIN = "789478e90ddd43babb2c55260e2b79c0b2ead00d"
COLLECTED = "2026-12-14T21:10:06.165975Z"
PRODUCT = "38b7b243b929756cfd411c9f863657b19773b0d8f93cd702611d7e10346d60df"

def need(ok, reason):
    if not ok:
        raise RuntimeError(reason)

def git(*args, cwd=ROOT):
    return subprocess.check_output(["git", *args], cwd=cwd)

def remote(branch):
    out=git("ls-remote","origin","refs/heads/"+branch).decode("ascii").split()
    need(len(out)==2 and out[1]=="refs/heads/"+branch,"REMOTE_REF_INVALID")
    return out[0]

def check_refs():
    need(remote("main")==MAIN and remote("cloudflare-release")==BASE,"PRODUCTION_REF_CHANGED")

def check_time():
    now=datetime.now(JST)
    need(now.date().isoformat()=="2026-12-15" and (10,0)<=(now.hour,now.minute)<(23,45),"NOTICE_AUTHORIZATION_EXPIRED")
    return now

def sha(raw):
    return hashlib.sha256(raw).hexdigest()

def hashes():
    return {name:sha((SITE/name).read_bytes()) for name in cf.paths_in(SITE)}

def main():
    now=check_time()
    need(os.environ.get("GITHUB_EVENT_NAME")=="push" and os.environ.get("GITHUB_REF")=="refs/heads/maintenance/price-notice-only-20261215" and os.environ.get("GITHUB_RUN_ATTEMPT")=="1" and os.environ.get("GITHUB_REPOSITORY")=="noranamani/noranamani-gadget-deals","NOTICE_EVENT_INVALID")
    check_refs()
    need(git("rev-parse","HEAD",cwd=RELEASE).decode().strip()==BASE,"WRONG_RELEASE")
    need(not git("status","--porcelain",cwd=RELEASE),"DIRTY_RELEASE")
    need(cf.config(ROOT)=={"enabled":True,"affiliateSiteRegistered":True,"siteUrl":cf.SITE,"mode":"production"},"CONFIG_CHANGED")
    status=json.loads((SITE/"release-status.json").read_bytes())
    collection=json.loads((ROOT/"data/collection-status.json").read_bytes())
    need(status=={"schemaVersion":1,"mode":"production","sourceCommit":"1ccbfd9f88264499c826b20d89188d40895d5295","collectedAt":COLLECTED,"productsSha256":PRODUCT},"GENERATION_CHANGED")
    need(collection["collectedAt"]==COLLECTED and collection["productsSha256"]==PRODUCT and collection["affiliateVerified"] is True and datetime.fromisoformat(collection["affiliateVerificationExpiresAt"])>now,"AFFILIATE_OR_GENERATION_HOLD")
    receipt_path=RELEASE/"windows-release-receipt.json"
    receipt_bytes=receipt_path.read_bytes()
    receipt=json.loads(receipt_bytes)
    before=hashes()
    need(receipt["schemaVersion"]==1 and receipt["runId"]==49401537703 and receipt["files"]==before and len(before)==39,"ORIGINAL_RECEIPT_MISMATCH")
    # First confirm that the exact existing snapshot is actually public.
    need(cf.verify_public(SITE)==38,"OLD_PUBLIC_MISMATCH")
    pages=sorted(name for name in before if is_price_page(name))
    need(len(pages)==29 and all("/" not in p for p in pages),"PRICE_PAGE_SET_CHANGED")
    marker=notice_markup(COLLECTED).encode("utf-8")
    expected=dict(before)
    for name in pages:
        path=SITE/name
        original=path.read_bytes()
        new=decorate(original.decode("utf-8"),name,COLLECTED).encode("utf-8")
        need(new.count(marker)==1 and new.replace(marker,b"",1)==original,"NON_NOTICE_CHANGE")
        need(new.startswith(b"<!doctype html>"),"UNEXPECTED_PAGE")
        path.write_bytes(new)
        expected[name]=sha(new)
    need(hashes()==expected and receipt_path.read_bytes()==receipt_bytes,"NON_NOTICE_OR_RECEIPT_CHANGE")
    changed=["site/"+name for name in pages]
    need(sorted(git("diff","--name-only",cwd=RELEASE).decode().splitlines())==changed,"UNEXPECTED_DIFF")
    check_time()
    check_refs()
    git("add","--",*changed,cwd=RELEASE)
    git("-c","user.name=github-actions[bot]","-c","user.email=41898282+github-actions[bot]@users.noreply.github.com","commit","-m","Add reviewed price snapshot notice to existing published pages only","-m",f"Owner 2026-12-15; reviewed #62 at {MAIN}; original daily receipt {sha(receipt_bytes)} retained as history for parent {BASE}; no new daily generation. 29 HTML notices only. Run {os.environ['GITHUB_RUN_ID']}.",cwd=RELEASE)
    need(sorted(git("diff","--name-only",BASE,"HEAD",cwd=RELEASE).decode().splitlines())==changed,"UNEXPECTED_COMMIT_DIFF")
    check_time()
    check_refs()
    git("push","origin","HEAD:refs/heads/cloudflare-release",cwd=RELEASE)
    tip=git("rev-parse","HEAD",cwd=RELEASE).decode().strip()
    need(remote("cloudflare-release")==tip,"RELEASE_TIP_CHANGED")
    print("PRICE_NOTICE_ONLY_RELEASE="+tip+" price_pages=29 unchanged_site_files=10 original_receipt="+sha(receipt_bytes))
    with open(os.environ["GITHUB_OUTPUT"],"a",encoding="utf-8") as f:
        f.write("commit="+tip+"\n")

if __name__=="__main__":
    main()
