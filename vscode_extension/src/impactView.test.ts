// The Impact view's flows (impactView.ts), driven through FakeViewRunHost: what is spawned, what
// the channel and the user are shown, which context keys are set, what is focused and opened, in
// order. The tree, the question, the run line and the reducers are impactCore's
// (impactCore.test.ts). What these tests do not reach: the host's VS Code implementation in
// commands.ts (one expression per member, the raw editor capture included) and
// reportViewsAdapter.ts's item conversion. The run indicator is inside that implementation of
// `runCaptured`, so the reach table's `showsIndicator` is read from the spawns, not from an
// indicator event.

import assert from "node:assert/strict";
import * as fs from "node:fs";
import * as path from "node:path";
import { test } from "node:test";
import { BUSY_REFUSAL } from "./busyRefusal";
import { buildImpactTreeArgv, COMMAND_IDS, SPAWNING_COMMAND_LABELS } from "./commandCore";
import {
  IMPACT_DEPENDENT_CONTEXT,
  IMPACT_LAYER_CONTEXT,
  IMPACT_ROOT_CONTEXT,
  type ImpactNode,
  impactFileNotFoundMessage,
  impactLayerLabel,
  impactNodes,
  impactQuestion,
  impactRunLine,
  NO_ELEMENT_FILE_MESSAGE,
  readImpactDocument,
} from "./impactCore";
import {
  IMPACT_VIEW_ID,
  IMPACT_VIEW_REACH,
  ImpactView,
  impactEditorOf,
  impactNodeCommand,
} from "./impactView";
import { dependentLocations, type ImpactDocument } from "./navigationCore";
import {
  BASIC_MODEL,
  diskReader,
  exited,
  FakeViewRunHost,
  flatten,
  impactFixture,
  ran,
  readManifest,
  settle,
  shippedReferences,
} from "./testSupport";
import type { EditorFacts } from "./viewRunHost";

const BUSY = "swcraft.impact.busy";
const AVAILABLE = "swcraft.impact.available";
const LOADED = "swcraft.impact.loaded";
const COMMAND_ID = COMMAND_IDS.impact;
const REFS = shippedReferences();
const IEXAMPLE = impactFixture("IExample.json");
const OTHER_RELEASE_STDOUT = JSON.stringify({ schemaVersion: 99, matched: {} });
const EXAMPLE_SWC = path.join(BASIC_MODEL, "swc", "example", "ExampleSWC.yaml");

function documentOf(text: string): ImpactDocument {
  const read = readImpactDocument(text);
  assert.ok(!("error" in read), "the fixture is a readable answer");
  return read;
}

function spawned(name: string): string {
  return `spawn ${COMMAND_ID}: ${buildImpactTreeArgv("swcraft.yaml", name).join(" ")} @ /w`;
}

function filesUnder(directory: string): string[] {
  return fs
    .readdirSync(directory, { withFileTypes: true })
    .flatMap((entry) =>
      entry.isDirectory()
        ? filesUnder(path.join(directory, entry.name))
        : [path.join(directory, entry.name)],
    );
}

/** A host on `examples/basic`: its model root, its files and the shipped references. */
function basicHost(): FakeViewRunHost {
  const host = new FakeViewRunHost();
  host.refs = REFS;
  host.modelRootPath = BASIC_MODEL;
  for (const file of filesUnder(BASIC_MODEL)) {
    host.files.set(file, fs.readFileSync(file, "utf8"));
  }
  return host;
}

/** The active editor on *file* as saved, the cursor on the line that is *line*. */
function editorOn(file: string, line: string, overrides: Partial<EditorFacts> = {}): EditorFacts {
  const text = overrides.text?.() ?? fs.readFileSync(file, "utf8");
  const index = text.split(/\r?\n/).indexOf(line);
  assert.notEqual(index, -1, `${file} holds no line '${line}'`);
  return { scheme: "file", file, text: () => text, line: index, isDirty: false, ...overrides };
}

/** The question impactQuestion asks for *editor* on `examples/basic` as saved. */
function questionOf(arg: unknown, editor: EditorFacts | undefined, lensUri?: unknown) {
  return impactQuestion(
    arg,
    { refs: REFS, modelRoot: BASIC_MODEL, reader: diskReader, editor: impactEditorOf(editor) },
    lensUri,
  );
}

function answered(outOfDate = false, failed = false) {
  return impactNodes(documentOf(IEXAMPLE), REFS, { question: "IExample", outOfDate, failed });
}

function nodeOf(contextValue: string): ImpactNode {
  const found = flatten(answered().nodes).find((node) => node.contextValue === contextValue);
  assert.ok(found, `no ${contextValue} node in the answer`);
  return found;
}

test("the Impact view's run: the whole walk as JSON, its stdout captured, the channel gets the log", async () => {
  const host = basicHost();
  const document = documentOf(IEXAMPLE);
  host.time = 100;
  host.runs.push(ran(IEXAMPLE));
  const view = new ImpactView(host);
  const release = host.hold("runCaptured");
  const asked = view.ask("IExample");
  await settle();
  // A change during the run marks the answer that run shows: the stamp is the run's start.
  view.markOutOfDate(120);
  host.time = 130;
  release();
  await asked;
  assert.deepEqual(host.events, [
    `context ${BUSY} true`,
    spawned("IExample"),
    `channel ${impactRunLine(0, document)}`,
    `outcome ${COMMAND_ID} 0`,
    `context ${LOADED} true`,
    `context ${AVAILABLE} true`,
    `focus ${IMPACT_VIEW_ID}`,
    `context ${BUSY} false`,
  ]);
  assert.deepEqual(view.tree(), answered(true));

  // A failed exit keeps the last good tree, marked failed; Refresh asks the shown question.
  host.time = 500;
  host.runs.push(exited(1), ran(OTHER_RELEASE_STDOUT));
  host.events.length = 0;
  await view.refresh();
  assert.deepEqual(host.events.slice(1, 5), [
    spawned("IExample"),
    `channel ${impactRunLine(1, undefined)}`,
    `outcome ${COMMAND_ID} 1`,
    `context ${LOADED} true`,
  ]);
  assert.deepEqual(view.tree(), answered(true, true), "a failed run never takes the stamp");

  // A document the view cannot read is a failure the user is told, in the parser's words.
  host.events.length = 0;
  await view.refresh();
  const refusal = readImpactDocument(OTHER_RELEASE_STDOUT);
  const line = impactRunLine(0, refusal);
  assert.deepEqual(host.events.slice(1, 6), [
    spawned("IExample"),
    `channel ${line}`,
    `failure ${COMMAND_ID} ${line}`,
    `warn ${line}`,
    `context ${LOADED} true`,
  ]);
  assert.deepEqual(view.tree(), answered(true, true));
  // The stdout is the view's alone: no event carries it.
  assert.ok(host.events.every((event) => !event.includes(IEXAMPLE)));

  // Refresh with nothing asked runs nothing.
  const fresh = basicHost();
  await new ImpactView(fresh).refresh();
  assert.deepEqual(fresh.events, []);
});

test("the Impact view's questions are refused while one runs, the shared busy refusal", async () => {
  const host = basicHost();
  host.runs.push(ran(IEXAMPLE), ran(IEXAMPLE));
  const view = new ImpactView(host);
  await view.ask("IExample");
  // Refresh holds the view: a new question and a second Refresh are refused.
  const release = host.hold("runCaptured");
  const first = view.refresh();
  await settle();
  await view.ask("ExampleSWC");
  await view.refresh();
  assert.deepEqual(host.events.slice(-2), [`warn ${BUSY_REFUSAL}`, `warn ${BUSY_REFUSAL}`]);
  release();
  await first;
  assert.equal(host.spawns.length, 2);
  assert.equal(host.events.at(-1), `context ${BUSY} false`, "busy is released when the run ends");
  assert.equal(SPAWNING_COMMAND_LABELS["swcraft.impact"], "Impact");
  assert.equal(SPAWNING_COMMAND_LABELS["swcraft.impactRefresh"], "Impact");
});

test("the Impact question is the active editor's, through impactQuestion, or a message and no run", async () => {
  // No editor, or a document that is no file: the message, no run, no focus.
  for (const editor of [undefined, editorOn(EXAMPLE_SWC, "name: ExampleSWC", { scheme: "git" })]) {
    const host = basicHost();
    host.editor = editor;
    await new ImpactView(host).ask();
    assert.deepEqual(host.events, [
      `context ${BUSY} true`,
      `inform ${NO_ELEMENT_FILE_MESSAGE}`,
      `context ${BUSY} false`,
    ]);
  }

  // The line under the primary cursor names the element asked.
  const host = basicHost();
  host.editor = editorOn(EXAMPLE_SWC, "    interface: IExample");
  assert.deepEqual(questionOf(undefined, host.editor), { name: "IExample" });
  host.runs.push(ran(IEXAMPLE));
  await new ImpactView(host).ask();
  assert.deepEqual(
    host.events.filter((event) => /^(spawn|focus) /.test(event)),
    [spawned("IExample"), `focus ${IMPACT_VIEW_ID}`],
  );

  // The live text and the dirty flag reach the question: an unsaved rename is "save first".
  const saved = fs.readFileSync(EXAMPLE_SWC, "utf8");
  const dirty = editorOn(EXAMPLE_SWC, "name: Renamed", {
    text: () => saved.replace("name: ExampleSWC", "name: Renamed"),
    isDirty: true,
  });
  const expected = questionOf(undefined, dirty);
  assert.ok("message" in expected, "the saved file declares another name");
  const renamed = basicHost();
  renamed.editor = dirty;
  await new ImpactView(renamed).ask();
  assert.deepEqual(renamed.events.slice(1, 2), [`inform ${expected.message}`]);
  assert.equal(renamed.spawns.length, 0);
});

test("a question and its refresh each resolve the project once, and the question and the run read it", async () => {
  // The question is read against the manifest's model root; re-resolving for the run could ask
  // project B about a name read in project A, and `impact` answers an unknown name with exit 0.
  const host = basicHost();
  host.root = "/p";
  host.project = {
    workspaceRoot: "/p",
    manifestPath: path.join("/p", "sub", "swcraft.yaml"),
    manifestRelPath: "sub/swcraft.yaml",
  };
  const read: string[] = [];
  host.resolveModelRoot = (manifestPath) => {
    read.push(manifestPath);
    return BASIC_MODEL;
  };
  host.runs.push(ran(IEXAMPLE), ran(IEXAMPLE));
  const view = new ImpactView(host);
  await view.ask("IExample");
  await view.refresh();
  assert.equal(host.queries.get("resolveProject"), 2, "once per command");
  assert.deepEqual(read, [host.project.manifestPath, host.project.manifestPath]);
  const run = {
    commandId: COMMAND_ID,
    argv: buildImpactTreeArgv("sub/swcraft.yaml", "IExample"),
    cwd: "/p",
  };
  assert.deepEqual(host.spawns, [run, run]);
});

test("the lens's name and its document reach impactQuestion through ask; a dependent row asks its name", async () => {
  const lensUri = { scheme: "file", fsPath: EXAMPLE_SWC };
  // The lens drew an unsaved rename: the saved file does not declare it, so "save first".
  const expected = questionOf("Renamed", undefined, lensUri);
  assert.ok("message" in expected);
  const host = basicHost();
  host.runs.push(ran(IEXAMPLE), ran(IEXAMPLE));
  const view = new ImpactView(host);
  await view.ask("Renamed", lensUri);
  assert.deepEqual(host.events.slice(1, 2), [`inform ${expected.message}`]);
  await view.ask("ExampleSWC", lensUri);
  const row = nodeOf(IMPACT_DEPENDENT_CONTEXT);
  assert.ok(row.element !== undefined);
  await view.ask(row);
  assert.deepEqual(
    host.events.filter((event) => event.startsWith("spawn ")),
    [spawned("ExampleSWC"), spawned(row.element.name)],
  );
});

test("an Impact row's click opens one preview tab at dependentLocations' first place, never a split", async () => {
  // Opening the tab is the host's showPreviewTab, reportViewsAdapter.ts's: the active group's
  // preview tab, never a split.
  const host = basicHost();
  const view = new ImpactView(host);
  const placeOf = (node: ImpactNode): string => {
    assert.ok(node.element !== undefined);
    const [place] = dependentLocations(
      REFS,
      { layer: node.element.token, name: node.element.name },
      node.rootLayer ?? "",
      node.rootName,
      BASIC_MODEL,
      diskReader,
    );
    assert.ok(place !== undefined);
    return `preview ${place.file}:${place.line}`;
  };
  const row = nodeOf(IMPACT_DEPENDENT_CONTEXT);
  const root = nodeOf(IMPACT_ROOT_CONTEXT);
  await view.open(row);
  await view.open(root);
  // A layer node and anything that is no node open nothing.
  await view.open(nodeOf(IMPACT_LAYER_CONTEXT));
  await view.open(undefined);
  assert.deepEqual(host.events, [placeOf(row), placeOf(root)]);
  assert.equal(host.queries.get("references"), 2, "the shipped table while none is held");

  // A file not found is a warning naming the element.
  assert.ok(row.element !== undefined);
  const missing = { ...row, element: { token: row.element.token, name: "Missing" } };
  host.events.length = 0;
  await view.open(missing);
  assert.deepEqual(host.events, [
    `warn ${impactFileNotFoundMessage(impactLayerLabel(REFS, row.element.token), "Missing")}`,
  ]);

  // Once an answer is held, its table is the one the click reads.
  host.runs.push(ran(IEXAMPLE));
  await view.ask("IExample");
  const before = host.queries.get("references");
  await view.open(row);
  assert.equal(host.queries.get("references"), before);
});

test("an Impact row's click reads the disk afresh: an edit between two clicks is seen", async () => {
  const host = basicHost();
  const view = new ImpactView(host);
  const row = nodeOf(IMPACT_DEPENDENT_CONTEXT);
  await view.open(row);
  const [first] = host.events;
  const file = first.slice("preview ".length, first.lastIndexOf(":"));
  const line = Number(first.slice(first.lastIndexOf(":") + 1));
  host.files.set(file, `# a comment line\n${host.files.get(file) ?? ""}`);
  await view.open(row);
  assert.deepEqual(host.events, [first, `preview ${file}:${line + 1}`]);
  assert.equal(host.queries.get("createReader"), 2, "one reader per click");
});

test("the Impact view: its out of date is the model watch's stamp, read through isOutOfDate", async () => {
  const host = basicHost();
  host.time = 100;
  host.runs.push(ran(IEXAMPLE));
  const view = new ImpactView(host);
  let redraws = 0;
  view.onChanged(() => {
    redraws += 1;
  });
  // Before any answer a change marks nothing.
  view.markOutOfDate(10);
  assert.equal(redraws, 0);
  await view.ask("IExample");
  assert.deepEqual(view.tree(), answered(false));
  host.events.length = 0;
  view.markOutOfDate(50);
  assert.deepEqual(host.events, [], "a change before the run's start is in it");
  view.markOutOfDate(150);
  // No Model item and no badge count: the view redraws itself alone.
  assert.deepEqual(host.events, [`context ${LOADED} true`]);
  assert.deepEqual(view.tree(), answered(true));
  view.markOutOfDate(140);
  assert.deepEqual(host.events, [`context ${LOADED} true`], "an older stamp moves nothing");
  assert.equal(redraws, 2, "the answer and the mark");
});

test("the Impact view: available with a project, the folder rules", async () => {
  // Its first state: not busy, its `when` the project's detection, nothing loaded.
  for (const detected of [true, false]) {
    const host = basicHost();
    host.detected = detected;
    new ImpactView(host).start();
    assert.deepEqual(host.events, [
      `context ${BUSY} false`,
      `context ${AVAILABLE} ${detected}`,
      `context ${LOADED} false`,
    ]);
  }
  const welcome = impactNodes(undefined, REFS, { outOfDate: false, failed: false });

  // A folder change keeps the answer of the folder open, drops another folder's.
  const host = basicHost();
  host.runs.push(ran(IEXAMPLE), exited(1));
  const view = new ImpactView(host);
  await view.ask("IExample");
  host.events.length = 0;
  view.foldersChanged();
  assert.deepEqual(host.events, [`context ${AVAILABLE} true`]);
  assert.deepEqual(view.tree(), answered());
  host.root = "/v";
  view.foldersChanged();
  assert.deepEqual(view.tree(), welcome);
  assert.equal(host.events.at(-1), `context ${LOADED} false`);

  // A failed first question belongs to its folder too.
  host.root = "/w";
  await view.ask("IExample");
  assert.notDeepEqual(view.tree(), welcome);
  host.root = "/v";
  view.foldersChanged();
  assert.deepEqual(view.tree(), welcome);

  // A run in flight across the change is shown nowhere and not revealed; its outcome is recorded.
  const moving = basicHost();
  moving.runs.push(ran(IEXAMPLE));
  const moved = new ImpactView(moving);
  const release = moving.hold("runCaptured");
  const asked = moved.ask("IExample");
  await settle();
  moving.root = "/v";
  moved.foldersChanged();
  release();
  await asked;
  assert.deepEqual(moved.tree(), { description: "", nodes: [] });
  assert.ok(!moving.events.some((event) => /^(focus|warn|failure) /.test(event)));
  assert.equal(moving.events.filter((event) => event.startsWith("outcome ")).length, 1);
});

test("the Impact view's reveal awaits its when before the focus", async () => {
  const host = basicHost();
  host.runs.push(ran(IEXAMPLE));
  const view = new ImpactView(host);
  // The busy and loaded keys are voided: held forever, the flow still goes ahead.
  host.hold("setContext");
  host.hold("setContext");
  const releaseAvailable = host.hold("setContext");
  const asked = view.ask("IExample");
  await settle();
  assert.equal(host.events.at(-1), `context ${AVAILABLE} true`, "no focus before the when");
  releaseAvailable();
  await asked;
  assert.deepEqual(host.events.slice(-3), [
    `context ${AVAILABLE} true`,
    `focus ${IMPACT_VIEW_ID}`,
    `context ${BUSY} false`,
  ]);
});

test("IMPACT_VIEW_REACH is what each public method does: which spawn, which resolve the project, which show the indicator", async () => {
  // The guards over commands.ts' commands (spawning, the run indicator, needing a project) read a
  // call on the controller from this table, so every method is driven here against it; Refresh
  // after a question, since with none shown it asks nothing.
  const drives: Record<
    keyof ImpactView,
    { before?: (view: ImpactView) => Promise<void>; call: (view: ImpactView) => unknown }
  > = {
    tree: { call: (view) => view.tree() },
    onChanged: { call: (view) => view.onChanged(() => undefined) },
    start: { call: (view) => view.start() },
    markOutOfDate: { call: (view) => view.markOutOfDate(1) },
    updateAvailable: { call: (view) => view.updateAvailable() },
    foldersChanged: { call: (view) => view.foldersChanged() },
    ask: { call: (view) => view.ask("IExample") },
    refresh: { before: (view) => view.ask("IExample"), call: (view) => view.refresh() },
    open: { call: (view) => view.open(nodeOf(IMPACT_DEPENDENT_CONTEXT)) },
  };
  for (const [method, reach] of Object.entries(IMPACT_VIEW_REACH)) {
    const host = basicHost();
    host.runs.push(ran(IEXAMPLE), ran(IEXAMPLE));
    const view = new ImpactView(host);
    const drive = drives[method as keyof ImpactView];
    await drive.before?.(view);
    const spawnsBefore = host.spawns.length;
    host.queries.delete("resolveProject");
    await drive.call(view);
    await settle();
    assert.equal(host.spawns.length > spawnsBefore, reach.spawns, `${method}: spawns`);
    assert.equal(host.queries.has("resolveProject"), reach.needsProject, `${method}: resolves`);
    // A view's one run is `runCaptured`, the run under its command's indicator.
    assert.equal(
      host.spawns.length > spawnsBefore,
      reach.showsIndicator,
      `${method}: shows the indicator`,
    );
  }
});

test("impactNodeCommand: a root and a dependent row open their element, a layer node nothing", () => {
  const declared = readManifest().contributes?.commands?.find(
    (command) => command.command === "swcraft.impactOpen",
  );
  assert.ok(declared, "package.json declares the open command");
  for (const node of [nodeOf(IMPACT_ROOT_CONTEXT), nodeOf(IMPACT_DEPENDENT_CONTEXT)]) {
    assert.deepEqual(impactNodeCommand(node), {
      command: declared.command,
      title: declared.title,
      arguments: [node],
    });
  }
  assert.equal(impactNodeCommand(nodeOf(IMPACT_LAYER_CONTEXT)), undefined);
});

test("impactEditorOf: no editor and a document that is no file are none, its text unread; a file keeps its live facts", () => {
  assert.equal(impactEditorOf(undefined), undefined);
  const facts: EditorFacts = {
    scheme: "file",
    file: EXAMPLE_SWC,
    text: () => "name: Live\n",
    line: 3,
    isDirty: true,
  };
  const unread = {
    ...facts,
    scheme: "untitled",
    text: () => assert.fail("a document that is no file is never read"),
  };
  assert.equal(impactEditorOf(unread), undefined);
  assert.deepEqual(impactEditorOf(facts), {
    file: EXAMPLE_SWC,
    text: "name: Live\n",
    line: 3,
    isDirty: true,
  });
});
