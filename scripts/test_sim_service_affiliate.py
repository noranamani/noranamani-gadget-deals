"""Offline only: synthetic tracking ID, no real ad impression, fetch, or click."""
import base64
import json
import shutil
import subprocess
import unittest
from datetime import timedelta
from urllib.parse import quote

import cloudflare_preview as cf
import sim_service_affiliate as sim
from pipeline_common import PipelineError, write_json
from sim_optimizer import sim_page
from test_cloudflare_preview import CloudflarePreviewTests


def config():
    token = quote(base64.b64encode(json.dumps({
        "page": "shop", "type": "pict", "col": 1, "cat": 1,
        "ban": 2377895, "amp": False
    }).encode()).decode(), safe="")
    identity = "11111111.22222222.33333333.44444444"
    return {"enabled": True, "source_html":
            '<a href="https://hb.afl.rakuten.co.jp/hsc/' + identity
            + '/?link_type=pict&rafst=rmn&ut=' + token
            + '" target="_blank" rel="nofollow sponsored noopener" style="word-wrap:break-word;">'
            + '<img src="https://hbb.afl.rakuten.co.jp/hsb/' + identity
            + '/?me_id=2101065&me_adv_id=2377895&t=pict" border="0" style="margin:2px" alt="" title=""></a>'}


class SimServiceTests(unittest.TestCase):
    def test_strict_official_banner_shape(self):
        cfg = config()
        self.assertEqual(sim.validate(cfg), cfg)
        self.assertEqual(sim.block({"enabled": False, "source_html": None}), "")
        source = cfg["source_html"]
        for bad in (
            source + '<script>bad()</script>',
            source.replace("hb.afl.rakuten.co.jp", "hb.afl.rakuten.co.jp.example.invalid"),
            source.replace("hbb.afl.rakuten.co.jp", "example.invalid"),
            source.replace("link_type=pict", "link_type=text"),
            source.replace("rafst=rmn", "rafst=other"),
            source.replace("me_id=2101065", "me_id=1"),
            source.replace("me_adv_id=2377895", "me_adv_id=2377896"),
            source.replace("/hsb/11111111", "/hsb/99999999"),
            source.replace('target="_blank"', 'target="_blank" onclick="bad()"'),
            source.replace('alt=""', 'alt="" onerror="bad()"'),
            source.replace('style="margin:2px"', 'style="width:100%"'),
        ):
            with self.assertRaises(PipelineError):
                sim.validate({"enabled": True, "source_html": bad})
        with self.assertRaises(PipelineError):
            sim.validate({"enabled": False, "source_html": source})

    def test_repository_configuration_is_valid(self):
        from pathlib import Path
        from pipeline_common import load_json
        cfg = sim.validate(load_json(Path(__file__).resolve().parents[1] / sim.CONFIG))
        if cfg["enabled"]:
            self.assertEqual(sim.block(cfg).count(cfg["source_html"]), 1)
            self.assertEqual(sim.block(cfg).count("<img "), 1)

    def fixture(self):
        f = CloudflarePreviewTests()
        f.setUp()
        self.addCleanup(f.doCleanups)
        return f

    def prepare_fixture(self, f, mode):
        write_json(f.root / sim.CONFIG, config())
        write_json(f.root / "config/cloudflare-publication.json", {
            "enabled": True, "affiliateSiteRegistered": True,
            "siteUrl": cf.SITE, "mode": mode})
        f.previous = {"schemaVersion": 1, "mode": "preview",
                      "sourceCommit": f.source,
                      "collectedAt": (f.now - timedelta(days=1)).isoformat(),
                      "productsSha256": f.product_hash}
        for name, content in (("sim-optimizer.html", sim_page()),
                              ("privacy.html", "<h2>データについて</h2>")):
            p = f.docs / name
            p.write_text(p.read_text(encoding="utf-8").replace("Test", content),
                         encoding="utf-8")
        (f.docs / "robots.txt").write_text("User-agent: *\nAllow: /\nSitemap: " + cf.LEGACY + "/sitemap.xml\n", encoding="utf-8")
        f.manifest()

    def test_production_overlay_preserves_calculation_and_other_pages(self):
        f = self.fixture()
        self.prepare_fixture(f, "production")
        old = (f.docs / "sim-optimizer.html").read_bytes()
        self.assertTrue(f.prepare())
        page = (f.output / "sim-optimizer.html").read_text(encoding="utf-8")
        self.assertIn(sim.block(config()), page)
        self.assertEqual(page.count(config()["source_html"]), 1)
        self.assertEqual(page.count("rafst=rmn"), 1)
        self.assertIn("250×250", page)
        expected = old.decode().replace("\r\n", "\n").replace(
            cf.LEGACY + "/sim-optimizer.html", cf.SITE + "/sim-optimizer")
        self.assertEqual(expected.count('<a href="index.html">ホーム</a>'), 1)
        self.assertEqual(page.replace(sim.block(config()), ""), expected.replace(
            '<a href="index.html">ホーム</a>', '<a href="/">ホーム</a>'))
        self.assertEqual((f.docs / "sim-optimizer.html").read_bytes(), old)
        self.assertIn(sim.DISCLOSURE, (f.output / "privacy.html").read_text(encoding="utf-8"))
        self.assertNotIn(sim.START, (f.output / "index.html").read_text(encoding="utf-8"))
        with self.assertRaises(PipelineError):
            sim.apply(f.root, f.output)
        self.assertGreater(cf.verify_public(f.output, lambda n: ((f.output / n).read_bytes(), "")), 0)

    def test_preview_does_not_insert_real_ad_slot(self):
        f = self.fixture()
        self.prepare_fixture(f, "preview")
        self.assertTrue(f.prepare())
        self.assertNotIn(sim.START, (f.output / "sim-optimizer.html").read_text(encoding="utf-8"))

    @unittest.skipUnless(shutil.which("node"), "Node required for browser-event fixture")
    def test_only_user_link_click_static_event_and_no_double_binding(self):
        script = r"""
const assert=require("node:assert/strict"), vm=require("node:vm");
const handlers=[], events=[];
const slot={dataset:{},addEventListener:(name,cb)=>handlers.push(cb)};
const window={gtag:(...args)=>events.push(args)};
const document={getElementById:()=>slot};
vm.runInNewContext(process.argv[1],{document,window});
vm.runInNewContext(process.argv[1],{document,window});
assert.equal(handlers.length,1);
assert.equal(events.length,0);
handlers[0]({isTrusted:false,target:{closest:()=>({})}});
handlers[0]({isTrusted:true,target:{closest:()=>null}});
assert.equal(events.length,0);
handlers[0]({isTrusted:true,target:{closest:()=>({})}});
assert.equal(JSON.stringify(events),JSON.stringify([["event","sim_service_click",
 {link_target:"rakuten_mobile",link_placement:"sim-optimizer",transport_type:"beacon"}]]));
delete window.gtag;
handlers[0]({isTrusted:true,target:{closest:()=>({})}});
assert.equal(events.length,1);
"""
        subprocess.run(["node", "-e", script, sim.SCRIPT], check=True, capture_output=True, timeout=15)
