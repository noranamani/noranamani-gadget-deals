"""Fictional weekly report, no network or owner data."""
from datetime import datetime, timedelta
from io import BytesIO, StringIO
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from zipfile import ZipFile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from insights import measure, routine, signals, workspace

from insights import handoff as imp
NOW = datetime(2026, 12, 31, 11, tzinfo=signals.JST)
PRE = NOW - timedelta(days=7)
GUIDES = ["/guide-family-data", "/guide-hub-display"]
OTHER = ["/sim-optimizer", "/comparison-mobile-router-simfree", "/category-usb-c-hub",
         "/product-selector", "/charger-planner"]
TITLES = {p[1:]: "test" for p in GUIDES + OTHER}


def blank():
    return {key: (",".join(row) + "\n").encode() for key, row in imp.OUTPUT.items()}


def fixture(now=NOW):
    tabs = {key: [head.copy()] for key, head in imp.HEAD.items()}
    _, a, b = routine.period(now)
    run = "11111111-2222-3333-4444-555555555555"
    dates = [str(a), str(b), str(a - timedelta(days=7)), str(b - timedelta(days=7))]
    head = [run, "ガジェット", *dates]
    tabs[imp.HISTORY].append([run, str(now.replace(tzinfo=None)), *dates[:2], 10, 20, 0, "取得成功（検索登録を要確認）"])
    for key in [*measure.METRICS, "検索CTR", "平均掲載順位"]:
        row = [*head, key, "件", 4, 4, 0, "0%", "比較可能"]
        if key == "商品リンククリック":
            row[8:] = [None, 4, "", "", "今回:行なし / 前回:正常"]
        tabs[imp.WEEKLY].append(row)
    tabs[imp.QUERIES] += [
        [*head[:4], "search_queries", 1, "'USB-Cハブ 画面が映らない", 0, 3, 0, 9],
        [*head[:4], "search_pages", 1, "https://example.invalid/", 9, 22, 0.4, 1],
        [run, "ガチャ", *dates[:2], "search_queries", 1, "対象外", 4, 5, 0.8, 1]]
    nav = ["navigationToTool", "navigationToCategory", "navigationToComparison"]
    pairs = [("property", "organicSessions")] + [(p, "views") for p in GUIDES + OTHER]
    pairs += [(p, key) for p in ["property", *GUIDES] for key in nav]
    pairs += [("campaign/guide_family_data", "noteSessions"), ("campaign/guide_hub_display", "noteSessions")]
    pairs += [(p, key) for p in GUIDES for key in ("impressions", "searchClicks")]
    for path, key in pairs:
        val, state = (None, "行なし") if path == "/charger-planner" else (0, "実測")
        if now == PRE:
            if path in GUIDES or path.startswith("campaign/"):
                val, state = None, "公開前"
            elif key in nav:
                val, state = 8, "定義週・実測"
        tabs[imp.ROUTES].append([*head, "項目", "説明", val, "", "", state, "行なし", path, key])
    tabs[imp.ROUTES].append([run, "ガチャ", *dates, "他", "別", 1, "", "", "実測", "", "/tools", "tool_plan"])
    return tabs


class Handoff(unittest.TestCase):
    def test_site_run_and_week_match_privately(self):
        tabs = fixture()
        tabs[imp.QUERIES].append(["other", *tabs[imp.QUERIES][1][1:]])
        data, summary = imp.prepare(blank(), tabs, NOW, TITLES)
        self.assertEqual(summary, dict(through="2026-12-27", search=1, observations=22, guides=2))
        self.assertNotIn("USB", str(summary))
        self.assertNotIn(b"example.invalid", data["search"])
        self.assertNotIn(b"charger-planner", data["pages"])
        self.assertIn(b"campaign/guide_family_data", data["pages"])
        self.assertIn(b'"navigationToTool","0"', data["pages"])
        week = measure.weekly(StringIO(data["weekly"].decode()), NOW.date())
        self.assertIsNone(week["weeks"][0]["values"]["affiliate_click"])
        _, first, last = routine.period(NOW)
        q = signals.read_queries(StringIO(data["search"].decode()), first, last, NOW.date())
        self.assertEqual(q["rows"], 1)
        self.assertIn("hub-display", q["topics"])
        self.assertEqual(imp.prepare(data, tabs, NOW, TITLES)[0], data)

    def test_baseline_excludes_partial_and_unreleased(self):
        tabs = fixture(PRE)
        del tabs[imp.QUERIES][1:]
        data, summary = imp.prepare(blank(), tabs, PRE, TITLES)
        self.assertEqual(summary, dict(through="2026-12-20", search=0, observations=5, guides=0))
        self.assertEqual(data["search"], blank()["search"])
        self.assertNotIn(b"guide", data["pages"])
        self.assertNotIn(b"navigation", data["pages"])
        self.assertIn(b'"organicSessions","0"', data["pages"])

    def test_preserve_and_conflicting_numbers(self):
        first = fixture(PRE)
        missing = imp.prepare(blank(), first, PRE, TITLES)[0]
        with self.assertRaises(ValueError):
            imp.prepare(missing, fixture(), NOW, TITLES)
        next(r for r in first[imp.WEEKLY] if r[6] == "商品リンククリック")[8:] = [4, 4, 0, "0%", "比較可能"]
        prior = imp.prepare(blank(), first, PRE, TITLES)[0]
        tabs = fixture()
        proposed, _ = imp.prepare(prior, tabs, NOW, TITLES)
        for key in prior:
            self.assertTrue(proposed[key].startswith(prior[key]))
        tabs[imp.WEEKLY][1][9] = 19
        with self.assertRaises(ValueError):
            imp.prepare(prior, tabs, NOW, TITLES)

    def test_ambiguous_incomplete_or_future(self):
        for mutation in [
            lambda t: t[imp.HISTORY].append(t[imp.HISTORY][1]),
            lambda t: t[imp.HISTORY][1].__setitem__(6, 1),
            lambda t: t[imp.HISTORY][1].__setitem__(1, "2027-01-01"),
            lambda t: t[imp.WEEKLY].pop(),
            lambda t: t[imp.WEEKLY][1].__setitem__(8, ""),
            lambda t: t[imp.WEEKLY][1].__setitem__(0, "another"),
            lambda t: t[imp.ROUTES].pop(1),
            lambda t: t[imp.ROUTES][1].__setitem__(13, "/fake"),
            lambda t: t[imp.ROUTES][1].__setitem__(11, "集計制限"),
            lambda t: t[imp.QUERIES][1].__setitem__(4, "other"),
            lambda t: t[imp.QUERIES][1].__setitem__(6, "　＝2+2"),
            lambda t: t[imp.QUERIES][1].__setitem__(7, -1),
        ]:
            tabs = fixture()
            mutation(tabs)
            with self.subTest(line=mutation.__code__.co_firstlineno), self.assertRaises(imp.Stop):
                imp.prepare(blank(), tabs, NOW, TITLES)
        with self.assertRaisesRegex(imp.Stop, "week-not-arrived"):
            imp.prepare(blank(), fixture(PRE), NOW, TITLES)


    def test_reopen_partial_transfer_without_rewriting_foreign_changes(self):
        original = blank()
        proposed, _ = imp.prepare(original, fixture(), NOW, TITLES)
        for foreign in (False, True):
            with TemporaryDirectory() as tmp:
                root = Path(tmp).resolve()
                (root / "inputs").mkdir()
                for key, value in original.items():
                    (root / "inputs" / (key + ".csv")).write_bytes(value)
                replace = os.replace
                def interrupt(source, dest):
                    if Path(source).name == "search.new":
                        raise KeyboardInterrupt()
                    replace(source, dest)
                with workspace.locked(root), patch.object(os, "replace", side_effect=interrupt):
                    with self.assertRaises(KeyboardInterrupt):
                        imp.replace_inputs(root, original, proposed)
                marker = root / imp.PENDING
                self.assertTrue(marker.is_file())
                with self.assertRaises(FileExistsError), workspace.locked(root):
                    self.fail("read-only invocation must not repair")
                edited = root / "inputs" / "weekly.csv"
                if foreign:
                    edited.write_bytes(b"outside")
                    with self.assertRaisesRegex(imp.Stop, "external-edit"), workspace.locked(root, recover=True):
                        self.fail("foreign change")
                    self.assertEqual(edited.read_bytes(), b"outside")
                    self.assertTrue(marker.exists())
                else:
                    with workspace.locked(root, recover=True):
                        for k, value in original.items():
                            self.assertEqual((root / "inputs" / (k + ".csv")).read_bytes(), value)
                        imp.replace_inputs(root, original, proposed)
                    self.assertFalse(marker.exists())
                    self.assertEqual(edited.read_bytes(), proposed["weekly"])

    def test_process_exit_releases_the_native_workspace_lock(self):
        import subprocess
        code = ("import os, sys\nfrom pathlib import Path\n"
                "from insights import workspace\n"
                "with workspace.locked(Path(sys.argv[1])): os._exit(7)")
        with TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            result = subprocess.run([sys.executable, "-B", "-X", "utf8", "-c", code, str(root)],
                                    cwd=ROOT, capture_output=True, timeout=20,
                                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            self.assertEqual(result.returncode, 7)
            with workspace.locked(root):
                with self.assertRaises(FileExistsError), workspace.locked(root):
                    self.fail("two owners")
            self.assertFalse((root / ".busy").exists())

    def test_unknown_old_lock_is_not_removed(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / ".busy").mkdir()
            with self.assertRaises(FileExistsError), workspace.locked(root, recover=True):
                self.fail("legacy lock")
            self.assertTrue((root / ".busy").is_dir())

    def test_noncanonical_input_alias_can_never_become_a_source(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp).resolve(strict=True)
            (root / "alias").mkdir()
            marker = root / imp.PENDING
            marker.write_bytes(b"{}")
            with self.assertRaisesRegex(imp.Stop, "source-path"):
                imp.local_bytes(root / "alias" / ".." / imp.PENDING, 4096)
            self.assertEqual(imp.local_bytes(marker, 4096), b"{}")

    def test_backup_idempotence_and_recovery(self):
        original = blank()
        proposed, _ = imp.prepare(original, fixture(), NOW, TITLES)
        with TemporaryDirectory() as tmp:
            # Production workspace() returns a canonical root. Windows CI
            # may provide TEMP through a short-name alias.
            root = Path(tmp).resolve(strict=True)
            (root / "inputs").mkdir()
            for key, value in original.items():
                (root / "inputs" / (key + ".csv")).write_bytes(value)
            replace = os.replace

            def stop_second(source, dest):
                if source.name == "search.new":
                    raise OSError("test")
                replace(source, dest)

            with workspace.locked(root), patch.object(os, "replace", side_effect=stop_second):
                with self.assertRaises(OSError):
                    imp.replace_inputs(root, original, proposed)
                with self.assertRaises(FileExistsError), workspace.locked(root):
                    self.fail("lock")
            for key in original:
                self.assertEqual((root / "inputs" / (key + ".csv")).read_bytes(), original[key])
            with workspace.locked(root):
                imp.replace_inputs(root, original, proposed)
                imp.replace_inputs(root, proposed, proposed)
            self.assertEqual(len(list(root.glob("before-week-*"))), 2)
            for key in original:
                self.assertEqual((root / "inputs" / (key + ".csv")).read_bytes(), proposed[key])
                for folder in root.glob("before-week-*"):
                    self.assertEqual((folder / (key + ".csv")).read_bytes(), original[key])

    def test_sheets_without_external_excel_packages(self):
        from unittest.mock import MagicMock
        book = MagicMock()
        book.sheetnames = [imp.HISTORY]
        tab = book.__getitem__.return_value
        cells = [MagicMock(data_type="s", value=v) for v in imp.HEAD[imp.HISTORY]]
        tab.iter_rows.return_value = [cells]
        raw = BytesIO()
        with ZipFile(raw, "w") as archive:
            archive.writestr("sheet.xml", b"<r/>")
        package = MagicMock()
        package.load_workbook.return_value = book
        with patch.dict(sys.modules, {"openpyxl": package}):
            self.assertEqual(imp.xlsx(raw.getvalue()), {imp.HISTORY: [imp.HEAD[imp.HISTORY]]})
            self.assertEqual(package.load_workbook.call_args.kwargs, dict(read_only=True, keep_links=False, data_only=False))
            cells[0].data_type = "f"
            with self.assertRaisesRegex(imp.Stop, "formula"):
                imp.xlsx(raw.getvalue())
            self.assertEqual(book.close.call_count, 2)
            with ZipFile(raw, "a") as archive:
                archive.writestr("other.xml", b"<!DOCTYPE a>")
            with self.assertRaisesRegex(imp.Stop, "xml-declaration"):
                imp.xlsx(raw.getvalue())
