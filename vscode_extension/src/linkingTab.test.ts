// The Link Requirements tab over a recording host (`FakeLinkingTabHost`) and a real temporary
// project holding the committed fixture's store: the link view read once on open, the page's
// messages applied and answered, the write through the imports' dry-run sequence over
// `swcraft links apply` with `--expect-plan` bound to the dry run's plan and the new words, the
// tab read again with Apply's marks, a refused run's line, the refusal while a run is under way,
// the flush on deactivation, on close and on a switch to another project, the store watcher, and
// the panel node that opens the tab. The CLI's answers are the fixture's, which Python generates:
// its link view, and `apply/`'s two runs of `swcraft links apply` in the argv forms the tab spawns,
// with their Markdown reports and the store and link view after the applied run.
//
// What no test here reaches: the CLI itself (the fake answers with what the fixture recorded),
// VS Code's webview, Markdown renderer and file watcher, and the page's script
// (linkingPage.test.ts).

import assert from "node:assert/strict";
import * as fs from "node:fs";
import * as path from "node:path";
import { test } from "node:test";
import { BUSY_REFUSAL } from "./busyRefusal";
import {
  LINK_REQUIREMENTS_COMMAND,
  LINKS_APPLY_TITLE,
  ONBOARD_PROJECT_COMMAND,
} from "./commandCore";
import { commandTable } from "./commandTable";
import { FAKE_IMPORT_TOKEN, FakeLinkingTabHost, temporaryDirectories } from "./hostFakes";
import {
  approvalsFileOf,
  approvalsText,
  LINKS_STORE_DIRECTORY,
  type LinkView,
  NO_ELEMENT,
  NOT_STARTED,
  NOT_STARTED_AGENT_LINE,
  NOT_STARTED_LINE,
  PROPOSALS_SUFFIX,
  parseApprovals,
  parseLinkView,
  pendingLinks,
  writeLabel,
} from "./linkingCore";
import {
  acceptLinkingMessage,
  applyLinkingMessage,
  LINKING_TAB_TITLE,
  type LinkingRender,
  linkingRender,
  PROPOSED_ELEMENT_GONE,
} from "./linkingPage";
import {
  ensureStore,
  LINKING_LOCK_RETRY_MS,
  LINKING_WRITE_DELAY_MS,
  LinkingStore,
  lockHeldLine,
  lockName,
  notSavedLine,
} from "./linkingStore";
import {
  AGENT_PICK_TITLE,
  LAST_CHOSEN,
  LINK_VIEW_UNREAD_LINE,
  LINKING_TAB_REACH,
  LINKING_TAB_VIEW_TYPE,
  LINKING_WATCH_DELAY_MS,
  LINKS_NOT_WRITTEN_LINE,
  LinkingTab,
  NO_AGENT_CHOSEN_LINE,
  promptPrefilledLine,
  SET_UP_ANOTHER_AGENT,
} from "./linkingTab";
import {
  copyLinkingFixtureStore,
  decodeEntities,
  linkingApprovalsPath,
  PLANT,
  PLANT_FIRST_READY,
  PLATFORM,
  readLinkingFixture,
  SERVICE,
} from "./linkingTestSupport";
import { writtenHeading } from "./linkingWritePage";
import { escapeHtml } from "./reviewCore";
import { exited, ran, recordingControllers, runToTheEnd, settle } from "./testSupport";
import { buildTree } from "./treeView";

/** The select that shows the fixture's Plant Spec's first ready element, where the document opens. */
const FIRST_READY = { type: "select", view: PLANT_FIRST_READY };

const VIEW_TEXT = readLinkingFixture("link-view.json");

/** One run of `swcraft links apply` as Python recorded it over the fixture's project. */
interface RecordedRun {
  /** The argv, its `--report=` file written as {@link REPORT}. */
  argv: string[];
  exit: number;
  stdout: string;
  stderr: string;
  /** The Markdown report the run wrote to its `--report=` file. */
  report: string;
}

const RUNS = JSON.parse(readLinkingFixture("apply/runs.json")) as {
  dryRun: RecordedRun;
  applied: RecordedRun;
};
/** The link view after the applied run. */
const APPLIED_VIEW_TEXT = readLinkingFixture("apply/link-view.json");
const REPORT = "<report>";

const temporaryDirectory = temporaryDirectories("swcraft-linking-tab-");

/** A project directory whose store holds the fixture's files, and a host over it. */
function harness(dir = temporaryDirectory()): {
  dir: string;
  host: FakeLinkingTabHost;
  tab: LinkingTab;
} {
  copyLinkingFixtureStore(ensureStore(dir));
  const host = new FakeLinkingTabHost(projectAt(dir));
  host.answer = (argv) => (argv[1] === "view" ? ran(VIEW_TEXT) : ran(""));
  return { dir, host, tab: new LinkingTab(host) };
}

function projectAt(dir: string) {
  return {
    workspaceRoot: dir,
    manifestPath: path.join(dir, "swcraft.yaml"),
    manifestRelPath: "swcraft.yaml",
  };
}

/** *run* as the fake CLI answers it. */
function answered(run: RecordedRun) {
  return { exitCode: run.exit, stdout: run.stdout, stderr: run.stderr, spawnFailed: false };
}

/** *argv* with its `--report=` file written as {@link REPORT}, as the fixture records it. */
function recordedForm(argv: readonly string[]): string[] {
  return argv.map((arg) => (arg.startsWith("--report=") ? `--report=${REPORT}` : arg));
}

/** Write *run*'s Markdown report to the `--report=` file *argv* names, as the CLI does. */
function writeReport(argv: readonly string[], run: RecordedRun): void {
  const option = argv.find((arg) => arg.startsWith("--report="));
  assert.ok(option !== undefined, argv.join(" "));
  fs.writeFileSync(option.slice("--report=".length), run.report, { encoding: "utf8" });
}

/**
 * The fake CLI over *dir* answering with the fixture's runs: the link view (after the applied run,
 * the one Python printed then), each run of `links apply` with its report, the applied run's store.
 */
function answerWithRuns(host: FakeLinkingTabHost, dir: string): { applied: () => boolean } {
  let written = false;
  host.answer = (argv) => {
    if (argv[1] === "view") {
      return ran(written ? APPLIED_VIEW_TEXT : VIEW_TEXT);
    }
    return answered(argv.includes("--dry-run") ? RUNS.dryRun : RUNS.applied);
  };
  host.onSpawn = (argv) => {
    if (argv[1] !== "apply") {
      return;
    }
    const dryRun = argv.includes("--dry-run");
    writeReport(argv, dryRun ? RUNS.dryRun : RUNS.applied);
    if (!dryRun) {
      copyLinkingFixtureStore(path.join(dir, LINKS_STORE_DIRECTORY), "apply");
      written = true;
    }
  };
  return { applied: () => written };
}

/** The CLI runs the host saw, each argv with a `--report=` file's path cut to its name. */
function spawns(host: FakeLinkingTabHost): string[] {
  return host.events
    .filter((event) => event.startsWith("spawn "))
    .map((event) => event.replace(/--report=\S*[\\/]/, "--report=…/"));
}

/** The Link Requirements tab's panel. */
function linkingPanel(host: FakeLinkingTabHost) {
  const panel = host.panel(LINKING_TAB_TITLE);
  assert.ok(panel !== undefined, "the tab is open");
  return panel;
}

/** The last render posted to the tab. */
function lastRender(host: FakeLinkingTabHost): LinkingRender {
  const posts = linkingPanel(host).posts;
  assert.ok(posts.length > 0, "a render was posted");
  return posts[posts.length - 1] as LinkingRender;
}

/**
 * A put of requirement *id* on *to* as the page's script posts it: the read, the requirement and
 * the element its button in the last render carries.
 */
function putClick(host: FakeLinkingTabHost, id: string, to: string): unknown {
  const buttons = lastRender(host).page.matchAll(
    /<button data-a="put" data-g="([^"]*)" data-id="([^"]*)" data-to="([^"]*)"/g,
  );
  const button = [...buttons].find(
    (match) => decodeEntities(match[2]) === id && decodeEntities(match[3]) === to,
  );
  assert.ok(button !== undefined, `the render shows the put of ${id} on ${to}`);
  return { type: "put", generation: Number(decodeEntities(button[1])), id, to };
}

/**
 * *Approve N* as the page's script posts it: the read, the view and the ids its button in the last
 * render carries.
 */
function approveClick(host: FakeLinkingTabHost): unknown {
  const button =
    /<button class="main" data-a="approve" data-g="([^"]*)" data-v="([^"]*)" data-ids="([^"]*)"/.exec(
      lastRender(host).page,
    );
  assert.ok(button !== null, "the render shows Approve N");
  return {
    type: "approve",
    generation: Number(decodeEntities(button[1])),
    view: decodeEntities(button[2]),
    ids: JSON.parse(decodeEntities(button[3])),
  };
}

/**
 * Wait until *ready*, turning the event loop (never a timer: a test may mock them). The deadline
 * only stops a hung test; nothing here waits for time to pass.
 */
async function until(ready: () => boolean, what: string): Promise<void> {
  const deadline = Date.now() + 10_000;
  while (!ready()) {
    if (Date.now() > deadline) {
      assert.fail(`never: ${what}`);
    }
    await new Promise((resolve) => setImmediate(resolve));
  }
}

/** The import tab titled *title* once its page offers *action*. */
async function offering(host: FakeLinkingTabHost, title: string, action: string) {
  await until(() => {
    const page = host.panel(title)?.webview.html ?? "";
    return page.includes(`data-action="${action}"`) && page.includes(FAKE_IMPORT_TOKEN);
  }, `${title} offers ${action}`);
  return host.panel(title) as NonNullable<ReturnType<FakeLinkingTabHost["panel"]>>;
}

const LINKS_VIEW_SPAWN = (dir: string) =>
  `spawn links view --project swcraft.yaml --format json @ ${dir} quiet`;

test("opening reads the link view once, opens one tab, and reopening reveals it and reads once more", async () => {
  const { dir, host, tab } = harness();
  await tab.open();
  assert.deepEqual(spawns(host), [LINKS_VIEW_SPAWN(dir)]);
  assert.deepEqual(
    host.events.filter((event) => event.startsWith("create ")),
    [
      `create ${LINKING_TAB_VIEW_TYPE} ${LINKING_TAB_TITLE} -1 false ${JSON.stringify({
        enableScripts: true,
        localResourceRoots: [],
        enableCommandUris: false,
        enableFindWidget: false,
        retainContextWhenHidden: true,
      })}`,
    ],
  );
  assert.equal(LINKING_TAB_VIEW_TYPE, "swcraft.linkRequirements");
  const page = linkingPanel(host).webview.html;
  for (const document of parseLinkView(VIEW_TEXT).documents) {
    assert.ok(page.includes(`>${document.document}<`), `${document.document} is listed`);
  }
  assert.ok(!page.includes(dir), "the page names no file location");
  assert.ok(host.events.includes(`watch ${dir}`), "the store folder is watched");
  assert.ok(
    host.events.includes(`indicator ${LINK_REQUIREMENTS_COMMAND} Link Requirements — running…`),
  );
  assert.ok(host.events.includes(`outcome ${LINK_REQUIREMENTS_COMMAND} Link Requirements 0`));

  await tab.open();
  assert.deepEqual(spawns(host), [LINKS_VIEW_SPAWN(dir), LINKS_VIEW_SPAWN(dir)]);
  assert.equal(host.panels.length, 1, "one tab per window");
  assert.ok(host.events.includes("reveal undefined false"));
  assert.equal(lastRender(host).type, "render");
});

test("no project opens nothing and runs nothing", async () => {
  const { host, tab } = harness();
  host.project = undefined;
  await tab.open();
  assert.deepEqual(host.events, []);
});

test("a refused link view shows its line: no tab on open, the tab's status line after", async () => {
  const { host, tab } = harness();
  host.answer = () => exited(1, { stderr: "Error: two documents share one stem\n" });
  await tab.open();
  assert.equal(host.panels.length, 0, "no tab without a link view");
  assert.ok(host.events.includes(`outcome ${LINK_REQUIREMENTS_COMMAND} Link Requirements 1`));
  assert.ok(!host.events.some((event) => event.startsWith("warn ")), "the outcome says it once");

  // A link view the tab cannot read: its reason in the channel, the fixed line as a warning.
  host.answer = () => ran("{}");
  await tab.open();
  assert.equal(host.panels.length, 0);
  assert.ok(host.events.includes(`warn ${LINK_VIEW_UNREAD_LINE}`));
  assert.ok(host.events.some((event) => /^channel SWCraft: .*link view/.test(event)));

  // With the tab open, a refused reread keeps the tab and says the line in it.
  host.answer = (argv) => (argv[1] === "view" ? ran(VIEW_TEXT) : ran(""));
  await tab.open();
  host.answer = () => exited(1, { stderr: "Error: refused\n" });
  await tab.open();
  assert.equal(host.panels.length, 1);
  assert.ok(lastRender(host).foot.includes(LINK_VIEW_UNREAD_LINE));
});

test("a link view with a version beyond 2^53 opens no tab and says the unread line", async () => {
  const { host, tab } = harness();
  const own = '"title": "Pump flow",\n      "version": 2\n';
  assert.equal(VIEW_TEXT.split(own).length, 2);
  const big = VIEW_TEXT.replace(own, own.replace('"version": 2', '"version": 9007199254740993'));
  host.answer = (argv) => (argv[1] === "view" ? ran(big) : ran(""));
  await tab.open();
  assert.equal(host.panels.length, 0, "no tab: nothing could be written back exactly");
  assert.ok(host.events.includes(`warn ${LINK_VIEW_UNREAD_LINE}`));
  assert.ok(host.events.some((event) => /^channel SWCraft: .*the link view/.test(event)));
});

test("every action is refused with one line while a run is under way, and nothing is written", async () => {
  const { dir, host, tab } = harness();
  await tab.open();
  const before = fs.readFileSync(linkingApprovalsPath(dir, PLANT));
  const release = host.hold("spawn");
  const reopened = tab.open();
  await settle();
  const panel = linkingPanel(host);
  panel.receive({ type: "open", doc: PLANT });
  panel.receive(FIRST_READY);
  assert.ok(lastRender(host).foot.includes(BUSY_REFUSAL));
  panel.receive({ type: "approve", generation: 0, view: "swc:Pump", ids: ["PL-5"] });
  assert.ok(lastRender(host).foot.includes(BUSY_REFUSAL));
  // *Find a document* is no action: it is taken while the run is under way, and renders nothing.
  const posts = panel.posts.length;
  panel.receive({ type: "filter", text: "plant" });
  assert.equal(panel.posts.length, posts);
  // A second open while the run is under way is refused too, and runs nothing.
  await tab.open();
  assert.equal(spawns(host).length, 2);
  release();
  await reopened;
  tab.flushLinkingWrites();
  assert.deepEqual(fs.readFileSync(linkingApprovalsPath(dir, PLANT)), before);
});

/**
 * The approvals file of document *index* the core writes after *messages*, applied to a fresh
 * read of the fixture's store: what the tab's flush must leave on disk.
 */
function expectedApprovals(index: number, messages: readonly unknown[]): string {
  const dir = temporaryDirectory();
  copyLinkingFixtureStore(ensureStore(dir));
  const state = new LinkingStore(dir).load(parseLinkView(VIEW_TEXT));
  for (const message of messages) {
    const accepted = acceptLinkingMessage(message);
    assert.ok(accepted !== undefined, JSON.stringify(message));
    applyLinkingMessage(state, accepted);
  }
  return approvalsText(approvalsFileOf(state, state.docs[index]));
}

test("an action is applied and answered with the next render; approvals are queued, then flushed", async () => {
  const { dir, host, tab } = harness();
  await tab.open();
  const panel = linkingPanel(host);
  const before = fs.readFileSync(linkingApprovalsPath(dir, PLANT), "utf8");
  const open = { type: "open", doc: PLANT };
  panel.receive(open);
  panel.receive(FIRST_READY);
  assert.ok(lastRender(host).head.includes("Plant Spec"));
  const approve = approveClick(host);
  panel.receive(approve);
  assert.equal(
    fs.readFileSync(linkingApprovalsPath(dir, PLANT), "utf8"),
    before,
    "queued, not written yet",
  );
  // A message outside the page's shapes is not answered and changes nothing.
  const posts = linkingPanel(host).posts.length;
  panel.receive({ type: "nonsense" });
  assert.equal(linkingPanel(host).posts.length, posts);
  tab.flushLinkingWrites();
  const written = fs.readFileSync(linkingApprovalsPath(dir, PLANT), "utf8");
  assert.notEqual(written, before);
  assert.equal(
    written,
    expectedApprovals(PLANT, [open, FIRST_READY, approve]),
    "deactivation's flush wrote them",
  );
  const ids = (approve as { ids: string[] }).ids;
  const approved = parseApprovals(written, "plant").approvals.map((each) => each.requirement);
  assert.ok(ids.length > 0 && ids.every((id) => approved.includes(id)));
});

test("closing the tab writes the queued approvals and stops watching", async () => {
  const { dir, host, tab } = harness();
  await tab.open();
  const panel = linkingPanel(host);
  const open = { type: "open", doc: PLANT };
  panel.receive(open);
  panel.receive(FIRST_READY);
  const approve = approveClick(host);
  panel.receive(approve);
  panel.close();
  assert.equal(
    fs.readFileSync(linkingApprovalsPath(dir, PLANT), "utf8"),
    expectedApprovals(PLANT, [open, FIRST_READY, approve]),
  );
  assert.ok(host.events.includes(`unwatch ${dir}`));
  tab.flushLinkingWrites();
  await tab.open();
  assert.equal(host.panels.filter((each) => !each.disposed).length, 1, "a fresh tab");
});

test("opening over another project of the window writes the old tab's queue, stops its watcher and reads the new project in a fresh tab", async () => {
  const { dir, host, tab } = harness();
  const other = temporaryDirectory();
  copyLinkingFixtureStore(ensureStore(other));
  await tab.open();
  const panel = linkingPanel(host);
  const open = { type: "open", doc: PLANT };
  panel.receive(open);
  panel.receive(FIRST_READY);
  const approve = approveClick(host);
  panel.receive(approve);
  const events = host.events.length;
  host.project = projectAt(other);
  await tab.open();
  assert.equal(
    fs.readFileSync(linkingApprovalsPath(dir, PLANT), "utf8"),
    expectedApprovals(PLANT, [open, FIRST_READY, approve]),
    "the old project's queue is written",
  );
  const switching = host.events.slice(events);
  const unwatched = switching.indexOf(`unwatch ${dir}`);
  const watched = switching.indexOf(`watch ${other}`);
  assert.ok(unwatched >= 0 && watched > unwatched, switching.join("\n"));
  assert.ok(
    switching.includes(`spawn links view --project swcraft.yaml --format json @ ${other} quiet`),
  );
  assert.equal(panel.disposed, true);
  assert.equal(
    host.panels.filter((each) => !each.disposed).length,
    1,
    "one tab, the new project's",
  );
  assert.equal(host.watchers.has(dir), false);
  // The new tab's actions write the new project's store, never the old one's.
  const fresh = linkingPanel(host);
  assert.notEqual(fresh, panel);
  const written = fs.readFileSync(linkingApprovalsPath(dir, PLANT));
  fresh.receive(open);
  fresh.receive(FIRST_READY);
  fresh.receive(approveClick(host));
  tab.flushLinkingWrites();
  assert.deepEqual(fs.readFileSync(linkingApprovalsPath(dir, PLANT)), written);
  assert.equal(
    fs.readFileSync(linkingApprovalsPath(other, PLANT), "utf8"),
    expectedApprovals(PLANT, [open, FIRST_READY, approve]),
  );
});

/** The view the fixture's link view is with *requirement* linked to *element* in the model. */
function viewWithLink(requirement: string, element: string): string {
  const view = JSON.parse(VIEW_TEXT) as LinkView;
  const row = view.requirements.find((each) => each.id === requirement);
  assert.ok(row !== undefined);
  row.links = [{ element, version: row.version }];
  return JSON.stringify(view);
}

/** A rendering of the Markdown the tab is given, as text the tests read back. */
const MARKDOWN = (markdown: string) => `<pre class="md">${escapeHtml(markdown)}</pre>`;

test("Write: the queue flushed, the dry run's preview from its report, then the applied run bound to the plan it printed, then Apply's marks", async () => {
  const { dir, host, tab } = harness();
  host.markdown = MARKDOWN;
  const argvs: string[][] = [];
  const cli = answerWithRuns(host, dir);
  const spawned = host.onSpawn;
  host.onSpawn = (argv) => {
    argvs.push(argv);
    spawned?.(argv);
  };
  await tab.open();
  const panel = linkingPanel(host);
  panel.receive({ type: "open", doc: PLATFORM });
  assert.ok(!lastRender(host).foot.includes(`>${writeLabel(0)}<`), "links wait to be written");
  panel.receive({ type: "write" });

  const preview = await offering(host, LINKS_APPLY_TITLE, "apply");
  // The tab spawned the argv Python ran, and shows the page built from that run's document: the
  // counts, the links by element, what the model holds as one line, the stale entry.
  assert.deepEqual(recordedForm(argvs[1]), RUNS.dryRun.argv);
  assert.equal(host.rendered.length, 0, "no Markdown rendered for the preview");
  const html = preview.webview.html;
  const order = [
    '<h2 class="wn">2 links for 2 elements</h2>',
    "Nothing is written until you press Write.",
    "<summary><b>Pump</b><small>component</small><span>1</span></summary>",
    "<summary><b>Core0</b><small>core</small><span>1</span></summary><p><span>PF-4</span>",
    "Already in the model: 2",
    "Stale, skipped: 1",
    "<summary><b>Mcu</b><small>processor</small><span>1</span></summary><p><span>PF-5</span>",
  ].map((part) => html.indexOf(part));
  assert.ok(
    order.every((at, index) => at >= 0 && (index === 0 || at > order[index - 1])),
    `${order}`,
  );
  assert.ok(html.includes("the link moves to version 2"), "the confirm of PL-1");
  assert.doesNotMatch(html, /PF-1|PF-2/, "what the model holds is counted, not listed");
  assert.ok(preview.webview.html.includes(`<h1>${LINKS_APPLY_TITLE}</h1>`));
  assert.ok(preview.webview.html.includes(">Write</button>"));
  assert.doesNotMatch(preview.webview.html, /class="meta"|Run <b>|File <b>/, "no run/file line");
  assert.equal(LINKS_APPLY_TITLE, "Write links to the model");
  preview.receive({ action: "apply", token: FAKE_IMPORT_TOKEN });

  await until(() => spawns(host).length === 4, "the tab read again after the write");
  // The applied run is the one Python ran, bound to the plan the dry run printed.
  assert.deepEqual(recordedForm(argvs[2]), RUNS.applied.argv);
  assert.ok(cli.applied());
  // The tab shows what a fresh read of the written store and the model shows.
  const expected = new LinkingStore(dir).load(parseLinkView(APPLIED_VIEW_TEXT));
  await until(() => lastRender(host).foot === linkingRender(expected).foot, "the marks shown");
  assert.equal(
    pendingLinks(expected),
    pendingLinks(new LinkingStore(dir).load(parseLinkView(VIEW_TEXT))) - 1,
    "the link Apply wrote waits no more",
  );
  assert.deepEqual(spawns(host), [
    LINKS_VIEW_SPAWN(dir),
    `spawn links apply --project swcraft.yaml --dry-run --format json --report=…/import-report.md @ ${dir} quiet`,
    `spawn ${recordedForm(argvs[2]).join(" ").replace(REPORT, "…/import-report.md")} @ ${dir} quiet`,
    LINKS_VIEW_SPAWN(dir),
  ]);
  // The page of what was written, from the applied run's document Python printed: the counts, what
  // the model held as one line, the links folded by element, then the time; no Markdown rendered.
  await until(
    () => preview.webview.html.includes(writtenHeading(2, 2)),
    "the page of what was written",
  );
  const written = preview.webview.html;
  const after = [
    `<h2 class="wn">${writtenHeading(2, 2)}</h2>`,
    "Already in the model: 2",
    "(the link moved to version 2)",
    "<summary><b>Core0</b><small>core</small><span>1</span></summary><p><span>PF-4</span>",
    "Stale, skipped: 1",
    '<p class="dim wtime">Written ',
  ].map((part) => written.indexOf(part));
  assert.ok(
    after.every((at, index) => at >= 0 && (index === 0 || at > after[index - 1])),
    `${after}`,
  );
  assert.equal(host.rendered.length, 0, "no Markdown rendered for the written page either");
  assert.doesNotMatch(written, /<button|class="meta"|Run <b>|File <b>/);
  assert.ok(
    host.events.includes(
      "channel SWCraft: wrote 1 link and moved 1 link to the requirement's version, in 2 files; 2 already in the model; 1 stale (see the report).",
    ),
    host.events.filter((event) => event.startsWith("channel SWCraft: wrote")).join("\n"),
  );
  assert.ok(lastRender(host).head.includes("Platform Spec"), "the document stays open");
  // A write that succeeds leaves the Output panel closed, as the imports and the trace tab do; its
  // lines are in the channel all the same.
  assert.ok(!host.events.includes("channel shown"), "no Output panel on success");
});

test("Write runs the dry run while an approval of another element than the model's link waits, and its preview shows Apply's stale line; Cancel writes nothing", async () => {
  const { dir, host, tab } = harness();
  // PL-1's approval of Pump is on disk; the model links PL-1 to Valve.
  const reason = "PL-1 is linked in the model to SWC 'Valve'";
  const document = JSON.parse(RUNS.dryRun.stdout);
  const stale = {
    ...document,
    stale: [
      ...document.stale,
      {
        reason,
        requirement: "PL-1",
        target: { kind: "swc", name: "Pump", owner: null },
        version: 2,
      },
    ],
    summary: { ...document.summary, stale: document.summary.stale + 1 },
  };
  host.answer = (argv) => {
    if (argv[1] === "view") {
      return ran(viewWithLink("PL-1", "swc:Valve"));
    }
    return answered({ ...RUNS.dryRun, stdout: `${JSON.stringify(stale, null, 2)}\n` });
  };
  const before = fs.readFileSync(linkingApprovalsPath(dir, PLANT));
  await tab.open();
  const panel = linkingPanel(host);
  panel.receive({ type: "open", doc: PLANT });
  panel.receive(FIRST_READY);
  panel.receive({ type: "write" });
  const preview = await offering(host, LINKS_APPLY_TITLE, "apply");
  assert.deepEqual(spawns(host), [
    LINKS_VIEW_SPAWN(dir),
    `spawn links apply --project swcraft.yaml --dry-run --format json --report=…/import-report.md @ ${dir} quiet`,
  ]);
  assert.ok(
    preview.webview.html.includes(`<p><span>PL-1</span>${escapeHtml(reason)}</p>`),
    "Apply's reason for Pump",
  );
  assert.ok(preview.webview.html.includes("Stale, skipped: 2"));
  preview.receive({ action: "cancel", token: FAKE_IMPORT_TOKEN });
  // Cancel ends the flow: the preview's tab is free again, and nothing more runs.
  await until(() => host.tabs.begin(LINKS_APPLY_TITLE) !== undefined, "the preview's tab is free");
  await settle();
  assert.equal(spawns(host).length, 2, "no applied run");
  tab.flushLinkingWrites();
  assert.deepEqual(
    fs.readFileSync(linkingApprovalsPath(dir, PLANT)),
    before,
    "the approval stays as read",
  );
});

test("a dry run the CLI refuses shows its words in the preview, offers no Write and runs nothing more", async () => {
  const { dir, host, tab } = harness();
  const refusal = "Error: the approvals file cannot be read\n";
  host.answer = (argv) => (argv[1] === "view" ? ran(VIEW_TEXT) : exited(1, { stderr: refusal }));
  await tab.open();
  linkingPanel(host).receive({ type: "write" });
  await until(
    () => host.panel(LINKS_APPLY_TITLE)?.webview.html.includes(escapeHtml(refusal.trim())) ?? false,
    "the refusal in the preview",
  );
  await settle();
  const preview = host.panel(LINKS_APPLY_TITLE);
  assert.ok(preview !== undefined);
  assert.doesNotMatch(preview.webview.html, /data-action="apply"/);
  assert.deepEqual(spawns(host), [
    LINKS_VIEW_SPAWN(dir),
    `spawn links apply --project swcraft.yaml --dry-run --format json --report=…/import-report.md @ ${dir} quiet`,
  ]);
  assert.ok(host.events.includes(`outcome ${LINK_REQUIREMENTS_COMMAND} Link Requirements 1`));
  assert.ok(host.events.includes("channel shown"), "a refused run opens the Output panel");
});

test("a flush refused just before Write's dry run says so in the tab, and the dry run still runs", async () => {
  const { dir, host, tab } = harness();
  answerWithRuns(host, dir);
  await tab.open();
  const panel = linkingPanel(host);
  panel.receive({ type: "open", doc: PLANT });
  panel.receive(FIRST_READY);
  panel.receive(approveClick(host));
  fs.appendFileSync(linkingApprovalsPath(dir, PLANT), "\n");
  panel.receive({ type: "write" });
  await offering(host, LINKS_APPLY_TITLE, "apply");
  assert.ok(lastRender(host).foot.includes(escapeHtml(notSavedLine("Plant Spec"))));
  assert.equal(spawns(host).length, 2, "the dry run ran");
  host.panel(LINKS_APPLY_TITLE)?.receive({ action: "cancel", token: FAKE_IMPORT_TOKEN });
});

test("Write while another write's preview holds its tab is refused with one line in the tab", async () => {
  const { host, tab } = harness();
  await tab.open();
  const ticket = host.tabs.begin(LINKS_APPLY_TITLE);
  assert.ok(ticket !== undefined);
  linkingPanel(host).receive({ type: "write" });
  await until(() => lastRender(host).foot.includes(BUSY_REFUSAL), "the refusal");
  host.tabs.end(ticket);
});

test("the store watcher: an outside change reloads the tab once it is quiet; the tab's own write does not", async (t) => {
  t.mock.timers.enable({ apis: ["setTimeout"] });
  const { dir, host, tab } = harness();
  await tab.open();
  const touched = host.watchers.get(dir);
  assert.ok(touched !== undefined);
  const panel = linkingPanel(host);
  panel.receive({ type: "open", doc: PLANT });
  panel.receive(FIRST_READY);
  panel.receive(approveClick(host));
  tab.flushLinkingWrites();
  touched();
  touched();
  t.mock.timers.tick(LINKING_WATCH_DELAY_MS * 2);
  await settle();
  assert.equal(spawns(host).length, 1, "its own write reloads nothing");

  const file = linkingApprovalsPath(dir, PLATFORM);
  fs.writeFileSync(file, fs.readFileSync(file, "utf8").replace('"version": 2', '"version": 3'));
  touched();
  t.mock.timers.tick(LINKING_WATCH_DELAY_MS - 1);
  touched();
  t.mock.timers.tick(LINKING_WATCH_DELAY_MS - 1);
  await settle();
  assert.equal(spawns(host).length, 1, "nothing while the folder is not quiet");
  t.mock.timers.tick(1);
  await until(() => spawns(host).length === 2, "one reload after the changes pause");
  t.mock.timers.tick(LINKING_WATCH_DELAY_MS * 2);
  await settle();
  assert.equal(spawns(host).length, 2, "one reload for the burst");
});

test("the store watcher waits for a run under way, then reloads once it ends", async (t) => {
  t.mock.timers.enable({ apis: ["setTimeout"] });
  const { dir, host, tab } = harness();
  await tab.open();
  const touched = host.watchers.get(dir);
  assert.ok(touched !== undefined);
  const release = host.hold("spawn");
  const reopened = tab.open();
  await settle();
  // Another program writes while the reread runs: the watcher's look waits for it.
  const file = linkingApprovalsPath(dir, PLATFORM);
  fs.writeFileSync(file, fs.readFileSync(file, "utf8").replace('"version": 2', '"version": 3'));
  touched();
  t.mock.timers.tick(LINKING_WATCH_DELAY_MS * 3);
  await settle();
  assert.equal(spawns(host).length, 2, "the reread only");
  release();
  await reopened;
  // The reread read the file as it is now: nothing differs, so no reload follows.
  t.mock.timers.tick(LINKING_WATCH_DELAY_MS);
  await settle();
  assert.equal(spawns(host).length, 2);
  // A change once the run ended reloads after the pause.
  fs.writeFileSync(file, fs.readFileSync(file, "utf8").replace('"version": 3', '"version": 4'));
  const release2 = host.hold("spawn");
  const again = tab.open();
  await settle();
  touched();
  t.mock.timers.tick(LINKING_WATCH_DELAY_MS);
  await settle();
  assert.equal(spawns(host).length, 3, "the second reread only, while it runs");
  // The store changes again after the reread read it: the rescheduled look finds it.
  release2();
  await again;
  fs.writeFileSync(file, fs.readFileSync(file, "utf8").replace('"version": 4', '"version": 5'));
  t.mock.timers.tick(LINKING_WATCH_DELAY_MS);
  await until(() => spawns(host).length === 4, "the reload the busy look put off");
});

test("a write refused by an outside change before a run says the change was not saved in the tab, after the tab is read again", async () => {
  const { dir, host, tab } = harness();
  await tab.open();
  const panel = linkingPanel(host);
  panel.receive({ type: "open", doc: PLANT });
  panel.receive(FIRST_READY);
  panel.receive(approveClick(host));
  fs.appendFileSync(linkingApprovalsPath(dir, PLANT), "\n");
  await tab.open();
  assert.equal(spawns(host).length, 2, "the flush ran before the link view");
  assert.ok(lastRender(host).foot.includes(escapeHtml(notSavedLine("Plant Spec"))));
});

test("a write refused on deactivation is a line in the channel; one at close a line and a warning", async () => {
  const { dir, host, tab } = harness();
  await tab.open();
  const panel = linkingPanel(host);
  const line = notSavedLine("Plant Spec");
  panel.receive({ type: "open", doc: PLANT });
  panel.receive(FIRST_READY);
  panel.receive(approveClick(host));
  fs.appendFileSync(linkingApprovalsPath(dir, PLANT), "\n");
  tab.flushLinkingWrites();
  assert.ok(host.events.includes(`channel ${line}`), "deactivation's refusal");
  assert.ok(!lastRender(host).foot.includes(escapeHtml(line)), "never in a tab going away");

  // The refusal read the document again with no render: Approve N counts from a page rendered since.
  panel.receive({ type: "open", doc: PLANT });
  panel.receive(FIRST_READY);
  panel.receive(approveClick(host));
  fs.appendFileSync(linkingApprovalsPath(dir, PLANT), "\n");
  const events = host.events.length;
  panel.close();
  const closing = host.events.slice(events);
  assert.ok(closing.includes(`channel ${line}`), closing.join("\n"));
  assert.ok(closing.includes(`warn ${line}`), closing.join("\n"));
});

test("reading the tab again keeps the open document, its view and its unfolded rows; Undo goes", async () => {
  const { host, tab } = harness();
  await tab.open();
  const panel = linkingPanel(host);
  panel.receive({ type: "open", doc: PLANT });
  panel.receive(FIRST_READY);
  panel.receive(approveClick(host));
  panel.receive({ type: "select", view: "none" });
  panel.receive({ type: "toggle", id: "PL-7" });
  const shown = lastRender(host);
  assert.match(shown.page, /data-v="none" aria-current="true"/);
  assert.match(shown.page, /data-id="PL-7" aria-expanded="true"/);
  assert.doesNotMatch(shown.foot, /data-a="undo" disabled/);
  await tab.open();
  const again = lastRender(host);
  assert.equal(again.head, shown.head);
  assert.match(again.page, /data-v="none" aria-current="true"/);
  assert.match(again.page, /data-id="PL-7" aria-expanded="true"/);
  assert.equal(again.stay, true, "the scroll is kept");
  assert.match(again.foot, /data-a="undo" disabled/);
});

test("a second click on Approve N from the page as it was approves nothing it did not show", async () => {
  const { dir, host, tab } = harness();
  await tab.open();
  const panel = linkingPanel(host);
  const before = fs.readFileSync(linkingApprovalsPath(dir, PLANT));
  panel.receive({ type: "open", doc: PLANT });
  panel.receive(FIRST_READY);
  const click = approveClick(host);
  panel.receive(click);
  const approved = lastRender(host).page;
  // The same click again, from the page as it was: the next group is not approved unseen.
  panel.receive(click);
  assert.equal(lastRender(host).page, approved);
  panel.receive({ type: "undo" });
  tab.flushLinkingWrites();
  assert.deepEqual(fs.readFileSync(linkingApprovalsPath(dir, PLANT)), before);
});

test("Approve N from the page before the tab was read again approves nothing, though the read shows the same rows", async () => {
  const { dir, host, tab } = harness();
  await tab.open();
  const panel = linkingPanel(host);
  const before = fs.readFileSync(linkingApprovalsPath(dir, PLANT));
  panel.receive({ type: "open", doc: PLANT });
  panel.receive(FIRST_READY);
  const click = approveClick(host) as { generation: number; view: string; ids: string[] };
  const [first] = click.ids;
  assert.ok(first !== undefined);
  // The link view read again: the requirement's text and version moved, its fingerprint kept, so
  // its proposal still holds and the same view shows the same rows.
  const read = JSON.parse(VIEW_TEXT) as {
    requirements: { id: string; description: string; version: number }[];
  };
  const changed = read.requirements.find((requirement) => requirement.id === first);
  assert.ok(changed !== undefined);
  changed.description = `${changed.description} Changed.`;
  changed.version += 1;
  host.answer = (argv) => (argv[1] === "view" ? ran(JSON.stringify(read)) : ran(""));
  await tab.open();
  const again = approveClick(host) as typeof click;
  assert.deepEqual([again.view, again.ids], [click.view, click.ids]);
  assert.notEqual(again.generation, click.generation);
  const posts = panel.posts.length;
  const shown = lastRender(host);
  panel.receive(click);
  assert.equal(panel.posts.length, posts + 1, "answered with a render");
  assert.equal(lastRender(host).page, shown.page, "nothing approved");
  assert.equal(lastRender(host).foot, shown.foot, "no line");
  tab.flushLinkingWrites();
  assert.deepEqual(fs.readFileSync(linkingApprovalsPath(dir, PLANT)), before);
  // The click from the page as read now approves the row at the version read now.
  panel.receive(again);
  tab.flushLinkingWrites();
  const written = parseApprovals(
    fs.readFileSync(linkingApprovalsPath(dir, PLANT), "utf8"),
    "plant",
  );
  const approval = written.approvals.find((each) => each.requirement === first);
  assert.equal(approval?.version, changed.version);
});

test("a put from the page before the tab was read again approves nothing; the page as read now approves at the version read now", async () => {
  const { dir, host, tab } = harness();
  await tab.open();
  const panel = linkingPanel(host);
  const before = fs.readFileSync(linkingApprovalsPath(dir, PLANT));
  panel.receive({ type: "open", doc: PLANT });
  panel.receive(FIRST_READY);
  const [first] = (approveClick(host) as { ids: string[] }).ids;
  assert.ok(first !== undefined);
  panel.receive({ type: "choose", id: first });
  const click = putClick(host, first, NO_ELEMENT) as { generation: number };
  // The link view read again: the requirement's text and version moved, its fingerprint kept; the
  // open pick is kept across the read, so the page shows the same put.
  const read = JSON.parse(VIEW_TEXT) as {
    requirements: { id: string; description: string; version: number }[];
  };
  const changed = read.requirements.find((requirement) => requirement.id === first);
  assert.ok(changed !== undefined);
  changed.description = `${changed.description} Changed.`;
  changed.version += 1;
  host.answer = (argv) => (argv[1] === "view" ? ran(JSON.stringify(read)) : ran(""));
  await tab.open();
  const again = putClick(host, first, NO_ELEMENT) as typeof click;
  assert.notEqual(again.generation, click.generation);
  const posts = panel.posts.length;
  const shown = lastRender(host);
  panel.receive(click);
  assert.equal(panel.posts.length, posts + 1, "answered with a render");
  assert.equal(lastRender(host).page, shown.page, "nothing approved");
  assert.equal(lastRender(host).foot, shown.foot, "no line");
  tab.flushLinkingWrites();
  assert.deepEqual(fs.readFileSync(linkingApprovalsPath(dir, PLANT)), before);
  // The put from the page as read now approves the row at the version read now.
  panel.receive(again);
  tab.flushLinkingWrites();
  const written = parseApprovals(
    fs.readFileSync(linkingApprovalsPath(dir, PLANT), "utf8"),
    "plant",
  );
  const approval = written.approvals.find((each) => each.requirement === first);
  assert.equal(approval?.version, changed.version);
  assert.equal(approval?.target, null);
});

test("a failed Write leaves its outcome on the panel's item: the link view read after it records no success", async () => {
  const { host, tab } = harness();
  host.answer = (argv) => {
    if (argv[1] === "view") {
      return ran(VIEW_TEXT);
    }
    return argv.includes("--dry-run")
      ? answered(RUNS.dryRun)
      : exited(1, { stderr: "Error: the model changed since the dry run\n" });
  };
  await tab.open();
  const panel = linkingPanel(host);
  panel.receive({ type: "open", doc: PLATFORM });
  panel.receive({ type: "write" });
  const preview = await offering(host, LINKS_APPLY_TITLE, "apply");
  preview.receive({ action: "apply", token: FAKE_IMPORT_TOKEN });
  await until(() => spawns(host).length === 4, "the tab read again after the write");
  await until(
    () =>
      host.events.some(
        (event) => event === `outcome ${LINK_REQUIREMENTS_COMMAND} Link Requirements 1`,
      ),
    "the applied run's outcome",
  );
  await settle();
  const outcomes = host.events.filter((event) =>
    event.startsWith(`outcome ${LINK_REQUIREMENTS_COMMAND} `),
  );
  assert.equal(
    outcomes[outcomes.length - 1],
    `outcome ${LINK_REQUIREMENTS_COMMAND} Link Requirements 1`,
  );
  // Only the failed applied run opens the Output panel: the dry run before it succeeded.
  const applied = host.events.findIndex((event) => event.includes("--expect-plan"));
  assert.ok(applied > 0, "the applied run");
  assert.ok(!host.events.slice(0, applied).includes("channel shown"), "not on the dry run");
  assert.ok(host.events.slice(applied).includes("channel shown"), "after the failed write");
});

test("a Write that fails outside the CLI shows a fixed line in the tab and the error in the channel", async () => {
  const { dir, host, tab } = harness();
  host.answer = (argv) => {
    if (argv[1] === "view") {
      return ran(VIEW_TEXT);
    }
    throw new Error(`EACCES: permission denied, open '${dir}/x'`);
  };
  await tab.open();
  linkingPanel(host).receive({ type: "write" });
  await until(() => lastRender(host).foot.includes(LINKS_NOT_WRITTEN_LINE), "the tab's line");
  assert.ok(!lastRender(host).foot.includes(dir), "the tab names no location");
  assert.ok(
    host.events.some((event) =>
      event.startsWith("channel SWCraft: the links were not written (EACCES"),
    ),
  );
  assert.ok(host.events.includes("channel shown"), "the failure opens the Output panel");
});

test("the panel's Link Requirements node opens the tab: its command is the one the table runs as the tab's open", async () => {
  const items = buildTree({}, new Date()).flatMap((section) => section.items);
  const node = items.find((item) => item.label === "Link Requirements");
  assert.ok(node !== undefined, "the node is drawn");
  assert.equal(node.commandId, LINK_REQUIREMENTS_COMMAND);
  const controllers = recordingControllers();
  const entry = commandTable(controllers).find((each) => each.id === node.commandId);
  assert.ok(entry !== undefined);
  await runToTheEnd(entry.run);
  assert.deepEqual(
    controllers.calls.map((call) => call.member),
    ["linkingTab.open"],
  );
});

test("each method works taken off its instance, and the reach is LINKING_TAB_REACH", async () => {
  const { host, tab } = harness();
  const { open, flushLinkingWrites } = tab;
  flushLinkingWrites();
  assert.equal(spawns(host).length, 0);
  assert.equal(host.queries.get("resolveManifestOrNotify") ?? 0, 0);
  await open();
  assert.equal(spawns(host).length, 1);
  assert.ok(host.events.some((event) => event.startsWith("indicator ")));
  assert.deepEqual(LINKING_TAB_REACH, {
    open: { spawns: true, needsProject: true, showsIndicator: true },
    flushLinkingWrites: { spawns: false, needsProject: false, showsIndicator: false },
    pendingNote: { spawns: false, needsProject: false, showsIndicator: false },
    countPending: { spawns: true, needsProject: false, showsIndicator: false },
  });
});

// --- Propose links with an AI agent -----------------------------------------------------

const SERVICE_PROMPT =
  'Propose requirement links for the document "Service Spec" with SWCraft\'s propose_links tool, part by part, until it answers done.';

/** A harness whose project holds the client files *files* (POSIX, from the project). */
function agentHarness(...files: string[]) {
  const harnessed = harness();
  for (const file of files) {
    const at = path.join(harnessed.dir, ...file.split("/"));
    fs.mkdirSync(path.dirname(at), { recursive: true });
    fs.writeFileSync(at, "", { encoding: "utf8" });
  }
  return harnessed;
}

/** The VS Code commands and clipboard writes the host saw, in order. */
function chatEvents(host: FakeLinkingTabHost): string[] {
  return host.events.filter((event) => /^(command|clipboard|pick|remember) /.test(event));
}

/** *Propose links* on the Service document from the documents table, until the tab has acted. */
async function proposeService(host: FakeLinkingTabHost): Promise<void> {
  const before = chatEvents(host).length;
  const panel = linkingPanel(host);
  panel.receive({ type: "documents" });
  panel.receive({ type: "propose", doc: SERVICE });
  await until(
    () => chatEvents(host).length > before || /chat|Paste|chosen/.test(lastRender(host).foot),
    "the tab acted on Propose links",
  );
  await settle();
}

test("one client set up: its command with the fixed prompt in its chat, never sent", async () => {
  for (const [file, command, args] of [
    ["CLAUDE.md", "claude-vscode.editor.open", [null, SERVICE_PROMPT]],
    [
      ".github/agents/swcraft-architect.agent.md",
      "workbench.action.chat.open",
      [{ query: SERVICE_PROMPT, isPartialQuery: true, mode: "SWCraft Architect" }],
    ],
    [
      ".kiro/steering/swcraft.md",
      "kiroAgent.focusChatInput",
      [{ prompt: SERVICE_PROMPT, clear: true }],
    ],
  ] as const) {
    const { host, tab } = agentHarness(file);
    await tab.open();
    await proposeService(host);
    assert.deepEqual(chatEvents(host), [`command ${command} ${JSON.stringify(args)}`], file);
    assert.ok(!chatEvents(host).join("").includes("submit"), "nothing is sent");
    assert.match(
      decodeEntities(lastRender(host).foot),
      /The prompt is in (Claude Code|GitHub Copilot|Kiro)'s chat: press Enter there to start\./,
    );
    assert.equal(host.clipboard, undefined);
  }
});

test("the Not started view offers Propose links once an agent is set up", async () => {
  const { host, tab } = agentHarness("CLAUDE.md");
  await tab.open();
  const panel = linkingPanel(host);
  panel.receive({ type: "open", doc: SERVICE });
  const page = lastRender(host).page;
  assert.ok(decodeEntities(page).includes(NOT_STARTED_AGENT_LINE));
  assert.match(page, /<button class="main" data-a="propose" data-v="2">Propose links<\/button>/);
});

test("several clients set up: the choice is asked every time, the remembered one first, so Enter keeps it", async () => {
  const { host, tab } = agentHarness("CLAUDE.md", ".kiro/settings/mcp.json");
  await tab.open();
  host.pickAnswer = undefined;
  await proposeService(host);
  assert.deepEqual(chatEvents(host), [
    `pick claude,kiro,<Set up another agent…> ${AGENT_PICK_TITLE}`,
  ]);
  assert.ok(lastRender(host).foot.includes(NO_AGENT_CHOSEN_LINE));

  const kiroChat = `command kiroAgent.focusChatInput ${JSON.stringify([{ prompt: SERVICE_PROMPT, clear: true }])}`;
  host.pickAnswer = "kiro";
  await proposeService(host);
  await proposeService(host);
  assert.deepEqual(chatEvents(host).slice(1), [
    `pick claude,kiro,<Set up another agent…> ${AGENT_PICK_TITLE}`,
    "remember kiro",
    kiroChat,
    // Asked again, Kiro first and marked: Enter keeps it, and nothing new is remembered.
    `pick kiro (${LAST_CHOSEN}),claude,<Set up another agent…> ${AGENT_PICK_TITLE}`,
    kiroChat,
  ]);
  // Another agent can be chosen at any time, and is then the one remembered.
  host.pickAnswer = "claude";
  await proposeService(host);
  assert.deepEqual(chatEvents(host).slice(6, 8), [
    `pick kiro (${LAST_CHOSEN}),claude,<Set up another agent…> ${AGENT_PICK_TITLE}`,
    "remember claude",
  ]);
  assert.equal(host.remembered, "claude");
  // A remembered client the project is no longer set up for is neither listed first nor marked.
  host.remembered = "copilot";
  host.pickAnswer = "kiro";
  await proposeService(host);
  assert.ok(
    chatEvents(host).includes(`pick claude,kiro,<Set up another agent…> ${AGENT_PICK_TITLE}`),
  );
  assert.equal(host.remembered, "kiro");
});

test("Set up another agent… stays in the pick after an agent is remembered", async () => {
  const { host, tab } = agentHarness("CLAUDE.md", ".kiro/settings/mcp.json");
  await tab.open();
  host.remembered = "kiro";
  host.pickAnswer = SET_UP_ANOTHER_AGENT.name;
  await proposeService(host);
  assert.deepEqual(chatEvents(host), [
    `pick kiro (${LAST_CHOSEN}),claude,<Set up another agent…> ${AGENT_PICK_TITLE}`,
    `command ${ONBOARD_PROJECT_COMMAND} []`,
  ]);
  assert.equal(host.remembered, "kiro");
});

test("Set up another agent… runs Onboard Project, opens no chat and remembers nothing", async () => {
  const { host, tab } = agentHarness("CLAUDE.md", ".kiro/settings/mcp.json");
  await tab.open();
  host.pickAnswer = SET_UP_ANOTHER_AGENT.name;
  await proposeService(host);
  assert.deepEqual(chatEvents(host), [
    `pick claude,kiro,<Set up another agent…> ${AGENT_PICK_TITLE}`,
    `command ${ONBOARD_PROJECT_COMMAND} []`,
  ]);
  assert.equal(host.remembered, undefined);
  assert.ok(!lastRender(host).foot.includes(NO_AGENT_CHOSEN_LINE));
});

test("one client set up: no pick, so no Set up another agent… either", async () => {
  const { host, tab } = agentHarness("CLAUDE.md");
  await tab.open();
  await proposeService(host);
  assert.ok(!chatEvents(host).some((event) => event.startsWith("pick ")));
});

test("no client file, or a shared AGENTS.md alone: no agent and the path without AI", async () => {
  for (const files of [[], ["AGENTS.md"]]) {
    const { host, tab } = agentHarness(...files);
    await tab.open();
    const panel = linkingPanel(host);
    panel.receive({ type: "propose", doc: SERVICE });
    await settle();
    assert.deepEqual(chatEvents(host), [], "no chat is opened, nor a choice of four asked");
    const page = decodeEntities(lastRender(host).page);
    assert.ok(page.includes(NOT_STARTED_LINE), files.join(","));
    assert.ok(!lastRender(host).page.includes('data-a="propose"'));
  }
});

test("a client no command fills, or one whose command fails: the prompt on the clipboard and the line", async () => {
  const codex = agentHarness(".codex/config.toml");
  await codex.tab.open();
  await proposeService(codex.host);
  assert.deepEqual(chatEvents(codex.host), [
    "command chatgpt.openSidebar []",
    `clipboard ${SERVICE_PROMPT}`,
  ]);
  assert.equal(
    lastRender(codex.host).foot.includes(escapeHtml("Paste this into Codex's chat.")),
    true,
  );

  const kiro = agentHarness(".kiro/hooks/swcraft-guard.json");
  kiro.host.failingCommands.add("kiroAgent.focusChatInput");
  await kiro.tab.open();
  await proposeService(kiro.host);
  assert.deepEqual(chatEvents(kiro.host).slice(1), [`clipboard ${SERVICE_PROMPT}`]);
  assert.ok(lastRender(kiro.host).foot.includes(escapeHtml("Paste this into Kiro's chat.")));
  assert.ok(
    kiro.host.events.some((event) =>
      /^channel SWCraft: kiroAgent\.focusChatInput did not open the chat/.test(event),
    ),
  );

  // The clipboard refuses too: the prompt in the channel, and the line says where.
  const none = agentHarness(".codex/hooks.json");
  none.host.clipboardFails = true;
  await none.tab.open();
  await proposeService(none.host);
  assert.ok(none.host.events.includes(`channel ${SERVICE_PROMPT}`));
  assert.ok(
    lastRender(none.host).foot.includes(
      escapeHtml("Copy the prompt from the SWCraft output channel into Codex's chat."),
    ),
  );
});

test("a part the agent saves: the watcher reads its proposals file alone, with its progress and groups", async (t) => {
  t.mock.timers.enable({ apis: ["setTimeout"] });
  const { dir, host, tab } = agentHarness("CLAUDE.md");
  await tab.open();
  const touched = host.watchers.get(dir);
  assert.ok(touched !== undefined);
  const view = parseLinkView(VIEW_TEXT);
  const sv1 = view.requirements.find((each) => each.id === "SV-1");
  assert.ok(sv1 !== undefined);
  const file = {
    kind: "requirement-link-proposals",
    formatVersion: 1,
    document: "Service Spec",
    proposals: [
      {
        requirement: "SV-1",
        version: sv1.version,
        fingerprint: sv1.fingerprint,
        context: sv1.context,
        by: "ai",
        group: {
          target: { kind: "swc", owner: null, name: "Valve" },
          reason: "it closes the valve",
        },
      },
    ],
    parts: [
      {
        token: "a".repeat(32),
        requirements: ["SV-1"],
        client: "Visual Studio Code",
        model: "Model Q",
      },
    ],
    openPart: null,
  };
  const stem = view.documents[SERVICE].stem;
  fs.writeFileSync(
    path.join(dir, LINKS_STORE_DIRECTORY, `${stem}.proposals.json`),
    `${JSON.stringify(file, null, 2)}\n`,
    { encoding: "utf8" },
  );
  touched();
  t.mock.timers.tick(LINKING_WATCH_DELAY_MS);
  await until(() => linkingPanel(host).posts.length > 0, "the tab is read again");
  assert.equal(spawns(host).length, 1, "no link view: only proposals files changed");
  const all = decodeEntities(lastRender(host).page);
  assert.ok(all.includes("The AI has proposed 1 of 2."), all);
  assert.match(all, /The AI's last part was saved at \d\d:\d\d\./);
  const panel = linkingPanel(host);
  panel.receive({ type: "open", doc: SERVICE });
  const group = decodeEntities(lastRender(host).page);
  assert.ok(group.includes("it closes the valve"));
  assert.ok(
    group.includes(
      "Proposed by \u2068Visual Studio Code\u2069; the agent says it runs \u2068Model Q\u2069.",
    ),
  );
});

/**
 * Write document *index*'s proposals file in *dir* as an agent's hand-in does: the file as it is
 * (an empty one when absent) with *change* applied.
 */
function saveProposals(dir: string, index: number, change: (file: StoredProposals) => void): void {
  const view = parseLinkView(VIEW_TEXT);
  const file = path.join(
    dir,
    LINKS_STORE_DIRECTORY,
    `${view.documents[index].stem}${PROPOSALS_SUFFIX}`,
  );
  const content = fs.existsSync(file)
    ? JSON.parse(fs.readFileSync(file, "utf8"))
    : {
        kind: "requirement-link-proposals",
        formatVersion: 1,
        document: view.documents[index].document,
        proposals: [],
        parts: [],
        openPart: null,
      };
  change(content);
  fs.writeFileSync(file, `${JSON.stringify(content, null, 2)}\n`, { encoding: "utf8" });
}

/** What a test changes of a proposals file: its proposals and its parts. */
interface StoredProposals {
  proposals: { requirement: string }[];
  parts: unknown[];
}

/** Put *proposal* in *file* as a hand-in does: in place of the requirement's proposal there. */
function propose<T extends { requirement: string }>(file: StoredProposals, proposal: T): void {
  file.proposals = file.proposals.filter((each) => each.requirement !== proposal.requirement);
  file.proposals.push(proposal);
}

/** A part handed in for *requirements*, its token made of *digit*. */
function handedIn(digit: string, requirements: string[]) {
  return {
    token: digit.repeat(32),
    requirements,
    client: "Visual Studio Code",
    model: "Model Q",
  };
}

test("a part saved while the person works: Undo and the Moved to marks outlive it, no link view runs", async (t) => {
  t.mock.timers.enable({ apis: ["setTimeout"] });
  const { dir, host, tab } = harness();
  await tab.open();
  const touched = host.watchers.get(dir);
  assert.ok(touched !== undefined);
  const panel = linkingPanel(host);
  panel.receive({ type: "open", doc: PLANT });
  panel.receive({ type: "select", view: NO_ELEMENT });
  panel.receive(approveClick(host));
  // The document goes on with its first ready element; the person turns to Pump's group.
  assert.match(lastRender(host).page, /data-v="swc:Valve" aria-current="true"/);
  panel.receive({ type: "select", view: "swc:Pump" });
  assert.match(lastRender(host).page, /data-v="swc:Pump" aria-current="true"/);
  panel.receive({ type: "choose", id: "PL-5" });
  panel.receive(putClick(host, "PL-5", NO_ELEMENT));
  const moved = "Moved to No element. Put back";
  assert.ok(decodeEntities(lastRender(host).page).includes(moved));
  t.mock.timers.tick(LINKING_WRITE_DELAY_MS);
  const saved = fs.readFileSync(linkingApprovalsPath(dir, PLANT), "utf8");
  // The agent hands in a part: a proposal of Pump for PL-8, still to approve, and its part.
  const pl8 = parseLinkView(VIEW_TEXT).requirements.find((each) => each.id === "PL-8");
  assert.ok(pl8 !== undefined);
  saveProposals(dir, PLANT, (file) => {
    propose(file, {
      requirement: "PL-8",
      version: pl8.version,
      fingerprint: pl8.fingerprint,
      context: pl8.context,
      by: "ai",
      group: {
        target: { kind: "swc", owner: null, name: "Pump" },
        reason: "it carries this behaviour",
      },
    });
    file.parts.push(handedIn("9", ["PL-8"]));
  });
  touched();
  t.mock.timers.tick(LINKING_WATCH_DELAY_MS);
  await settle();
  assert.equal(spawns(host).length, 1, "no link view: the proposals file alone is read");
  const read = decodeEntities(lastRender(host).page);
  assert.ok(read.includes(moved), "the moved row is still there");
  assert.match(read, /data-id="PL-8"/, "the new proposal is shown");
  assert.doesNotMatch(lastRender(host).foot, /data-a="undo" disabled/);
  // Undo takes back the put, then the approval, as before the part.
  panel.receive({ type: "undo" });
  const undone = decodeEntities(lastRender(host).page);
  assert.ok(!undone.includes(moved));
  assert.match(undone, /data-a="choose" data-id="PL-5"/);
  panel.receive({ type: "undo" });
  t.mock.timers.tick(LINKING_WRITE_DELAY_MS);
  assert.notEqual(fs.readFileSync(linkingApprovalsPath(dir, PLANT), "utf8"), saved);
  const left = parseApprovals(fs.readFileSync(linkingApprovalsPath(dir, PLANT), "utf8"), "f");
  assert.deepEqual(
    left.approvals.map((approval) => approval.requirement),
    ["PL-1"],
  );
  assert.match(lastRender(host).foot, /data-a="undo" disabled/);
});

test("an approval that no longer holds, replaced, then a part saved: Undo brings the approval read back, and the write keeps it", async (t) => {
  t.mock.timers.enable({ apis: ["setTimeout"] });
  const { dir, host, tab } = harness();
  await tab.open();
  const touched = host.watchers.get(dir);
  assert.ok(touched !== undefined);
  const read = parseApprovals(fs.readFileSync(linkingApprovalsPath(dir, PLATFORM), "utf8"), "f");
  const pf5 = read.approvals.find((approval) => approval.requirement === "PF-5");
  assert.ok(pf5 !== undefined, "the fixture holds an approval of PF-5 its text no longer holds");
  const panel = linkingPanel(host);
  panel.receive({ type: "open", doc: PLATFORM });
  // *Decide later* on PF-1, PF-2 and PF-3: the unclear view shows PF-5, its approval of Mcu stale.
  for (let later = 0; later < 3; later += 1) {
    panel.receive({ type: "later" });
  }
  panel.receive(putClick(host, "PF-5", NO_ELEMENT));
  t.mock.timers.tick(LINKING_WRITE_DELAY_MS);
  const replaced = parseApprovals(
    fs.readFileSync(linkingApprovalsPath(dir, PLATFORM), "utf8"),
    "f",
  ).approvals.find((approval) => approval.requirement === "PF-5");
  assert.equal(replaced?.target, null, "the replacement is saved");
  saveProposals(dir, PLATFORM, (file) => {
    propose(file, aiProposal("PF-4", "Pump"));
    file.parts.push(handedIn("9", ["PF-4"]));
  });
  touched();
  t.mock.timers.tick(LINKING_WATCH_DELAY_MS);
  await settle();
  assert.equal(spawns(host).length, 1, "no link view: the proposals file alone is read");
  panel.receive({ type: "undo" });
  t.mock.timers.tick(LINKING_WRITE_DELAY_MS);
  const written = parseApprovals(fs.readFileSync(linkingApprovalsPath(dir, PLATFORM), "utf8"), "f");
  assert.deepEqual(
    written.approvals.find((approval) => approval.requirement === "PF-5"),
    pf5,
    "the approval read is back, as it would be without the part",
  );
  assert.deepEqual(written.approvals, read.approvals);
});

test("a held lock keeps the person's approvals in the tab, through a read of the link view, and writes them once free", async (t) => {
  t.mock.timers.enable({ apis: ["setTimeout"] });
  const { dir, host, tab } = harness();
  await tab.open();
  const fixture = fs.readFileSync(linkingApprovalsPath(dir, PLANT), "utf8");
  const stem = parseLinkView(VIEW_TEXT).documents[PLANT].stem;
  const lock = path.join(dir, LINKS_STORE_DIRECTORY, lockName(stem));
  fs.writeFileSync(lock, "another holder");
  const panel = linkingPanel(host);
  panel.receive({ type: "open", doc: PLANT });
  panel.receive(FIRST_READY);
  panel.receive(approveClick(host));
  t.mock.timers.tick(LINKING_WRITE_DELAY_MS + LINKING_LOCK_RETRY_MS);
  assert.equal(fs.readFileSync(linkingApprovalsPath(dir, PLANT), "utf8"), fixture);
  assert.match(lastRender(host).head, /3 of 8 approved/);
  assert.doesNotMatch(lastRender(host).foot, /not saved/);
  assert.doesNotMatch(lastRender(host).foot, /data-a="undo" disabled/, "the undo step stays");
  await tab.open();
  assert.equal(spawns(host).length, 2);
  assert.match(lastRender(host).head, /3 of 8 approved/, "kept through the read again");
  fs.unlinkSync(lock);
  t.mock.timers.tick(LINKING_WRITE_DELAY_MS);
  const written = parseApprovals(fs.readFileSync(linkingApprovalsPath(dir, PLANT), "utf8"), "f");
  assert.deepEqual(
    written.approvals.map((approval) => approval.requirement),
    ["PL-1", "PL-3", "PL-8"],
  );
  assert.doesNotMatch(lastRender(host).foot, /not saved/);
});

test("approvals kept by a held lock and changed on disk during a read of the link view: the loss stays on the status line", async (t) => {
  t.mock.timers.enable({ apis: ["setTimeout"] });
  const { dir, host, tab } = harness();
  await tab.open();
  const stem = parseLinkView(VIEW_TEXT).documents[PLANT].stem;
  fs.writeFileSync(path.join(dir, LINKS_STORE_DIRECTORY, lockName(stem)), "another holder");
  const panel = linkingPanel(host);
  panel.receive({ type: "open", doc: PLANT });
  panel.receive(FIRST_READY);
  panel.receive(approveClick(host));
  t.mock.timers.tick(LINKING_WRITE_DELAY_MS + LINKING_LOCK_RETRY_MS);
  const shown = lastRender(host).foot;
  const line = notSavedLine("Plant Spec");
  assert.ok(!shown.includes(escapeHtml(line)));
  // Another program writes the approvals file while the link view runs, the person's still unsaved.
  host.onSpawn = (argv) => {
    if (argv[1] === "view") {
      fs.appendFileSync(linkingApprovalsPath(dir, PLANT), "\n");
    }
  };
  await tab.open();
  assert.equal(spawns(host).length, 2);
  const foot = lastRender(host).foot;
  assert.ok(foot.includes(escapeHtml(line)), foot);
  assert.match(lastRender(host).head, /1 of 8 approved/, "the file as read");
});

/**
 * A proposal of the AI's for requirement *id* of the fixture, on *name*, at *fingerprint* and
 * *context* (the view's by default).
 */
function aiProposal(id: string, name: string, fingerprint?: string, context?: string) {
  const requirement = parseLinkView(VIEW_TEXT).requirements.find((each) => each.id === id);
  assert.ok(requirement !== undefined);
  return {
    requirement: id,
    version: requirement.version,
    fingerprint: fingerprint ?? requirement.fingerprint,
    context: context ?? requirement.context,
    by: "ai",
    group: { target: { kind: "swc", owner: null, name }, reason: "it carries this behaviour" },
  };
}

test("a part naming an element the tab's link view does not hold reads the link view again: never an element gone", async (t) => {
  t.mock.timers.enable({ apis: ["setTimeout"] });
  const { dir, host, tab } = harness();
  await tab.open();
  const touched = host.watchers.get(dir);
  assert.ok(touched !== undefined);
  // The agent made a component since the tab read the link view, then proposed it.
  const view = JSON.parse(VIEW_TEXT) as { elements: unknown[] };
  view.elements.push({
    address: { kind: "swc", name: "Heater", owner: null },
    description: "heats the coolant",
    fullName: "Heater",
    kind: "swc",
    label: "swc:Heater",
    ports: [],
    runnables: [],
  });
  host.answer = (argv) => (argv[1] === "view" ? ran(JSON.stringify(view)) : ran(""));
  saveProposals(dir, PLANT, (file) => {
    propose(file, aiProposal("PL-8", "Heater"));
    file.parts.push(handedIn("9", ["PL-8"]));
  });
  touched();
  t.mock.timers.tick(LINKING_WATCH_DELAY_MS);
  await until(() => spawns(host).length === 2, "the link view is read again");
  await settle();
  const panel = linkingPanel(host);
  panel.receive({ type: "open", doc: PLANT });
  panel.receive(FIRST_READY);
  panel.receive({ type: "select", view: NOT_STARTED });
  assert.ok(!decodeEntities(lastRender(host).page).includes(PROPOSED_ELEMENT_GONE));
  panel.receive({ type: "select", view: "swc:Heater" });
  assert.match(lastRender(host).page, /data-id="PL-8"/, "the proposal holds");
});

test("a part whose fingerprint the link view does not hold reads the link view again; one the file held before does not", async (t) => {
  t.mock.timers.enable({ apis: ["setTimeout"] });
  const { dir, host, tab } = harness();
  await tab.open();
  const touched = host.watchers.get(dir);
  assert.ok(touched !== undefined);
  // A proposal made against a requirement text newer than the tab's link view.
  saveProposals(dir, PLANT, (file) => {
    propose(file, aiProposal("PL-8", "Pump", `sha256:${"1".repeat(64)}`));
    file.parts.push(handedIn("9", ["PL-8"]));
  });
  touched();
  t.mock.timers.tick(LINKING_WATCH_DELAY_MS);
  await until(() => spawns(host).length === 2, "the link view is read again");
  await settle();
  // The next part leaves that proposal as the file held it: the proposals file is read alone.
  saveProposals(dir, PLANT, (file) => {
    propose(file, aiProposal("PL-5", "Pump"));
    file.parts.push(handedIn("d", ["PL-5"]));
  });
  touched();
  t.mock.timers.tick(LINKING_WATCH_DELAY_MS);
  await settle();
  assert.equal(spawns(host).length, 2, "no link view: the view places every proposal");
});

test("a part whose team fields the link view does not hold reads the link view again; one the file held before does not", async (t) => {
  t.mock.timers.enable({ apis: ["setTimeout"] });
  const { dir, host, tab } = harness();
  await tab.open();
  const touched = host.watchers.get(dir);
  assert.ok(touched !== undefined);
  // A proposal made for team fields the re-import gave the requirement since the tab's link view.
  saveProposals(dir, PLANT, (file) => {
    propose(file, aiProposal("PL-8", "Pump", undefined, `sha256:${"2".repeat(64)}`));
    file.parts.push(handedIn("9", ["PL-8"]));
  });
  touched();
  t.mock.timers.tick(LINKING_WATCH_DELAY_MS);
  await until(() => spawns(host).length === 2, "the link view is read again");
  await settle();
  saveProposals(dir, PLANT, (file) => {
    propose(file, aiProposal("PL-5", "Pump"));
    file.parts.push(handedIn("d", ["PL-5"]));
  });
  touched();
  t.mock.timers.tick(LINKING_WATCH_DELAY_MS);
  await settle();
  assert.equal(spawns(host).length, 2, "no link view: the view places every proposal");
});

test("a tab closed while its write waits on a held lock says so, and its store writes nothing after", async (t) => {
  t.mock.timers.enable({ apis: ["setTimeout"] });
  const { dir, host, tab } = harness();
  await tab.open();
  const fixture = fs.readFileSync(linkingApprovalsPath(dir, PLANT), "utf8");
  const lock = path.join(
    dir,
    LINKS_STORE_DIRECTORY,
    lockName(parseLinkView(VIEW_TEXT).documents[PLANT].stem),
  );
  fs.writeFileSync(lock, "another holder");
  const panel = linkingPanel(host);
  panel.receive({ type: "open", doc: PLANT });
  panel.receive(FIRST_READY);
  panel.receive(approveClick(host));
  t.mock.timers.tick(LINKING_WRITE_DELAY_MS);
  const events = host.events.length;
  panel.close();
  const line = lockHeldLine("Plant Spec");
  const closing = host.events.slice(events);
  assert.ok(closing.includes(`channel ${line}`), closing.join("\n"));
  assert.ok(closing.includes(`warn ${line}`), closing.join("\n"));
  fs.unlinkSync(lock);
  const closed = host.events.length;
  t.mock.timers.tick(LINKING_WRITE_DELAY_MS + 10 * LINKING_LOCK_RETRY_MS);
  assert.equal(fs.readFileSync(linkingApprovalsPath(dir, PLANT), "utf8"), fixture, "no retry");
  assert.deepEqual(host.events.slice(closed), [], "no line after the close");
  await tab.open();
  assert.match(linkingPanel(host).webview.html, /1 of 8 approved/, "a fresh store read from disk");
});

test("Propose links' line goes once the agent hands in a part; a line said since stays", async (t) => {
  t.mock.timers.enable({ apis: ["setTimeout"] });
  const { dir, host, tab } = agentHarness("CLAUDE.md");
  await tab.open();
  const touched = host.watchers.get(dir);
  assert.ok(touched !== undefined);
  const line = promptPrefilledLine("Claude Code");
  await proposeService(host);
  assert.ok(decodeEntities(lastRender(host).foot).includes(line));
  saveProposals(dir, SERVICE, (file) => file.parts.push(handedIn("a", ["SV-1"])));
  touched();
  t.mock.timers.tick(LINKING_WATCH_DELAY_MS);
  await settle();
  assert.ok(!decodeEntities(lastRender(host).foot).includes(line), "the agent has started");

  await proposeService(host);
  assert.ok(decodeEntities(lastRender(host).foot).includes(line));
  const panel = linkingPanel(host);
  panel.receive({ type: "open", doc: SERVICE });
  panel.receive({ type: "choose", id: "SV-2" });
  panel.receive(putClick(host, "SV-2", NO_ELEMENT));
  const said = decodeEntities(lastRender(host).foot);
  assert.ok(said.includes("SV-2: No element."), said);
  saveProposals(dir, SERVICE, (file) => file.parts.push(handedIn("b", ["SV-2"])));
  touched();
  t.mock.timers.tick(LINKING_WATCH_DELAY_MS);
  await settle();
  assert.ok(decodeEntities(lastRender(host).foot).includes("SV-2: No element."));
});

test("the count when the window opens: a failed run counts nothing, a tab opened meanwhile keeps its own, an unreadable view is a channel line", async () => {
  const failed = harness();
  failed.host.answer = () => exited(1, { stderr: "Error: no model" });
  await failed.tab.countPending();
  assert.equal(failed.tab.pendingNote(), undefined);
  assert.ok(!failed.host.events.includes("pending changed"));

  const opened = harness();
  const release = opened.host.hold("spawn");
  const counting = opened.tab.countPending();
  await settle();
  await opened.tab.open();
  const shown = opened.tab.pendingNote();
  opened.host.answer = (argv) => (argv[1] === "view" ? ran(APPLIED_VIEW_TEXT) : ran(""));
  release();
  await counting;
  assert.equal(opened.tab.pendingNote(), shown, "the tab's count stands");

  const unread = harness();
  unread.host.answer = () => ran("not json");
  await unread.tab.countPending();
  assert.equal(unread.tab.pendingNote(), undefined);
  assert.ok(
    unread.host.events.some((event) => event.startsWith("channel SWCraft: the link view")),
    unread.host.events.join("\n"),
  );
});

test("an unreadable client table is a channel line, and the tab offers the path without AI", async () => {
  const { host, tab } = agentHarness("CLAUDE.md");
  host.clientTableError = new Error("the client table is gone");
  await tab.open();
  assert.ok(host.events.includes("channel SWCraft: the client table is gone"));
  const panel = linkingPanel(host);
  panel.receive({ type: "propose", doc: SERVICE });
  await settle();
  assert.ok(decodeEntities(lastRender(host).page).includes(NOT_STARTED_LINE));
  assert.ok(!host.events.some((event) => event.startsWith("command ")), "no chat opened");
});

test("a tab closed while the agent is picked opens no chat", async () => {
  const { host, tab } = agentHarness("CLAUDE.md", ".github/agents/swcraft-architect.agent.md");
  await tab.open();
  host.pickAnswer = "claude";
  const release = host.hold("pick");
  const panel = linkingPanel(host);
  panel.receive({ type: "documents" });
  panel.receive({ type: "propose", doc: SERVICE });
  await settle();
  assert.ok(host.events.some((event) => event.startsWith("pick ")));
  panel.close();
  release();
  await settle();
  assert.ok(
    !host.events.some((event) => /^(command|clipboard) /.test(event)),
    host.events.join("\n"),
  );
});

test("a Write whose run cannot start opens the Output panel", async () => {
  const { host, tab } = harness();
  host.answer = (argv) =>
    argv[1] === "view"
      ? ran(VIEW_TEXT)
      : exited(null, { stderr: "spawn ENOENT", spawnFailed: true });
  await tab.open();
  linkingPanel(host).receive({ type: "write" });
  await until(() => host.events.includes("channel shown"), "the Output panel");
  assert.equal(spawns(host).length, 2, "the dry run only");
});

// --- The panel's line and the place kept ------------------------------------------------

test("the panel's line counts the approved links not in the model: once when the window opens, then from the tab, also closed", async () => {
  const { host, tab } = harness();
  assert.equal(tab.pendingNote(), undefined, "nothing is said before a count");
  await tab.countPending();
  assert.equal(spawns(host).length, 1, "one link view run counts them");
  assert.equal(
    host.queries.get("resolveManifestOrNotify") ?? 0,
    0,
    "and says nothing when no project",
  );
  const counted = tab.pendingNote();
  assert.match(counted ?? "", /^[1-9][\d,]* approved, not in the model$/);
  assert.ok(host.events.includes("pending changed"));
  await tab.countPending();
  assert.equal(spawns(host).length, 1, "counted once");

  await tab.open();
  const changes = () => host.events.filter((event) => event === "pending changed").length;
  const before = changes();
  const panel = linkingPanel(host);
  panel.receive({ type: "open", doc: PLANT });
  panel.receive(FIRST_READY);
  panel.receive(approveClick(host));
  await settle();
  const more = tab.pendingNote();
  assert.notEqual(more, counted, "an approval moves the line");
  assert.equal(changes(), before + 1, "and the panel is told once");
  panel.close();
  assert.equal(tab.pendingNote(), more, "the line stays when the tab closes");
});

test("a write refused by an outside change reads its document again, and the panel's line counts what it read: timed, before a run and at close", async (t) => {
  t.mock.timers.enable({ apis: ["setTimeout"] });
  const { dir, host, tab } = harness();
  await tab.open();
  const read = tab.pendingNote();
  const touched = host.watchers.get(dir);
  assert.ok(touched !== undefined);
  const approve = async () => {
    const panel = linkingPanel(host);
    panel.receive({ type: "open", doc: PLANT });
    panel.receive(FIRST_READY);
    panel.receive(approveClick(host));
    assert.notEqual(tab.pendingNote(), read, "the approval moves the line");
    fs.appendFileSync(linkingApprovalsPath(dir, PLANT), "\n");
    return panel;
  };

  // The timed write: refused, its document read again; the watcher then finds nothing new.
  await approve();
  t.mock.timers.tick(LINKING_WRITE_DELAY_MS);
  assert.ok(decodeEntities(lastRender(host).foot).includes(notSavedLine("Plant Spec")));
  assert.equal(tab.pendingNote(), read, "the line counts the document read again");
  touched();
  t.mock.timers.tick(LINKING_WATCH_DELAY_MS);
  await settle();
  assert.equal(spawns(host).length, 1, "the watcher reloads nothing");
  assert.equal(tab.pendingNote(), read);

  // The flush before Write's dry run, its preview cancelled.
  answerWithRuns(host, dir);
  const panel = await approve();
  panel.receive({ type: "write" });
  const preview = await offering(host, LINKS_APPLY_TITLE, "apply");
  assert.equal(tab.pendingNote(), read, "the line counts the document read before the run");
  preview.receive({ action: "cancel", token: FAKE_IMPORT_TOKEN });
  await settle();

  // The flush at close.
  (await approve()).close();
  assert.equal(tab.pendingNote(), read, "the line counts the document read at close");
});

test("no approvals file, or no project: nothing is run and the panel's line says nothing", async () => {
  const empty = harness();
  for (const name of fs.readdirSync(path.join(empty.dir, LINKS_STORE_DIRECTORY))) {
    fs.rmSync(path.join(empty.dir, LINKS_STORE_DIRECTORY, name));
  }
  await empty.tab.countPending();
  assert.equal(spawns(empty.host).length, 0);
  assert.equal(empty.tab.pendingNote(), undefined);
  const none = harness();
  none.host.project = undefined;
  await none.tab.countPending();
  assert.equal(spawns(none.host).length, 0);
  assert.equal(none.tab.pendingNote(), undefined);
});

test("opened again in the window, the tab starts where it was left: the document and the find text, no old line", async () => {
  const { host, tab } = harness();
  await tab.open();
  let panel = linkingPanel(host);
  panel.receive({ type: "filter", text: "plant" });
  panel.receive({ type: "open", doc: PLANT });
  panel.receive(FIRST_READY);
  await settle();
  const left = lastRender(host).page;
  panel.close();
  await tab.open();
  panel = linkingPanel(host);
  assert.ok(panel.webview.html.includes(left), "the same document and view");
  panel.receive({ type: "documents" });
  assert.ok(lastRender(host).page.includes('value="plant"'), "the find text is kept");
});
