// The Resources view's flows (resourceView.ts), driven through FakeViewRunHost: what is spawned,
// what the channel and the user are shown, which context keys are set, what is focused and
// opened, in order. The tree, the run line and the click targets are resourceCore's
// (resourceCore.test.ts). What these tests do not reach: the host's VS Code implementation in
// commands.ts (one expression per member) and reportViewsAdapter.ts's item conversion. The run
// indicator is inside that implementation of `runCaptured`, so the reach table's
// `showsIndicator` is read from the spawns, not from an indicator event.

import assert from "node:assert/strict";
import * as fs from "node:fs";
import * as path from "node:path";
import { test } from "node:test";
import { buildCliArgv, COMMAND_IDS, resourceReportJsonArgv } from "./commandCore";
import { placeSubject } from "./diagnosticsCore";
import {
  isResourceRefusal,
  parseResourceDocument,
  type ResourceDocument,
  type ResourceNode,
  type ResourceReportOptions,
  resourceLine,
  resourceNodes,
  resourceNotFoundMessage,
  resourceRunLine,
} from "./resourceCore";
import {
  RESOURCE_VIEW_REACH,
  RESOURCES_VIEW_ID,
  ResourceView,
  resourceNodeCommand,
} from "./resourceView";
import {
  BASIC_MODEL,
  exited,
  FakeViewRunHost,
  flatten,
  PROJECT_ROOT,
  ran,
  readManifest,
  settle,
  shippedReferences,
} from "./testSupport";
import { BUSY_REFUSAL } from "./traceCore";
import { isOutOfDate } from "./treeView";

const PRESS: ResourceReportOptions = { report: true };
const REFRESH: ResourceReportOptions = { report: false };
const BUSY = "swcraft.resources.busy";
const AVAILABLE = "swcraft.resources.available";
const COMMAND_ID = COMMAND_IDS["resource-report"];

function fixtureText(name: string): string {
  return fs.readFileSync(path.join(PROJECT_ROOT, "src", "fixtures", "resources", name), "utf8");
}

function documentOf(text: string): ResourceDocument {
  const read = parseResourceDocument(text);
  assert.ok(!isResourceRefusal(read), "the fixture is a readable report");
  return read;
}

const BASIC = fixtureText("basic.json");
const OTHER_RELEASE_STDOUT = JSON.stringify({ schemaVersion: 99 });

function spawned(options: ResourceReportOptions): string {
  const argv = resourceReportJsonArgv(buildCliArgv("resource-report", "swcraft.yaml"), options);
  return `spawn ${COMMAND_ID}: ${argv.join(" ")} @ /w`;
}

function nodeOpening(document: ResourceDocument, element: string): ResourceNode {
  const found = flatten(resourceNodes(document, false, false).nodes).find(
    (node) => node.open?.element === element && node.lineKeys !== undefined,
  );
  assert.ok(found, `no row opens ${element}`);
  return found;
}

function withProject(host: FakeViewRunHost): FakeViewRunHost {
  host.refs = shippedReferences();
  return host;
}

const CORE0_FILE = path.join("/w", "model", "hardware", "CORE0.yaml");
const CORE0_TEXT = fs.readFileSync(path.join(BASIC_MODEL, "hardware", "CORE0.yaml"), "utf8");

test("only a press asks for the file: Refresh and the refresh after a Build do not", async () => {
  const host = new FakeViewRunHost();
  host.runs.push(ran(BASIC), ran(BASIC), ran(BASIC));
  const view = new ResourceView(host);
  await view.press(PRESS);
  await view.press(REFRESH);
  await view.refreshAfterBuild({ workspaceRoot: "/w", manifestRelPath: "swcraft.yaml" });
  assert.deepEqual(
    host.events.filter((event) => event.startsWith("spawn ")),
    [spawned(PRESS), spawned(REFRESH), spawned(REFRESH)],
  );
});

test("the Resources view's run: --format json, its stdout captured, the channel gets the log", async () => {
  const host = new FakeViewRunHost();
  const document = documentOf(BASIC);
  host.time = 100;
  host.runs.push(ran(BASIC));
  const view = new ResourceView(host);
  const release = host.hold("runCaptured");
  const pressed = view.press(REFRESH);
  await settle();
  // A change during the run marks the document that run shows: the stamp is the run's start.
  view.markOutOfDate(120);
  host.time = 130;
  release();
  await pressed;
  assert.deepEqual(host.events, [
    `context ${BUSY} true`,
    spawned(REFRESH),
    `channel ${resourceRunLine(0, document, REFRESH)}`,
    `outcome ${COMMAND_ID} 0`,
    "artifacts",
    `context ${AVAILABLE} true`,
    `focus ${RESOURCES_VIEW_ID}`,
    `context ${BUSY} false`,
  ]);
  assert.ok(isOutOfDate(view.reportState()), "a change made during the run marks its document");
  assert.deepEqual(view.tree(), resourceNodes(document, true, false));

  // A shown document is current until a change after its run's start; each move redraws.
  const fresh = new FakeViewRunHost();
  fresh.time = 100;
  fresh.runs.push(ran(BASIC), exited(1), ran(OTHER_RELEASE_STDOUT));
  const shown = new ResourceView(fresh);
  let redraws = 0;
  shown.onChanged(() => {
    redraws += 1;
  });
  await shown.press(REFRESH);
  assert.equal(shown.reportState(), "current");
  fresh.events.length = 0;
  shown.markOutOfDate(50);
  assert.equal(shown.reportState(), "current", "a change before the run's start is in it");
  assert.deepEqual(fresh.events, [], "nothing moved, nothing redrawn");
  shown.markOutOfDate(150);
  assert.ok(isOutOfDate(shown.reportState()));
  assert.deepEqual(fresh.events, ["artifacts"], "the Model item and the badge are redrawn");
  assert.deepEqual(shown.tree(), resourceNodes(document, true, false));

  // A failed exit keeps the last good tree and its mark, marked failed; it never takes the stamp.
  fresh.time = 500;
  fresh.events.length = 0;
  await shown.press(REFRESH);
  assert.deepEqual(fresh.events.slice(1, 5), [
    spawned(REFRESH),
    `channel ${resourceRunLine(1, undefined, REFRESH)}`,
    `outcome ${COMMAND_ID} 1`,
    "artifacts",
  ]);
  assert.ok(isOutOfDate(shown.reportState()), "a failed run never clears a change");
  assert.deepEqual(shown.tree(), resourceNodes(document, true, true));

  // A document the view cannot read is a failure the user is told, in the parser's words.
  fresh.events.length = 0;
  await shown.press(REFRESH);
  const refusal = parseResourceDocument(OTHER_RELEASE_STDOUT);
  const line = resourceRunLine(0, refusal, REFRESH);
  assert.deepEqual(fresh.events.slice(1, 6), [
    spawned(REFRESH),
    `channel ${line}`,
    `failure ${COMMAND_ID} ${line}`,
    `warn ${line}`,
    "artifacts",
  ]);
  assert.deepEqual(shown.tree(), resourceNodes(document, true, true));
  assert.equal(redraws, 4, "the first run, the mark, and the two failures");
  // The stdout is the view's alone: no event carries it.
  assert.ok([...host.events, ...fresh.events].every((event) => !event.includes(BASIC)));
});

test("the Resources view's runs are refused while one is in progress, the busy refusal of Trace Links", async () => {
  const host = new FakeViewRunHost();
  host.runs.push(ran(BASIC));
  const view = new ResourceView(host);
  const release = host.hold("runCaptured");
  const first = view.press(PRESS);
  await settle();
  await view.press(REFRESH);
  await view.press(PRESS);
  assert.deepEqual(host.events.slice(-2), [`warn ${BUSY_REFUSAL}`, `warn ${BUSY_REFUSAL}`]);
  release();
  await first;
  assert.equal(host.spawns.length, 1);
  assert.equal(host.events.at(-1), `context ${BUSY} false`, "busy is released when the run ends");
});

test("the refresh after a Build skips silently and moves no focus", async () => {
  const project = { workspaceRoot: "/w", manifestRelPath: "swcraft.yaml" };
  // A refresh runs: its `when` first, then the run; no reveal, no tab.
  const host = new FakeViewRunHost();
  host.runs.push(ran(BASIC, "stderr"));
  await new ResourceView(host).refreshAfterBuild(project);
  assert.deepEqual(host.events, [
    `context ${BUSY} true`,
    `context ${AVAILABLE} true`,
    spawned(REFRESH),
    `channel ${resourceRunLine(0, documentOf(BASIC), REFRESH)}`,
    `outcome ${COMMAND_ID} 0`,
    "artifacts",
    `context ${BUSY} false`,
  ]);

  // A toolchain run in flight, or a Build of a folder no longer open first: nothing at all.
  const toolchain = new FakeViewRunHost();
  toolchain.toolchain = true;
  await new ResourceView(toolchain).refreshAfterBuild(project);
  assert.deepEqual(toolchain.events, []);
  const moved = new FakeViewRunHost();
  moved.root = "/v";
  await new ResourceView(moved).refreshAfterBuild(project);
  assert.deepEqual(moved.events, []);

  // A report holding busy: the refresh is skipped, never refused.
  const busy = new FakeViewRunHost();
  busy.runs.push(ran(BASIC));
  const view = new ResourceView(busy);
  const release = busy.hold("runCaptured");
  const pressed = view.press(PRESS);
  await settle();
  const before = busy.events.length;
  await view.refreshAfterBuild(project);
  assert.deepEqual(busy.events.slice(before), []);
  release();
  await pressed;
  assert.equal(busy.spawns.length, 1);
});

test("the refresh after a Build skips one asked for between its busy release and its end", async () => {
  // Busy is released a few turns before the refresh's `finally`; a second refresh in that gap
  // would start its own run and erase the first one's promise.
  const project = { workspaceRoot: "/w", manifestRelPath: "swcraft.yaml" };
  const host = new FakeViewRunHost();
  host.runs.push(ran(BASIC), ran(BASIC));
  const view = new ResourceView(host);
  let second: Promise<void> | undefined;
  const setContext = host.setContext.bind(host);
  host.setContext = async (key, value) => {
    if (key === BUSY && !value && second === undefined) {
      second = view.refreshAfterBuild(project);
    }
    await setContext(key, value);
  };
  await view.refreshAfterBuild(project);
  await second;
  assert.ok(second !== undefined, "the busy release was reached");
  assert.equal(host.spawns.length, 1);
  assert.equal(view.refreshing(), false);
});

test("the Resources view's first state: not busy, its when the project's detection, drawn", () => {
  for (const detected of [true, false]) {
    const host = new FakeViewRunHost();
    host.detected = detected;
    new ResourceView(host).start();
    assert.deepEqual(host.events, [
      `context ${BUSY} false`,
      `context ${AVAILABLE} ${detected}`,
      "artifacts",
    ]);
  }
});

test("the refresh after a Build never rejects: a failure ends in the channel and the hold is released", async () => {
  const host = new FakeViewRunHost();
  const view = new ResourceView(host);
  const failure = new Error("the spawn broke");
  host.runCaptured = async () => {
    throw failure;
  };
  await view.refreshAfterBuild({ workspaceRoot: "/w", manifestRelPath: "swcraft.yaml" });
  const [released, channel] = host.events.slice(-2);
  assert.equal(released, `context ${BUSY} false`, "busy is released before the failure is written");
  assert.ok(channel.startsWith("channel ") && channel.endsWith(failure.message), channel);
  assert.equal(view.refreshing(), false);
  // Released: the next press runs.
  host.runCaptured = FakeViewRunHost.prototype.runCaptured;
  host.runs.push(ran(BASIC));
  await view.press(REFRESH);
  assert.equal(host.spawns.length, 1);
});

test("during the refresh after a Build a press waits and runs its own report; Refresh waits, reveals and opens no tab", async () => {
  const host = new FakeViewRunHost();
  host.runs.push(ran(BASIC), ran(BASIC, "stderr of the press"));
  const view = new ResourceView(host);
  const release = host.hold("runCaptured");
  const refresh = view.refreshAfterBuild({ workspaceRoot: "/w", manifestRelPath: "swcraft.yaml" });
  await settle();
  assert.equal(view.refreshing(), true);
  const press = view.press(PRESS);
  const refreshPress = view.press(REFRESH);
  await settle();
  assert.equal(host.spawns.length, 1, "both wait");
  release();
  await Promise.all([refresh, press, refreshPress]);
  assert.ok(!host.events.some((event) => event.startsWith("warn ")), "neither is refused");
  assert.deepEqual(
    host.events.filter((event) => event.startsWith("spawn ")),
    [spawned(REFRESH), spawned(PRESS)],
    "Refresh starts no second run; the press runs its own, with the file",
  );
  assert.deepEqual(
    host.events.filter((event) => event.startsWith("focus ") || event.startsWith("report ")),
    [`focus ${RESOURCES_VIEW_ID}`, `focus ${RESOURCES_VIEW_ID}`, "report /w stderr of the press"],
  );
  assert.equal(view.refreshing(), false);
});

test("the command reveals, then previews the run's stderr, and only a press with a shown document does", async () => {
  const host = new FakeViewRunHost();
  host.runs.push(ran(BASIC, "the press's stderr"), exited(1), ran(OTHER_RELEASE_STDOUT));
  host.runs.push(ran(BASIC, "the refresh's stderr"));
  const view = new ResourceView(host);
  await view.press(PRESS);
  assert.deepEqual(host.events.slice(-4), [
    `context ${AVAILABLE} true`,
    `focus ${RESOURCES_VIEW_ID}`,
    "report /w the press's stderr",
    `context ${BUSY} false`,
  ]);
  await view.press(PRESS);
  await view.press(PRESS);
  await view.press(REFRESH);
  assert.equal(host.events.filter((event) => event.startsWith("report ")).length, 1);
  assert.equal(host.events.filter((event) => event.startsWith("focus ")).length, 4);
});

test("a press hands its run's stderr to the report preview as it is, a stderr with no report line too", async () => {
  // A pin mismatch: the document fills the view and the stderr carries the CLI's warning only.
  // The view hands that stderr over as it is; saying that no path was printed is
  // previewGeneratedReport's (reportRuns.test.ts), and the echo is spawnCli's.
  const host = new FakeViewRunHost();
  const stderr = "Warning: this project pins another release\n";
  host.runs.push(ran(BASIC, stderr));
  await new ResourceView(host).press(PRESS);
  assert.ok(host.events.includes(`report /w ${stderr}`));
});

test("the reveal awaits the view's when before its focus, and selects no row", async () => {
  const host = new FakeViewRunHost();
  host.runs.push(ran(BASIC));
  const view = new ResourceView(host);
  // The busy key is voided: held forever, the run still goes ahead.
  host.hold("setContext");
  const releaseAvailable = host.hold("setContext");
  const pressed = view.press(REFRESH);
  await settle();
  assert.ok(host.events.includes(spawned(REFRESH)), "the busy key is not awaited");
  assert.equal(host.events.at(-1), `context ${AVAILABLE} true`, "no focus before the when");
  releaseAvailable();
  await pressed;
  assert.deepEqual(host.events.slice(-3), [
    `context ${AVAILABLE} true`,
    `focus ${RESOURCES_VIEW_ID}`,
    `context ${BUSY} false`,
  ]);
});

test("a workspace-folder change drops a report read in another folder, never one of the folder open", async () => {
  const document = documentOf(BASIC);
  const welcome = resourceNodes(undefined, false, false);
  const host = new FakeViewRunHost();
  host.runs.push(ran(BASIC));
  const view = new ResourceView(host);
  await view.press(REFRESH);
  host.events.length = 0;
  view.foldersChanged();
  assert.deepEqual(host.events, [`context ${AVAILABLE} true`], "the folder open keeps its report");
  assert.deepEqual(view.tree(), resourceNodes(document, false, false));
  host.root = "/v";
  view.foldersChanged();
  assert.deepEqual(view.tree(), welcome);
  assert.equal(view.reportState(), undefined, "the stamp goes with the report");

  // A first run that failed belongs to its folder too.
  const failed = new FakeViewRunHost();
  failed.runs.push(exited(1));
  const failing = new ResourceView(failed);
  await failing.press(REFRESH);
  assert.deepEqual(failing.tree(), resourceNodes(undefined, false, true));
  failed.root = "/v";
  failing.foldersChanged();
  assert.deepEqual(failing.tree(), welcome);

  // A run in flight across the change brings nothing back: no document, no failure, no tab.
  const moving = new FakeViewRunHost();
  moving.runs.push(ran(BASIC, "stderr"), ran(OTHER_RELEASE_STDOUT));
  const moved = new ResourceView(moving);
  for (const stdout of [BASIC, OTHER_RELEASE_STDOUT]) {
    moving.root = "/w";
    const release = moving.hold("runCaptured");
    const pressed = moved.press(PRESS);
    await settle();
    moving.root = "/v";
    moved.foldersChanged();
    release();
    await pressed;
    assert.deepEqual(moved.tree(), welcome, stdout);
  }
  assert.ok(!moving.events.some((event) => /^(report|warn|failure) /.test(event)));
  assert.equal(moving.events.filter((event) => event.startsWith("outcome ")).length, 2);
});

test("a Resources row's click opens one preview tab, Trace Links' showPreviewTab, never a split", async () => {
  const document = documentOf(BASIC);
  const host = withProject(new FakeViewRunHost());
  host.files.set(CORE0_FILE, CORE0_TEXT);
  const view = new ResourceView(host);
  const core = nodeOpening(document, "CORE0");
  await view.open(core);
  assert.deepEqual(host.events, [
    `preview ${CORE0_FILE}:${resourceLine(CORE0_TEXT, core.lineKeys ?? [])}`,
  ]);

  // A named element the storage rule does not find warns and opens nothing.
  host.events.length = 0;
  await view.open(nodeOpening(document, "RAM0"));
  assert.deepEqual(host.events, [
    `warn ${resourceNotFoundMessage({ layer: "hardware", element: "RAM0" })}`,
  ]);

  // A finding opens at its first subject's place; a row that opens nothing does nothing.
  const over = documentOf(fixtureText("over-budget.json"));
  const finding = flatten(resourceNodes(over, false, false).nodes).find(
    (node) => node.open !== undefined && node.lineKeys === undefined,
  );
  assert.ok(finding?.open, "the fixture carries a finding");
  const project = host.project;
  assert.ok(project !== undefined);
  const place = placeSubject(
    host.refs,
    finding.open,
    host.modelRootPath ?? "",
    project.manifestPath,
    host.createReader(),
  );
  host.events.length = 0;
  await view.open(finding);
  await view.open(resourceNodes(document, false, false).nodes[0]);
  await view.open(undefined);
  assert.deepEqual(host.events, [`preview ${place.file}:${place.line}`]);
});

test("a Resources row's click reads the disk afresh: an edit between two clicks is seen", async () => {
  const host = withProject(new FakeViewRunHost());
  host.files.set(CORE0_FILE, CORE0_TEXT);
  const view = new ResourceView(host);
  const core = nodeOpening(documentOf(BASIC), "CORE0");
  const line = resourceLine(CORE0_TEXT, core.lineKeys ?? []);
  await view.open(core);
  host.files.set(CORE0_FILE, `# a comment line\n${CORE0_TEXT}`);
  await view.open(core);
  assert.deepEqual(host.events, [
    `preview ${CORE0_FILE}:${line}`,
    `preview ${CORE0_FILE}:${line + 1}`,
  ]);
  assert.equal(host.queries.get("createReader"), 2, "one reader per click");
});

test("RESOURCE_VIEW_REACH is what each public method does: which spawn, which resolve the project, which show the indicator", async () => {
  // The guards over commands.ts' commands (spawning, the run indicator, needing a project) read a
  // call on the controller from this table, so every method is driven here against it.
  const core = nodeOpening(documentOf(BASIC), "CORE0");
  const drives: Record<keyof ResourceView, (view: ResourceView) => unknown> = {
    tree: (view) => view.tree(),
    onChanged: (view) => view.onChanged(() => undefined),
    start: (view) => view.start(),
    refreshing: (view) => view.refreshing(),
    reportState: (view) => view.reportState(),
    markOutOfDate: (view) => view.markOutOfDate(1),
    updateAvailable: (view) => view.updateAvailable(),
    foldersChanged: (view) => view.foldersChanged(),
    press: (view) => view.press(PRESS),
    refreshAfterBuild: (view) =>
      view.refreshAfterBuild({ workspaceRoot: "/w", manifestRelPath: "swcraft.yaml" }),
    open: (view) => view.open(core),
  };
  for (const [method, reach] of Object.entries(RESOURCE_VIEW_REACH)) {
    const host = withProject(new FakeViewRunHost());
    host.files.set(CORE0_FILE, CORE0_TEXT);
    host.runs.push(ran(BASIC));
    await drives[method as keyof ResourceView](new ResourceView(host));
    await settle();
    assert.equal(host.spawns.length > 0, reach.spawns, `${method}: spawns`);
    assert.equal(host.queries.has("resolveProject"), reach.needsProject, `${method}: resolves`);
    // A view's one run is `runCaptured`, the run under its command's indicator.
    assert.equal(host.spawns.length > 0, reach.showsIndicator, `${method}: shows the indicator`);
  }
});

test("resourceNodeCommand: a row naming what it opens gets the open command, any other row none", () => {
  const document = documentOf(BASIC);
  const core = nodeOpening(document, "CORE0");
  const declared = readManifest().contributes?.commands?.find(
    (command) => command.command === "swcraft.resourcesOpen",
  );
  assert.ok(declared, "package.json declares the open command");
  assert.deepEqual(resourceNodeCommand(core), {
    command: declared.command,
    title: declared.title,
    arguments: [core],
  });
  const section = resourceNodes(document, false, false).nodes[0];
  assert.equal(section.open, undefined);
  assert.equal(resourceNodeCommand(section), undefined);
});
