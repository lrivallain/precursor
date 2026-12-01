// Smoke check of the keep-alive tabs (#538) against the seeded demo: hidden
// tabs stay mounted (CSS hidden + inert), so state survives a switch, the
// shared lists aren't refetched, and a hidden tab's key handlers stay quiet. Run it like capture_screenshots.js:
//
//   ./scripts/demo_server.sh &
//   NODE_PATH=.demo/node_modules node scripts/check_tabs_keepalive.js
//
// Exits non-zero on the first failed check.

const fs = require("fs");
const path = require("path");
const { chromium } = require("playwright");
const { BASE, prepareDemoPage } = require("./demo_browser");

const DEMO_DATA = path.resolve(__dirname, "..", ".demo", "data");
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

function tab(id, url) {
  return { id, history: [url], cursor: 0, pinned: false, lastActiveAt: 0, title: null, target: null };
}

function check(label, ok, detail = "") {
  console.log(`${ok ? "  ✓" : "  ✗"} ${label}${detail ? ` (${detail})` : ""}`);
  if (!ok) process.exitCode = 1;
}

async function run() {
  const browser = await chromium.launch();
  const page = await browser.newPage({ viewport: { width: 1440, height: 900 } });
  await prepareDemoPage(page);
  const state = {
    tabs: [
      tab("chat", "/chats/regex-for-semver-tags"),
      tab("wf", "/workflows"),
      tab("file", "/ws/definitions/workflows/weekly-digest.workflow.yaml"),
      tab("agent", "/agents"),
      tab("home", "/"),
      tab("file2", "/ws/definitions/workflows/weekly-digest.workflow.yaml"),
      tab("topic", "/topics/platform/hosting-options-review"),
    ],
    activeId: "chat",
    closed: [],
  };
  await page.addInitScript((value) => {
    if (!sessionStorage.getItem("precursor.tabs")) sessionStorage.setItem("precursor.tabs", value);
  }, JSON.stringify(state));
  const fetches = new Map();
  page.on("request", (req) => {
    const path = new URL(req.url()).pathname;
    fetches.set(path, (fetches.get(path) ?? 0) + 1);
  });
  const count = (path) => fetches.get(path) ?? 0;
  // Tabs by their place in the bar: titles change once a tab has been shown.
  const ORDER = { chat: 0, workflows: 1, file: 2, agents: 3, home: 4, file2: 5, topic: 6 };
  const show = async (name) => {
    await page.getByRole("tab").nth(ORDER[name]).click();
    await sleep(700);
  };

  await page.goto(`${BASE}/chats/regex-for-semver-tags`, { waitUntil: "networkidle" });
  const composer = () => page.locator("textarea[data-composer]").filter({ visible: true }).first();
  await composer().fill("a draft that must survive");
  await page.locator('input[type="file"]').filter({ visible: false }).first().setInputFiles({
    name: "notes.txt",
    mimeType: "text/plain",
    buffer: Buffer.from("attached while switching tabs"),
  });
  await page.getByText("notes.txt").first().waitFor();

  // Mount the workflows tab once, open the editor and type a name.
  await show("workflows");
  await page.getByRole("button", { name: "New workflow" }).first().click();
  await sleep(500);
  const nameField = page.getByPlaceholder("Weekly release digest").filter({ visible: true }).first();
  await nameField.fill("Unsaved pipeline");

  // A Monaco editor with an unsaved edit and its cursor moved.
  await show("file");
  const monaco = page.locator(".monaco-editor").filter({ visible: true }).first();
  await monaco.waitFor();
  await monaco.click();
  await page.keyboard.press("ControlOrMeta+End");
  await page.keyboard.type("#unsaved");
  const editorText = () =>
    page.evaluate(() => [...document.querySelectorAll(".monaco-editor .view-lines")].find((v) => v.getClientRects().length)?.textContent ?? "");

  // The same file opened in a second tab loads from disk into its own buffer.
  await show("file2");
  await page.locator(".monaco-editor").filter({ visible: true }).first().waitFor();
  check("a second tab on the same file starts from disk", !(await editorText()).includes("unsaved"));
  await show("file");
  check("the first tab keeps its unsaved edit", (await editorText()).includes("unsaved"));
  await show("file2");
  check("the two tabs keep separate buffers", !(await editorText()).includes("unsaved"));

  // The agent start form with a task typed in.
  await show("agents");
  await page.getByRole("button", { name: "New agent" }).first().click();
  const task = page.getByPlaceholder(/Investigate the flaky CI test/).filter({ visible: true }).first();
  await task.fill("A task typed before switching");

  // Every tab has been shown once (its first mount loads); count from here.
  await show("home");
  await show("workflows");
  const before = { tree: count("/api/topics/tree"), collections: count("/api/collections") };
  await show("chat");
  check("chat draft kept across a switch", (await composer().inputValue()) === "a draft that must survive");
  check("chat attachment kept across a switch", await page.getByText("notes.txt").filter({ visible: true }).first().isVisible());
  await show("file");
  check("Monaco keeps its unsaved edit", (await editorText()).includes("unsaved"));
  // ⌘S from another tab must not save the hidden file's edit.
  await show("home");
  await page.keyboard.press("ControlOrMeta+s");
  await sleep(800);
  const onDisk = fs.readFileSync(path.join(DEMO_DATA, "workspaces/definitions/workflows/weekly-digest.workflow.yaml"), "utf8");
  check("a hidden tab's save shortcut stays quiet", !onDisk.includes("#unsaved"));
  await show("agents");
  const taskValue = await page.getByPlaceholder(/Investigate the flaky CI test/).filter({ visible: true }).first().inputValue().catch(() => "");
  check("agent start form keeps its task", taskValue === "A task typed before switching", taskValue);
  await show("workflows");
  const editorName = await page.getByPlaceholder("Weekly release digest").filter({ visible: true }).first().inputValue().catch(() => "");
  check("workflow editor kept open with its unsaved name", editorName === "Unsaved pipeline", editorName);
  await show("home");
  await show("chat");
  // The chat list may reload once on reveal: its store stopped listening to
  // the bus while no visible view read it, and showing a chat marks it read.
  check(
    "no mount reload of the topic tree or collections on a switch",
    count("/api/topics/tree") === before.tree && count("/api/collections") === before.collections,
    `tree ${before.tree}→${count("/api/topics/tree")}, collections ${before.collections}→${count("/api/collections")}`,
  );
  await checkHiddenTopic(page, show);
  await browser.close();
}

// A topic in a hidden tab: a reply that finishes there stays unread, and a
// message deleted elsewhere leaves its transcript.
async function checkHiddenTopic(page, show) {
  const TOPIC = 7; // hosting-options-review in the seeded demo
  const api = async (method, url) => (await page.request.fetch(`${BASE}${url}`, { method })).json().catch(() => null);
  const unread = async () => {
    const walk = (nodes) => nodes.flatMap((n) => [n, ...walk(n.children ?? [])]);
    return walk(await api("GET", "/api/topics/tree")).find((n) => n.id === TOPIC)?.unread_count ?? 0;
  };
  await show("topic");
  const box = page.locator("textarea[data-composer]").filter({ visible: true }).first();
  await box.fill("A question answered while I look elsewhere");
  await box.press("Enter");
  await sleep(300);
  await show("home");
  await sleep(6000);
  check("a reply that finishes in a hidden tab stays unread", (await unread()) > 0, `unread ${await unread()}`);

  // Hidden tabs keep their DOM: count the mock replies in the topic tab's own box.
  const replies = () =>
    page.evaluate(() => (document.querySelector('div[data-tab-id="topic"]:not([role=tab])')?.textContent ?? "").split("I received:").length - 1);
  const before = await replies();
  const listed = await api("GET", `/api/topics/${TOPIC}/messages?limit=50`);
  const messages = Array.isArray(listed) ? listed : (listed?.items ?? listed?.messages ?? []);
  const last = messages.filter((m) => m.role === "assistant").at(-1);
  await api("DELETE", `/api/topics/${TOPIC}/messages/${last?.id}`);
  await sleep(2500);
  const after = await replies();
  check("a message deleted elsewhere leaves a hidden tab's transcript", before > 0 && after === before - 1, `${before}→${after}`);
}

run().catch((e) => {
  console.error(e);
  process.exit(1);
});
