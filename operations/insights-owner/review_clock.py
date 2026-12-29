"""User-invoked checks and a console-free entry point for the existing private kit."""
from __future__ import annotations

import hashlib
import json
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path
import subprocess
import sys

JST = timezone(timedelta(hours=9))
HOME = Path(__file__).resolve().parent
LAUNCH = HOME.parent / "f2311a0"  # Preserve the registered tasks and their working directory.
KIT = HOME.parent / "weekly-bridge-v4"
INBOX = HOME.parent.parent / "media-review"
DRIVE = Path("D:/GoogleDrive")
SITE = KIT / "reference-8b2cdf2"
REVIEW = HOME.parent.parent / "gadget-review"
LOGS = HOME / "logs"
PIN = "b1b72d32a336f29d865686b1c3d71f1ee8d14fc935454718d91fd84f3255c3d8"
PHASES = ("daily", "weekly")
FEEDS = ("trends", "network", "news_release", "product", "support")
SUCCESS = ("ok", "unchanged")


def need(ok, reason):
    if not ok:
        raise ValueError(reason)


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def plain(path):
    need(path.resolve() == path and not path.is_symlink() and not path.is_junction(), "linked-path")
    return path


def validate_kit(kit):
    root = plain(kit)
    index = plain(root / "sha256.json")
    need(sha(index) == PIN, "manifest-mismatch")
    items = json.loads(index.read_bytes())
    need(len(items) == 60, "manifest-count")
    seen = set()
    for file in root.rglob("*"):
        plain(file)
        if file.is_file() and file != index:
            name = file.relative_to(root).as_posix()
            need(name in items and sha(file) == items[name], "unexpected-or-modified-file")
            seen.add(name)
    need(seen == set(items), "missing-file")


def preflight():
    need(os.name == "nt" and sys.version_info[:2] == (3, 12), "runtime")
    need(plain(HOME).drive.upper() == "D:" and Path.cwd() in (plain(LAUNCH), plain(KIT)), "working-directory")
    need(datetime.now().astimezone().utcoffset() == timedelta(hours=9), "timezone")
    manifest = json.loads(plain(HOME / "runtime.json").read_bytes())
    exe = Path(sys.executable)
    need(manifest["version"] == 1 and sha(plain(HOME / "review_clock.py")).upper() == manifest["worker"],
         "runtime-hash")
    for name in ("python", "pythonw"):
        path = plain(exe.with_name(name + ".exe"))
        need(path == Path(manifest[name]["path"]) and sha(path).upper() == manifest[name]["sha256"],
             "python-changed")
    validate_kit(KIT)
    need(plain(REVIEW / ".gadget-review-v1").read_bytes() == b"private-v1", "workspace")
    for name in ("observations", "reports", "reviews", "inputs"):
        need(plain(REVIEW / name).is_dir(), "workspace-folders")
    need(not (REVIEW / ".busy").exists(), "busy")
    need(not any((p / ".git").exists() for p in (HOME, *HOME.parents, REVIEW)), "private-only")


def arguments(exe, phase, run):
    need(phase in PHASES and type(run) is bool, "unknown-option")
    cmd = [str(exe), "-B", "-s", "-E", "-X", "utf8", "-m", "insights", "cycle",
           "--phase", phase, "--workspace", str(REVIEW)]
    if phase == "weekly":
        cmd.extend(["--site", str(SITE), "--limit", "1"])
    if run:
        cmd.append("--run")
    return cmd


def summarize(phase, run, status, code, now):
    expected = now.date().isoformat() if phase == "daily" else now.strftime("%G-W%V")
    need(type(status.get("published")) is int and status["published"] == 0 and
         status["period"] == expected and status["phase"] == phase and
         status["mode"] == ("run" if run else "check") and
         (code, status["status"]) in ((0, "ok"), (2, "review")), "unconfirmed-result")
    data = status["stages"]
    out = {"phase": phase, "period": expected, "mode": status["mode"], "exit": code,
           "status": status["status"], "published": 0}
    technical = status.get("technical", "complete" if code == 0 else "partial")
    editorial = status.get("editorial", "clear")
    need(technical in ("complete", "partial", "invalid") and editorial in ("clear", "held")
         and (technical == "complete") == (code == 0), "inconsistent-summary")
    out.update(technical=technical, editorial=editorial)
    if phase == "daily":
        if run:
            count = sum(data.get(k) in SUCCESS for k in FEEDS)
            need(count == 5 or code == 2, "feed-state")
            out.update(feedsOk=count, feedsMissing=5-count)
        else:
            need(data["feedsPlanned"] == 5, "feed-plan")
            out["feedsPlanned"] = 5
    else:
        made = data.get("made")
        need(made is None or type(made) is int and made in (0, 1), "draft-count")
        result = data.get("topics")
        if result not in ("ready", "done", "kept") or made is None:
            action = "assessment_incomplete"
        elif not run:
            action = "assessment_check_only"
        elif result == "kept":
            action = "kept"
        elif made:
            action = "draft_pair"
        elif data.get("proof") != "ok" or data.get("referencesDue"):
            action = "held_for_review"
        elif data.get("search") != "ok" or data.get("trendDays") != 7 or data.get("officialFeeds") != 4:
            action = "no_draft_partial_signals"
        else:
            action = "no_eligible_topic"
        out.update(selection=action, made=made)
        for key in ("site", "topics", "weekly", "weeklyReason", "pages", "pagesReason", "search",
                    "proof", "articles", "releasedMatches", "archiveMatches", "invalidArchives",
                    "trendDays", "officialFeeds", "referencesDue"):
            if key in data:
                value = data[key]
                need(type(value) is int or value in ("missing", "ready", "invalid", "blocked",
                     "not-supplied", "no-rows", "ok", "done", "kept", "review", "observed",
                     "different-week", "no-current-period", "no-page-observations", "no-observations",
                     "baseline"), "unexpected-status")
                out[key] = value
    return out


# An additional view only. Do not feed this back into weekly selection or mutate receipts.
def prioritize(report, titles, blocked):
    need(report["publishable"] is False and report["bulletins"]["evidenceForDrafts"] is False, "unsafe")
    history, queries = report["pastSevenDays"], report["search"]
    manual = set(history["manual"]) | set((queries or {}).get("manual", [])) | set(blocked)
    news = report["bulletins"]["items"]
    # Cross-source matches are leads. A release and an outage are never user demand.
    devices = {}
    for item in news:
        for device in item["models"]:
            record = devices.setdefault(device, {"noticeCount": 0, "manual": False, "sources": []})
            record["noticeCount"] += 1
            record["manual"] |= item["manual"]
            record["sources"].extend(item["sources"])
    for key in set(history["models"]) | set((queries or {}).get("models", [])) | devices.keys():
        record = devices.setdefault(key, {"noticeCount": 0, "manual": False, "sources": []})
        record["trendDays"] = len(history["models"].get(key, []))
        record["seenInSearch"] = key in (queries or {}).get("models", [])
        record["sources"] = sorted(set(record["sources"]))
        record["distinctChannels"] = sum(map(bool, (record["noticeCount"], record["trendDays"],
                                                     record["seenInSearch"])))
    actions = []
    # The broad cost concern overlaps the already released comparison. Other USB-C
    # problems have different outcomes (charge, file transfer, display) and remain distinct.
    related = {"mobile-budget": "family-data"}
    for row in report["candidates"]:
        key = row["topic"]
        slug = "guide-" + related.get(key, key)
        target = slug if slug in titles else None
        references = [report["references"][ref] for ref in row["refs"]]
        due = [r["url"] for r in references if r["valid"] is not True]
        days = len(history["topics"].get(key, {}).get("problemDays", []))
        exposure = (row["gsc"] or {}).get("problemImpressions")
        change = (report["problemImpressionChange"] or {}).get(key)
        if key in manual or due or related.get(key) in blocked:
            action = "safety_or_source_review"
        elif target:
            action = "review_existing"
        elif key in report["reviews"]:
            action = "review_saved"
        elif row["eligible"] and references:
            action = "weekly_candidate"
        elif days or exposure:
            action = "check_unresolved_problem"
        else:
            action = "monitor"
        actions.append({"topic": key, "intent": row["intent"], "action": action, "target": target,
                        "problemDays": days, "problemImpressions": exposure, "impressionDelta": change,
                        "score": row["score"], "reasons": row["reasons"], "routes": row["routes"],
                        "references": references, "due": due})
    actions.sort(key=lambda a: (a["action"] == "monitor", not bool(a["problemImpressions"]),
                                -a["problemDays"], -a["score"], a["topic"]))
    return {"dateJST": report["dateJST"], "publishable": False, "draftsCreatedByThisView": 0,
            "observedTrendDays": len(history["observedDays"]), "feedStates": report["bulletins"]["feeds"],
            "manualNotices": sum(bool(item["manual"]) for item in news),
            "noticesForReviewOnly": news, "devices": devices, "actions": actions}


# A mirrored replacement may inherit broad local ACLs. Never change Drive
# sharing, another file, explicit permissions or the approved owner.
MIRROR_CHECK = r"""
$ErrorActionPreference='Stop'
$ProgressPreference='SilentlyContinue'
$path='D:\GoogleDrive\gadget-report-private-v1.json'
$sid=[Security.Principal.SecurityIdentifier]
$id=[Security.Principal.WindowsIdentity]::GetCurrent()
$allowed=@($id.User.Value,'S-1-5-18','S-1-5-32-544')
$item=Get-Item -LiteralPath $path -Force
$invalid=[IO.FileAttributes]::ReparsePoint -bor [IO.FileAttributes]::Offline
if($item.PSIsContainer -or ($item.Attributes -band $invalid) -or
   ($item.Directory.Attributes -band $invalid) -or !$item.Length -or $item.Length -gt 262144){throw 'file'}
$hold=[IO.File]::Open($path,'Open','Read','Read')
try {
 $acl=[IO.File]::GetAccessControl($path)
 if($acl.GetOwner($sid) -ne $id.User){throw 'owner'}
 $rules=@($acl.GetAccessRules($true,$true,$sid))
 if(!$rules.Count -or @($rules|Where-Object {$_.AccessControlType -ne 'Allow'}).Count){throw 'acl'}
 if(!$acl.AreAccessRulesProtected){
   if(!$apply -or @($rules|Where-Object {!$_.IsInherited}).Count){throw 'pending'}
   $valid=@($rules|Where-Object {($_.IdentityReference -eq $id.User -or
       ($_.IdentityReference.Value -notin $allowed -and $id.Groups.Contains($_.IdentityReference))) -and
       ($_.FileSystemRights -band [Security.AccessControl.FileSystemRights]::Modify) -eq [Security.AccessControl.FileSystemRights]::Modify})
   if(!$valid.Count){throw 'rights'}
   # Only keep pre-existing allow permissions. Replace group access with
   # the current file owner's existing Modify rights, never FullControl.
   $acl.SetAccessRuleProtection($true,$false)
   foreach($r in $rules){
     if($r.IdentityReference.Value -in @('S-1-5-18','S-1-5-32-544')){
       $acl.AddAccessRule([Security.AccessControl.FileSystemAccessRule]::new($r.IdentityReference,$r.FileSystemRights,'Allow'))
     }
   }
   $acl.AddAccessRule([Security.AccessControl.FileSystemAccessRule]::new($id.User,'Modify','Allow'))
   [IO.File]::SetAccessControl($path,$acl)
 }
 $acl=[IO.File]::GetAccessControl($path)
 $rules=@($acl.GetAccessRules($true,$true,$sid))
 if(!$acl.AreAccessRulesProtected -or $acl.GetOwner($sid) -ne $id.User -or
   !@($rules|Where-Object {$_.IdentityReference -eq $id.User -and ($_.FileSystemRights -band 1)}).Count -or
   @($rules|Where-Object {$_.IdentityReference.Value -notin $allowed -or $_.IsInherited -or $_.AccessControlType -ne 'Allow'}).Count){throw 'verify'}
} finally {$hold.Dispose()}
'PRIVATE'
"""


def protect_packet(source, apply):
    need(os.name == "nt" and type(apply) is bool and
         plain(source) == Path("D:/GoogleDrive/gadget-report-private-v1.json"), "mirror-scope")
    plain(source.parent)
    before = source.stat()
    need(source.is_file() and before.st_nlink == 1 and 0 < before.st_size <= 262144 and
         not before.st_file_attributes & 0x1400, "mirror-file")
    program = Path(os.environ["SystemRoot"]) / "System32/WindowsPowerShell/v1.0/powershell.exe"
    command = ("$apply=$true\n" if apply else "$apply=$false\n") + MIRROR_CHECK
    result = subprocess.run([str(program), "-NoProfile", "-NoLogo", "-NonInteractive", "-WindowStyle", "Hidden",
                             "-Command", command], stdin=subprocess.DEVNULL, capture_output=True, timeout=15,
                            creationflags=subprocess.CREATE_NO_WINDOW)
    after = plain(source).stat()
    need(result.returncode == 0 and result.stdout.strip() == b"PRIVATE" and
         after.st_nlink == 1 and before.st_ino == after.st_ino and
         before.st_size == after.st_size and before.st_mtime_ns == after.st_mtime_ns, "mirror-changed")
    return before.st_ino


def receive_week(now, apply):
    # Invoke only after the same checks as the editorial round. No network, Office or user packages.
    sys.path.insert(0, str(KIT))
    try:
        from insights import handoff, workspace
        from insights.sitecheck import audit
        return handoff.receive(workspace.workspace(REVIEW), plain(INBOX), DRIVE, now,
                               audit(SITE)["titles"], apply=apply, protection=protect_packet)
    except Exception:
        return {"status": "REJECTED"}
    finally:
        sys.path.pop(0)


def private_view(now, persist):
    # Called after pin verification in isolated mode, never importing from the operator's PATH.
    sys.path.insert(0, str(KIT))
    try:
        from insights import decisions, feedback, measure, routine, summary, workspace
        from insights.sitecheck import audit
    finally:
        sys.path.pop(0)
    root = workspace.workspace(REVIEW)
    with workspace.locked(root):
        titles = audit(SITE)["titles"]
        day = now.date()
        _, first, last = routine.reporting_period(now)
        saved = workspace.inventory(root)
        _, blocked = routine.check_saved(root, saved, SITE, titles, day)
        try:
            queries, delta = routine.queries(root, first, last, day)
            state = "missing" if queries is None else "matched" if queries["rows"] else "no_matching_rows"
        except routine.ERRORS:
            queries, delta, state = None, None, "invalid"
        report, created = workspace.plan(root, now, titles, queries, delta, 0, persist=False)
        need(not created, "budget")
        view = prioritize(report, titles, blocked)
        view["search"] = {"state": state, "start": str(first), "end": str(last),
                          "rows": queries["rows"] if queries else None}
        # Late Thursday exports are re-evaluated without reopening Tuesday's draft budget.
        rows, weeks = [], []
        for source in ("weekly", "pages"):
            try:
                stream = routine.export(root, source)
                if stream is None:
                    view[source] = {"state": "missing"}
                elif source == "weekly":
                    weeks = measure.weekly(stream, day)["weeks"]
                    week = weeks[0]
                    if week["to"] != str(last):
                        view[source] = {"state": "different_week", "through": week["to"]}
                    else:
                        status = "matched" if measure.measured(week["values"]) else "no_matching_rows"
                        view[source] = {"state": status, "values": week}
                else:
                    rows = measure.page_rows(stream, titles, day)
                    articles = measure.article_week(rows, titles, first, last)
                    view[source] = {**measure.coverage(rows, first, last), "articles": articles}
            except routine.ERRORS:
                view[source] = {"state": "invalid"}
        rankings = {}
        prior = workspace.checked(root / "reports" / f"feedback-{last - timedelta(days=7)}.json")
        try:
            rankings = feedback.positions(routine.export(root, "search"), titles, last, weeks=8)
            checks = feedback.review(last, titles, rows, rankings, view["actions"])
            if prior.exists():
                feedback.compare(json.loads(workspace.read(prior)), checks)
            if persist:
                workspace.save(root / "reports" / f"feedback-{last}.json", checks)
            view["feedback"] = {"through": str(last), "checks": len(checks["priorities"])}
        except routine.ERRORS:
            view["feedback"] = {"state": "invalid"}
        try:
            need(all(view[k].get("state") != "invalid" for k in ("weekly", "pages", "search", "feedback")),
                 "invalid-input")
            path = workspace.checked(root / "inputs" / "changes.json")
            changes = json.loads(workspace.read(path)) if path.exists() else []
            decision = decisions.plan(last, titles, rows, weeks, rankings, checks, changes, day)
            view["decision"] = decision
        except routine.ERRORS:
            view["decision"] = {"state": "invalid", "publishable": False, "nextReview": None}
        if persist:
            workspace.save(root / "reports" / f"decision-{last}.json", view["decision"])
            workspace.save(root / "reports" / f"review-{day}.json", view)
            summary.save(root, summary.render(view, weeks, rows, rankings))
        return {"queue": len(view["actions"]), "models": len(view["devices"]),
                "existing": sum(bool(a["target"]) for a in view["actions"]),
                "signals": state, "weeklyInput": view["weekly"]["state"],
                "pageInput": view["pages"]["state"], "through": str(last),
                "feedback": view["feedback"].get("checks", "invalid"),
                "decision": view["decision"].get("state", "checked")}


def output(row, now, background):
    # Only counters and fixed status codes leave the child process. No raw query, URL or account names.
    if background:
        folder = plain(LOGS)
        folder.mkdir(exist_ok=True)
        file = folder / (now.strftime("%Y%m%d-%H%M%S-%f") + "-" + row["phase"] + ".json")
        with file.open("x", encoding="utf-8") as handle:
            json.dump({"startedJST": now.isoformat(), **row}, handle, sort_keys=True)
            handle.write("\n")
    if sys.stdout is not None:
        print(json.dumps(row, sort_keys=True))


def evaluation_time(started):
    # The child records its own timestamps after launch. The launch instant is
    # appropriate for the receipt, not for validating a just-finished capture.
    finished = datetime.now(JST)
    need(started <= finished and started.date() == finished.date()
         and not 6 <= finished.hour < 8, "review-clock")
    if started.weekday() == 3:
        need((started.hour < 10) == (finished.hour < 10), "review-window")
    return finished


def start(phase, run, background, now):
    step = "preflight"
    try:
        preflight()
        need(phase in PHASES, "phase")
        if run:
            need(background, "no-interactive-write")
            need(not (6 <= now.hour < 8), "price-priority")
            if phase == "weekly":
                need(now.weekday() == 1, "wrong-weekday")
        receipt = receive_week(now, run) if run or phase == "weekly" else None
        exe = Path(sys.executable).with_name("python.exe")
        step = "cycle"
        proc = subprocess.run(arguments(exe, phase, run), cwd=KIT,
                              stdin=subprocess.DEVNULL, capture_output=True, timeout=235,
                              creationflags=subprocess.CREATE_NO_WINDOW)
        need(proc.returncode in (0, 2), "child-stopped")
        row = summarize(phase, run, json.loads(proc.stdout), proc.returncode, now)
        if receipt is not None:
            row["handoff"] = receipt
            if receipt["status"] in ("REJECTED", "WRONG_WEEK", "WAITING"):
                row.update(exit=2, status="review", transfer="held")
                if row["technical"] == "complete":
                    row["technical"] = "input_wait" if receipt["status"] != "REJECTED" else "input_invalid"
        if run:
            stamp = plain(REVIEW / "reports" / ("cycle-" + row["period"] + "-" + phase + "-status.json"))
            need(json.loads(stamp.read_bytes()) == json.loads(proc.stdout), "receipt-difference")
        if run or phase == "weekly":
            try:
                row["review"] = private_view(evaluation_time(now), run)
                summary = row["review"]
                if (summary["feedback"] == "invalid" or "invalid" in summary.values()
                        or (run and summary["weeklyInput"] != "matched")):
                    row.update(exit=2, status="review")
                    if row["technical"] == "complete":
                        row["technical"] = ("input_invalid" if "invalid" in summary.values() else "input_wait")
            except Exception as error:
                # Never repeat an issued fetch or consume another slot for a reporting failure.
                row["review"] = {"state": "unavailable"}
                safe = ("review-clock", "review-window", "observation-date-or-source",
                        "source-or-time", "budget", "busy")
                if isinstance(error, ValueError) and str(error) in safe:
                    row["review"]["reason"] = str(error)
                row.update(exit=2, status="review", technical="report_unavailable")
        step = "receipt"
        output(row, now, background)
        return row["exit"]
    except Exception as error:
        reason = "timeout" if isinstance(error, subprocess.TimeoutExpired) else step + "_failed"
        try:
            output({"phase": phase if phase in PHASES else "invalid", "mode": "run" if run else "check",
                    "status": "stopped", "reason": reason, "exit": 1}, now, background)
        except (OSError, ValueError):
            pass
        return 1


def main():
    if sys.argv[1:] == ["report"] and Path(sys.executable).name.lower() == "python.exe":
        try:
            preflight()
            now = datetime.now(JST)
            need(not 6 <= now.hour < 8, "price-priority")
            print(json.dumps(private_view(now, True), sort_keys=True))
            return 0
        except Exception:
            print("report stopped", file=sys.stderr)
            return 1
    if len(sys.argv) != 3 or sys.argv[1] not in ("check", "run") or sys.argv[2] not in PHASES:
        return 1
    background = Path(sys.executable).name.lower() == "pythonw.exe"
    return start(sys.argv[2], sys.argv[1] == "run", background, datetime.now(JST))


if __name__ == "__main__":
    sys.exit(main())
