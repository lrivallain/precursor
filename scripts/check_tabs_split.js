// Smoke check of side-by-side panes (#546) against the seeded demo: "Open to
// the side" from a sidebar menu, ⌥-click, `t s`, `t ←` / `t →`, focus by
// click, tab bars on top with a sidebar per pane, the address bar and title
// following the focused pane, an unfocused
// pane keeping its own route, reload, closing a pane, and phones showing one
// pane. Run it like check_tabs_keepalive.js:
//
//   ./scripts/demo_server.sh &
//   NODE_PATH=.demo/node_modules node scripts/check_tabs_split.js
//
// Exits non-zero on a failed check.

const { chromium } = require("playwright");
const { BASE, prepareDemoPage } = require("./demo_browser");

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

function check(label, ok, detail = "") {
  console.log(`${ok ? "  ✓" : "  ✗"} ${label}${detail ? ` (${detail})` : ""}`);
  if (!ok) process.exitCode = 1;
}

// Each pane's tab on screen, left to right, and which pane is focused.
const layout = (page) =>
  page.evaluate(() => {
    const st = JSON.parse(sessionStorage.getItem("precursor.tabs") ?? "{}");
    const urls = (st.panes ?? []).map((p) => {
      const t = p.tabs.find((x) => x.id === p.activeId);
      return t.history[t.cursor];
    });
    return { urls, counts: (st.panes ?? []).map((p) => p.tabs.length), focused: st.panes?.findIndex((p) => p.id === st.focusedId) };
  });

const path = (page) => new URL(page.url()).pathname;

async function leader(page, key) {
  await page.evaluate(() => document.activeElement?.blur());
  await page.keyboard.press("t");
  await page.keyboard.press(key);
  await sleep(300);
}

async function run() {
  const browser = await chromium.launch();
  const page = await browser.newPage({ viewport: { width: 1440, height: 900 } });
  await prepareDemoPage(page);
  const left = "/chats/regex-for-semver-tags";
  await page.goto(`${BASE}${left}`, { waitUntil: "networkidle" });

  // Open to the side from a sidebar row's menu.
  const row = page.locator("aside li [role=button]").filter({ visible: true }).filter({ hasText: "Tighten the on-call handoff" }).first();
  await row.click({ button: "right" });
  await page.getByRole("menuitem", { name: "Open to the side" }).click();
  await sleep(800);
  let l = await layout(page);
  check("Open to the side makes a second pane, focused", l.urls.length === 2 && l.focused === 1, JSON.stringify(l));
  check("the address bar shows the focused pane", path(page) === "/chats/tighten-the-on-call-handoff", path(page));
  check("both panes are on screen", (await page.locator("section[data-pane-id]").filter({ visible: true }).count()) === 2);
  // Each pane: its tab bar at the top edge, its tab's own sidebar below it.
  const bars = await page.locator("section[data-pane-id] > [role=tablist]").evaluateAll((els) => els.map((e) => Math.round(e.getBoundingClientRect().top)));
  check("each pane's tab bar sits at the top of the window", bars.length === 2 && bars.every((top) => top === 0), bars.join(","));
  const sidebars = await page.locator("section[data-pane-id]").evaluateAll((els) => els.map((e) => [...e.querySelectorAll("aside")].some((a) => a.offsetParent !== null)));
  check("each pane shows its tab's own sidebar", sidebars.length === 2 && sidebars.every(Boolean), sidebars.join(","));

  // Focus by click, and with the keys.
  await page.locator("section[data-pane-id]").first().locator("main").click({ position: { x: 200, y: 500 } });
  await sleep(300);
  check("a click in the left pane focuses it", path(page) === left && (await layout(page)).focused === 0, path(page));
  check("the window title follows", /Regex for semver tags/.test(await page.title()), await page.title());
  await leader(page, "ArrowRight");
  check("t → focuses the right pane", (await layout(page)).focused === 1);
  await leader(page, "ArrowLeft");
  check("t ← focuses the left pane", (await layout(page)).focused === 0);

  // ⌥-click opens in the pane beside the focused one.
  const other = page.locator("aside li [role=button]").filter({ visible: true }).filter({ hasText: "Rewrite anything I paste" }).first();
  await other.click({ modifiers: ["Alt"] });
  await sleep(800);
  l = await layout(page);
  check("⌥-click opens in the right pane", l.counts[1] === 2 && l.focused === 1 && l.urls[0] === left, JSON.stringify(l));

  // Reload keeps the layout.
  await page.reload({ waitUntil: "networkidle" });
  const after = await layout(page);
  check("a reload restores the panes and the focus", JSON.stringify(after) === JSON.stringify(l), JSON.stringify(after));

  // Closing the right pane's tabs closes it.
  const rightBar = page.locator("section[data-pane-id]").nth(1).getByRole("tablist");
  for (let i = 0; i < 2; i += 1) await rightBar.getByRole("tab").first().getByRole("button", { name: /^Close / }).click({ force: true });
  await sleep(500);
  l = await layout(page);
  check("closing a pane's last tab closes the pane", l.urls.length === 1 && l.urls[0] === left, JSON.stringify(l));

  // `t s` splits the tab on screen.
  await leader(page, "s");
  l = await layout(page);
  check("t s opens the same page to the side", l.urls.length === 2 && l.urls[0] === left && l.urls[1] === left, JSON.stringify(l));

  // Phones: the focused pane only.
  await page.setViewportSize({ width: 600, height: 900 });
  await sleep(500);
  check("a phone shows one pane", (await page.locator("section[data-pane-id]").filter({ visible: true }).count()) === 1);
  await browser.close();
}

run().catch((e) => {
  console.error(e);
  process.exit(1);
});
