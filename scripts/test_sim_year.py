"""Offline cases for the optional day-pass comparison on the existing SIM page."""
from html.parser import HTMLParser
import re
import shutil
import subprocess
import unittest

import sim_optimizer as sim
import sim_year


class Controls(HTMLParser):
    def __init__(self):
        super().__init__()
        self.ids, self.fields, self.labels = [], [], []

    def handle_starttag(self, tag, attrs):
        attr = dict(attrs)
        if "id" in attr:
            self.ids.append(attr["id"])
        if tag == "input":
            self.fields.append(attr)
        if "for" in attr:
            self.labels.append(attr["for"])


class AnnualTests(unittest.TestCase):
    def test_one_panel_before_existing_diagnosis_and_outside_it(self):
        for router in (True, False):
            source = sim.sim_page(show_router=router)
            self.assertEqual(source.count(sim_year.PANEL), 1)
            self.assertEqual(source.count(sim_year.SCRIPT), 1)
            self.assertLess(source.index(sim_year.PANEL), source.index('id="sim-tool"'))
            parser = Controls()
            parser.feed(source)
            self.assertEqual(len(parser.ids), len(set(parser.ids)))
            self.assertEqual(source.count(sim.SIM_JS), 1)
            self.assertEqual(source.count("</aside></section>"), 1)
        self.assertIn(sim_year.STYLE, sim.SIM_STYLE)
        self.assertIn("#sim-year .yr-grid[hidden]{display:none}", sim_year.STYLE)

    def test_clear_disclosure_no_ad_and_no_data_extraction(self):
        source = sim_year.PANEL + sim_year.SCRIPT
        self.assertNotRegex(source.lower(), r'https?:|href=|<a[ >]|<form|action=|src=|<iframe|localstorage|'
                                             r'sessionstorage|indexeddb|cookie|fetch\(|beacon|xmlhttp|'
                                             r'gtag|datalayer|window\.|innerhtml|楽天|povo|[0-9]円')
        self.assertIn("有効期限", source)
        self.assertIn("自動更新", source)
        self.assertIn("送信・保存しません", source)
        parser = Controls()
        parser.feed(sim_year.PANEL)
        self.assertEqual(len(parser.fields), 10)
        for field in parser.fields:
            self.assertNotIn("value", field)
            self.assertNotIn("name", field)
            if field["type"] == "text":
                self.assertEqual(field["autocomplete"], "off")
                self.assertEqual(field["inputmode"], "numeric")
                self.assertIn(field["id"], parser.labels)
            else:
                self.assertEqual(field["type"], "checkbox")
                self.assertIn(field["aria-controls"], parser.ids)
        self.assertTrue(all("yr-" + key in parser.ids
                            for key in re.findall(r'el\("([a-z-]+)"\)', sim_year.SCRIPT)))

    def execute(self, program):
        if not shutil.which("node"):
            self.skipTest("Node.js not installed")
        # UTF-8 stdin avoids both the Windows command-length limit and locale issues.
        run = subprocess.run(["node", "-"], input=program, encoding="utf-8",
                             capture_output=True, timeout=20)
        self.assertEqual(run.returncode, 0, run.stdout + run.stderr)

    def test_annual_comparison_and_boundaries(self):
        self.execute(sim_year.SCRIPT + r"""
const assert = require("node:assert/strict");
const annual = module.exports.annual;
const sample = {base:"１，２５０",unit:"1,200",keep:"14400"};
assert.deepEqual(annual(sample),
  {monthly:15000,limit:12,at:14400,next:15600,count:null,keep:14400,topup:null});
assert.equal(annual({...sample,count:"12"}).topup,14400);
assert.equal(annual({...sample,count:"13"}).topup,15600);
assert.equal(annual({...sample,base:1200}).limit,12); // equality included
assert.equal(annual({...sample,base:0}).limit,0);
assert.equal(annual({...sample,keep:0}).keep,0);
assert.equal(annual({...sample,keep:""}).keep,null);
const extra = {...sample,vary:true,high:2250,months:3,more:true,extra:3600,fixed:1200,count:14};
assert.deepEqual(annual(extra),
  {monthly:19200,limit:13,at:19200,next:20400,count:14,keep:14400,topup:20400});
assert.equal(annual({...extra,months:12}).monthly,28200);
assert.equal(annual({...extra,extra:19201}).limit,0);
assert.equal(annual({...extra,vary:false,more:false}).monthly,15000);
assert.equal(annual({...extra,vary:false,more:false}).topup,16800);
for(const raw of ["", "-1","1e2", "1.3", "15,00", "１ ００", "①", "0x10","123円","9".repeat(400),10000001])
  assert.throws(()=>annual({...sample,unit:raw}));
for(const invalid of [{base:null},{unit:0},{months:0},{months:13},{months:""},
    {count:0},{count:1000},{high:""},{fixed:""},{extra:""},{keep:-1},{keep:100000001}])
  assert.throws(()=>annual({...extra,...invalid}));
""")

    def test_count_equivalence_ten_thousand_cases(self):
        self.execute(sim_year.SCRIPT + r"""
const assert = require("node:assert/strict");
for(let i=0;i<10000;i++){
  const v={base:i%9203,unit:1+(i*37)%7351,months:i%12+1,high:(i*137)%11003,
    count:i%365+1,fixed:(i*883)%6099,extra:(i*173)%38000,more:!!(i%2),vary:!!(i%3)};
  const r=module.exports.annual(v);
  let flat=v.more ? v.fixed : 0, day=v.more ? v.extra : 0;
  for(let m=0;m<12;m++) flat+=(v.vary && m<v.months ? v.high : v.base);
  const times=n=>day+v.unit*n;
  assert.equal(r.monthly,flat);assert.equal(r.topup,times(v.count));
  assert.equal(r.at,times(r.limit));assert.equal(r.next,times(r.limit+1));
  assert.ok((r.limit===0 || r.at<=flat) && r.next>flat);
  assert.equal(r.topup<=flat,v.count<=r.limit);
}
""")

    def test_input_changes_clear_stale_results_and_reset_is_local(self):
        self.execute(r"""
const assert = require("node:assert/strict");
const controls = new Map();
for (const id of """ + str(re.findall(r'id="(yr-[^"]+)"', sim_year.PANEL)) + r""") {
  controls.set(id, {value:"", checked:false, dataset:{}, textContent:"", events:{},
    addEventListener(event, listener){this.events[event]=listener;},
    focus(){this.focused=true;}});
}
const document = {getElementById:id=>controls.get(id)};
""" + sim_year.SCRIPT + r"""
const el = x=>controls.get("yr-"+x), txt = key=>el(key).textContent;
const set=(k,v)=>{el(k).value=v;el(k).events.input();};
const toggle=k=>{el(k).checked=!el(k).checked;el(k).events.change();};
assert.equal(el("body").hidden,false);
assert.equal(el("costs").hidden,true);
set("base","1250"); set("unit","1200"); set("keep","14400");
assert.match(txt("title"),/12回まで/);
assert.match(txt("total"),/13回で15,600円/);
assert.match(txt("current"),/日数制は予定回数/);
set("count","12");assert.match(txt("current"),/日数制は同額/);
set("count","13");assert.match(txt("total"),/600円高い/);
toggle("more"); assert.equal(txt("total"),"");
set("fixed","0");set("extra","16666");assert.match(txt("title"),/1回目から/);
toggle("more");assert.match(txt("title"),/12回まで/);
toggle("vary");assert.equal(txt("current"),"");
set("months","2");set("high","2000");assert.match(txt("total"),/16,500円/);
set("high","");assert.equal(txt("total"),"");assert.equal(txt("current"),"");
assert.equal(el("answer").dataset.state,"error");
el("clear").events.click();
assert.equal(el("peak").hidden,true);assert.equal(el("base").focused,true);
for(const c of controls.values()){assert.equal(c.value,"");assert.equal(c.checked,false);}
assert.equal(el("answer").dataset.state,"empty");
""")
