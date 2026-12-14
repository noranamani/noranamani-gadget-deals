"use strict";
/*
 * Offline regression using the existing Playwright Core and Chromium.
 * Build the static site, then: node scripts/check_short_window_menu.cjs docs
 * Set CHROME_PATH for a local Chrome executable instead of bundled Chromium.
 * Every request is intercepted. No local server, live site or account is used.
 */
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const { chromium } = require("playwright-core");
const root = path.resolve(process.argv[2] || "docs");
const origin = "https://menu-check.invalid";
const files = new Set(fs.readdirSync(root).filter(name => /^[a-z0-9-]+\.html$/.test(name)));
files.add("assets/style.css");

async function run() {
  const browser = await chromium.launch({headless:true, executablePath: process.env.CHROME_PATH || undefined});
  try {
    const context = await browser.newContext({serviceWorkers:"block", acceptDownloads:false});
    await context.route("**/*", route => {
      const url = new URL(route.request().url());
      const file = url.pathname.slice(1) || "index.html";
      if (url.origin !== origin || !files.has(file)) return route.abort();
      return route.fulfill({path:path.join(root, file)});
    });
    const page = await context.newPage();
    page.setDefaultTimeout(4000);
    const nav = page.locator("aside.side-nav");
    const links = nav.locator("a");
    const view = async (width, height) => {
      await page.setViewportSize({width, height});
      await page.goto(origin + "/", {waitUntil:"load"});
      await page.evaluate(() => document.fonts.ready);
    };
    async function reached(link, label) {
      const visible = el => {
        const b = el.getBoundingClientRect(), box = el.parentElement.getBoundingClientRect();
        const hit = document.elementFromPoint(b.left + b.width/2, b.top + b.height/2);
        return document.activeElement === el && el.contains(hit)
          && b.top >= Math.max(0, box.top) - 1 && b.bottom <= Math.min(innerHeight, box.bottom) + 1
          && b.left >= Math.max(0, box.left) - 1 && b.right <= Math.min(innerWidth, box.right) + 1;
      };
      // Native snap scrolling can finish after the keyboard event.
      if (!await link.evaluate(visible)) {
        await page.waitForFunction(visible, await link.elementHandle(), {timeout:1500})
          .catch(async () => {
            const b = await link.boundingBox();
            const v = page.viewportSize();
            assert.fail(label + " bounds=" + JSON.stringify(b) + " viewport=" + JSON.stringify(v));
          });
      }
    }

    const sizes = [[1440,940],[1366,768],[1280,720],[1280,600],[1024,480],
                   [901,360],[1024,260],[960,220],[900,360],[844,390],[390,720],[320,480]];
    for (const [width,height] of sizes) {
      await view(width,height);
      const label = width + "x" + height;
      const total = await links.count();
      assert.ok(total > 1);
      const desktop = width > 900 && height > 240;
      const start = await nav.evaluate(el => {
        const r = el.getBoundingClientRect();
        const head = document.querySelector("header").getBoundingClientRect();
        const boxes = [...el.querySelectorAll("a")].map(a => a.getBoundingClientRect());
        return {
          inside:r.top >= head.bottom - 1 && r.bottom <= innerHeight + 1,
          vertical:el.scrollHeight > el.clientHeight + 1,
          horizontal:el.scrollWidth > el.clientWidth + 1,
          overflow:document.documentElement.scrollWidth > innerWidth + 1,
          tap:Math.min(...boxes.map(b => b.height))
        };
      });
      assert.ok(start.inside && !start.overflow && start.tap >= 24, label + " menu bounds");
      if (desktop) {
        assert.ok(!start.horizontal, label + " unexpected horizontal scrollbar");
        if (height >= 600 && total <= 18) assert.ok(!start.vertical, label + " unnecessary scroll");
        if (start.vertical) {
          const r = await nav.boundingBox();
          await page.mouse.move(r.x + r.width/2, r.y + r.height/2);
          await page.mouse.wheel(0, 1600);
          await page.waitForFunction(() => {
            const el = document.querySelector("aside.side-nav");
            return el.scrollHeight - el.clientHeight - el.scrollTop <= 1;
          });
          assert.equal(await page.evaluate(() => window.scrollY), 0, label + " wheel left menu");
          await nav.evaluate(el => el.scrollTop = 0);
        }
      }
      await links.first().focus();
      if (!desktop && start.horizontal) {
        // A mandatory snap point on the focused link can trap a later swipe.
        await page.keyboard.press("Tab");
        const r = await nav.boundingBox();
        await page.mouse.move(r.x + r.width/2, r.y + r.height/2);
        await page.mouse.wheel(800, 0);
        await page.waitForFunction(() => document.querySelector("aside.side-nav").scrollLeft > 100);
        await links.first().focus();
      }
      for (let i = 0; i < total; i++) {
        if (i) await page.keyboard.press("Tab");
        await reached(links.nth(i), label + " Tab " + (i+1));
      }
      for (let i = total - 2; i >= 0; i--) {
        await page.keyboard.press("Shift+Tab");
        await reached(links.nth(i), label + " Shift+Tab " + (i+1));
      }
      if (desktop) {
        await page.evaluate(() => window.scrollTo(0, document.documentElement.scrollHeight));
        const clear = await page.locator("footer").evaluate(footer => {
          const right = document.querySelector("aside.side-nav").getBoundingClientRect().right;
          return [...footer.querySelectorAll("p,a")].every(el => el.getBoundingClientRect().left >= right);
        });
        assert.ok(clear, label + " footer covered");
      }
    }
    // Resize an already open window with keyboard focus on the last item.
    // Also test text-only zoom, independently of browser viewport zoom.
    for (const font of [16, 20, 24, 32]) {
      await view(1440,960);
      await page.evaluate(n => { document.documentElement.style.fontSize = n + "px"; }, font);
      await links.first().focus();
      await page.keyboard.press("Tab");
      await links.last().focus();
      for (const [width,height] of [[1280,600],[1024,480],[901,360],[901,241],[901,240],
                                     [900,370],[667,330],[320,500],[1280,420],[1366,768],[1440,960]]) {
        await page.setViewportSize({width,height});
        await page.evaluate(() => new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve))));
        const label = width + "x" + height + " at " + font + "px";
        await reached(links.last(), label + " resized");
        await page.keyboard.press("Shift+Tab");
        await reached(links.nth(-2), label + " previous");
        await page.keyboard.press("Tab");
        await reached(links.last(), label + " last");
        await links.first().focus();
        await reached(links.first(), label + " first");
        const inside = await nav.evaluate(el => {
          const r = el.getBoundingClientRect();
          return r.top >= document.querySelector("header").getBoundingClientRect().bottom - 1
            && r.bottom <= innerHeight + 1 && document.documentElement.scrollWidth <= innerWidth + 1;
        });
        assert.ok(inside, label + " header or viewport overlap");
        await links.last().focus();
      }
    }
    // Verify real keyboard activation without following any off-site link.
    await view(1024, 420);
    const last = links.last();
    const expected = await last.evaluate(el => new URL(el.href).pathname);
    assert.ok(files.has(expected.slice(1)));
    await last.focus();
    await reached(last, "last link");
    await page.keyboard.press("Enter");
    await page.waitForURL(origin + expected);
    console.log("Menu passed at " + sizes.length + " viewport sizes, 44 live resizes and last-link activation.");
  } finally {
    await browser.close();
  }
}
run().catch(error => { console.error(error.message); process.exitCode = 1; });
