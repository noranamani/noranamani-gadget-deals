import tempfile
import unittest
from pathlib import Path

import cloudflare_cutover as c
import cloudflare_preview as cf
from pipeline_common import PipelineError, load_json, write_json

class CutoverTests(unittest.TestCase):
    def test_same_generation_promotion_and_individual_redirects(self):
        with tempfile.TemporaryDirectory() as tmp:
            base=Path(tmp)
            site,production,legacy=base/"site",base/"production",base/"legacy"
            status={"schemaVersion":1,"mode":"preview","sourceCommit":"a"*40,
                    "productsSha256":"b"*64,"collectedAt":"2026-12-03T21:10:00Z"}
            for name in cf.REQUIRED:
                p=site/name
                p.parent.mkdir(parents=True,exist_ok=True)
                if name.endswith(".html"):
                    p.write_text('<link rel="canonical" href="'+cf.LEGACY+"/"+name+'"><body>original</body>',encoding="utf-8")
                elif name=="sitemap.xml":
                    p.write_text("<urlset>"+ "".join("<url><loc>"+cf.LEGACY+"/"+n+"</loc></url>" for n in cf.REQUIRED if n.endswith(".html"))+"</urlset>",encoding="utf-8")
                elif name=="robots.txt":
                    p.write_text("Sitemap: "+cf.LEGACY+"/sitemap.xml",encoding="utf-8")
                elif name=="feed.json":
                    write_json(p,{"updatedAt":status["collectedAt"],"deals":[],"priceDrops":[]})
                else:
                    p.write_bytes(b"unchanged")
            write_json(site/"release-status.json",status)
            (site/"_headers").write_bytes(cf.HEADERS.encode())
            with self.assertRaises(PipelineError):
                c.redirects(site,legacy)
            c.promote(site,production)
            self.assertEqual(load_json(production/"release-status.json"),{**status,"mode":"production"})
            self.assertEqual(load_json(site/"release-status.json"),status)
            self.assertEqual((production/"feed.json").read_bytes(),(site/"feed.json").read_bytes())
            self.assertIn(cf.SITE+"/sim-optimizer",(production/"sim-optimizer.html").read_text(encoding="utf-8"))
            self.assertEqual((production/"_headers").read_bytes(),cf.PRODUCTION_HEADERS.encode())
            c.redirects(production,legacy)
            for n in cf.REQUIRED:
                if n.endswith(".html"):
                    html=(legacy/n).read_text(encoding="utf-8")
                    self.assertIn('content="0; url='+cf.canonical_url(n)+'"',html)
                    self.assertIn("location.search+location.hash",html)
                    self.assertNotIn("original",html)
            self.assertEqual(load_json(legacy/"feed.json")["updatedAt"],status["collectedAt"])
            self.assertEqual(load_json(legacy/"feed.json")["movedTo"],cf.SITE+"/feed.json")
    def test_setup_not_promotable(self):
        with tempfile.TemporaryDirectory() as tmp:
            site=Path(tmp)/"site"
            write_json(site/"release-status.json",{"schemaVersion":1,"mode":"setup"})
            with self.assertRaises(PipelineError):
                c.promote(site,Path(tmp)/"out")
