// The Impact view's documents under `src/fixtures/impact/` are recorded from the CLI on
// `examples/basic`; re-record them, after reading the difference, with
// `.venv/bin/python scripts/panel_fixtures.py impact`
// (`packages/tools/tests/test_impact_panel_fixtures.py` holds every file equal to a fresh run).
import assert from "node:assert/strict";
import * as fs from "node:fs";
import * as path from "node:path";
import { test } from "node:test";

import { parseElementsBlock } from "./diagramsTab";
import {
  DIAGRAM_VIEW_PREFIXES,
  dependentLocations,
  IMPACT_SCHEMA_VERSION,
  ImpactDocumentError,
  type ImpactRow,
  identityAt,
  lensPlan,
  locateSubject,
  parseImpactDocument,
  type Reader,
  referenceLocations,
  referencesAnswer,
  unsavedIdentityAnswer,
} from "./navigationCore";
import {
  at,
  BASIC_MODEL,
  capture,
  diskReader,
  doc,
  fakeReader,
  impactDoc,
  impactFixture,
  MODEL_ROOT,
  OPTIONS,
  PROJECT_ROOT,
  rangeOf,
  requirementDependents,
  shipped,
} from "./testSupport";

// --- Find All References -----------------------------------------------------

/** The `impact` document recorded verbatim from the live CLI on `examples/basic`. */
function recordedImpact(): string {
  return fs.readFileSync(
    path.join(PROJECT_ROOT, "src", "fixtures", "navigation", "impact-IExample.json"),
    "utf8",
  );
}

/** `examples/basic`'s two dependents of `IExample`, one of them behind a `~N` name. */
function dependentsReader(): Reader {
  return fakeReader(
    {
      [at("swc", "example", "ExampleConsumerSWC.yaml")]: doc([
        "name: ExampleConsumerSWC",
        "ports:",
        "  - name: rIn",
        "    interface: IExample",
      ]),
      // The plain name is held by another element in another case, so the
      // element lives at `~1` (`model_state.free_storage_path`).
      [at("swc", "example", "exampleswc.yaml")]: doc(["name: exampleswc"]),
      [at("swc", "example", "ExampleSWC~1.yaml")]: doc([
        "# header",
        "name: ExampleSWC",
        "ports:",
        "  - name: pOut",
        "    interface: IExample",
      ]),
    },
    true,
  );
}

test("the recorded impact document parses: schemaVersion 3, matched by layer token", () => {
  const parsed = parseImpactDocument(recordedImpact());
  assert.equal(IMPACT_SCHEMA_VERSION, 3);
  assert.deepEqual([...parsed.matched.keys()], ["interface"]);
  assert.deepEqual(parsed.matched.get("interface"), [
    { layer: "swc", name: "ExampleConsumerSWC", detail: "via port rIn" },
    { layer: "swc", name: "ExampleSWC", detail: "via port pOut" },
  ]);
});

test("the recorded document's dependents resolve to their files, a ~N target among them", () => {
  const refs = shipped();
  const locations = referenceLocations(
    refs,
    parseImpactDocument(recordedImpact()),
    "interfaces",
    MODEL_ROOT,
    dependentsReader(),
  );
  assert.deepEqual(locations, {
    locations: [
      { file: at("swc", "example", "ExampleConsumerSWC.yaml"), line: 0 },
      { file: at("swc", "example", "ExampleSWC~1.yaml"), line: 1 },
    ],
    unlocated: [],
  });
});

test("only the cursor layer's match is read; an unknown token or an unconfirmed file is unlocated", () => {
  const refs = shipped();
  const parsed = parseImpactDocument(
    impactDoc({
      // The same name matched an interface and an SWC; the cursor is on the SWC.
      interface: [{ layer: "swc", name: "ExampleConsumerSWC", detail: "", details: [] }],
      swc: [
        { layer: "swc", name: "ExampleSWC", detail: "", details: [] },
        { layer: "no_such_token", name: "ExampleSWC", detail: "", details: [] },
        { layer: "swc", name: "Missing", detail: "", details: [] },
      ],
    }),
  );
  assert.deepEqual(referenceLocations(refs, parsed, "swc", MODEL_ROOT, dependentsReader()), {
    locations: [{ file: at("swc", "example", "ExampleSWC~1.yaml"), line: 1 }],
    unlocated: [
      { layer: "no_such_token", name: "ExampleSWC" },
      { layer: "swc", name: "Missing" },
    ],
  });
});

test("an unknown name — matched: {} — has no locations", () => {
  const refs = shipped();
  const parsed = parseImpactDocument(impactDoc({}));
  assert.equal(parsed.matched.size, 0);
  assert.deepEqual(referenceLocations(refs, parsed, "interfaces", MODEL_ROOT, dependentsReader()), {
    locations: [],
    unlocated: [],
  });
});

test("a foreign schemaVersion, or a malformed document, is a refusal naming what is wrong", () => {
  assert.throws(
    () => parseImpactDocument(impactDoc({}, 2)),
    (error: unknown) => {
      assert.ok(error instanceof ImpactDocumentError);
      assert.match(error.message, /schemaVersion 2 is not the 3/);
      return true;
    },
  );
  assert.throws(() => parseImpactDocument("not json"), ImpactDocumentError);
  assert.throws(() => parseImpactDocument(impactDoc([])), /matched must be an object/);
  assert.throws(
    () => parseImpactDocument(impactDoc({ swc: { layer: "swc", name: "X" } })),
    /matched\.swc must be an array/,
  );
  assert.throws(
    () => parseImpactDocument(impactDoc({ swc: [{ layer: "swc" }] })),
    /matched\.swc\[0\] must carry a string layer and name/,
  );
});

test("exit 0: the locations, the declaration first when asked; no message on a quiet stderr", () => {
  const refs = shipped();
  const declaration = { file: at("interfaces", "IExample.yaml"), line: 0 };
  const answer = referencesAnswer(
    refs,
    capture({ stdout: recordedImpact() }),
    "interfaces",
    MODEL_ROOT,
    dependentsReader(),
    { ...OPTIONS, declaration },
  );
  assert.deepEqual(answer, {
    locations: [
      declaration,
      { file: at("swc", "example", "ExampleConsumerSWC.yaml"), line: 0 },
      { file: at("swc", "example", "ExampleSWC~1.yaml"), line: 1 },
    ],
  });
});

test("exit 0 with a stderr (a pin mismatch's Warning:): the locations and the text as information", () => {
  const answer = referencesAnswer(
    shipped(),
    capture({ stdout: recordedImpact(), stderr: "Warning: this project pins 0.14.0\n" }),
    "interfaces",
    MODEL_ROOT,
    dependentsReader(),
    OPTIONS,
  );
  assert.equal(answer.locations.length, 2);
  assert.deepEqual(answer.message, {
    severity: "information",
    text: "SWCraft: Find All References: Warning: this project pins 0.14.0",
  });
});

test("exit 1 (the project could not be read): no locations, the stderr as a warning", () => {
  const answer = referencesAnswer(
    shipped(),
    capture({
      exitCode: 1,
      stdout: recordedImpact(),
      stderr: "Error: swc/X.yaml does not parse\n",
    }),
    "interfaces",
    MODEL_ROOT,
    dependentsReader(),
    OPTIONS,
  );
  assert.deepEqual(answer.locations, []);
  assert.equal(answer.message?.severity, "warning");
  assert.match(answer.message?.text ?? "", /exit 1.*swc\/X\.yaml does not parse/);
});

test("the timeout (exitCode null, not spawnFailed): no locations, the did-not-answer line", () => {
  const stopped =
    "SWCraft: /opt/swcraft/bin/swcraft did not answer within 60000 ms and was stopped.";
  const answer = referencesAnswer(
    shipped(),
    capture({ exitCode: null, stderr: `partial\n${stopped}\n` }),
    "interfaces",
    MODEL_ROOT,
    dependentsReader(),
    OPTIONS,
  );
  assert.deepEqual(answer.locations, []);
  assert.deepEqual(answer.message, {
    severity: "warning",
    text: `SWCraft: Find All References: ${stopped}`,
  });
});

test("a cancelled request: no locations and no message, whatever the run captured", () => {
  for (const captured of [capture({ exitCode: null }), capture({ stdout: recordedImpact() })]) {
    assert.deepEqual(
      referencesAnswer(shipped(), captured, "interfaces", MODEL_ROOT, dependentsReader(), {
        ...OPTIONS,
        cancelled: true,
      }),
      { locations: [] },
    );
  }
});

test("a CLI that could not be started: no locations and the install hint", () => {
  const answer = referencesAnswer(
    shipped(),
    capture({ exitCode: null, spawnFailed: true, stderr: "spawn ENOENT\n" }),
    "interfaces",
    MODEL_ROOT,
    dependentsReader(),
    OPTIONS,
  );
  assert.deepEqual(answer.locations, []);
  assert.equal(answer.message?.severity, "warning");
  assert.match(answer.message?.text ?? "", /could not be started \(\/opt\/swcraft\/bin\/swcraft\)/);
  assert.match(answer.message?.text ?? "", /SWCraft: Install Toolchain/);
});

test("a foreign schemaVersion on exit 0: no locations, the refusal naming it", () => {
  const answer = referencesAnswer(
    shipped(),
    capture({ stdout: impactDoc({}, 4) }),
    "interfaces",
    MODEL_ROOT,
    dependentsReader(),
    OPTIONS,
  );
  assert.deepEqual(answer.locations, []);
  assert.match(answer.message?.text ?? "", /schemaVersion 4/);
});

test("the name asked about: the cursor on the file's only column-0 identity line", () => {
  const refs = shipped();
  const text = doc(["name: IExample", "kind: sender_receiver", "elements:", "  - name: value"]);
  assert.equal(identityAt(refs, text, "interfaces", 0), "IExample");
  // Not the identity line: a member's indented name, another key.
  assert.equal(identityAt(refs, text, "interfaces", 3), undefined);
  assert.equal(identityAt(refs, text, "interfaces", 1), undefined);
  // Two identity lines (the loader keeps the last): neither asks the CLI.
  const twice = doc(["name: IExample", "name: IOther", "kind: sender_receiver"]);
  assert.equal(identityAt(refs, twice, "interfaces", 0), undefined);
  assert.equal(identityAt(refs, twice, "interfaces", 1), undefined);
  // A continued identity loads as `IExample Extra`: no name, no CLI call.
  const continued = doc(["name: IExample", "  Extra", "kind: sender_receiver"]);
  assert.equal(identityAt(refs, continued, "interfaces", 0), undefined);
  // A layer the artifact does not declare.
  assert.equal(identityAt(refs, text, "no_such_layer", 0), undefined);
});

// --- Find All References' remaining answers ----------------------------------

test("a stopped run or a failed exit with an empty stderr still says what happened", () => {
  const stopped = referencesAnswer(
    shipped(),
    capture({ exitCode: null }),
    "interfaces",
    MODEL_ROOT,
    dependentsReader(),
    OPTIONS,
  );
  assert.deepEqual(stopped.message, {
    severity: "warning",
    text: "SWCraft: Find All References: the CLI was stopped before it answered.",
  });
  const failed = referencesAnswer(
    shipped(),
    capture({ exitCode: 1, stderr: "  \n" }),
    "interfaces",
    MODEL_ROOT,
    dependentsReader(),
    OPTIONS,
  );
  assert.deepEqual(failed.message, {
    severity: "warning",
    text: "SWCraft: Find All References: the CLI could not read the project (exit 1).",
  });
});

test("the declaration is listed once, even when the CLI names the element among its dependents", () => {
  const refs = shipped();
  const self = { file: at("swc", "example", "ExampleSWC~1.yaml"), line: 1 };
  const answer = referencesAnswer(
    refs,
    capture({ stdout: impactDoc({ swc: [{ layer: "swc", name: "ExampleSWC" }] }) }),
    "swc",
    MODEL_ROOT,
    dependentsReader(),
    { ...OPTIONS, declaration: self },
  );
  assert.deepEqual(answer, { locations: [self] });
});

test("unlocated dependents and a stderr share the one information message", () => {
  const answer = referencesAnswer(
    shipped(),
    capture({
      stdout: impactDoc({ interface: [{ layer: "swc", name: "Missing" }] }),
      stderr: "Warning: this project pins 0.14.0\n",
    }),
    "interfaces",
    MODEL_ROOT,
    dependentsReader(),
    OPTIONS,
  );
  assert.deepEqual(answer.locations, []);
  assert.equal(answer.message?.severity, "information");
  assert.match(answer.message?.text ?? "", /1 dependent .* not listed: Missing \(swc\)\. Warning:/);
});

test("an unsaved identity: asked only when the saved file declares the same name", () => {
  const refs = shipped();
  const saved = doc(["name: IExample", "kind: sender_receiver"]);
  assert.equal(unsavedIdentityAnswer(refs, saved, "interfaces", "IExample"), undefined);
  for (const [label, text] of [
    ["renamed, not saved", saved],
    ["unreadable", undefined],
    ["two identity lines on disk", doc(["name: IRenamed", "name: IRenamed"])],
  ] as Array<[string, string | undefined]>) {
    assert.deepEqual(
      unsavedIdentityAnswer(refs, text, "interfaces", "IRenamed"),
      {
        locations: [],
        message: {
          severity: "information",
          text:
            "SWCraft: Find All References: save the file first — the CLI reads the saved model, " +
            "and the saved file does not declare 'IRenamed'.",
        },
      },
      label,
    );
  }
});

test("an unsaved identity: the message's prefix is the caller's, Find All References' by default", () => {
  const refs = shipped();
  const saved = doc(["name: IExample", "kind: sender_receiver"]);
  assert.equal(
    unsavedIdentityAnswer(refs, saved, "interfaces", "IRenamed", "SWCraft: Impact")?.message?.text,
    "SWCraft: Impact: save the file first — the CLI reads the saved model, " +
      "and the saved file does not declare 'IRenamed'.",
  );
  assert.equal(
    unsavedIdentityAnswer(refs, saved, "interfaces", "IExample", "SWCraft: Impact"),
    undefined,
  );
});

// --- CodeLens --------------------------------------------------------------------

test("lensPlan: references and impact on the one identity line, nowhere else", () => {
  const refs = shipped();
  const text = doc(["# a component", "name: BrakeController", "type: application", "ports: []"]);
  assert.deepEqual(lensPlan(refs, text, "swc", ["ibd-BrakeController.html"]), {
    line: 1,
    name: "BrakeController",
    lenses: [{ kind: "references" }, { kind: "impact", name: "BrakeController" }],
  });
  // Two identity lines: the loader keeps the last, a lens names neither.
  const twice = doc(["name: A", "name: B"]);
  assert.equal(lensPlan(refs, twice, "swc", []), undefined);
  // No identity, a refused identity, a layer the artifact does not declare.
  assert.equal(lensPlan(refs, doc(["type: application"]), "swc", []), undefined);
  assert.equal(lensPlan(refs, doc(["name: A", "  more"]), "swc", []), undefined);
  assert.equal(lensPlan(refs, doc(["name: A"]), "no_such_layer", []), undefined);
});

test("DIAGRAM_VIEW_PREFIXES transcribes the writer's view ids for compositions and sequences", () => {
  // Duplicated, a stated limit; the generator's own output keeps the two spellings one: in
  // every committed golden set, each element of a prefixed layer is listed in the view
  // `<prefix><stem>`, and that page is one the generator wrote. Not reached: which of a
  // composition's own pages (`ibd-` or `overview-`) the lens should open -- both are named for
  // it -- and a layer the goldens hold no element of.
  const goldens = path.join(
    PROJECT_ROOT,
    "..",
    "packages",
    "tools",
    "tests",
    "fixtures",
    "diagrams_golden",
  );
  const seen = new Set<string>();
  for (const set of fs.readdirSync(goldens, { withFileTypes: true })) {
    if (!set.isDirectory()) {
      continue;
    }
    const directory = path.join(goldens, set.name);
    const index = parseElementsBlock(fs.readFileSync(path.join(directory, "index.html"), "utf8"));
    assert.equal(index.kind, "ok", set.name);
    for (const [file, views] of index.kind === "ok" ? index.value : []) {
      const [layer, ...rest] = file.split("/");
      const prefix = DIAGRAM_VIEW_PREFIXES.get(layer);
      if (prefix === undefined) {
        continue;
      }
      const view = `${prefix}${path.posix.basename(rest.join("/"), ".yaml")}`;
      assert.ok(views.views.includes(view), `${set.name}: ${file} is not drawn in ${view}`);
      assert.ok(
        fs.existsSync(path.join(directory, `${view}.html`)),
        `${set.name}: no ${view}.html`,
      );
      seen.add(layer);
    }
  }
  assert.deepEqual([...seen].sort(), [...DIAGRAM_VIEW_PREFIXES.keys()].sort());
});

test("lensPlan: the diagram lens for a composition's ibd page and a sequence's page, listed exactly", () => {
  const refs = shipped();
  const composition = doc(["name: Chassis", "members: []"]);
  const sequence = doc(["name: BrakeFlow", "steps: []"]);
  const listing = [
    "index.html",
    "ibd-Chassis.html",
    "overview-Chassis.html",
    "sequence-BrakeFlow.html",
  ];
  assert.deepEqual(lensPlan(refs, composition, "compositions", listing)?.lenses.at(-1), {
    kind: "diagram",
    view: "ibd-Chassis",
  });
  assert.deepEqual(lensPlan(refs, sequence, "sequences", listing)?.lenses.at(-1), {
    kind: "diagram",
    view: "sequence-BrakeFlow",
  });
  const diagramOf = (text: string, layer: string, entries: string[] | undefined) =>
    lensPlan(refs, text, layer, entries)?.lenses.find((lens) => lens.kind === "diagram");
  // A case variant, a `~N` page or the SVG alone is not the element's page.
  assert.equal(diagramOf(composition, "compositions", ["ibd-chassis.html"]), undefined);
  assert.equal(diagramOf(composition, "compositions", ["ibd-Chassis~1.html"]), undefined);
  assert.equal(diagramOf(composition, "compositions", ["ibd-Chassis.svg"]), undefined);
  // views_root refused or unreadable.
  assert.equal(diagramOf(composition, "compositions", undefined), undefined);
  // Any other layer has no page, even when a file of that name is listed.
  assert.equal(diagramOf(doc(["name: Chassis"]), "swc", ["ibd-Chassis.html"]), undefined);
});

/** An index page holding only an elements block of *json*, read as the lens reads it. */
function indexBlock(json: string) {
  return parseElementsBlock(
    `<body><script type="application/json" id="swcraft-elements">${json}</script></body>`,
  );
}

test("lensPlan with the diagrams' index: the diagram lens on every element it lists", () => {
  const refs = shipped();
  const elements = indexBlock(
    JSON.stringify({
      "swc/chassis/Sensor.yaml": {
        views: ["ibd-Chassis", "nesting", "deployment"],
        members: { "ports/pSpeed": ["ibd-Chassis"] },
      },
      "connectors/C1.yaml": { views: ["ibd-Chassis"], members: {} },
      "compositions/Chassis.yaml": { views: ["ibd-Chassis", "ibd-Vehicle"], members: {} },
      "tasks/Unused.yaml": { views: [], members: {} },
    }),
  );
  assert.equal(elements.kind, "ok");
  const lastOf = (text: string, layer: string, file: string | undefined, listing: string[] = []) =>
    lensPlan(refs, text, layer, listing, { file, elements })?.lenses.at(-1);
  const show = (file: string) => ({ kind: "show-in-diagram", file });
  // An element on several views, and one on one view: Show in Diagram on the element.
  assert.deepEqual(
    lastOf(doc(["name: Sensor"]), "swc", "swc/chassis/Sensor.yaml"),
    show("swc/chassis/Sensor.yaml"),
  );
  assert.deepEqual(
    lastOf(doc(["name: C1"]), "connectors", "connectors/C1.yaml"),
    show("connectors/C1.yaml"),
  );
  // On no view: listed with none, or not listed at all — no lens.
  assert.equal(lastOf(doc(["name: Unused"]), "tasks", "tasks/Unused.yaml")?.kind, "impact");
  assert.equal(
    lastOf(doc(["name: ISpeed"]), "interfaces", "interfaces/ISpeed.yaml")?.kind,
    "impact",
  );
  // The file's name was not found in the index (no lexical or single real-path match).
  assert.equal(lastOf(doc(["name: Sensor"]), "swc", undefined)?.kind, "impact");
  // A composition keeps its own page and the direct open while its page is listed…
  assert.deepEqual(
    lastOf(doc(["name: Chassis"]), "compositions", "compositions/Chassis.yaml", [
      "ibd-Chassis.html",
    ]),
    { kind: "diagram", view: "ibd-Chassis" },
  );
  // …and is Show in Diagram when the index draws it and its page is not listed.
  assert.deepEqual(
    lastOf(doc(["name: Chassis"]), "compositions", "compositions/Chassis.yaml"),
    show("compositions/Chassis.yaml"),
  );
  // One lens only: the page's lens is not doubled by the index's.
  const both = lensPlan(refs, doc(["name: Chassis"]), "compositions", ["ibd-Chassis.html"], {
    file: "compositions/Chassis.yaml",
    elements,
  });
  assert.equal(both?.lenses.filter((lens) => lens.kind !== "references").length, 2);
});

test("lensPlan with the diagrams' index: a duplicate identity, no index and an unreadable one draw no lens", () => {
  const refs = shipped();
  const text = doc(["name: Sensor"]);
  // Two files declaring one identity: the generator's entries refuse both, so its
  // index lists neither file, and neither file's lens is drawn.
  const duplicate = indexBlock(
    JSON.stringify({ "connectors/C1.yaml": { views: ["ibd-Chassis"], members: {} } }),
  );
  for (const file of ["swc/chassis/Sensor.yaml", "swc/other/Sensor.yaml"]) {
    assert.equal(
      lensPlan(refs, text, "swc", [], { file, elements: duplicate })?.lenses.at(-1)?.kind,
      "impact",
      file,
    );
  }
  // No index: no `index.html`, or no index argument at all (the old call).
  const none = lensPlan(refs, text, "swc", [], {
    file: "swc/chassis/Sensor.yaml",
    elements: undefined,
  });
  assert.equal(none?.lenses.at(-1)?.kind, "impact");
  assert.equal(lensPlan(refs, text, "swc", [])?.lenses.at(-1)?.kind, "impact");
  // An unreadable index: no elements block (another release's index), malformed JSON, a wrong shape.
  for (const elements of [
    parseElementsBlock("<body><h1>Old index</h1></body>"),
    indexBlock("{"),
    indexBlock('{"swc/chassis/Sensor.yaml": {"views": "ibd-Chassis", "members": {}}}'),
  ]) {
    assert.notEqual(elements.kind, "ok");
    const plan = lensPlan(refs, text, "swc", [], { file: "swc/chassis/Sensor.yaml", elements });
    assert.equal(plan?.lenses.at(-1)?.kind, "impact", elements.kind);
  }
  // No identity line: no lens at all, the index notwithstanding.
  assert.equal(
    lensPlan(refs, doc(["type: application"]), "swc", [], {
      file: "swc/chassis/Sensor.yaml",
      elements: indexBlock(
        JSON.stringify({ "swc/chassis/Sensor.yaml": { views: ["ibd-Chassis"], members: {} } }),
      ),
    }),
    undefined,
  );
});

// --- The Impact view's documents: the detail, and the shared per-row placement ---

/** The 0-based line of *file* (under `examples/basic`'s model root) that is exactly *text*. */
function basicLine(file: string, text: string): number {
  const lines = fs.readFileSync(path.join(BASIC_MODEL, file), "utf8").split(/\r?\n/);
  const index = lines.indexOf(text);
  assert.notEqual(index, -1, `${file} holds no line '${text}'`);
  return index;
}

/** *file*'s identity line (`name: <name>`) under `examples/basic`'s model root, as a location list. */
function basicIdentity(file: string, name: string) {
  return [{ file: path.join(BASIC_MODEL, file), line: basicLine(file, `name: ${name}`) }];
}

test("the whole walk's rows keep their detail; an empty one is none", () => {
  const interfaceRows = parseImpactDocument(impactFixture("IExample.json")).matched;
  assert.deepEqual(interfaceRows.get("interface"), [
    { layer: "swc", name: "ExampleConsumerSWC", detail: "via port rIn" },
    { layer: "swc", name: "ExampleSWC", detail: "via port pOut" },
    {
      layer: "connector",
      name: "Example_to_Consumer",
      detail: "via ports ExampleSWC.pOut, ExampleConsumerSWC.rIn",
    },
    { layer: "composition", name: "Root", detail: "members ExampleSWC, ExampleConsumerSWC" },
    { layer: "task", name: "Task_10ms", detail: "runnable ExampleConsumerRun" },
    { layer: "sequence", name: "task10ms_consumer_cycle", detail: "step: ExampleConsumerRun" },
  ]);
  // The requirement's direct dependents carry `"detail": ""`: no detail key.
  const requirement = parseImpactDocument(impactFixture("REQ_EXAMPLE_001.json")).matched;
  assert.deepEqual(requirement.get("requirement")?.slice(0, 2), [
    { layer: "swc", name: "ExampleConsumerSWC" },
    { layer: "swc", name: "ExampleSWC" },
  ]);
  assert.equal(parseImpactDocument(impactFixture("NoSuchElement.json")).matched.size, 0);
  const root = parseImpactDocument(impactFixture("Root.json")).matched;
  assert.deepEqual([...root], [["composition", []]]);
});

test("a row's detail: a string is kept, an absent or non-string one is none, never a refusal", () => {
  const parsed = parseImpactDocument(
    impactDoc({
      interface: [
        { layer: "swc", name: "Kept", detail: "via port p" },
        { layer: "swc", name: "Absent" },
        { layer: "swc", name: "Number", detail: 3 },
        { layer: "swc", name: "Null", detail: null },
        { layer: "swc", name: "List", detail: ["via port p"] },
        { layer: "swc", name: "Empty", detail: "" },
      ],
    }),
  );
  assert.deepEqual(parsed.matched.get("interface"), [
    { layer: "swc", name: "Kept", detail: "via port p" },
    { layer: "swc", name: "Absent" },
    { layer: "swc", name: "Number" },
    { layer: "swc", name: "Null" },
    { layer: "swc", name: "List" },
    { layer: "swc", name: "Empty" },
  ]);
});

test("dependentLocations: each kind of row the whole walk holds opens at its identity line", () => {
  const refs = shipped();
  const parsed = parseImpactDocument(impactFixture("IExample.json"));
  const placed = (parsed.matched.get("interface") ?? []).map((row) =>
    dependentLocations(refs, row, "interfaces", parsed.name, BASIC_MODEL, diskReader),
  );
  assert.deepEqual(placed, [
    basicIdentity(path.join("swc", "example", "ExampleConsumerSWC.yaml"), "ExampleConsumerSWC"),
    basicIdentity(path.join("swc", "example", "ExampleSWC.yaml"), "ExampleSWC"),
    basicIdentity(path.join("connectors", "Example_to_Consumer.yaml"), "Example_to_Consumer"),
    basicIdentity(path.join("compositions", "Root.yaml"), "Root"),
    basicIdentity(path.join("tasks", "Task_10ms.yaml"), "Task_10ms"),
    basicIdentity(
      path.join("sequences", "task10ms_consumer_cycle.yaml"),
      "task10ms_consumer_cycle",
    ),
  ]);
});

test("dependentLocations under a requirement: a direct row's member lines, a transitive row's identity", () => {
  const refs = shipped();
  const parsed = parseImpactDocument(impactFixture("REQ_EXAMPLE_001.json"));
  const rows = parsed.matched.get("requirement") ?? [];
  const row = (name: string) => {
    const found = rows.find((candidate) => candidate.name === name);
    assert.ok(found, name);
    return found;
  };
  const place = (name: string, reader: Reader, model: string) =>
    dependentLocations(refs, row(name), "requirements", parsed.name, model, reader);
  // Direct, on disk: the one block-list member line naming the requirement.
  const swc = path.join("swc", "example", "ExampleSWC.yaml");
  const member = "- REQ_EXAMPLE_001@1";
  assert.deepEqual(place("ExampleSWC", diskReader, BASIC_MODEL), [
    {
      file: path.join(BASIC_MODEL, swc),
      line: basicLine(swc, member),
      start: 2,
      end: member.length,
    },
  ]);
  // Direct, a file naming it three times: every member line, in file order.
  const fake = at("swc", "example", "ExampleSWC.yaml");
  assert.deepEqual(place("ExampleSWC", requirementDependents(), MODEL_ROOT), [
    { file: fake, line: 4, start: 8, end: 23 },
    { file: fake, line: 8, start: 8, end: 25 },
    { file: fake, line: 10, start: 2, end: 19 },
  ]);
  // Transitive: the connector, the composition, the task and the sequence name no requirement.
  for (const [file, name] of [
    [path.join("connectors", "Example_to_Consumer.yaml"), "Example_to_Consumer"],
    [path.join("compositions", "Root.yaml"), "Root"],
    [path.join("tasks", "Task_10ms.yaml"), "Task_10ms"],
    [path.join("sequences", "task10ms_consumer_cycle.yaml"), "task10ms_consumer_cycle"],
  ]) {
    assert.deepEqual(place(name, diskReader, BASIC_MODEL), basicIdentity(file, name));
  }
  // Without the document's name, a direct dependent keeps its identity line too.
  assert.deepEqual(
    dependentLocations(refs, row("ExampleSWC"), "requirements", undefined, BASIC_MODEL, diskReader),
    basicIdentity(swc, "ExampleSWC"),
  );
});

test("dependentLocations for a root (no root layer, the empty string): its identity line, a requirement's id:", () => {
  // The Impact view's root click passes "": no relation targets it, so the file is not read for members.
  const refs = shipped();
  const requirement = path.join("requirements", "REQ_EXAMPLE_001.yaml");
  assert.deepEqual(
    dependentLocations(
      refs,
      { layer: "requirement", name: "REQ_EXAMPLE_001" },
      "",
      "REQ_EXAMPLE_001",
      BASIC_MODEL,
      diskReader,
    ),
    [
      {
        file: path.join(BASIC_MODEL, requirement),
        line: basicLine(requirement, "id: REQ_EXAMPLE_001"),
      },
    ],
  );
  assert.deepEqual(
    dependentLocations(
      refs,
      { layer: "interface", name: "IExample" },
      "",
      "IExample",
      BASIC_MODEL,
      diskReader,
    ),
    basicIdentity(path.join("interfaces", "IExample.yaml"), "IExample"),
  );
});

test("dependentLocations: an unknown token, or a file not found, places nothing", () => {
  const refs = shipped();
  const parsed = parseImpactDocument(impactFixture("unknown-token.json"));
  const rows = parsed.matched.get("interface") ?? [];
  const future = rows.find((row) => row.layer === "future_layer");
  assert.ok(future);
  const place = (row: ImpactRow) =>
    dependentLocations(refs, row, "interfaces", parsed.name, BASIC_MODEL, diskReader);
  assert.deepEqual(place(future), []);
  assert.deepEqual(place({ layer: "swc", name: "Missing" }), []);
});

test("locateSubject: a composite identity with a null field matches on its other fields", () => {
  const refs = shipped();
  const text = doc([
    "name: X",
    "runnables:",
    "- name: Run",
    "  writes:",
    "  - port: pIn",
    "  - port: pOut",
    "    element: raw",
  ]);
  const writes = [{ field: "runnables" }, { member: "Run" }, { field: "writes" }];
  assert.deepEqual(
    locateSubject(refs, "swc", "swc", text, [
      ...writes,
      { member: { port: "pIn", element: null } },
    ]),
    rangeOf(text, "  - port: pIn", "pIn"),
  );
});

// A key no field declares (`model.unknown-key`) inside an event: the event is a
// whole value whose identity is a mapping, matched over its string entries.
const SUBJECT_EVENTS = doc([
  "name: X",
  "ports:",
  "- name: pOut",
  "  intrface: ISig",
  "- name: pSrv",
  "  direction: provide",
  "runnables:",
  "- name: Other",
  "  events:",
  "  - type: timing",
  "    period: 0.02",
  "    perod: 0.02",
  "- name: R",
  "  events:",
  "  - type: init",
  "  - type: timing",
  "    period: 0.01",
  "    perod: 0.01",
  "  - type: operation",
  "    port: pSrv",
  "    operation: Op",
  "    oepration: Op",
  "  - type: operation",
  "    port: pSrv",
  "    operation: Op2",
  "    oepration: Op2",
  "  satisfies:",
  "  - REQ-12@3",
]);

test("locateSubject places a key inside an event, the event matched over its string entries", () => {
  const refs = shipped();
  const locate = (steps: Parameters<typeof locateSubject>[4]) =>
    locateSubject(refs, "swc", "swc", SUBJECT_EVENTS, steps);
  const events = [{ field: "runnables" }, { member: "R" }, { field: "events" }];
  // A key below a field-identity member: the key's columns on its own line.
  assert.deepEqual(
    locate([{ field: "ports" }, { member: "pOut" }, { key: "intrface" }]),
    rangeOf(SUBJECT_EVENTS, "  intrface: ISig", "intrface"),
  );
  // The runnable's only timing event, `type` its one string entry (`period` is a
  // number, not compared): the stray key inside that event, not the other runnable's.
  assert.deepEqual(
    locate([...events, { member: { type: "timing", period: 0.01 } }, { key: "perod" }]),
    rangeOf(SUBJECT_EVENTS, "    perod: 0.01", "perod"),
  );
  // An operation event matched by `type`, `port` and `operation`: one of two.
  assert.deepEqual(
    locate([
      ...events,
      { member: { type: "operation", port: "pSrv", operation: "Op2" } },
      { key: "oepration" },
    ]),
    rangeOf(SUBJECT_EVENTS, "    oepration: Op2", "oepration"),
  );
  // The event itself: its first compared entry's value columns.
  assert.deepEqual(
    locate([...events, { member: { type: "operation", port: "pSrv", operation: "Op" } }]),
    rangeOf(SUBJECT_EVENTS, "  - type: operation", "operation", 0),
  );
});

test("locateSubject: an event it cannot single out, and a step below a scalar whole value, answer undefined", () => {
  const refs = shipped();
  const locate = (text: string, steps: Parameters<typeof locateSubject>[4]) =>
    locateSubject(refs, "swc", "swc", text, steps);
  const events = [{ field: "runnables" }, { member: "R" }, { field: "events" }];
  // Two timing events of one runnable: their string entries are equal.
  const twoTimings = doc([
    "name: X",
    "runnables:",
    "- name: R",
    "  events:",
    "  - type: timing",
    "    period: 0.01",
    "    perod: 0.01",
    "  - type: timing",
    "    period: 0.02",
  ]);
  assert.equal(
    locate(twoTimings, [...events, { member: { type: "timing", period: 0.01 } }, { key: "perod" }]),
    undefined,
  );
  // A flow-style event has no key line to match.
  const flow = doc([
    "name: X",
    "runnables:",
    "- name: R",
    "  events:",
    "  - {type: timing, period: 0.01, perod: 0.01}",
  ]);
  assert.equal(
    locate(flow, [...events, { member: { type: "timing", period: 0.01 } }, { key: "perod" }]),
    undefined,
  );
  // A key inside a `disabled_modes` member: that collection names no discriminator,
  // so its mapping members are not matched.
  const disabled = doc([
    "name: X",
    "runnables:",
    "- name: R",
    "  events:",
    "  - type: timing",
    "    period: 0.01",
    "    disabled_modes:",
    "    - port: rMode",
    "      mode_group_ref: /M/G",
    "      mode_ref: /M/G/OFF",
    "      mdoe: x",
  ]);
  const mode = { port: "rMode", mode_group_ref: "/M/G", mode_ref: "/M/G/OFF" };
  assert.equal(
    locate(disabled, [
      ...events,
      { member: { type: "timing", period: 0.01, disabled_modes: [mode] } },
      { field: "disabled_modes" },
      { member: mode },
      { key: "mdoe" },
    ]),
    undefined,
  );
  // The event above it is still found: the list entry is not compared.
  assert.deepEqual(
    locate(disabled, [
      ...events,
      { member: { type: "timing", period: 0.01, disabled_modes: [mode] } },
      { field: "disabled_modes" },
    ]),
    rangeOf(disabled, "    disabled_modes:", "disabled_modes"),
  );
  // A mapping without its discriminator, or with it not a string, is no event identity.
  assert.equal(locate(SUBJECT_EVENTS, [...events, { member: { port: "pSrv" } }]), undefined);
  assert.equal(locate(SUBJECT_EVENTS, [...events, { member: { type: 1 } }]), undefined);
  // A `satisfies` member keeps today's answer: nothing below a scalar whole value.
  assert.equal(
    locate(SUBJECT_EVENTS, [
      { field: "runnables" },
      { member: "R" },
      { field: "satisfies" },
      { member: "REQ-12@3" },
      { key: "x" },
    ]),
    undefined,
  );
});
