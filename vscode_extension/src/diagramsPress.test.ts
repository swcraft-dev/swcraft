// The Diagrams press and Show in Diagram driven through a recording fake host over a temporary
// copy of `examples/basic`: the refusals and their order, the direct open and its conditions,
// the one queued generation under the run indicator, the record, the open, the one status and
// the notification of every ending; the element Show in Diagram reads, the view it chooses and
// the reveal it asks for; the element under the cursor and a model file's line.
//
// What these do not reach: the host's VS Code implementation in commands.ts (one expression per
// member: which channel, which queue, which spawn, which quick pick, which notice), the tab
// itself (diagramsTabPanel.test.ts) and `openModelFileAt`'s conversion into a VS Code editor.

import assert from "node:assert/strict";
import * as fs from "node:fs";
import * as path from "node:path";
import { after, test } from "node:test";

import {
  buildGenerateDiagramsArgv,
  DIAGRAMS_PROGRESS_TEXT,
  mapExitCodeToOutcome,
  outcomeMessage,
  toolchainRunningRefusal,
} from "./commandCore";
import { DIAGRAMS_INDEX_FILENAME, reportDiagramsPress } from "./diagrams";
import {
  DIAGRAMS_PRESS_REACH,
  DiagramsPress,
  diagramElementOf,
  modelFileLine,
} from "./diagramsPress";
import {
  noDiagramsLine,
  notOnAnyDiagramLine,
  pickPlaceholder,
  revealName,
  SHOW_IN_DIAGRAM_NO_ELEMENT_LINE,
  SHOW_IN_DIAGRAM_NO_MODEL_ROOT_LINE,
} from "./diagramsTab";
import { helpTopicForRun, PIN_REFUSAL_PREFIX } from "./helpLinks";
import { resolveViewsRoot } from "./project";
import {
  type DiagramsProject,
  diagramsProject,
  exited,
  FakeDiagramsPressHost,
  settle,
  shippedReferences,
} from "./testSupport";
import type { EditorFacts } from "./viewRunHost";

const DIAGRAMS = "swcraft.diagrams";
const REFS = shippedReferences();
/** A view `examples/basic`'s goldens hold, and the elements it draws. */
const VIEW = "ibd-Root";
const SWC = "swc/example/ExampleSWC.yaml";
const CONSUMER = "swc/example/ExampleConsumerSWC.yaml";

const projects: DiagramsProject[] = [];
after(() => {
  for (const project of projects) {
    fs.rmSync(project.root, { recursive: true, force: true });
  }
});

/** A copy of `examples/basic` (with its golden views when *views*), removed after the file. */
function project(options: { views?: boolean; manifest?: string } = {}): DiagramsProject {
  const made = diagramsProject(options);
  projects.push(made);
  return made;
}

function pressOf(made: DiagramsProject) {
  const host = new FakeDiagramsPressHost(made.resolved);
  host.root = made.modelRoot;
  host.refs = REFS;
  return { host, press: new DiagramsPress(host) };
}

/** The events of a full press up to its open: the channel, the stamp, the queued generation. */
function generationEvents(host: FakeDiagramsPressHost, made: DiagramsProject): string[] {
  return [
    "channel shown",
    `stamp ${host.clock}`,
    `indicator ${DIAGRAMS} ${DIAGRAMS_PROGRESS_TEXT}`,
    "queue",
    `spawn ${host.executablePath} ${buildGenerateDiagramsArgv("swcraft.yaml").join(" ")} @ ${made.root}`,
    "queue end",
    `indicator end ${DIAGRAMS}`,
  ];
}

function statuses(host: FakeDiagramsPressHost): string[] {
  return host.events.filter((event) => event.startsWith("status "));
}

/** The editor facts of *file* under *made*'s model, its text read now, the cursor on *line*. */
function editorOn(made: DiagramsProject, file: string, line = 0): EditorFacts {
  const full = path.join(made.modelRoot, ...file.split("/"));
  return {
    scheme: "file",
    file: full,
    text: () => fs.readFileSync(full, "utf8"),
    line,
    isDirty: false,
  };
}

/** The 0-based line of *needle* in *made*'s model file *file*. */
function lineOf(made: DiagramsProject, file: string, needle: string): number {
  const lines = fs.readFileSync(path.join(made.modelRoot, ...file.split("/")), "utf8").split("\n");
  const at = lines.findIndex((line) => line.includes(needle));
  assert.notEqual(at, -1, `${file} holds ${needle}`);
  return at;
}

// --- the refusals --------------------------------------------------------------------

test("a press refuses while a toolchain run is in flight, before it resolves views_root, and queues nothing", async () => {
  // views_root inside model_root is refused too, so a press that resolved it first would say so.
  const made = project({ manifest: "name: p\nmodel_root: model\nviews_root: model/views\n" });
  const { host, press } = pressOf(made);
  host.inFlight = true;
  const refusal = toolchainRunningRefusal("Diagrams");
  await press.press();
  assert.deepEqual(host.events, [
    "refresh lenses",
    `status ${DIAGRAMS} failure :: ${refusal}`,
    `notify error undefined :: ${refusal}`,
  ]);
});

test("a refused views_root records its reason and generates nothing", async () => {
  const made = project({ manifest: "name: p\nmodel_root: model\nviews_root: model/views\n" });
  const { host, press } = pressOf(made);
  const views = resolveViewsRoot(made.resolved.manifestPath);
  assert.equal(views.ok, false);
  const reason = views.ok ? "" : views.reason;
  await press.press({ view: VIEW });
  assert.deepEqual(host.events, [
    "refresh lenses",
    `status ${DIAGRAMS} failure :: ${reason}`,
    `notify error undefined :: ${reason}`,
  ]);
});

test("a press with no project ends silently: resolveManifestOrNotify said why", async () => {
  const host = new FakeDiagramsPressHost(undefined);
  await new DiagramsPress(host).press();
  assert.deepEqual(host.events, []);
});

// --- the generation ------------------------------------------------------------------

test("the generation: the channel shown, the stamp before the queue, the spawn inside the queued task under the indicator, the record, then the index opened", async () => {
  const made = project({ views: true });
  const { host, press } = pressOf(made);
  await press.press();
  assert.deepEqual(host.events, [
    ...generationEvents(host, made),
    `record views ${made.root} ${host.clock}`,
    `tab show ${made.viewsRoot} index generated`,
    "refresh lenses",
    `status ${DIAGRAMS} success`,
  ]);
});

test("the press's spawn waits its turn in the views_root queue; the open happens outside it", async () => {
  const made = project({ views: true });
  const { host, press } = pressOf(made);
  let releaseBuild = (): void => {};
  const build = host.queue.run(
    () =>
      new Promise<void>((resolve) => {
        releaseBuild = resolve;
      }),
  );
  const pressed = press.press();
  await settle();
  assert.equal(host.events.at(-1), "queue", "the press queued its generation behind the Build");
  assert.equal(
    host.events.some((event) => event.startsWith("spawn ")),
    false,
    "and spawns nothing until the Build is done",
  );
  releaseBuild();
  await Promise.all([build, pressed]);
  const events = host.events;
  assert.equal(events.filter((event) => event.startsWith("spawn ")).length, 1, "one spawn");
  assert.ok(events.indexOf("queue end") < events.findIndex((e) => e.startsWith("tab show ")));
});

test("a refused generation forgets the in-window record, then reports with the run's help topic", async () => {
  const made = project({ views: true });
  const { host, press } = pressOf(made);
  // A pin refusal: the one run whose notification offers Learn more.
  host.run = exited(2, { stderr: `${PIN_REFUSAL_PREFIX} 9.9.9, but 1.0.0 is installed\n` });
  assert.equal(helpTopicForRun(host.run), "pin");
  const message = outcomeMessage("Diagrams", mapExitCodeToOutcome(2));
  assert.ok(message !== undefined);
  await press.press({ view: VIEW });
  assert.deepEqual(host.events, [
    ...generationEvents(host, made),
    `forget views ${made.root}`,
    "refresh lenses",
    `status ${DIAGRAMS} failure :: ${message}`,
    `notify warning ${helpTopicForRun(host.run)} :: ${message}`,
  ]);
});

test("a successful generation opens the requested page when it wrote it, else the index with a line saying why", async () => {
  const made = project({ views: true });
  const { host, press } = pressOf(made);
  await press.press({ view: VIEW });
  assert.deepEqual(host.events.slice(-4), [
    `record views ${made.root} ${host.clock}`,
    `tab show ${made.viewsRoot} ${VIEW} generated`,
    "refresh lenses",
    `status ${DIAGRAMS} success`,
  ]);

  const gone = pressOf(made);
  gone.host.onSpawn = () => fs.rmSync(path.join(made.viewsRoot, `${VIEW}.html`));
  await gone.press.press({ view: VIEW });
  const notification = reportDiagramsPress({
    kind: "opened",
    view: { id: VIEW, found: false },
  }).notification;
  assert.equal(notification?.severity, "information");
  assert.deepEqual(gone.host.events.slice(-4), [
    `tab show ${made.viewsRoot} index generated`,
    "refresh lenses",
    `status ${DIAGRAMS} success`,
    `inform ${notification?.message}`,
  ]);
});

test("a page the tab refuses ends the press as a failure carrying the tab's line, and no notification", async () => {
  const made = project({ views: true });
  const { host, press } = pressOf(made);
  host.showAnswer = { kind: "refused", line: "the tab's line" };
  await press.press();
  assert.deepEqual(host.events.slice(-2), [
    "refresh lenses",
    `status ${DIAGRAMS} failure :: the tab's line`,
  ]);
});

// --- the lens's argument and the direct open -----------------------------------------

test("the direct open: a listed page, no regenerate, the artifacts on disk, no queued write and the tracker's yes; no indicator, channel or record", async () => {
  const made = project({ views: true });
  const { host, press } = pressOf(made);
  host.direct = true;
  await press.press({ view: VIEW });
  assert.deepEqual(host.events, [
    `tab show ${made.viewsRoot} ${VIEW}`,
    "refresh lenses",
    `status ${DIAGRAMS} success`,
  ]);
  assert.equal(host.queries.get(`artifactsOnDisk ${made.root}`), 1);
  assert.equal(
    host.queries.get(`opensDirectly views ${made.root} ${JSON.stringify(host.onDisk)}`),
    1,
    "the record is asked about the views of this folder, with what is on disk",
  );
});

test("the direct open probes no index file: a listed page opens with index.html gone", async () => {
  const made = project({ views: true });
  fs.rmSync(path.join(made.viewsRoot, DIAGRAMS_INDEX_FILENAME));
  const { host, press } = pressOf(made);
  host.direct = true;
  await press.press({ view: VIEW });
  assert.deepEqual(host.events, [
    `tab show ${made.viewsRoot} ${VIEW}`,
    "refresh lenses",
    `status ${DIAGRAMS} success`,
  ]);
});

test("each condition of the direct open, unmet, runs the full press", async () => {
  const made = project({ views: true });
  const unmet: Array<[string, (host: FakeDiagramsPressHost) => void, unknown, boolean]> = [
    ["the tab's Generate", () => undefined, { view: VIEW }, true],
    ["no lens argument", () => undefined, undefined, false],
    ["a page that is not listed", () => undefined, { view: "Nowhere" }, false],
    ["a page of no view id's shape", () => undefined, { view: "../ibd-Root" }, false],
    ["no artifacts on disk", (host) => (host.onDisk = undefined), { view: VIEW }, false],
    ["a views_root write queued", (host) => (host.busy = true), { view: VIEW }, false],
    ["the tracker's no", (host) => (host.direct = false), { view: VIEW }, false],
    ["no tracker", (host) => (host.hasTracker = false), { view: VIEW }, false],
  ];
  for (const [why, arrange, arg, regenerate] of unmet) {
    const { host, press } = pressOf(made);
    host.direct = true;
    arrange(host);
    await press.press(arg, { regenerate });
    assert.equal(
      host.events.filter((event) => event.startsWith("spawn ")).length,
      1,
      `${why}: the press generates`,
    );
  }
});

test("the lens's argument is decoded against the listing: the record is asked only for a listed page", async () => {
  const made = project({ views: true });
  for (const arg of [undefined, { view: "Nowhere" }, { view: "../ibd-Root" }, "ibd-Root"]) {
    const { host, press } = pressOf(made);
    host.direct = true;
    await press.press(arg);
    assert.equal(
      [...host.queries.keys()].some((key) => key.startsWith("artifactsOnDisk ")),
      false,
      `${JSON.stringify(arg)}: nothing on disk is asked`,
    );
    assert.ok(host.events.includes(`tab show ${made.viewsRoot} index generated`));
  }
  // Generate asks by the shape alone: a page removed under the tab is shown once generated.
  const { host, press } = pressOf(made);
  fs.rmSync(path.join(made.viewsRoot, "nesting.html"));
  host.onSpawn = () => fs.writeFileSync(path.join(made.viewsRoot, "nesting.html"), "", "utf8");
  await press.press({ view: "nesting" }, { regenerate: true });
  assert.ok(host.events.includes(`tab show ${made.viewsRoot} nesting generated`));
});

test("every path past the manifest records one swcraft.diagrams status and refreshes the lenses once", async () => {
  const refused = project({ manifest: "name: p\nmodel_root: model\nviews_root: model/views\n" });
  const made = project({ views: true });
  const paths: Array<[string, DiagramsProject, (host: FakeDiagramsPressHost) => void, unknown]> = [
    ["a toolchain run", made, (host) => (host.inFlight = true), undefined],
    ["a refused views_root", refused, () => undefined, undefined],
    ["the direct open", made, (host) => (host.direct = true), { view: VIEW }],
    ["a refused generation", made, (host) => (host.run = exited(1)), undefined],
    ["a refused page", made, (host) => (host.showAnswer = { kind: "refused", line: "x" }), {}],
    ["the index", made, () => undefined, undefined],
  ];
  for (const [why, where, arrange, arg] of paths) {
    const { host, press } = pressOf(where);
    arrange(host);
    await press.press(arg);
    assert.equal(statuses(host).length, 1, `${why}: one status`);
    assert.ok(statuses(host)[0].startsWith(`status ${DIAGRAMS} `), why);
    assert.equal(host.events.filter((event) => event === "refresh lenses").length, 1, why);
  }
});

test("a refusal's error carries no help topic, and the information is shown by the press, never through notifyWithHelp", async () => {
  const made = project({ views: true });
  const refusedViews = project({
    manifest: "name: p\nmodel_root: model\nviews_root: model/views\n",
  });
  const toolchain = pressOf(made);
  toolchain.host.inFlight = true;
  await toolchain.press.press();
  const views = pressOf(refusedViews);
  await views.press.press();
  for (const host of [toolchain.host, views.host]) {
    const notices = host.events.filter((event) => /^(notify|inform) /.test(event));
    assert.equal(notices.length, 1);
    assert.match(notices[0], /^notify error undefined :: /);
  }
  const gone = pressOf(made);
  gone.host.onSpawn = () => fs.rmSync(path.join(made.viewsRoot, "nesting.html"), { force: true });
  await gone.press.press({ view: "nesting" });
  assert.equal(
    gone.host.events.filter((event) => event.startsWith("notify ")).length,
    0,
    "the information is shown by the press itself",
  );
  assert.equal(gone.host.events.filter((event) => event.startsWith("inform ")).length, 1);
});

// --- Show in Diagram ------------------------------------------------------------------

test("Show in Diagram: each refusal is one notice; the missing manifest and a dismissed pick are the only silent ends", async () => {
  const made = project({ views: true });
  const refused = project({ manifest: "name: p\nmodel_root: model\nviews_root: model/views\n" });
  const bare = project();
  const reason = (() => {
    const views = resolveViewsRoot(refused.resolved.manifestPath);
    return views.ok ? "" : views.reason;
  })();

  const none = new FakeDiagramsPressHost(undefined);
  await new DiagramsPress(none).showInDiagram();
  assert.deepEqual(none.events, [], "no project: resolveManifestOrNotify said why");

  const cases: Array<
    [string, DiagramsProject, (host: FakeDiagramsPressHost) => void, unknown, string]
  > = [
    ["a refused views_root", refused, () => undefined, undefined, `warn ${reason}`],
    [
      "no model_root",
      made,
      (host) => (host.root = undefined),
      undefined,
      `warn ${SHOW_IN_DIAGRAM_NO_MODEL_ROOT_LINE}`,
    ],
    ["no element", made, () => undefined, undefined, `inform ${SHOW_IN_DIAGRAM_NO_ELEMENT_LINE}`],
    [
      "no index",
      bare,
      () => undefined,
      { file: SWC, name: "ExampleSWC" },
      `offer ${noDiagramsLine("ExampleSWC")}`,
    ],
    [
      "an element no view draws",
      made,
      () => undefined,
      { file: "interfaces/IExample.yaml", name: "IExample" },
      `offer ${notOnAnyDiagramLine("IExample")}`,
    ],
  ];
  for (const [why, where, arrange, arg, event] of cases) {
    const { host, press } = pressOf(where);
    arrange(host);
    await press.showInDiagram(arg);
    assert.deepEqual(host.events, [event], why);
  }

  const dismissed = pressOf(made);
  await dismissed.press.showInDiagram({ file: SWC, name: "ExampleSWC" });
  assert.equal(dismissed.host.events.length, 1, "a dismissed pick shows nothing more");
  assert.match(dismissed.host.events[0], /^pick /);
});

test("Show in Diagram: the lens's element, one view drawing it, reveals it there", async () => {
  const made = project({ views: true });
  const { host, press } = pressOf(made);
  await press.showInDiagram({ file: "connectors/Example_to_Consumer.yaml", name: "Link" });
  assert.deepEqual(host.events, [
    `tab show ${made.viewsRoot} ${VIEW} reveal connectors/Example_to_Consumer.yaml null Link`,
  ]);
  assert.equal(host.queries.has("activeEditor"), false, "a lens's element reads no editor");
});

test("Show in Diagram: several views ask a pick of the index's headings, or the one the tab shows", async () => {
  const made = project({ views: true });
  const picked = pressOf(made);
  picked.host.picked = 1;
  await picked.press.showInDiagram({ file: CONSUMER, name: "ExampleConsumerSWC" });
  const pick = picked.host.events[0];
  assert.ok(pick.endsWith(` :: ${pickPlaceholder("ExampleConsumerSWC", 5)}`), pick);
  const second = pick.slice("pick ".length).split(" :: ")[0].split(",")[1];
  assert.deepEqual(picked.host.events.slice(1), [
    `tab show ${made.viewsRoot} ${second} reveal ${CONSUMER} null ExampleConsumerSWC`,
  ]);

  const shown = pressOf(made);
  shown.host.shownView = "nesting";
  await shown.press.showInDiagram({ file: CONSUMER, name: "ExampleConsumerSWC" });
  assert.deepEqual(shown.host.events, [
    `tab show ${made.viewsRoot} nesting reveal ${CONSUMER} null ExampleConsumerSWC`,
  ]);
  assert.equal(shown.host.queries.get(`shownViewIn ${made.viewsRoot}`), 1);
});

test("Show in Diagram: the active editor's element, with the member at the cursor", async () => {
  const made = project({ views: true });
  const { host, press } = pressOf(made);
  host.editor = editorOn(made, SWC, lineOf(made, SWC, "- name: pOut"));
  await press.showInDiagram();
  assert.deepEqual(host.events, [
    `tab show ${made.viewsRoot} ${VIEW} reveal ${SWC} ports/pOut ${revealName("ExampleSWC", "ports/pOut")}`,
  ]);
});

test("diagramElementOf: no editor, another scheme, a file in no layer or no table answer nothing; else the root's name or the stem", () => {
  const made = project();
  assert.equal(diagramElementOf(undefined, made.modelRoot, REFS), undefined);
  assert.equal(
    diagramElementOf({ ...editorOn(made, SWC), scheme: "untitled" }, made.modelRoot, REFS),
    undefined,
  );
  assert.equal(diagramElementOf(editorOn(made, SWC), made.modelRoot, undefined), undefined);
  const outside = path.join(made.root, "notes.yaml");
  fs.writeFileSync(outside, "name: Notes\n", "utf8");
  assert.equal(
    diagramElementOf(
      { scheme: "file", file: outside, text: () => "name: Notes\n", line: 0, isDirty: false },
      made.modelRoot,
      REFS,
    ),
    undefined,
  );
  assert.deepEqual(diagramElementOf(editorOn(made, SWC), made.modelRoot, REFS), {
    documentPath: path.join(made.modelRoot, "swc", "example", "ExampleSWC.yaml"),
    name: "ExampleSWC",
    member: null,
  });
  const renamed = { ...editorOn(made, SWC), text: () => "name: Renamed\n" };
  assert.equal(diagramElementOf(renamed, made.modelRoot, REFS)?.name, "Renamed", "the root's name");
  const empty = { ...editorOn(made, SWC), text: () => "" };
  assert.equal(diagramElementOf(empty, made.modelRoot, REFS)?.name, "ExampleSWC", "the stem");
});

test("modelFileLine: a member's line, the identity line for none or an unknown member, line 0 with no table", () => {
  const made = project();
  const text = fs.readFileSync(
    path.join(made.modelRoot, "swc", "example", "ExampleSWC.yaml"),
    "utf8",
  );
  const target = { storageName: SWC, modelRoot: made.modelRoot };
  const identity = lineOf(made, SWC, "name: ExampleSWC");
  assert.equal(
    modelFileLine(REFS, { ...target, member: "ports/pOut" }, text),
    lineOf(made, SWC, "- name: pOut"),
  );
  assert.equal(modelFileLine(REFS, { ...target, member: null }, text), identity);
  assert.equal(modelFileLine(REFS, { ...target, member: "ports/nope" }, text), identity);
  assert.equal(modelFileLine(undefined, { ...target, member: "ports/pOut" }, text), 0);
  assert.equal(
    modelFileLine(
      REFS,
      { storageName: "notes.yaml", modelRoot: made.modelRoot, member: null },
      text,
    ),
    0,
    "a file in no layer",
  );
});

// --- the instance ----------------------------------------------------------------------

test("a method taken off the instance keeps it", async () => {
  const made = project({ views: true });
  const { host, press } = pressOf(made);
  const { press: pressed, showInDiagram } = press;
  await pressed();
  await showInDiagram({ file: "connectors/Example_to_Consumer.yaml", name: "Link" });
  assert.equal(statuses(host).length, 1);
  assert.equal(host.events.filter((event) => event.startsWith("tab show ")).length, 2);
});

test("DIAGRAMS_PRESS_REACH is what each public method does: which spawn, which resolve the project, which show the indicator", async () => {
  // The guards over commands.ts' commands (spawning, the run indicator, needing a project) read a
  // call on the controller from this table, so every method is driven here against it.
  const made = project({ views: true });
  const drives: Record<keyof DiagramsPress, (press: DiagramsPress) => unknown> = {
    press: (press) => press.press(),
    showInDiagram: (press) => press.showInDiagram({ file: SWC, name: "ExampleSWC" }),
  };
  for (const [method, reach] of Object.entries(DIAGRAMS_PRESS_REACH)) {
    const { host, press } = pressOf(made);
    host.picked = 0;
    await drives[method as keyof DiagramsPress](press);
    assert.equal(
      host.events.some((event) => event.startsWith("spawn ")),
      reach.spawns,
      `${method}: spawns`,
    );
    assert.equal(
      host.queries.has("resolveManifestOrNotify"),
      reach.needsProject,
      `${method}: resolves`,
    );
    assert.equal(
      host.events.some((event) => event.startsWith("indicator ")),
      reach.showsIndicator,
      `${method}: shows the indicator`,
    );
  }
});
