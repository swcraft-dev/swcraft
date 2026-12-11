// Navigation's decisions driven through a recording fake host over a temporary copy of
// `examples/basic`: the quick fixes of the two link warnings, the hover's card, Find All
// References' one bounded and cancellable run and its locations, and the lenses of an
// element's identity line with what each click runs.
//
// What these do not reach: the host's VS Code implementation in commands.ts (one expression per
// member: which spawn, which notice, and that `findingTarget` reads the key problemsAdapter.ts
// fills), and navigationAdapter.ts's conversion of the records into `vscode.Location`,
// `vscode.CodeLens` and `vscode.CodeAction`, with the providers' registration options (the
// `QuickFix` kind among them). The smoke's Go to Symbol in Workspace witness runs that adapter.

import assert from "node:assert/strict";
import * as fs from "node:fs";
import * as path from "node:path";
import { after, test } from "node:test";

import { LIST_PROBE_TIMEOUT_MS } from "./cliRun";
import { buildImpactJsonArgv } from "./commandCore";
import {
  CONFIRM_LINK_RULE,
  DIAGNOSTIC_SOURCE,
  linkAt,
  quickFixFor,
  STATE_VERSION_RULE,
} from "./diagnosticsCore";
import { guideLens, guideLensCommand } from "./guideLens";
import {
  hoverCard,
  hoverMarkdown,
  referencesAnswer,
  unsavedIdentityAnswer,
} from "./navigationCore";
import {
  codeLensRecords,
  type DiagnosticFacts,
  definitionAt,
  hoverMarkdownAt,
  LENS_TITLES,
  provideReferencesAt,
  quickFixRecords,
} from "./navigationFlow";
import {
  type DiagramsProject,
  diagramsProject,
  diskReader,
  documentOf,
  FakeCancellation,
  FakeNavigationHost,
  PROJECT_ROOT,
  settle,
  shippedReferences,
} from "./testSupport";
import { ASSIGN_ELEMENT_UUIDS_COMMAND } from "./uuidHelp";

const REFS = shippedReferences();
const SWC = path.join("swc", "example", "ExampleSWC.yaml");
const REQUIREMENT = "REQ_EXAMPLE_001";

const projects: DiagramsProject[] = [];
after(() => {
  for (const project of projects) {
    fs.rmSync(project.root, { recursive: true, force: true });
  }
});

/** A copy of `examples/basic` (with its golden views when *views*), removed after the file. */
function project(options: { views?: boolean } = {}): DiagramsProject {
  const made = diagramsProject(options);
  projects.push(made);
  return made;
}

/** A host over *made*: its folder and model root. */
function hostOf(made: DiagramsProject): FakeNavigationHost {
  const host = new FakeNavigationHost();
  host.root = made.root;
  host.model = made.modelRoot;
  return host;
}

function lineOf(text: string, needle: string): number {
  const line = text.split("\n").findIndex((candidate) => candidate.includes(needle));
  assert.ok(line >= 0, `the fixture holds ${needle}`);
  return line;
}

/** The editor's position of a line, as the adapter passes it. */
const position = (line: number) => ({ at: line });

function recordedImpact(name: string): string {
  return fs.readFileSync(
    path.join(PROJECT_ROOT, "src", "fixtures", "navigation", `impact-${name}.json`),
    "utf8",
  );
}

// --- the quick fixes -------------------------------------------------------------

/** A Problems entry of *code* on *line*, SWCraft's unless *source* says otherwise. */
function entry(
  code: DiagnosticFacts["code"],
  line: number,
  source: string = DIAGNOSTIC_SOURCE,
): DiagnosticFacts {
  return { source, code, message: `finding ${String(code)}`, range: { start: { line } } };
}

/** The component file with its one link rewritten to *link*. */
function linkedComponent(made: DiagramsProject, link: string): string {
  const file = path.join(made.modelRoot, SWC);
  const text = fs.readFileSync(file, "utf8").replace(`- ${REQUIREMENT}@1`, `- ${link}`);
  fs.writeFileSync(file, text, { encoding: "utf8" });
  return file;
}

test("a quick fix is a range and a replacement on the entry's line, with no command: confirm and state the version", () => {
  const made = project();
  const file = path.join(made.modelRoot, SWC);
  const original = fs.readFileSync(file, "utf8");
  for (const [link, code] of [
    [`${REQUIREMENT}@2`, CONFIRM_LINK_RULE],
    [REQUIREMENT, STATE_VERSION_RULE],
  ] as const) {
    fs.writeFileSync(file, original.replace(`- ${REQUIREMENT}@1`, `- ${link}`), {
      encoding: "utf8",
    });
    const document = documentOf(file);
    const text = document.text();
    const line = lineOf(text, `- ${link}`);
    const host = hostOf(made);
    const diagnostic = entry(code, line);
    host.targets.set(`${document.uri.uri} ${code} ${diagnostic.message}`, REQUIREMENT);
    const fix = quickFixFor(code, REQUIREMENT, linkAt(text, line), () => "1");
    assert.ok(fix !== undefined, "the core decides a fix for this line");
    const records = quickFixRecords(host, REFS, document, [diagnostic], true);
    assert.deepEqual(records, [
      {
        title: fix.title,
        line,
        start: fix.start,
        end: fix.end,
        replacement: fix.replacement,
        diagnostic,
      },
    ]);
    // The replacement states the version the requirement's saved file holds.
    const lineText = text.split("\n")[line];
    assert.equal(
      lineText.slice(0, records[0].start) + records[0].replacement + lineText.slice(records[0].end),
      `- ${REQUIREMENT}@1`,
    );
    assert.equal(host.events.length, 0, "a fix runs nothing and notifies nothing");
  }
});

test("a request that is not Invoke gets no fix and reads nothing", () => {
  const made = project();
  const file = linkedComponent(made, `${REQUIREMENT}@2`);
  const document = documentOf(file);
  const host = hostOf(made);
  const diagnostic = entry(CONFIRM_LINK_RULE, lineOf(document.text(), `- ${REQUIREMENT}@2`));
  host.targets.set(`${document.uri.uri} ${CONFIRM_LINK_RULE} ${diagnostic.message}`, REQUIREMENT);
  assert.deepEqual(quickFixRecords(host, REFS, document, [diagnostic], false), []);
  assert.equal(host.queries.get("modelRoot"), undefined, "no model root read");
  assert.deepEqual(host.targetsAsked, [], "no finding's target asked");
  // The same request, invoked, is fixed: the refusal is the trigger alone.
  assert.equal(quickFixRecords(host, REFS, document, [diagnostic], true).length, 1);
});

test("only SWCraft entries of the two link rules get a fix, filtered before any file is read", () => {
  const made = project();
  const file = linkedComponent(made, `${REQUIREMENT}@2`);
  const document = documentOf(file);
  const line = lineOf(document.text(), `- ${REQUIREMENT}@2`);
  const host = hostOf(made);
  const others = [
    entry(CONFIRM_LINK_RULE, line, "yaml"),
    entry("trace.some-other-rule", line),
    entry(undefined, line),
    entry(7, line),
  ];
  assert.deepEqual(quickFixRecords(host, REFS, document, others, true), []);
  assert.equal(host.queries.get("modelRoot"), undefined, "no model root read");
  assert.deepEqual(host.targetsAsked, [], "no finding's target asked");
  // A linked code (an object, as the Problems panel's rule link) keeps its fix.
  const linked = entry({ value: CONFIRM_LINK_RULE, target: "rule link" }, line);
  host.targets.set(`${document.uri.uri} ${CONFIRM_LINK_RULE} ${linked.message}`, REQUIREMENT);
  assert.equal(quickFixRecords(host, REFS, document, [...others, linked], true).length, 1);
});

test("the finding's target is asked by its key: a line linking another requirement gets no fix", () => {
  const made = project();
  const file = linkedComponent(made, `${REQUIREMENT}@2`);
  const document = documentOf(file);
  const diagnostic = entry(CONFIRM_LINK_RULE, lineOf(document.text(), `- ${REQUIREMENT}@2`));
  const key = `${document.uri.uri} ${CONFIRM_LINK_RULE} ${diagnostic.message}`;
  const host = hostOf(made);
  host.targets.set(key, "REQ_SOMETHING_ELSE");
  assert.deepEqual(quickFixRecords(host, REFS, document, [diagnostic], true), []);
  assert.deepEqual(host.targetsAsked, [key]);
  // No target recorded for the entry: no fix either.
  const unrecorded = hostOf(made);
  assert.deepEqual(quickFixRecords(unrecorded, REFS, document, [diagnostic], true), []);
  // A file in no layer, or no model root: nothing asked.
  const outside = hostOf(made);
  outside.model = undefined;
  assert.deepEqual(quickFixRecords(outside, REFS, document, [diagnostic], true), []);
  assert.deepEqual(outside.targetsAsked, []);
});

// --- the hover -------------------------------------------------------------------

test("the hover draws no card for a member reference, and the target's card for a reference", () => {
  const made = project();
  const file = path.join(made.modelRoot, SWC);
  const written = fs
    .readFileSync(file, "utf8")
    .replace(
      "  - name: ExampleRun\n    min_start_interval: 0.01\n",
      "  - name: ExampleRun\n    min_start_interval: 0.01\n    writes:\n      - port: pOut\n        element: value\n",
    );
  fs.writeFileSync(file, written, { encoding: "utf8" });
  const component = documentOf(file);
  const text = component.text();
  const host = hostOf(made);
  const port = lineOf(text, "- port: pOut");
  assert.equal(
    definitionAt(host, REFS, component, port)?.edgeKind,
    "memberReference",
    "the data write's port is a member reference",
  );
  assert.equal(hoverMarkdownAt(host, REFS, component, port), undefined);
  const reference = lineOf(text, "interface: IExample");
  const facts = REFS.layers.get("interfaces");
  assert.ok(facts !== undefined);
  const card = hoverCard(
    fs.readFileSync(path.join(made.modelRoot, "interfaces", "IExample.yaml"), "utf8"),
    facts,
  );
  assert.ok(card !== undefined);
  assert.equal(hoverMarkdownAt(host, REFS, component, reference), hoverMarkdown(card));
  // A document that is no saved file, or no model root: no card.
  const untitled = documentOf(file, { scheme: "untitled", text });
  assert.equal(hoverMarkdownAt(host, REFS, untitled, reference), undefined);
  host.model = undefined;
  assert.equal(hoverMarkdownAt(host, REFS, component, reference), undefined);
  assert.deepEqual(host.events, [], "a hover runs nothing");
});

// --- Find All References -----------------------------------------------------------

test("Find All References: one impact run bounded by LIST_PROBE_TIMEOUT_MS, its signal aborted by the cancellation", async () => {
  const made = project();
  const document = documentOf(path.join(made.modelRoot, "interfaces", "IExample.yaml"));
  const host = hostOf(made);
  host.capture = {
    exitCode: 0,
    spawnFailed: false,
    stdout: recordedImpact("IExample"),
    stderr: "",
  };
  const release = host.hold("spawnCaptured");
  const token = new FakeCancellation();
  const answer = provideReferencesAt(host, REFS, document, 0, true, token);
  await settle();
  assert.deepEqual(host.events, [
    `spawn ${host.executablePath} ${buildImpactJsonArgv("swcraft.yaml", "IExample").join(" ")} @ ${made.root} ${LIST_PROBE_TIMEOUT_MS}`,
  ]);
  assert.equal(token.listening, 1, "the cancellation is listened to during the run");
  assert.equal(host.signals[0].aborted, false);
  token.cancel();
  assert.equal(host.signals[0].aborted, true, "the cancellation aborts the run");
  release();
  // A cancelled request answers nothing and says nothing.
  assert.deepEqual(await answer, []);
  assert.equal(token.listening, 0, "the listener is disposed");
  assert.equal(host.events.length, 1);
});

test("Find All References with a token cancelled before the call answers nothing, says nothing and leaves no listener", async () => {
  // The run is not skipped: the abort comes from the token's listener, which VS Code calls for a
  // token already cancelled; the answer reads `isCancellationRequested` either way.
  const made = project();
  const document = documentOf(path.join(made.modelRoot, "interfaces", "IExample.yaml"));
  const host = hostOf(made);
  host.capture = {
    exitCode: 0,
    spawnFailed: false,
    stdout: recordedImpact("IExample"),
    stderr: "",
  };
  const token = new FakeCancellation();
  token.cancel();
  assert.deepEqual(await provideReferencesAt(host, REFS, document, 0, true, token), []);
  assert.equal(token.listening, 0, "the listener is disposed");
  assert.deepEqual(
    host.events.filter((event) => !event.startsWith("spawn ")),
    [],
    "no message is shown",
  );
});

test("Find All References' locations: a member line keeps its columns, any other its line; the declaration first", async () => {
  const made = project();
  const document = documentOf(path.join(made.modelRoot, "requirements", `${REQUIREMENT}.yaml`));
  const host = hostOf(made);
  host.capture = {
    exitCode: 0,
    spawnFailed: false,
    stdout: recordedImpact(REQUIREMENT),
    stderr: "",
  };
  const token = new FakeCancellation();
  const found = await provideReferencesAt(host, REFS, document, 0, true, token);
  const memberLine = (file: string) => {
    const text = fs.readFileSync(file, "utf8");
    const line = lineOf(text, `- ${REQUIREMENT}@1`);
    const start = text.split("\n")[line].indexOf(REQUIREMENT);
    return { file, line, start, end: start + `${REQUIREMENT}@1`.length };
  };
  assert.deepEqual(found, [
    { file: document.file, line: 0 },
    memberLine(path.join(made.modelRoot, "swc", "example", "ExampleConsumerSWC.yaml")),
    memberLine(path.join(made.modelRoot, SWC)),
  ]);
  // Without the declaration, the dependents alone; a quiet stderr notifies nothing.
  const dependents = await provideReferencesAt(host, REFS, document, 0, false, token);
  assert.equal(dependents?.length, 2);
  assert.deepEqual(
    host.events.filter((event) => !event.startsWith("spawn ")),
    [],
  );
  assert.equal(token.listening, 0);
});

test("Find All References shows the answer's message at its severity", async () => {
  const made = project();
  const document = documentOf(path.join(made.modelRoot, "interfaces", "IExample.yaml"));
  for (const capture of [
    { exitCode: 0, spawnFailed: false, stdout: recordedImpact("IExample"), stderr: "Warning: x\n" },
    { exitCode: 1, spawnFailed: false, stdout: "", stderr: "Error: y\n" },
  ]) {
    const host = hostOf(made);
    host.capture = capture;
    await provideReferencesAt(host, REFS, document, 0, false, new FakeCancellation());
    const message = referencesAnswer(REFS, capture, "interfaces", made.modelRoot, diskReader, {
      cancelled: false,
      executable: host.executablePath,
    }).message;
    assert.ok(message !== undefined);
    assert.deepEqual(host.events.slice(1), [
      `${message.severity === "information" ? "inform" : "warn"} ${message.text}`,
    ]);
  }
});

test("Find All References disposes its listener when the run throws", async () => {
  const made = project();
  const document = documentOf(path.join(made.modelRoot, "interfaces", "IExample.yaml"));
  const host = hostOf(made);
  host.spawnError = new Error("the spawn threw");
  const token = new FakeCancellation();
  await assert.rejects(
    provideReferencesAt(host, REFS, document, 0, true, token),
    /the spawn threw/,
  );
  assert.equal(token.listening, 0);
});

test("an unsaved identity edit is answered before any run: save first", async () => {
  const made = project();
  const file = path.join(made.modelRoot, "interfaces", "IExample.yaml");
  const saved = fs.readFileSync(file, "utf8");
  const edited = saved.replace("name: IExample", "name: IRenamed");
  const document = documentOf(file, { text: edited, isDirty: true });
  const host = hostOf(made);
  const token = new FakeCancellation();
  assert.deepEqual(await provideReferencesAt(host, REFS, document, 0, true, token), []);
  const message = unsavedIdentityAnswer(REFS, saved, "interfaces", "IRenamed")?.message;
  assert.ok(message !== undefined);
  assert.deepEqual(host.events, [
    `${message.severity === "information" ? "inform" : "warn"} ${message.text}`,
  ]);
  assert.equal(host.queries.get("executable"), undefined, "no executable resolved");
  assert.equal(token.listening, 0, "no cancellation listened to");
  // A dirty document whose saved file declares the same identity still asks the CLI.
  const same = documentOf(file, { text: `${saved}\n`, isDirty: true });
  await provideReferencesAt(host, REFS, same, 0, true, token);
  assert.equal(host.events.filter((event) => event.startsWith("spawn ")).length, 1);
});

test("no identity, no project, no saved file: no run", async () => {
  const made = project();
  const file = path.join(made.modelRoot, "interfaces", "IExample.yaml");
  const document = documentOf(file);
  const token = new FakeCancellation();
  const host = hostOf(made);
  // A line that is not the identity line.
  const kind = lineOf(document.text(), "kind:");
  assert.equal(await provideReferencesAt(host, REFS, document, kind, true, token), undefined);
  // No folder, no manifest in it, no file document, a file in no layer.
  const noFolder = hostOf(made);
  noFolder.root = undefined;
  assert.equal(await provideReferencesAt(noFolder, REFS, document, 0, true, token), undefined);
  const noManifest = hostOf(made);
  noManifest.root = made.modelRoot;
  assert.equal(await provideReferencesAt(noManifest, REFS, document, 0, true, token), undefined);
  const untitled = documentOf(file, { scheme: "untitled" });
  assert.equal(await provideReferencesAt(host, REFS, untitled, 0, true, token), undefined);
  const outside = documentOf(path.join(made.root, "swcraft.yaml"));
  assert.equal(await provideReferencesAt(host, REFS, outside, 0, true, token), undefined);
  for (const quiet of [host, noFolder, noManifest]) {
    assert.deepEqual(quiet.events, [], "nothing spawned or shown");
    assert.equal(quiet.queries.get("executable"), undefined);
  }
  assert.equal(token.listening, 0);
});

// --- the lenses ------------------------------------------------------------------

test("an element's lenses: references at its line, impact with the name and the document, show-in-diagram, guide, assign UUIDs", () => {
  const made = project({ views: true });
  // Every uuid line removed by hand, as a file written before the field existed.
  const file = path.join(made.modelRoot, SWC);
  const stripped = fs
    .readFileSync(file, "utf8")
    .split("\n")
    .filter((line) => !/^ *uuid: /.test(line));
  fs.writeFileSync(file, stripped.join("\n"), { encoding: "utf8" });
  const document = documentOf(file);
  const host = hostOf(made);
  const guide = guideLens(REFS, document.text(), "swc");
  assert.ok(guide !== undefined);
  assert.deepEqual(codeLensRecords(host, REFS, document, position), [
    {
      line: 0,
      command: {
        title: LENS_TITLES.references,
        command: "editor.action.findReferences",
        arguments: [document.uri, position(0)],
      },
    },
    {
      line: 0,
      command: {
        title: LENS_TITLES.impact,
        command: "swcraft.impact",
        arguments: ["ExampleSWC", document.uri],
      },
    },
    {
      line: 0,
      command: {
        title: LENS_TITLES.diagram,
        command: "swcraft.showInDiagram",
        arguments: [{ file: "swc/example/ExampleSWC.yaml", name: "ExampleSWC" }],
      },
    },
    { line: 0, command: guideLensCommand(guide) },
    // The element holds no UUID: the lens names it by its identity line, lowercase like the
    // lenses before it.
    {
      line: 0,
      command: {
        title: "assign UUIDs",
        command: ASSIGN_ELEMENT_UUIDS_COMMAND,
        arguments: [{ layer: "swc", identity: "ExampleSWC" }],
      },
    },
  ]);
  assert.deepEqual(host.events, [], "no lens reaches a spawn or a notice");
  assert.equal(host.queries.get("executable"), undefined, "no executable resolved for a lens");
});

test("the references lens carries no count: the same lens for a dirty document", () => {
  const made = project({ views: true });
  const file = path.join(made.modelRoot, SWC);
  const saved = documentOf(file);
  const dirty = documentOf(file, { text: `${saved.text()}# edited\n`, isDirty: true });
  const host = hostOf(made);
  const [references] = codeLensRecords(host, REFS, dirty, position);
  assert.deepEqual(references, codeLensRecords(host, REFS, saved, position)[0]);
  assert.equal(references.command.title, LENS_TITLES.references);
  assert.deepEqual(host.events, []);
});

test("a composition's diagram lens opens its own page; no views, no diagram lens", () => {
  const made = project({ views: true });
  const document = documentOf(path.join(made.modelRoot, "compositions", "Root.yaml"));
  const host = hostOf(made);
  const diagram = codeLensRecords(host, REFS, document, position).filter(
    (lens) => lens.command.title === LENS_TITLES.diagram,
  );
  assert.deepEqual(diagram, [
    {
      line: 0,
      command: {
        title: LENS_TITLES.diagram,
        command: "swcraft.diagrams",
        arguments: [{ view: "ibd-Root" }],
      },
    },
  ]);
  // Without views_root's pages and index: references, impact and guide alone (examples/basic
  // ships its UUIDs, so no Assign UUIDs either).
  const bare = project();
  const component = documentOf(path.join(bare.modelRoot, SWC));
  assert.deepEqual(
    codeLensRecords(hostOf(bare), REFS, component, position).map((lens) => lens.command.command),
    ["editor.action.findReferences", "swcraft.impact", "swcraft.openGuide"],
  );
});

test("no lens outside a layer of model_root, or without a manifest", () => {
  const made = project({ views: true });
  const host = hostOf(made);
  assert.deepEqual(
    codeLensRecords(host, REFS, documentOf(path.join(made.root, "swcraft.yaml")), position),
    [],
  );
  const noManifest = hostOf(made);
  noManifest.root = made.modelRoot;
  assert.deepEqual(
    codeLensRecords(noManifest, REFS, documentOf(path.join(made.modelRoot, SWC)), position),
    [],
  );
  const untitled = documentOf(path.join(made.modelRoot, SWC), { scheme: "untitled" });
  assert.deepEqual(codeLensRecords(host, REFS, untitled, position), []);
});
