// Smoke check of side-by-side panes (#546) against the seeded demo: "Open to
// the side" from a sidebar menu, ⌥-click, `t s`, `t ←` / `t →`, focus by
// click, tab bars on top with a sidebar per pane, the address bar and title
// following the focused pane, an unfocused
// pane keeping its own route, reload, closing a pane, and phones showing one
// pane, and moving a tab between panes without remounting it (draft, scroll,
// Monaco edit), by the keys, the menus and by drag and drop (onto an edge,
// onto another pane's bar, the last tab out of a pane), a sibling copy
// refetching an edit while it keeps its draft and pending undo, and one
// composer draft shared by both copies (#548). Run it like check_tabs_keepalive.js:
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

// The workspaces on screen (one per pane), in DOM order: by tab, not by pane.
const workspaces = (page) => page.locator("[data-pane-of]").filter({ visible: true });

// The workspace on screen in pane `i` (left to right).
async function paneWorkspace(page, i) {
  const id = await page.evaluate((n) => JSON.parse(sessionStorage.getItem("precursor.tabs")).panes[n].id, i);
  return page.locator(`[data-pane-of="${id}"]`).filter({ visible: true });
}

// Tag a tab's workspace node and scroll its longest scroller: both must
// survive a move (a remount would drop the tag and reset the scroll).
const probe = (page, tabId) =>
  page.evaluate((id) => {
    const el = document.querySelector(`[data-pane-of][data-tab-id="${id}"]`);
    el.dataset.probe = "kept";
    const scrollers = [...el.querySelectorAll("*")].filter((e) => e.scrollHeight > e.clientHeight + 50 && /auto|scroll/.test(getComputedStyle(e).overflowY));
    const longest = scrollers.sort((a, b) => b.scrollHeight - a.scrollHeight)[0];
    if (!longest) return null;
    longest.dataset.probeScroll = "1";
    longest.scrollTop = 120;
    return longest.scrollTop;
  }, tabId);
const probed = (page, tabId) =>
  page.evaluate((id) => {
    const el = document.querySelector(`[data-pane-of][data-tab-id="${id}"]`);
    return { tag: el?.dataset.probe ?? null, scroll: el?.querySelector("[data-probe-scroll]")?.scrollTop ?? null };
  }, tabId);

// Click the editor's first line and type at its start. Monaco renders only
// the lines in view, and a narrow pane (a 360 px pane is mostly its tab's
// sidebar) may leave room for a single line: the edit must be on line 1 to
// be readable from the DOM after a move.
async function editAtTop(page, monaco) {
  const box = await monaco.boundingBox();
  await page.mouse.click(box.x + 80, box.y + 8);
  await page.keyboard.press("Home");
}

// ⌘-click an in-app link: a background tab in the focused pane.
async function openInBackground(page, url) {
  await page.evaluate((href) => {
    const a = Object.assign(document.createElement("a"), { href, textContent: "probe link", id: "probe-link" });
    document.body.append(a);
  }, url);
  await page.locator("#probe-link").click({ modifiers: ["ControlOrMeta"] });
  await page.evaluate(() => document.getElementById("probe-link")?.remove());
}

async function leader(page, key) {
  await page.evaluate(() => document.activeElement?.blur());
  await page.keyboard.press("t");
  await page.keyboard.press(key);
  await sleep(300);
}

// Drag a tab (HTML5 drag and drop) to where `target` is, found once the drag
// has started (the edge zones only show during a drag), on its left edge,
// middle or right edge (`at`).
async function drag(page, source, target, at = "middle") {
  const s = await source.boundingBox();
  await page.mouse.move(s.x + s.width / 2, s.y + s.height / 2);
  await page.mouse.down();
  await page.mouse.move(s.x + s.width / 2 + 12, s.y + s.height / 2 + 12, { steps: 4 });
  await target.waitFor({ timeout: 2000 });
  const t = await target.boundingBox();
  const x = { start: t.x + 4, middle: t.x + t.width / 2, end: t.x + t.width - 4 }[at];
  await page.mouse.move(x, t.y + t.height / 2, { steps: 8 });
  await page.mouse.up();
  await sleep(500);
}

const tabIds = (page) =>
  page.evaluate(() => JSON.parse(sessionStorage.getItem("precursor.tabs")).panes.map((p) => p.tabs.map((t) => t.id)));
const tabEl = (page, id) => page.locator(`[role=tab][data-tab-id="${id}"]`);

// Drop marks across bars, with synthetic drag events (Playwright's mouse
// drag fires no dragover until the drop): a bar's trailing mark clears when
// the drag moves on to the other bar, and none is left for the next drag.
async function checkMarks(page) {
  const fire = (sel, type, related) =>
    page.evaluate(([sel, type, related]) => {
      window.__probeDt ??= new DataTransfer();
      const el = document.querySelector(sel);
      const r = el.getBoundingClientRect();
      const init = { bubbles: true, cancelable: true, dataTransfer: window.__probeDt, clientX: r.left + r.width / 2, clientY: r.top + r.height / 2 };
      el.dispatchEvent(new DragEvent(type, { ...init, relatedTarget: related ? document.querySelector(related) : null }));
    }, [sel, type, related]);
  const marks = () => page.locator("[role=tab] span.bg-accent").count();
  const [barA, barB] = ['[data-pane-bar]:nth-of-type(1) [role=tablist]', '[data-pane-bar]:nth-of-type(2) [role=tablist]'];
  await fire(`${barA} [role=tab]`, "dragstart");
  await fire(barA, "dragover");
  await sleep(100);
  const onA = await marks();
  await fire(barA, "dragleave", `${barB} [role=tab]`);
  await fire(`${barB} [role=tab]`, "dragover");
  await sleep(100);
  const onB = await marks();
  await fire(`${barA} [role=tab]`, "dragend");
  await fire(`${barA} [role=tab]`, "dragstart");
  await sleep(100);
  const next = await marks();
  await fire(`${barA} [role=tab]`, "dragend");
  check("one drop mark at a time across bars, none left for the next drag", onA === 1 && onB === 1 && next === 0, `${onA},${onB},${next}`);
}

// Drag and drop (#547): onto the right edge (a new pane), onto another pane's
// bar (at the drop spot), and the last tab out of a pane (it closes). The
// moved tab keeps its node, draft, scroll and Monaco edit.
async function checkDrag(page) {
  await page.evaluate(() => sessionStorage.clear());
  await page.goto(`${BASE}/chats/regex-for-semver-tags`, { waitUntil: "networkidle" });
  const topicUrl = "/topics/platform/billing-db-migration";
  const fileUrl = "/ws/definitions/workflows/weekly-digest.workflow.yaml";
  await openInBackground(page, topicUrl);
  await openInBackground(page, fileUrl);
  // Background tabs open right of the active one: find them by URL.
  const byUrl = await page.evaluate(() =>
    Object.fromEntries(JSON.parse(sessionStorage.getItem("precursor.tabs")).panes[0].tabs.map((t) => [t.history[0], t.id])),
  );
  const [chatTab, topicTab, fileTab] = ["/chats/regex-for-semver-tags", topicUrl, fileUrl].map((u) => byUrl[u]);
  await tabEl(page, topicTab).click();
  await sleep(1200);
  await (await paneWorkspace(page, 0)).locator("textarea[data-composer]").fill("draft across a drag");
  const scrolled = await probe(page, topicTab);
  await drag(page, tabEl(page, topicTab), page.locator('[data-pane-drop="right"]'));
  let l = await layout(page);
  check("a tab dropped on the right edge opens in a new pane, focused", l.urls.length === 2 && l.urls[1] === topicUrl && l.focused === 1, JSON.stringify(l));
  const kept = await probed(page, topicTab);
  check("the dragged tab did not remount", kept.tag === "kept");
  check("its draft is kept", (await (await paneWorkspace(page, 1)).locator("textarea[data-composer]").inputValue()) === "draft across a drag");
  check("its scroll is kept", scrolled != null && kept.scroll === scrolled, `${scrolled} -> ${kept.scroll}`);
  check("no edge zone shows once the drag is over", (await page.locator("[data-pane-drop]").count()) === 0);
  await checkMarks(page);

  await tabEl(page, fileTab).click();
  const monaco = (await paneWorkspace(page, 0)).locator(".monaco-editor");
  await monaco.waitFor();
  await editAtTop(page, monaco);
  await page.keyboard.type("#dragged ");
  await probe(page, fileTab);
  await drag(page, tabEl(page, fileTab), tabEl(page, topicTab), "end");
  l = await layout(page);
  const ids = await tabIds(page);
  check("a tab dropped on another pane's bar lands at the mark, focused", JSON.stringify(ids[1]) === JSON.stringify([topicTab, fileTab]) && l.focused === 1, JSON.stringify(ids));
  const editor = await (await paneWorkspace(page, 1)).locator(".monaco-editor .view-lines").textContent();
  check("the dragged editor keeps its unsaved edit and its node", editor.includes("dragged") && (await probed(page, fileTab)).tag === "kept");

  await drag(page, tabEl(page, chatTab), tabEl(page, topicTab), "start");
  l = await layout(page);
  check("dragging a pane's last tab out closes the pane", l.urls.length === 1 && l.counts[0] === 3, JSON.stringify(l));
  check("the drop lands before the hovered tab", JSON.stringify((await tabIds(page))[0]) === JSON.stringify([chatTab, topicTab, fileTab]));
  // Within one bar, a drag still reorders.
  await drag(page, tabEl(page, chatTab), tabEl(page, fileTab), "end");
  check("a drag within one bar reorders", JSON.stringify((await tabIds(page))[0]) === JSON.stringify([topicTab, fileTab, chatTab]));
}

// One chat in two panes: an edit on the left reaches the right copy, which
// refetches in place and keeps its draft and its pending (undoable) delete.
// The edit is restored at the end, so the demo data is left as it was.
async function checkSiblingRefetch(page) {
  await page.evaluate(() => sessionStorage.clear());
  await page.goto(`${BASE}/chats/regex-for-semver-tags`, { waitUntil: "networkidle" });
  await leader(page, "s");
  await sleep(800);
  const [left, right] = [await paneWorkspace(page, 0), await paneWorkspace(page, 1)];
  const reply = (ws) => ws.getByText("Anchoring both ends").last();
  await right.locator("textarea[data-composer]").fill("right draft");
  await reply(right).hover();
  await right.getByRole("button", { name: "Delete message" }).last().click();
  await reply(left).hover();
  await left.getByRole("button", { name: "Edit reply" }).last().click();
  const editor = left.getByRole("textbox", { name: "Edit reply" });
  const original = await editor.inputValue();
  await editor.fill(`${original} (edited in the left pane)`);
  await left.getByRole("button", { name: "Save", exact: true }).click();
  await sleep(800);
  check("the right copy keeps its draft", (await right.locator("textarea[data-composer]").inputValue()) === "right draft");
  const undo = right.getByRole("button", { name: /^Undo: restore/ });
  check("the right copy keeps its pending delete", await undo.isVisible());
  await undo.click();
  await sleep(500);
  check("the right copy refetched the edit", (await right.getByText("(edited in the left pane)").count()) > 0);
  // Put the reply back as it was.
  await reply(left).hover();
  await left.getByRole("button", { name: "Edit reply" }).last().click();
  await left.getByRole("textbox", { name: "Edit reply" }).fill(original);
  await left.getByRole("button", { name: "Save", exact: true }).click();
  await sleep(800);
  check("the demo reply is restored", (await right.getByText("(edited in the left pane)").count()) === 0);
}

// A 1x1 PNG, attached through the composer's file input.
const PNG = Buffer.from(
  "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg==",
  "base64",
);

// One chat in two panes shares its composer: typed text and an attachment
// show in both, and sending from the right clears both.
async function checkSharedDraft(page) {
  await page.evaluate(() => sessionStorage.clear());
  await page.goto(`${BASE}/chats/release-notes-wording`, { waitUntil: "networkidle" });
  await leader(page, "s");
  await sleep(800);
  const [left, right] = [await paneWorkspace(page, 0), await paneWorkspace(page, 1)];
  const box = (ws) => ws.locator("textarea[data-composer]");
  await box(left).click();
  await page.keyboard.type("shared draft");
  await sleep(200);
  check("typing on the left shows on the right", (await box(right).inputValue()) === "shared draft");
  // Type in the middle: a caret thrown to the end by the shared value would
  // put the next keys after "draft".
  await box(left).evaluate((el) => el.setSelectionRange(6, 6));
  await page.keyboard.type(" big");
  await sleep(200);
  const caret = await box(left).evaluate((el) => ({ focused: el === document.activeElement, at: el.selectionStart, value: el.value }));
  check("the left copy keeps its caret mid-text", caret.focused && caret.at === 10 && caret.value === "shared big draft", JSON.stringify(caret));
  check("and the right copy follows", (await box(right).inputValue()) === "shared big draft");
  await left.locator("input[type=file]").setInputFiles({ name: "shared.png", mimeType: "image/png", buffer: PNG });
  const chip = (ws) => ws.getByRole("button", { name: /^Remove shared\.png/ });
  await chip(right).waitFor({ timeout: 5000 }).catch(() => {});
  check("an attachment added on the left shows on the right", (await chip(right).count()) === 1);
  await box(right).press("Enter");
  await sleep(1500);
  check("sending from the right clears both drafts", (await box(left).inputValue()) === "" && (await box(right).inputValue()) === "");
  check("and both attachment lists", (await chip(left).count()) === 0 && (await chip(right).count()) === 0);
  await checkSharedRewind(page, left, right, box);
}

// The prompts "shared big draft" in the demo chat, read from the server (the
// mock reply echoes the prompt, so the panes' text can't tell them apart).
async function sentPrompts(page) {
  const chats = await (await page.request.get(`${BASE}/api/chats?limit=200`)).json();
  const chat = (Array.isArray(chats) ? chats : chats.items).find((c) => c.slug === "release-notes-wording");
  const res = await (await page.request.get(`${BASE}/api/chats/${chat.id}/messages?limit=50`)).json();
  return (Array.isArray(res) ? res : res.items ?? res.messages).filter((m) => m.role === "user" && m.content === "shared big draft").length;
}

// Edit & resend confirmed on the left, sent from the right: the right's send
// flushes the same pending cut first, so the undo bar goes in both panes and
// the old turn is replaced rather than kept under the new prompt.
async function checkSharedRewind(page, left, right, box) {
  const prompt = (ws) => ws.getByText("shared big draft", { exact: true });
  await sleep(1500);
  const before = await sentPrompts(page);
  await prompt(left).last().hover();
  await left.getByRole("button", { name: "Edit and resend" }).last().click();
  await left.getByRole("button", { name: "Edit & resend", exact: true }).click();
  await sleep(300);
  check("Edit & resend on the left fills the right's draft", (await box(right).inputValue()) === "shared big draft");
  const undoBars = async () => (await left.getByRole("button", { name: /^Undo rewind/ }).count()) + (await right.getByRole("button", { name: /^Undo rewind/ }).count());
  check("both panes show the pending rewind", (await undoBars()) === 2);
  await box(right).press("Enter");
  await sleep(2500);
  check("sending from the right commits the rewind in both panes", (await undoBars()) === 0);
  const after = await sentPrompts(page);
  check("the old turn is replaced by the resent prompt", before >= 1 && after === before, `${before} -> ${after}`);
  const shown = [await prompt(left).count(), await prompt(right).count()];
  check("both panes show the resent turn", shown[0] > 0 && shown[0] === shown[1], JSON.stringify(shown));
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
  check("both panes are on screen", (await workspaces(page).count()) === 2);
  // Each pane: its tab bar at the top edge, its tab's own sidebar below it.
  const bars = await page.locator("[data-pane-bar] [role=tablist]").evaluateAll((els) => els.map((e) => Math.round(e.getBoundingClientRect().top)));
  check("each pane's tab bar sits at the top of the window", bars.length === 2 && bars.every((top) => top === 0), bars.join(","));
  const sidebars = await workspaces(page).evaluateAll((els) => els.map((e) => [...e.querySelectorAll("aside")].some((a) => a.offsetParent !== null)));
  check("each pane shows its tab's own sidebar", sidebars.length === 2 && sidebars.every(Boolean), sidebars.join(","));

  // Focus by click, and with the keys.
  await (await paneWorkspace(page, 0)).locator("main").click({ position: { x: 200, y: 500 } });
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
  const rightBar = page.locator("[data-pane-bar]").nth(1).getByRole("tablist");
  for (let i = 0; i < 2; i += 1) await rightBar.getByRole("tab").first().getByRole("button", { name: /^Close / }).click({ force: true });
  await sleep(500);
  l = await layout(page);
  check("closing a pane's last tab closes the pane", l.urls.length === 1 && l.urls[0] === left, JSON.stringify(l));

  // `t s` splits the tab on screen.
  await leader(page, "s");
  l = await layout(page);
  check("t s opens the same page to the side", l.urls.length === 2 && l.urls[0] === left && l.urls[1] === left, JSON.stringify(l));

  // Moving a tab keeps its workspace mounted: draft, scroll and Monaco edit.
  const topicUrl = "/topics/platform/billing-db-migration";
  const fileUrl = "/ws/definitions/workflows/weekly-digest.workflow.yaml";
  await openInBackground(page, topicUrl);
  await openInBackground(page, fileUrl);
  // Tabs never shown are titled by their section until they report a title.
  const rightTabs = page.locator("[data-pane-bar]").nth(1).getByRole("tab");
  check("⌘-click opens background tabs in the focused pane", (await rightTabs.count()) === 3, String(await rightTabs.count()));
  await rightTabs.filter({ hasText: /^Topics$/ }).click();
  await sleep(1200);
  const topicTab = await (await paneWorkspace(page, 1)).getAttribute("data-tab-id");
  await (await paneWorkspace(page, 1)).locator("textarea[data-composer]").fill("draft across a move");
  const scrolled = await probe(page, topicTab);
  await leader(page, "Shift+ArrowLeft");
  await sleep(500);
  l = await layout(page);
  const kept = await probed(page, topicTab);
  check("t ⇧← moves the tab to the left pane, focused", l.urls[0] === topicUrl && l.focused === 0, JSON.stringify(l));
  check("the moved tab did not remount", kept.tag === "kept");
  check("its draft is kept", (await (await paneWorkspace(page, 0)).locator("textarea[data-composer]").inputValue()) === "draft across a move");
  check("its scroll is kept", scrolled != null && kept.scroll === scrolled, `${scrolled} -> ${kept.scroll}`);

  await rightTabs.filter({ hasText: /weekly-digest|Files|Workspaces/ }).click();
  const monaco = (await paneWorkspace(page, 1)).locator(".monaco-editor");
  await monaco.waitFor();
  await editAtTop(page, monaco);
  await page.keyboard.type("#unsaved ");
  const fileTab = await (await paneWorkspace(page, 1)).getAttribute("data-tab-id");
  await probe(page, fileTab);
  await rightTabs.filter({ hasText: /weekly-digest|Files|Workspaces/ }).click({ button: "right" });
  await page.getByRole("menuitem", { name: "Move to new pane on the right" }).click();
  await sleep(500);
  l = await layout(page);
  const editor = await (await paneWorkspace(page, 2)).locator(".monaco-editor .view-lines").textContent();
  check("Move to new pane on the right makes a third pane, focused", l.urls.length === 3 && l.urls[2] === fileUrl && l.focused === 2, JSON.stringify(l));
  check("the moved editor keeps its unsaved edit and its node", editor.includes("unsaved") && (await probed(page, fileTab)).tag === "kept");

  // A pane too narrow to halve into two of the minimum width doesn't split.
  await leader(page, "s");
  const after3 = await layout(page);
  check("t s does nothing when the focused pane is too narrow", after3.urls.length === 3, JSON.stringify(after3));

  await checkDrag(page);
  await checkSiblingRefetch(page);
  await checkSharedDraft(page);

  // Phones: the focused pane only.
  await page.setViewportSize({ width: 600, height: 900 });
  await sleep(500);
  check("a phone shows one pane", (await workspaces(page).count()) === 1);
  await browser.close();
}

run().catch((e) => {
  console.error(e);
  process.exit(1);
});
