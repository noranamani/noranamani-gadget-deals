"""One owner-authorized menu CSS hotfix, independent of daily publication.
No product, HTML, status, original daily receipt, note or configuration writes.
Only this checked-out one-time workflow can publish the exact reviewed CSS.
"""
import hashlib
import json
import os
import pathlib
import subprocess
import sys
from datetime import datetime, timedelta, timezone

ROOT = pathlib.Path.cwd()
RELEASE = pathlib.Path(os.environ["MENU_RELEASE_CHECKOUT"])
BASE = "5e89a18652f89d413db48deb27829e9fe42a2e92"
MAIN = "ebf1ead63ea6d7cc54c154b858dd1fb0855dea3e"
REVIEW = "cdc027449bb0ade518bc17b2f98bfccd12fea2d6"
OLD_BLOB = "20c61a5638d1f9825b6a274acbc761dbdb39ef83"
NEW_BLOB = "f03c0e16d13eaf24621fca7412e8de73d9b63c42"
FILE = "site/assets/style.css"
JST = timezone(timedelta(hours=9))
def need(ok, message):
    if not ok:
        raise RuntimeError(message)
def git(*args, cwd=ROOT):
    return subprocess.check_output(["git", *args], cwd=cwd)
def sha(raw):
    return hashlib.sha256(raw).hexdigest()
def blob(raw):
    return hashlib.sha1(("blob %d\0" % len(raw)).encode("ascii")+raw).hexdigest()
def time_ok():
    now = datetime.now(JST)
    need(now.date().isoformat()=="2026-12-14" and 16 <= now.hour < 23, "MENU_HOTFIX_EXPIRED")
    return now
def remote(branch):
    out = git("ls-remote", "origin", "refs/heads/"+branch).decode("ascii").split()
    need(len(out)==2 and out[1]=="refs/heads/"+branch,"REMOTE_REF_INVALID")
    return out[0]
def file_hashes():
    site = RELEASE/"site"
    need(site.is_dir() and not site.is_symlink(),"SITE_MISSING")
    result={}
    for p in site.rglob("*"):
        need(not p.is_symlink(),"SITE_SYMLINK")
        if p.is_file(): result[p.relative_to(site).as_posix()]=sha(p.read_bytes())
    return result
def prepare():
    now=time_ok()
    need(os.environ.get("GITHUB_EVENT_NAME")=="push" and os.environ.get("GITHUB_REF")=="refs/heads/maintenance/menu-only-20261214" and os.environ.get("GITHUB_RUN_ATTEMPT")=="1" and os.environ.get("GITHUB_REPOSITORY")=="noranamani/noranamani-gadget-deals","OWNER_HOTFIX_EVENT_INVALID")
    need(remote("main")==MAIN and remote("cloudflare-release")==BASE,"PRODUCTION_REF_CHANGED")
    need(git("rev-parse","HEAD",cwd=RELEASE).decode().strip()==BASE,"WRONG_RELEASE")
    cfg=json.loads((ROOT/"config/cloudflare-publication.json").read_text())
    need(cfg=={"enabled":True,"affiliateSiteRegistered":True,"siteUrl":"https://noranamani-gadget-deals.pages.dev","mode":"production"},"PRODUCTION_CONFIG_CHANGED")
    status=json.loads((RELEASE/"site/release-status.json").read_text())
    collected=json.loads((ROOT/"data/collection-status.json").read_text())
    need(status=={"schemaVersion":1,"mode":"production","sourceCommit":"6e1e1a1ae50ceb8fc41e7c308a82ff1bcdaa2f28","collectedAt":collected["collectedAt"],"productsSha256":collected["productsSha256"]},"ORIGINAL_GENERATION_MISMATCH")
    need(datetime.fromisoformat(collected["collectedAt"]).astimezone(JST).date()==now.date() and collected["affiliateVerified"] is True and datetime.fromisoformat(collected["affiliateVerificationExpiresAt"])>now,"ORIGINAL_GENERATION_OR_AFFILIATE_HOLD")
    receipt_raw=(RELEASE/"windows-release-receipt.json").read_bytes()
    receipt=json.loads(receipt_raw)
    before=file_hashes()
    need(receipt["schemaVersion"]==1 and receipt["runId"]==49168520658 and receipt["files"]==before,"ORIGINAL_DAILY_RECEIPT_MISMATCH")
    path=RELEASE/FILE
    old=path.read_bytes()
    new=git("show", REVIEW+":docs/assets/style.css")
    need(blob(old)==OLD_BLOB and blob(new)==NEW_BLOB and old==git("show", "e6d7c90f21b4a4360da0ea093766d805beae673f:docs/assets/style.css"),"EXACT_CSS_SOURCE_MISMATCH")
    need(new.strip() in (ROOT/"docs/assets/style.css").read_bytes(),"HOTFIX_NOT_IN_MAIN")
    path.write_bytes(new)
    after=file_hashes()
    need(after=={**before,"assets/style.css":sha(new)} and (RELEASE/"windows-release-receipt.json").read_bytes()==receipt_raw,"NON_CSS_CHANGE")
    need(git("diff","--name-only",cwd=RELEASE).decode().splitlines()==[FILE],"UNEXPECTED_DIFF")
    print("MENU_HOTFIX_PREPARED original_receipt="+sha(receipt_raw)+" old_css="+sha(old)+" new_css="+sha(new)+" unchanged_site_files="+str(len(before)-1))
    # The original immutable daily receipt remains evidence for BASE, not
    # evidence of this CSS repair. No fresh daily-publication claim.
    return sha(old),sha(new),sha(receipt_raw)
if __name__=="__main__":
    old,new,receipt=prepare()
    time_ok()
    need(remote("main")==MAIN and remote("cloudflare-release")==BASE,"PRODUCTION_REF_CHANGED")
    git("add","--",FILE,cwd=RELEASE)
    git("-c","user.name=github-actions[bot]","-c","user.email=41898282+github-actions[bot]@users.noreply.github.com","commit","-m","Apply reviewed sidebar layout only (owner 2026-12-14)","-m",f"Reviewed CSS {REVIEW}; original daily receipt {receipt} preserved for parent {BASE}. This is NOT a daily product publication. Old CSS {old}; new CSS {new}. Workflow {os.environ['GITHUB_RUN_ID']}.",cwd=RELEASE)
    need(git("diff","--name-only",BASE,"HEAD",cwd=RELEASE).decode().splitlines()==[FILE],"UNEXPECTED_COMMIT_DIFF")
    need(remote("main")==MAIN and remote("cloudflare-release")==BASE,"PRODUCTION_REF_CHANGED")
    # Normal non-force push; concurrent release wins and rejects this commit.
    git("push","origin","HEAD:refs/heads/cloudflare-release",cwd=RELEASE)
    commit=git("rev-parse","HEAD",cwd=RELEASE).decode().strip()
    need(remote("cloudflare-release")==commit,"RELEASE_TIP_CHANGED")
    print("MENU_ONLY_RELEASE_COMMIT="+commit)
    with open(os.environ["GITHUB_OUTPUT"],"a",encoding="utf-8") as f:
        f.write("commit="+commit+"\n")
