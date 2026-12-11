// The diagrams' tab driven through a recording fake host and a fake webview panel over a
// temporary `views_root` holding `examples/basic`'s golden pages: one panel per window and its
// options, the order of a show, what a page read sets and what a refusal sets instead, the
// page script's hash and its re-read, the page's messages (links, opens, reload, back and
// forward, Generate), the column a file opens in, and the out-of-date line.
//
// What these do not reach: the host's VS Code implementation in commands.ts (one expression per
// member, the `vscode.ViewColumn` values among them), the webview as VS Code draws it
// (`FakeTabPanel` records what is set, not what is shown), and `openModelFileAt`.

import assert from "node:assert/strict";
import * as fs from "node:fs";
import * as os from "node:os";
import * as path from "node:path";
import { after, test } from "node:test";

import {
  acceptOpen,
  DIAGRAMS_TAB_TITLE,
  DIAGRAMS_TAB_VIEW_TYPE,
  followLink,
  generatedByAnotherReleaseLine,
  MISSING_PAGE_LINE,
  NO_SCRIPT_HASH_LINE,
  OUT_OF_DATE_MESSAGE,
  PAGE_SCRIPT_HASH_FILE,
  parsePageScriptHash,
  refusalDocument,
  tabTitle,
  webviewDocument,
} from "./diagramsTab";
import {
  DiagramsTabPanel,
  elementNotOpenedLine,
  linkNotFollowedLine,
  NO_PROJECT_ELEMENT_LINE,
  tabRefusalLine,
} from "./diagramsTabPanel";
import {
  type DiagramsProject,
  diagramsProject,
  FAKE_COLUMNS,
  FakeDiagramsTabHost,
  SCHEMAS_DIR,
  settle,
} from "./testSupport";

const VIEW = "ibd-Root";
const SWC = "swc/example/ExampleSWC.yaml";
const HASH =
  parsePageScriptHash(fs.readFileSync(path.join(SCHEMAS_DIR, PAGE_SCRIPT_HASH_FILE), "utf8")) ?? "";
/** A hash of the shape the file holds that no page carries: a page under it is another release's. */
const STALE_HASH = `${"A".repeat(43)}=`;

const temporary: string[] = [];
after(() => {
  for (const directory of temporary) {
    fs.rmSync(directory, { recursive: true, force: true });
  }
});

function project(): DiagramsProject {
  const made = diagramsProject({ views: true });
  temporary.push(made.root);
  return made;
}

/** An extension directory whose `schemas/` holds *hash* as the page script's, or nothing. */
function extensionWith(hash: string | undefined): string {
  const directory = fs.mkdtempSync(path.join(os.tmpdir(), "swcraft-extension-"));
  temporary.push(directory);
  fs.mkdirSync(path.join(directory, "schemas"));
  if (hash !== undefined) {
    writeHash(directory, hash);
  }
  return directory;
}

function writeHash(extensionPath: string, hash: string): void {
  fs.writeFileSync(
    path.join(extensionPath, "schemas", PAGE_SCRIPT_HASH_FILE),
    `${JSON.stringify({ sha256: hash })}\n`,
    "utf8",
  );
}

function tabOf(made: DiagramsProject) {
  const host = new FakeDiagramsTabHost();
  host.root = made.modelRoot;
  return { host, tab: new DiagramsTabPanel(host) };
}

/** How many times the lenses were redrawn. */
function lensRefreshes(host: FakeDiagramsTabHost): number {
  return host.events.filter((event) => event === "refresh lenses").length;
}

function page(made: DiagramsProject, name: string): string {
  return fs.readFileSync(path.join(made.viewsRoot, name), "utf8");
}

/** The nonce the tab drew for the document it set: the first `nonce="…"` in it. */
function drawnNonce(host: FakeDiagramsTabHost): string {
  const nonce = /nonce="([^"]+)"/.exec(host.panel.webview.html)?.[1];
  assert.ok(nonce !== undefined, "the document carries a nonce");
  return nonce;
}

/** The refusal page the tab sets for *line*, under the nonce it drew. */
function refusalPage(host: FakeDiagramsTabHost, line: string): string {
  return refusalDocument(drawnNonce(host), line);
}

/** The lines a refusal of the tab writes to the shared channel, whatever page and reason they name. */
function refusalLines(host: FakeDiagramsTabHost): string[] {
  const marker = "DETAIL";
  const [head, tail] = `channel ${tabRefusalLine(marker)}`.split(marker);
  return host.events.filter((event) => event.startsWith(head) && event.endsWith(tail));
}

// --- the panel ---------------------------------------------------------------------------

test("one webview panel per window, with the panel's options, reused while open and made again once closed", () => {
  const made = project();
  const { host, tab } = tabOf(made);
  tab.show(made.viewsRoot, { view: VIEW, fragment: "" });
  tab.show(made.viewsRoot, { view: "nesting", fragment: "" });
  const options = {
    enableScripts: true,
    localResourceRoots: [],
    enableCommandUris: false,
    enableFindWidget: false,
    retainContextWhenHidden: true,
  };
  const created = `create ${DIAGRAMS_TAB_VIEW_TYPE} ${DIAGRAMS_TAB_TITLE} ${FAKE_COLUMNS.active} false ${JSON.stringify(options)}`;
  assert.deepEqual(
    host.events.filter((event) => event.startsWith("create ")),
    [created],
  );
  host.panel.close();
  assert.equal(tab.shownViewIn(made.viewsRoot), undefined, "a closed panel shows nothing");
  tab.show(made.viewsRoot, { view: VIEW, fragment: "" });
  assert.equal(host.panels.length, 2, "a show after the close makes the panel again");
});

test("a show carries out planShow's steps in order: a reveal on the page shown reveals the panel, then posts", () => {
  const made = project();
  const { host, tab } = tabOf(made);
  tab.show(made.viewsRoot, { view: VIEW, fragment: "" });
  assert.equal(host.events.at(-1), "reveal undefined false", "a render, then the panel revealed");
  const before = host.events.length;
  const reveal = { file: SWC, member: null, name: "ExampleSWC" };
  assert.deepEqual(tab.show(made.viewsRoot, { view: VIEW, fragment: "" }, { reveal }), {
    kind: "shown",
  });
  assert.deepEqual(host.events.slice(before), [
    "reveal undefined false",
    `post ${JSON.stringify({ type: "reveal", ...reveal })}`,
  ]);
  // Another view renders with the reveal in its state: nothing is posted.
  const other = host.events.length;
  tab.show(made.viewsRoot, { view: "nesting", fragment: "" }, { reveal });
  assert.deepEqual(host.events.slice(other), ["reveal undefined false"]);
  assert.equal(tab.shownViewIn(made.viewsRoot), "nesting");
});

// --- what a page read sets ---------------------------------------------------------------

test("a listed page is read through resolveViewsFile and set as the rewrite, titled by its heading", () => {
  const made = project();
  const { host, tab } = tabOf(made);
  assert.deepEqual(tab.show(made.viewsRoot, { view: VIEW, fragment: "" }), { kind: "shown" });
  const html = page(made, `${VIEW}.html`);
  assert.equal(host.panel.title, tabTitle(html, VIEW));
  const expected = webviewDocument(html, {
    nonce: drawnNonce(host),
    scriptHash: HASH,
    state: { fragment: "", reveal: null, canBack: false, canForward: false, outOfDate: false },
  });
  assert.equal(expected.kind, "page");
  assert.equal(host.panel.webview.html, expected.kind === "page" ? expected.html : "");
  assert.deepEqual(refusalLines(host), []);
  assert.equal(host.queries.get("viewsOutOfDate"), 1, "the shown page reads the views' state");
});

test("a page that cannot be read, or has no page script hash to check against, is the tab's own line and one channel line", () => {
  const made = project();
  const missing = tabOf(made);
  assert.deepEqual(missing.tab.show(made.viewsRoot, { view: "Nowhere", fragment: "" }), {
    kind: "refused",
    line: MISSING_PAGE_LINE,
  });
  assert.equal(missing.host.panel.title, DIAGRAMS_TAB_TITLE);
  assert.equal(missing.host.panel.webview.html, refusalPage(missing.host, MISSING_PAGE_LINE));
  assert.equal(refusalLines(missing.host).length, 1);

  // A name resolveViewsFile refuses (no file name of views_root) is refused as a missing page too,
  // with the existing page beside it never read.
  assert.deepEqual(missing.tab.show(made.viewsRoot, { view: `../views/${VIEW}`, fragment: "" }), {
    kind: "refused",
    line: MISSING_PAGE_LINE,
  });
  assert.equal(refusalLines(missing.host).length, 2);

  const noHash = tabOf(made);
  noHash.host.extensionPath = extensionWith(undefined);
  assert.deepEqual(noHash.tab.show(made.viewsRoot, { view: VIEW, fragment: "" }), {
    kind: "refused",
    line: NO_SCRIPT_HASH_LINE,
  });
  assert.equal(noHash.host.panel.webview.html, refusalPage(noHash.host, NO_SCRIPT_HASH_LINE));
  assert.equal(refusalLines(noHash.host).length, 1);
});

test("a page of another release is refused with its line, and a page the press just generated names this extension's release", () => {
  const made = project();
  const { host, tab } = tabOf(made);
  host.extensionPath = extensionWith(STALE_HASH);
  const html = page(made, `${VIEW}.html`);
  const document = webviewDocument(html, {
    nonce: "bm9uY2Vub25jZW5vbmNlbm9u",
    scriptHash: STALE_HASH,
    state: { fragment: "", reveal: null, canBack: false, canForward: false, outOfDate: false },
  });
  assert.equal(document.kind, "refused");
  const line = document.kind === "refused" ? document.line : "";
  assert.deepEqual(tab.show(made.viewsRoot, { view: VIEW, fragment: "" }), {
    kind: "refused",
    line,
  });
  assert.equal(host.panel.webview.html, refusalPage(host, line));
  const generatedLine = generatedByAnotherReleaseLine(host.extensionVersion);
  assert.deepEqual(
    tab.show(made.viewsRoot, { view: VIEW, fragment: "" }, { justGenerated: true }),
    { kind: "refused", line: generatedLine },
  );
  assert.equal(host.panel.webview.html, refusalPage(host, generatedLine));
});

test("the page script's hash is re-read once on another release's page, and the cache keeps what it read", () => {
  const made = project();
  const { host, tab } = tabOf(made);
  host.extensionPath = extensionWith(STALE_HASH);
  assert.equal(tab.show(made.viewsRoot, { view: VIEW, fragment: "" }).kind, "refused");
  // A same-version install over the running copy replaces the file: the next page is shown.
  writeHash(host.extensionPath, HASH);
  assert.deepEqual(tab.show(made.viewsRoot, { view: "nesting", fragment: "" }), {
    kind: "shown",
  });
  // The refreshed hash is cached: the file is not read again for the next page.
  writeHash(host.extensionPath, STALE_HASH);
  assert.deepEqual(tab.show(made.viewsRoot, { view: VIEW, fragment: "" }), { kind: "shown" });
});

// --- the page's messages -----------------------------------------------------------------

test("a link: a listed page in the tab, a file beside it, anything else one channel line and the page stays", async () => {
  const made = project();
  const { host, tab } = tabOf(made);
  tab.show(made.viewsRoot, { view: VIEW, fragment: "" });
  host.panel.receive({ type: "navigate", href: "nesting.html" });
  await settle();
  assert.equal(tab.shownViewIn(made.viewsRoot), "nesting");
  host.panel.receive({ type: "navigate", href: `${VIEW}.svg` });
  await settle();
  assert.equal(
    host.events.at(-1),
    `open file ${fs.realpathSync(path.join(made.viewsRoot, `${VIEW}.svg`))} ${FAKE_COLUMNS.beside}`,
  );
  const before = host.events.length;
  const href = "../swcraft.yaml";
  const refused = followLink(href, made.viewsRoot, fs.readdirSync(made.viewsRoot));
  assert.equal(refused.kind, "refused");
  host.panel.receive({ type: "navigate", href });
  await settle();
  assert.deepEqual(host.events.slice(before), [
    `channel ${linkNotFollowedLine(refused.kind === "refused" ? refused.reason : "", href)}`,
  ]);
  assert.equal(tab.shownViewIn(made.viewsRoot), "nesting", "the page stays");
  assert.equal(lensRefreshes(host), 0, "a link redraws no lens");
});

test("an open: an element the page lists, under model_root, opened beside the panel and never over it", async () => {
  const made = project();
  const { host, tab } = tabOf(made);
  tab.show(made.viewsRoot, { view: VIEW, fragment: "" });
  host.panel.receive({ type: "open", file: SWC, member: "ports/pOut" });
  await settle();
  assert.equal(host.events.at(-1), `open model ${SWC} ports/pOut ${FAKE_COLUMNS.beside}`);
  // The editor's column is remembered: the next open goes there, a file too.
  host.panel.receive({ type: "open", file: SWC, member: null });
  await settle();
  assert.equal(host.events.at(-1), `open model ${SWC} null ${host.editorColumn}`);
  host.panel.receive({ type: "navigate", href: `${VIEW}.svg` });
  await settle();
  assert.match(host.events.at(-1) ?? "", new RegExp(` ${host.editorColumn}$`));
  // Moved into that column, the panel is never covered: the opens go beside it again.
  host.panel.moveTo(host.editorColumn ?? 0);
  host.panel.receive({ type: "open", file: SWC, member: null });
  await settle();
  assert.equal(host.events.at(-1), `open model ${SWC} null ${FAKE_COLUMNS.beside}`);
  // An editor that landed in the panel's own column is not reused either.
  host.editorColumn = host.panel.viewColumn;
  host.panel.receive({ type: "open", file: SWC, member: null });
  await settle();
  host.panel.receive({ type: "open", file: SWC, member: null });
  await settle();
  assert.equal(host.events.at(-1), `open model ${SWC} null ${FAKE_COLUMNS.beside}`);
  assert.equal(lensRefreshes(host), 0, "an open redraws no lens");
});

test("an open the page does not list, or with no project open, is one channel line and opens nothing", async () => {
  const made = project();
  const { host, tab } = tabOf(made);
  tab.show(made.viewsRoot, { view: VIEW, fragment: "" });
  const unlisted = "interfaces/IExample.yaml";
  const refused = acceptOpen(unlisted, null, new Set(), made.modelRoot);
  assert.equal(refused.kind, "refused");
  host.panel.receive({ type: "open", file: unlisted, member: null });
  await settle();
  assert.equal(
    host.events.at(-1),
    `channel ${elementNotOpenedLine(refused.kind === "refused" ? refused.reason : "", unlisted)}`,
  );
  host.root = undefined;
  host.panel.receive({ type: "open", file: SWC, member: null });
  await settle();
  assert.equal(host.events.at(-1), `channel ${NO_PROJECT_ELEMENT_LINE}`);
  assert.equal(
    host.events.some((event) => event.startsWith("open ")),
    false,
  );
  assert.equal(lensRefreshes(host), 0, "a refused open redraws no lens");
});

test("reload re-reads the page and redraws the lenses; reloadViews is that pair, reloadShown the re-read alone", () => {
  const made = project();
  const { host, tab } = tabOf(made);
  tab.reloadViews();
  assert.deepEqual(host.events, ["refresh lenses"], "no panel: the lenses alone");
  tab.show(made.viewsRoot, { view: VIEW, fragment: "" });
  const reads = (): number => host.queries.get("viewsOutOfDate") ?? 0;
  const before = reads();
  host.panel.receive({ type: "reload" });
  assert.equal(reads(), before + 1, "the page is read again");
  assert.equal(host.events.at(-1), "refresh lenses");
  tab.reloadShown();
  assert.equal(reads(), before + 2);
  assert.equal(host.events.filter((event) => event === "refresh lenses").length, 2);
  tab.reloadViews();
  assert.equal(reads(), before + 3);
  assert.equal(host.events.filter((event) => event === "refresh lenses").length, 3);
});

test("back and forward move in the history; Generate runs the press regenerating, asked for the page shown", () => {
  const made = project();
  const { host, tab } = tabOf(made);
  tab.show(made.viewsRoot, { view: undefined, fragment: "" });
  host.panel.receive({ type: "generate" });
  assert.equal(host.events.at(-1), `press undefined ${JSON.stringify({ regenerate: true })}`);
  tab.show(made.viewsRoot, { view: VIEW, fragment: "" });
  host.panel.receive({ type: "back" });
  assert.equal(tab.shownViewIn(made.viewsRoot), undefined, "back to the index");
  assert.equal(host.panel.title, tabTitle(page(made, "index.html"), undefined), "shown again");
  host.panel.receive({ type: "forward" });
  assert.equal(tab.shownViewIn(made.viewsRoot), VIEW);
  assert.equal(host.panel.title, tabTitle(page(made, `${VIEW}.html`), VIEW));
  host.panel.receive({ type: "generate" });
  assert.equal(
    host.events.at(-1),
    `press ${JSON.stringify({ view: VIEW })} ${JSON.stringify({ regenerate: true })}`,
  );
  const before = host.events.length;
  host.panel.receive({ type: "unknown" });
  host.panel.receive("not a message");
  assert.equal(host.events.length, before, "anything else is ignored");
});

test("the out-of-date line is posted when the tracker's reading moves, and only then", () => {
  const made = project();
  const { host, tab } = tabOf(made);
  tab.syncOutOfDate();
  assert.deepEqual(host.events, [], "no panel, nothing to tell");
  tab.show(made.viewsRoot, { view: VIEW, fragment: "" });
  const before = host.events.length;
  tab.syncOutOfDate();
  assert.equal(host.events.length, before, "unchanged: nothing posted");
  host.outOfDate = true;
  tab.syncOutOfDate();
  tab.syncOutOfDate();
  assert.deepEqual(host.events.slice(before), [
    `post ${JSON.stringify({ type: OUT_OF_DATE_MESSAGE, outOfDate: true })}`,
  ]);
});

test("a method taken off the instance keeps it", () => {
  const made = project();
  const { host, tab } = tabOf(made);
  const { show, shownViewIn, reloadViews } = tab;
  show(made.viewsRoot, { view: VIEW, fragment: "" });
  assert.equal(shownViewIn(made.viewsRoot), VIEW);
  reloadViews();
  assert.equal(host.events.at(-1), "refresh lenses");
});
