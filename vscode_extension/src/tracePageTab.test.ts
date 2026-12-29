// The traceability tab (tracePageTab.ts) over a fake host and a temporary copy of the basic
// project: the command the table registers opens the tab on the last written page and runs
// nothing; the tab's buttons run `generate trace` once each; a failed run shows its `Error:`
// line, never the old file; an `open` is followed only for a name the page's data block lists,
// under the model root; a model change marks the page out of date. The bridge runs in a `vm`
// context over a DOM stub: a current page has no bar, a page out of date has one.
//
// A file changed on disk outside the editor reaches the tab through the window's model watch
// (`ModelChanges`) with its real mtime.
//
// Every page is the generator's own: `src/fixtures/trace-page/trace.html`, `examples/basic`'s page
// as `swcraft generate trace` writes it (held byte-equal by
// `packages/tools/tests/test_trace_page_tab_fixture.py`), opened as it stands or with its data block
// or script replaced, so its file name, head, body and data-block tag are the generator's.
//
// What these do not reach: the webview's own rendering of the page (no window is opened), the
// webview's real DOM (the stub holds what the bridge calls and nothing else), VS Code's own file
// watcher (its events are fired by hand here), and the host's VS Code side in commands.ts (one
// expression per member).

import assert from "node:assert/strict";
import * as fs from "node:fs";
import * as os from "node:os";
import * as path from "node:path";
import { after, test } from "node:test";
import * as vm from "node:vm";
import type { RunOutput } from "./commandCore";
import { commandTable } from "./commandTable";
import type { ModelFileTarget } from "./diagramsPress";
import { ModelChanges } from "./modelChanges";
import { readManifestPaths } from "./project";
import { resolveModelFile } from "./storageName";
import {
  type DiagramsProject,
  diagramsProject,
  exited,
  FAKE_COLUMNS,
  FakeModelChangesHost,
  FakeTabPanel,
  PROJECT_ROOT,
  ran,
  recordingControllers,
  runToTheEnd,
  settle,
} from "./testSupport";
import {
  acceptTraceOpen,
  DRAW_BUTTON,
  errorLineOf,
  NO_PAGE_LINE,
  parseTraceTabMessage,
  RELOAD_BUTTON,
  TRACE_BRIDGE_SCRIPT,
  TRACE_DATA_BLOCK_ID,
  TRACE_DRAWING_LINE,
  TRACE_NOT_DRAWN_LINE,
  TRACE_OTHER_RELEASE_LINE,
  TRACE_OUT_OF_DATE_LINE,
  TRACE_OUT_OF_DATE_MESSAGE,
  TRACE_PAGE_FILE,
  TRACE_PAGE_TAB_REACH,
  TRACE_RUNNING_TEXT,
  TRACE_TAB_COMMAND,
  TRACE_TAB_STYLE,
  TRACE_TAB_TITLE,
  TRACE_TAB_VIEW_TYPE,
  TRACE_UNREADABLE_LINE,
  TracePageTab,
  type TracePageTabHost,
  traceArgv,
  traceOwnPage,
  traceStorages,
} from "./tracePageTab";
import type { CreateTabPanel, ResolvedProject, SpawnCliResult } from "./viewRunHost";

const WRITER = path.join(PROJECT_ROOT, "..", "packages", "tools", "src", "swcraft_tools", "writer");
const SWC = "swc/example/ExampleSWC.yaml";

const projects: DiagramsProject[] = [];
const scratch: string[] = [];
after(() => {
  for (const project of projects) {
    fs.rmSync(project.root, { recursive: true, force: true });
  }
  for (const dir of scratch) {
    fs.rmSync(dir, { recursive: true, force: true });
  }
});

/** `examples/basic`'s page, as `swcraft generate trace` writes it. */
const GENERATED_PAGE = fs.readFileSync(
  path.join(PROJECT_ROOT, "src", "fixtures", "trace-page", TRACE_PAGE_FILE),
  "utf8",
);

const DATA_TAG = `<script type="application/json" id="${TRACE_DATA_BLOCK_ID}">`;

/** The generated page's data block: where it starts and ends, and its value. */
function generatedData(): { start: number; end: number; data: Record<string, unknown> } {
  const start = GENERATED_PAGE.indexOf(DATA_TAG);
  assert.ok(start > 0, "the generated page holds the data block's tag");
  const end = GENERATED_PAGE.indexOf("</script>", start);
  const data = JSON.parse(GENERATED_PAGE.slice(start + DATA_TAG.length, end));
  return { start, end, data };
}

/**
 * The generated page with its elements replaced by one per storage name, *extra* markup before
 * the data block, and its script replaced by *script*.
 */
function tracePage(storages: readonly string[], options: { script?: string; extra?: string } = {}) {
  const { start, end, data } = generatedData();
  const elements = storages.map((storage, index) => ({
    kind: "swc",
    layer: "swc",
    name: `E${index}`,
    storage,
  }));
  const block = JSON.stringify({ ...data, elements, rows: [], sites: [] })
    .replace(/</g, "\\u003c")
    .replace(/>/g, "\\u003e");
  let page = `${GENERATED_PAGE.slice(0, start)}${options.extra ?? ""}${DATA_TAG}${block}${GENERATED_PAGE.slice(end)}`;
  if (options.script !== undefined) {
    const script = fs.readFileSync(path.join(WRITER, "trace_page.js"), "utf8");
    assert.equal(page.split(script).length, 2, "the generated page inlines the script once");
    page = page.replace(script, () => options.script ?? "");
  }
  return page;
}

/** A tab host over *project*: the real manifest reader and hash file, recorded otherwise. */
class FakeTraceHost implements TracePageTabHost {
  readonly events: string[] = [];
  readonly panels: FakeTabPanel[] = [];
  readonly opened: ModelFileTarget[] = [];
  readonly activeColumn = FAKE_COLUMNS.active;
  readonly besideColumn = FAKE_COLUMNS.beside;
  readonly extensionPath = PROJECT_ROOT;
  project: ResolvedProject | undefined;
  newest: number | undefined = undefined;
  run: SpawnCliResult = ran("");
  /** What the run writes before it answers. */
  onSpawn: () => void = () => undefined;
  /** What a queued run waits for: a Build before it in the window's queue. */
  queueAhead: Promise<void> = Promise.resolve();
  /** While set, each read of the newest change waits here until a test answers it. */
  heldNewest: ((newest: number | undefined) => void)[] | undefined;

  constructor(project: ResolvedProject | undefined) {
    this.project = project;
  }

  readonly createPanel: CreateTabPanel = (viewType, title, showOptions, options) => {
    this.events.push(`create ${viewType} ${title} ${showOptions.viewColumn}`);
    const panel = new FakeTabPanel(this.events, viewType, title, showOptions, options);
    this.panels.push(panel);
    return panel;
  };

  resolveManifestOrNotify(): ResolvedProject | undefined {
    if (this.project === undefined) {
      this.events.push("no project");
    }
    return this.project;
  }

  readManifestPaths(manifest: string) {
    return readManifestPaths(manifest);
  }

  async newestModelChange(): Promise<number | undefined> {
    const held = this.heldNewest;
    if (held !== undefined) {
      return new Promise((answer) => held.push(answer));
    }
    return this.newest;
  }

  executable(): string {
    return "swcraft";
  }

  showChannel(): void {
    this.events.push("channel shown");
  }

  async withRunIndicator<T>(commandId: string, text: string, task: () => Promise<T>): Promise<T> {
    this.events.push(`indicator ${commandId} ${text}`);
    try {
      return await task();
    } finally {
      this.events.push(`indicator end ${commandId}`);
    }
  }

  async queueOutputWrite<T>(task: () => Promise<T>): Promise<T> {
    this.events.push("queued");
    await this.queueAhead;
    return task();
  }

  async spawn(executable: string, argv: string[], cwd: string): Promise<SpawnCliResult> {
    this.events.push(`spawn ${executable} ${argv.join(" ")} @ ${cwd}`);
    this.onSpawn();
    return this.run;
  }

  recordCliOutcome(commandId: string, label: string, run: RunOutput): boolean {
    this.events.push(`outcome ${commandId} ${label} ${run.exitCode}`);
    return run.exitCode === 0 && !run.spawnFailed;
  }

  sharedChannelLine(line: string): void {
    this.events.push(`channel ${line}`);
  }

  async openModelFile(target: ModelFileTarget, column: number): Promise<unknown> {
    this.events.push(`open model ${target.storageName} ${column}`);
    this.opened.push(target);
    return undefined;
  }
}

function harness(page?: string) {
  const project = diagramsProject();
  projects.push(project);
  const pageFile = path.join(project.root, "dist", "trace.html");
  if (page !== undefined) {
    writePage(pageFile, page);
  }
  const host = new FakeTraceHost(project.resolved);
  return { project, host, tab: new TracePageTab(host), pageFile };
}

function writePage(file: string, text: string): void {
  fs.mkdirSync(path.dirname(file), { recursive: true });
  fs.writeFileSync(file, text, { encoding: "utf8" });
}

function spawns(host: FakeTraceHost): string[] {
  return host.events.filter((event) => event.startsWith("spawn "));
}

/** How often the tab revealed the output channel. */
function channelReveals(host: FakeTraceHost): number {
  return host.events.filter((event) => event === "channel shown").length;
}

/** The state the page's bridge is called with, read back from the tab's document. */
function bridgeStateOf(html: string): { outOfDate: boolean } {
  const start = html.indexOf(`${TRACE_BRIDGE_SCRIPT}(`);
  assert.notEqual(start, -1, "the bridge is on the page");
  const from = start + TRACE_BRIDGE_SCRIPT.length + 1;
  return JSON.parse(html.slice(from, html.indexOf(");", from)));
}

/** The part of a DOM element the bridge touches. */
interface StubNode {
  tag: string;
  id: string;
  type: string;
  title: string;
  className: string;
  textContent: string;
  disabled: boolean;
  children: StubNode[];
  listeners: Record<string, Array<() => void>>;
  firstChild: StubNode | undefined;
  appendChild(child: StubNode): StubNode;
  insertBefore(child: StubNode, before: StubNode | undefined): StubNode;
  addEventListener(type: string, listener: () => void): void;
  setAttribute(name: string, value: string): void;
}

function stubNode(tag: string): StubNode {
  const node: StubNode = {
    tag,
    id: "",
    type: "",
    title: "",
    className: "",
    textContent: "",
    disabled: false,
    children: [],
    listeners: {},
    get firstChild() {
      return node.children[0];
    },
    appendChild(child) {
      node.children.push(child);
      return child;
    },
    insertBefore(child, before) {
      const at = before === undefined ? -1 : node.children.indexOf(before);
      node.children.splice(at < 0 ? node.children.length : at, 0, child);
      return child;
    },
    addEventListener(type, listener) {
      node.listeners[type] = [...(node.listeners[type] ?? []), listener];
    },
    setAttribute() {},
  };
  return node;
}

/** The bridge run with *state* over a body holding the page: what it posts, its bar, a message to it. */
function runTraceBridge(state: { outOfDate: boolean }) {
  const posted: unknown[] = [];
  const messageListeners: Array<(event: unknown) => void> = [];
  const body = Object.assign(stubNode("body"), { classList: { contains: () => false } });
  body.appendChild(stubNode("div"));
  const context = {
    document: {
      body,
      documentElement: stubNode("html"),
      createElement: (tag: string) => stubNode(tag),
      addEventListener: () => undefined,
    },
    window: {
      addEventListener: (type: string, listener: (event: unknown) => void) => {
        if (type === "message") {
          messageListeners.push(listener);
        }
      },
    },
    acquireVsCodeApi: () => ({ postMessage: (message: unknown) => posted.push(message) }),
  };
  vm.runInNewContext(`${TRACE_BRIDGE_SCRIPT}(${JSON.stringify(state)});`, context);
  const bars = () => body.children.filter((child) => child.id === "swcraft-bar");
  return {
    posted,
    bars,
    deliver: (data: unknown) => {
      for (const listener of messageListeners) {
        listener({ data });
      }
    },
    /** The bar's Reload and line; fails when the page has no bar. */
    bar: () => {
      assert.equal(bars().length, 1, "one bar");
      const [reload, line] = bars()[0].children;
      return { reload, line };
    },
  };
}

function click(node: StubNode): void {
  for (const listener of node.listeners.click ?? []) {
    listener();
  }
}

function panelOf(host: FakeTraceHost): FakeTabPanel {
  assert.equal(host.panels.length, 1, "one tab per window");
  return host.panels[0];
}

test("Show Traceability, run through the command table, opens the tab on the last written page and spawns nothing", async () => {
  const { host, tab } = harness(tracePage([SWC]));
  const controllers = recordingControllers();
  controllers.tracePageTab = tab;
  const entry = commandTable(controllers).find((each) => each.id === TRACE_TAB_COMMAND);
  assert.ok(entry !== undefined, "the table registers Show Traceability");
  await runToTheEnd(entry.run);
  assert.deepEqual(spawns(host), []);
  const panel = panelOf(host);
  assert.equal(panel.viewType, TRACE_TAB_VIEW_TYPE);
  assert.equal(panel.title, TRACE_TAB_TITLE);
  assert.equal(panel.options.enableScripts, true);
  assert.equal(panel.options.enableCommandUris, false);
  assert.deepEqual(panel.options.localResourceRoots, []);
  assert.match(panel.webview.html, /Content-Security-Policy/);
  assert.match(panel.webview.html, /'sha256-/);
  assert.ok(panel.webview.html.includes('id="swcraft-trace"'), "the page's data block is kept");
  assert.ok(panel.webview.html.includes("body { padding: 0; }"), "VS Code's body padding reset");
  assert.deepEqual(bridgeStateOf(panel.webview.html), { outOfDate: false }, "a current page");

  // A second press reveals the one tab and still runs nothing.
  await tab.open();
  assert.equal(host.panels.length, 1);
  assert.deepEqual(spawns(host), []);
});

test("with no page the tab offers Draw the traceability and runs nothing; the button runs generate trace once, the channel closed", async () => {
  const { host, tab, project, pageFile } = harness();
  await tab.open();
  const panel = panelOf(host);
  assert.ok(panel.webview.html.includes(NO_PAGE_LINE));
  assert.ok(panel.webview.html.includes(DRAW_BUTTON));
  assert.deepEqual(spawns(host), []);

  host.onSpawn = () => writePage(pageFile, tracePage([SWC]));
  panel.receive({ type: "reload" });
  await settle();
  assert.deepEqual(spawns(host), [
    `spawn swcraft ${traceArgv("swcraft.yaml").join(" ")} @ ${project.root}`,
  ]);
  assert.ok(host.events.includes(`indicator ${TRACE_TAB_COMMAND} ${TRACE_RUNNING_TEXT}`));
  assert.ok(host.events.includes(`outcome ${TRACE_TAB_COMMAND} Traceability 0`));
  assert.ok(panel.webview.html.includes('id="swcraft-trace"'), "the drawn page is shown");
  assert.equal(channelReveals(host), 0, "a successful run leaves the output channel closed");
});

test("Reload on the page runs generate trace once and shows the page it wrote, the channel closed", async () => {
  const { host, tab, pageFile } = harness(tracePage([SWC]));
  await tab.open();
  const panel = panelOf(host);
  host.onSpawn = () => writePage(pageFile, tracePage([SWC, "swc/example/ExampleConsumerSWC.yaml"]));
  panel.receive({ type: "reload" });
  await settle();
  assert.equal(spawns(host).length, 1);
  assert.ok(panel.webview.html.includes("ExampleConsumerSWC.yaml"), "the new page is shown");
  panel.receive({ type: "reload" });
  await settle();
  assert.equal(spawns(host).length, 2, "each press is one run");
  assert.equal(channelReveals(host), 0, "a successful run leaves the output channel closed");
});

test("a failed run reveals the channel once and shows its Error: line in place of the page, never the old file", async () => {
  const { host, tab } = harness(tracePage([SWC]));
  await tab.open();
  const panel = panelOf(host);
  host.run = exited(1, { stderr: "Warning: a pin\nError: the model cannot be read\n" });
  panel.receive({ type: "reload" });
  await settle();
  assert.equal(spawns(host).length, 1);
  assert.equal(channelReveals(host), 1, "a failure opens the output channel once");
  assert.ok(
    host.events.indexOf("channel shown") >
      host.events.indexOf(`outcome ${TRACE_TAB_COMMAND} Traceability 1`),
    "the channel opens once the run is known to have failed",
  );
  assert.ok(panel.webview.html.includes("Error: the model cannot be read"));
  assert.ok(!panel.webview.html.includes('id="swcraft-trace"'), "the old page is not shown");
  assert.ok(panel.webview.html.includes(RELOAD_BUTTON));

  host.run = exited(null, { spawnFailed: true });
  panel.receive({ type: "reload" });
  await settle();
  assert.equal(channelReveals(host), 2, "each failed run opens it once");
  assert.ok(panel.webview.html.includes(TRACE_NOT_DRAWN_LINE));
});

test("open follows a name the page's block lists, beside, at its real path", async () => {
  const { host, tab, project } = harness(tracePage([SWC]));
  await tab.open();
  panelOf(host).receive({ type: "open", file: SWC });
  await settle();
  assert.deepEqual(host.opened, [
    {
      realPath: fs.realpathSync.native(path.join(project.modelRoot, ...SWC.split("/"))),
      storageName: SWC,
      modelRoot: readManifestPaths(project.resolved.manifestPath).resolved.model_root,
      member: null,
    },
  ]);
  assert.ok(host.events.includes(`open model ${SWC} ${FAKE_COLUMNS.beside}`));
  assert.deepEqual(spawns(host), []);
});

test("open refuses a name outside the data block, and a listed ../, absolute or escaping name", async () => {
  const outside = fs.mkdtempSync(path.join(os.tmpdir(), "swcraft-trace-outside-"));
  scratch.push(outside);
  fs.writeFileSync(path.join(outside, "x.yaml"), "name: X\n", { encoding: "utf8" });
  const absolute = path.join(outside, "x.yaml").split(path.sep).join("/");
  const project = diagramsProject();
  projects.push(project);
  // A directory link: a junction on Windows, which needs no privilege, a symbolic link elsewhere.
  fs.symlinkSync(outside, path.join(project.modelRoot, "swc", "escape"), "junction");
  const listed = ["../x.yaml", absolute, "swc/escape/x.yaml"];
  writePage(path.join(project.root, "dist", "trace.html"), tracePage(listed));
  const host = new FakeTraceHost(project.resolved);
  const tab = new TracePageTab(host);
  await tab.open();
  const panel = panelOf(host);
  for (const file of [SWC, ...listed]) {
    panel.receive({ type: "open", file });
  }
  await settle();
  assert.deepEqual(host.opened, [], "nothing opens");
  const lines = host.events.filter((event) =>
    event.startsWith("channel SWCraft: a traceability element was not opened"),
  );
  assert.equal(lines.length, 4);
  const reasons = lines.map((line) =>
    line.slice(line.indexOf("opened: ") + 8, line.lastIndexOf(" (")),
  );
  assert.deepEqual(reasons.slice(0, 1), ["the element is not one the page lists"]);
  for (const [index, reason] of reasons.entries()) {
    const expected = resolveModelFile(project.modelRoot, [SWC, ...listed][index]);
    if (index > 0) {
      assert.equal(
        expected.kind,
        "refused",
        `${listed[index - 1]} is refused by the model-file rule`,
      );
      assert.equal(reason, expected.kind === "refused" ? expected.reason : "", listed[index - 1]);
    }
  }
  const storages = traceStorages(tracePage(listed));
  assert.ok(storages !== undefined);
  const modelRoot = readManifestPaths(project.resolved.manifestPath).resolved.model_root;
  for (const file of listed) {
    assert.equal(acceptTraceOpen(file, storages, modelRoot).kind, "refused", file);
  }
});

test("a page the rewrite refuses is the tab's own line with Reload, and one channel line", async () => {
  const foreign = harness(tracePage([SWC], { extra: '<iframe src="x"></iframe>\n' }));
  await foreign.tab.open();
  assert.ok(panelOf(foreign.host).webview.html.includes(TRACE_UNREADABLE_LINE));
  assert.ok(foreign.host.events.some((event) => event.includes("did not show trace.html")));

  const other = harness(tracePage([SWC], { script: "/* another release */" }));
  await other.tab.open();
  assert.ok(panelOf(other.host).webview.html.includes(TRACE_OTHER_RELEASE_LINE));
  assert.deepEqual(spawns(other.host), []);
});

test("a model change after the page was drawn marks it out of date; a save regenerates nothing", async () => {
  const { host, tab, pageFile } = harness(tracePage([SWC]));
  await tab.open();
  const drawnAt = fs.statSync(pageFile).mtimeMs;
  tab.markOutOfDate(drawnAt - 1);
  assert.deepEqual(panelOf(host).posts, [], "an older change marks nothing");
  tab.markOutOfDate(drawnAt + 1000);
  tab.markOutOfDate(drawnAt + 2000);
  assert.deepEqual(panelOf(host).posts, [{ type: TRACE_OUT_OF_DATE_MESSAGE }], "marked once");
  assert.deepEqual(spawns(host), []);

  // Opened on a model already newer than the page, the line is on from the start.
  const later = harness(tracePage([SWC]));
  later.host.newest = Date.now() + 60_000;
  await later.tab.open();
  assert.ok(panelOf(later.host).webview.html.includes('({"outOfDate":true})'));
  assert.ok(panelOf(later.host).webview.html.includes(JSON.stringify(TRACE_OUT_OF_DATE_LINE)));
});

test("reloadShown re-reads the page after a Build, and does nothing with no tab", async () => {
  const { host, tab, pageFile } = harness(tracePage([SWC]));
  tab.reloadShown();
  await settle();
  assert.equal(host.panels.length, 0);
  await tab.open();
  fs.rmSync(pageFile);
  tab.reloadShown();
  await settle();
  assert.ok(panelOf(host).webview.html.includes(NO_PAGE_LINE));
  assert.deepEqual(spawns(host), []);
});

test("each method works taken off its instance, and the reach is TRACE_PAGE_TAB_REACH", async () => {
  const none = new FakeTraceHost(undefined);
  const { open, reloadShown, markOutOfDate } = new TracePageTab(none);
  await open();
  assert.deepEqual(none.events, ["no project"], "open needs a project");
  reloadShown();
  markOutOfDate(1);
  assert.deepEqual(none.events, ["no project"]);
  assert.deepEqual(TRACE_PAGE_TAB_REACH, {
    open: { spawns: false, needsProject: true, showsIndicator: false },
    reloadShown: { spawns: false, needsProject: false, showsIndicator: false },
    markOutOfDate: { spawns: false, needsProject: false, showsIndicator: false },
  });
});

test("the messages, the own page's nonce, the Error: line and the data block are read strictly", () => {
  assert.deepEqual(parseTraceTabMessage({ type: "reload" }), { type: "reload" });
  assert.deepEqual(parseTraceTabMessage({ type: "open", file: SWC }), { type: "open", file: SWC });
  for (const raw of [null, "reload", { type: "open" }, { type: "open", file: 1 }, { type: "x" }]) {
    assert.equal(parseTraceTabMessage(raw), undefined);
  }
  assert.equal(parseTraceTabMessage({ type: "open", file: "a".repeat(5000) }), undefined);
  assert.equal(parseTraceTabMessage({ type: "open", file: "a".repeat(4096) })?.type, "open");
  assert.throws(() => traceOwnPage('n" onload="x', "line", "Reload"), /base64/);
  assert.equal(errorLineOf("x\r\n  Error: one\nError: two"), "Error: one");
  assert.equal(errorLineOf("Warning: only"), undefined);
  assert.deepEqual([...(traceStorages(tracePage([SWC, SWC])) ?? [])], [SWC]);
  assert.equal(traceStorages("<html></html>"), undefined);
  assert.equal(
    traceStorages('<script type="application/json" id="swcraft-trace">{"elements":[{}]}</script>'),
    undefined,
  );
});

test("the bar's button never shrinks: in a narrow tab the out-of-date line wraps beside a whole Reload", () => {
  // The walk's drive, 2026-12-25: in a 421 px tab the wrapped line squeezed Reload to 40 px for 49 px of text.
  const rule = TRACE_TAB_STYLE.split("}").find((block) =>
    block.trimStart().startsWith("#swcraft-bar button,"),
  );
  assert.ok(rule, "the bar's button rule");
  assert.match(rule, /(^|[;{\s])flex: none;/);
  assert.match(
    TRACE_TAB_STYLE,
    /#swcraft-bar \{ display: flex;/,
    "the bar is the flex row the rule is for",
  );
});

test("the tab resets VS Code's body padding, so a 566 px tab gives the page the box a browser gives it", () => {
  // VS Code's webview pads the body 20 px each side, which would narrow the picture's box from 510 to 470.
  const rule = TRACE_TAB_STYLE.split("}").find((block) => block.trimStart().startsWith("body {"));
  assert.ok(rule, "the body rule");
  assert.match(`${rule}}`, /^body \{ padding: 0; \}$/);
});

test("a current page has no bar and no Reload; the out-of-date message brings the bar with its line and Reload", () => {
  const page = runTraceBridge({ outOfDate: false });
  assert.deepEqual(page.bars(), [], "no bar, no empty strip");
  page.deliver({ type: "other" });
  page.deliver(null);
  assert.deepEqual(page.bars(), []);
  page.deliver({ type: TRACE_OUT_OF_DATE_MESSAGE });
  const { reload, line } = page.bar();
  assert.equal(reload.tag, "button");
  assert.equal(reload.textContent, RELOAD_BUTTON);
  assert.equal(reload.disabled, false);
  assert.equal(line.textContent, TRACE_OUT_OF_DATE_LINE);
  page.deliver({ type: TRACE_OUT_OF_DATE_MESSAGE });
  assert.equal(page.bars().length, 1, "a second message builds no second bar");
  assert.deepEqual(page.posted, []);
});

test("a page drawn out of date opens with the bar", async () => {
  const page = runTraceBridge({ outOfDate: true });
  assert.equal(page.bar().line.textContent, TRACE_OUT_OF_DATE_LINE);

  const { host, tab } = harness(tracePage([SWC]));
  host.newest = Date.now() + 60_000;
  await tab.open();
  assert.deepEqual(bridgeStateOf(panelOf(host).webview.html), { outOfDate: true });
});

test("Reload disables the button and shows the drawing line; the new current page has no bar", async () => {
  const page = runTraceBridge({ outOfDate: true });
  const { reload, line } = page.bar();
  click(reload);
  assert.equal(reload.disabled, true);
  assert.equal(line.textContent, TRACE_DRAWING_LINE);
  assert.equal(line.className, "drawing");
  click(reload);
  assert.deepEqual(JSON.parse(JSON.stringify(page.posted)), [{ type: "reload" }], "posted once");

  const { host, tab, pageFile } = harness(tracePage([SWC]));
  host.newest = Date.now() + 60_000;
  await tab.open();
  const panel = panelOf(host);
  host.onSpawn = () => {
    host.newest = Date.now() - 60_000;
    writePage(pageFile, tracePage([SWC]));
  };
  panel.receive({ type: "reload" });
  await settle();
  assert.equal(spawns(host).length, 1);
  assert.deepEqual(bridgeStateOf(panel.webview.html), { outOfDate: false });
  assert.deepEqual(runTraceBridge(bridgeStateOf(panel.webview.html)).bars(), []);
});

test("a change made while the run drew the page, before its file was written, brings the bar on the new page, and a re-read of that file keeps it", async () => {
  const { host, tab, pageFile } = harness(tracePage([SWC]));
  await tab.open();
  const panel = panelOf(host);
  let changedAt = 0;
  host.onSpawn = () => {
    // The model changed after the run started; the page's file is written after it.
    changedAt = Date.now() + 1;
    host.newest = changedAt;
    writePage(pageFile, tracePage([SWC]));
    const writtenAt = (changedAt + 5000) / 1000;
    fs.utimesSync(pageFile, writtenAt, writtenAt);
  };
  panel.receive({ type: "reload" });
  await settle();
  assert.deepEqual(bridgeStateOf(panel.webview.html), { outOfDate: true });
  // The watcher's late event for that change marks nothing twice.
  tab.markOutOfDate(changedAt);
  assert.deepEqual(panel.posts, []);

  // Show Traceability re-reads that same file: it is still out of date, revealed or reopened.
  await tab.open();
  assert.deepEqual(bridgeStateOf(panel.webview.html), { outOfDate: true }, "revealed");
  panel.dispose();
  await tab.open();
  assert.equal(host.panels.length, 2);
  assert.deepEqual(bridgeStateOf(host.panels[1].webview.html), { outOfDate: true }, "reopened");

  // A file written afterwards, outside the tab, is judged by its own time.
  writePage(pageFile, tracePage([SWC]));
  await tab.open();
  assert.deepEqual(bridgeStateOf(host.panels[1].webview.html), { outOfDate: false }, "rewritten");
});

test("a Build while the tab's first read is under way is re-read: the page it removed is not shown", async () => {
  const { host, tab, pageFile } = harness(tracePage([SWC]));
  host.heldNewest = [];
  void tab.open();
  await settle();
  assert.equal(host.heldNewest.length, 1, "Show Traceability reads the model");
  fs.rmSync(pageFile);
  tab.reloadShown(Date.now());
  await settle();
  const [first] = host.heldNewest;
  first(undefined);
  await settle();
  const html = panelOf(host).webview.html;
  assert.ok(html.includes(NO_PAGE_LINE), "Build's re-read is shown");
  assert.ok(!html.includes('id="swcraft-trace"'), "the page read before Build is not");
});

test("a failed Reload is not overwritten by a re-read begun before it", async () => {
  const { host, tab } = harness(tracePage([SWC]));
  await tab.open();
  const panel = panelOf(host);
  host.heldNewest = [];
  void tab.open();
  await settle();
  assert.equal(host.heldNewest.length, 1, "Show Traceability reads the model");
  host.run = exited(1, { stderr: "Error: the model cannot be read\n" });
  panel.receive({ type: "reload" });
  await settle();
  assert.ok(panel.webview.html.includes("Error: the model cannot be read"));
  const [earlier] = host.heldNewest;
  earlier(undefined);
  await settle();
  assert.ok(panel.webview.html.includes("Error: the model cannot be read"), "the failure stays");
  assert.ok(!panel.webview.html.includes('id="swcraft-trace"'), "the old page is not shown");
});

/** How far after the page a change outside the editor is stamped, so the order does not hang on the clock's grain. */
const CHANGED_LATER_MS = 5000;

/**
 * The window's model watch over *project* on disk: real mtimes, the real tab marked, and a clock
 * {@link CHANGED_LATER_MS} ahead, the time a deleted file's failed stat is stamped with.
 */
class DiskModelChangesHost extends FakeModelChangesHost {
  /** Every stat asked for: each answers on libuv's thread pool, which `settle()`'s turns do not wait for. */
  private readonly stats: Promise<unknown>[] = [];

  constructor(
    project: DiagramsProject,
    private readonly tab: TracePageTab,
  ) {
    super();
    this.root = project.root;
    this.resolution = { ok: true, ...project.resolved };
    this.modelRoot = project.modelRoot;
  }

  override async stat(file: string): Promise<{ mtimeMs: number }> {
    this.events.push(`stat ${file}`);
    const answer = fs.promises.stat(file);
    this.stats.push(answer);
    return { mtimeMs: (await answer).mtimeMs };
  }

  override now(): number {
    return Date.now() + CHANGED_LATER_MS;
  }

  /** Once every stat asked for has answered, and what each answer marks has run. */
  async answered(): Promise<void> {
    await Promise.allSettled(this.stats);
    await settle();
  }

  override traceTab(): TracePageTab {
    return this.tab;
  }
}

test("a file changed outside the editor brings the bar through the window's watch; one with an older mtime does not", async () => {
  const { host, tab, project, pageFile } = harness(tracePage([SWC]));
  await tab.open();
  const panel = panelOf(host);
  const disk = new DiskModelChangesHost(project, tab);
  new ModelChanges(disk).startWindow({ get: () => undefined, update: () => undefined }, () => ({
    dispose: () => undefined,
  }));
  await settle();
  const watcherOf = (glob: string) => {
    const found = disk.watchers.find((watcher) => watcher.glob === glob);
    assert.ok(found, `a watcher over ${glob}`);
    return found;
  };
  const model = watcherOf("**");
  const manifest = watcherOf("swcraft.yaml");
  const swcFile = path.join(project.modelRoot, ...SWC.split("/"));
  const stampLater = (file: string) => {
    const at = (Date.now() + CHANGED_LATER_MS) / 1000;
    fs.utimesSync(file, at, at);
  };
  const outOfDate = [{ type: TRACE_OUT_OF_DATE_MESSAGE }];
  const reload = async () => {
    host.onSpawn = () => writePage(pageFile, tracePage([SWC]));
    panel.receive({ type: "reload" });
    await settle();
    assert.deepEqual(bridgeStateOf(panel.webview.html), { outOfDate: false }, "current again");
    panel.posts.length = 0;
  };

  // Another program writes a model file in place.
  fs.appendFileSync(swcFile, "# edited outside the editor\n", { encoding: "utf8" });
  stampLater(swcFile);
  model.fire("change", swcFile);
  await disk.answered();
  assert.deepEqual(panel.posts, outOfDate, "a file written in place");
  await reload();

  // A file renamed over one, as the CLI, a checkout or an editor's atomic save writes it.
  const written = `${swcFile}.tmp`;
  fs.writeFileSync(written, fs.readFileSync(swcFile, "utf8"), { encoding: "utf8" });
  stampLater(written);
  fs.renameSync(written, swcFile);
  model.fire("create", swcFile);
  await disk.answered();
  assert.deepEqual(panel.posts, outOfDate, "a file renamed over one");
  await reload();

  // The manifest edited.
  fs.appendFileSync(project.resolved.manifestPath, "# edited outside the editor\n", {
    encoding: "utf8",
  });
  stampLater(project.resolved.manifestPath);
  manifest.fire("change", project.resolved.manifestPath);
  await disk.answered();
  assert.deepEqual(panel.posts, outOfDate, "the manifest");
  await reload();

  // A file deleted (a checkout that removes it): stamped with the time its stat failed.
  fs.rmSync(swcFile);
  model.fire("delete", swcFile);
  await disk.answered();
  assert.deepEqual(panel.posts, outOfDate, "a deleted file");
  await reload();

  // A copy that keeps its older mtime (`cp -p`, an unpacked archive): the watch drops it.
  const copied = path.join(project.modelRoot, "swc", "example", "Copied.yaml");
  fs.writeFileSync(copied, "name: Copied\n", { encoding: "utf8" });
  const before = (fs.statSync(pageFile).mtimeMs - 60_000) / 1000;
  fs.utimesSync(copied, before, before);
  model.fire("create", copied);
  await disk.answered();
  assert.deepEqual(panel.posts, [], "a file older than the page marks nothing");
  assert.equal(spawns(host).length, 4, "the events ran nothing; each Reload ran once");
});

// --- the page `generate trace` writes, and the tab's own runs ---------------------------

test("the page generate trace writes opens as it stands: its data block, head and body pass the rewrite", async () => {
  const { host, tab } = harness(GENERATED_PAGE);
  await tab.open();
  const panel = panelOf(host);
  assert.ok(!panel.webview.html.includes(TRACE_UNREADABLE_LINE), "not refused");
  assert.ok(!panel.webview.html.includes(TRACE_OTHER_RELEASE_LINE), "this release's script");
  assert.deepEqual(bridgeStateOf(panel.webview.html), { outOfDate: false });
  const { data } = generatedData();
  const listed = (data.elements as { storage: string }[]).map((element) => element.storage);
  assert.deepEqual([...(traceStorages(GENERATED_PAGE) ?? [])], listed);
  assert.ok(listed.includes(SWC));
  panel.receive({ type: "open", file: SWC });
  await settle();
  assert.deepEqual(
    host.opened.map((target) => target.storageName),
    [SWC],
  );

  // A model change after it was written brings the bar.
  tab.markOutOfDate(Date.now() + 60_000);
  assert.deepEqual(panel.posts, [{ type: TRACE_OUT_OF_DATE_MESSAGE }]);
});

test("two Reload presses before the run answers run generate trace once", async () => {
  const { host, tab } = harness(GENERATED_PAGE);
  await tab.open();
  const panel = panelOf(host);
  panel.receive({ type: "reload" });
  panel.receive({ type: "reload" });
  await settle();
  assert.equal(spawns(host).length, 1);
});

test("Reload waits in the window's queue of output writes: a Build before it runs first", async () => {
  const { host, tab } = harness(GENERATED_PAGE);
  await tab.open();
  let buildDone: () => void = () => undefined;
  host.queueAhead = new Promise((done) => {
    buildDone = done;
  });
  panelOf(host).receive({ type: "reload" });
  await settle();
  assert.deepEqual(spawns(host), [], "nothing spawns while the Build runs");
  assert.ok(host.events.includes("queued"));
  buildDone();
  await settle();
  assert.equal(spawns(host).length, 1);
});

test("Build's re-read takes its start time: a change after Build started is not on the page", async () => {
  const { host, tab, pageFile } = harness(GENERATED_PAGE);
  await tab.open();
  const writtenAt = fs.statSync(pageFile).mtimeMs;
  host.newest = writtenAt - 500;
  tab.reloadShown();
  await settle();
  assert.deepEqual(
    bridgeStateOf(panelOf(host).webview.html),
    { outOfDate: false },
    "older than the file",
  );
  tab.reloadShown(writtenAt - 1000);
  await settle();
  assert.deepEqual(
    bridgeStateOf(panelOf(host).webview.html),
    { outOfDate: true },
    "after Build started",
  );
});

test("a change noted while the tab reads the model is on the page it then shows", async () => {
  const { host, tab, pageFile } = harness(GENERATED_PAGE);
  await tab.open();
  const writtenAt = fs.statSync(pageFile).mtimeMs;
  host.heldNewest = [];
  tab.reloadShown();
  await settle();
  tab.markOutOfDate(writtenAt + 60_000);
  const [answer] = host.heldNewest;
  answer(undefined);
  await settle();
  assert.deepEqual(bridgeStateOf(panelOf(host).webview.html), { outOfDate: true });
});

test("of two re-reads under way, the later one's page is shown whichever answers last", async () => {
  const { host, tab, pageFile } = harness(GENERATED_PAGE);
  await tab.open();
  host.heldNewest = [];
  tab.reloadShown();
  writePage(pageFile, tracePage([SWC, "swc/example/ExampleConsumerSWC.yaml"]));
  tab.reloadShown();
  await settle();
  const [earlier, later] = host.heldNewest;
  later(undefined);
  await settle();
  earlier(undefined);
  await settle();
  const html = panelOf(host).webview.html;
  assert.deepEqual([...(traceStorages(html) ?? [])], [SWC, "swc/example/ExampleConsumerSWC.yaml"]);
});
