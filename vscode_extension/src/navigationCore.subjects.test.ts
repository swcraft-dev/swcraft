import assert from "node:assert/strict";
import * as fs from "node:fs";
import * as path from "node:path";
import { test } from "node:test";

import {
  definitionTarget,
  HOVER_EXCERPT_LINES,
  hoverCard,
  hoverMarkdown,
  locateSubject,
  memberLinesOf,
  parseImpactDocument,
  type References,
  referenceLocations,
  referencesAnswer,
  requirementMemberLines,
} from "./navigationCore";
import {
  at,
  capture,
  doc,
  fakeReader,
  layer,
  lineOf,
  MODEL_ROOT,
  OPTIONS,
  PROJECT_ROOT,
  rangeOf,
  requirementDependents,
  shipped,
} from "./testSupport";

// --- the hover card ----------------------------------------------------------

test("the card: a discriminated layer's kind from its kind: line, the identity, no description", () => {
  const interfaces = layer(shipped(), "interfaces");
  assert.deepEqual(hoverCard(doc(["name: ISig", "kind: sender_receiver"]), interfaces), {
    kind: "sender_receiver",
    identity: "ISig",
    description: undefined,
    excerpt: "name: ISig\nkind: sender_receiver",
  });
});

test("the card: a single-kind layer's one kind, and a single-line description", () => {
  const tasks = layer(shipped(), "tasks");
  const card = hoverCard(doc(["name: T10ms", "description: Runs every 10 ms # cyclic"]), tasks);
  assert.equal(card?.kind, "task");
  assert.equal(card?.identity, "T10ms");
  assert.equal(card?.description, "Runs every 10 ms");
});

test("the card: a description the writer wrapped, a block, a quoted one", () => {
  const tasks = layer(shipped(), "tasks");
  const cases: Array<[string, string, string | undefined]> = [
    [
      "wrapped",
      doc(["name: T", "description: The first half", "  and the second half", "period: 10"]),
      "The first half and the second half",
    ],
    [
      "a | block",
      doc(["name: T", "description: |-", "  Line one", "", "  Line two", "period: 10"]),
      "Line one Line two",
    ],
    ["a > block", doc(["name: T", "description: >", "  Folded text"]), "Folded text"],
    ["single-quoted", doc(["name: T", "description: 'a # not a comment'"]), "a # not a comment"],
    [
      "double-quoted over two lines",
      doc(["name: T", 'description: "opens here', '  and closes here"']),
      "opens here and closes here",
    ],
    [
      "a member's description is not the target's",
      doc(["name: T", "runnables:", "  - name: R", "    description: a member's"]),
      undefined,
    ],
    ["two description lines", doc(["name: T", "description: one", "description: two"]), undefined],
    ["absent", doc(["name: T"]), undefined],
  ];
  for (const [label, text, expected] of cases) {
    assert.equal(hoverCard(text, tasks)?.description, expected, label);
  }
});

test("the card's excerpt is the file's first twelve lines", () => {
  const tasks = layer(shipped(), "tasks");
  const lines = ["name: T", ...Array.from({ length: 20 }, (_, index) => `# line ${index}`)];
  const card = hoverCard(doc(lines), tasks);
  assert.equal(HOVER_EXCERPT_LINES, 12);
  assert.deepEqual(card?.excerpt.split("\n"), lines.slice(0, 12));
});

test("no card: no identity, two kind: lines, a continued identity, a continued kind:", () => {
  const interfaces = layer(shipped(), "interfaces");
  const refused: Array<[string, string]> = [
    ["not found (no identity line)", doc(["kind: sender_receiver"])],
    ["two kind: lines, equal", doc(["name: I", "kind: sender_receiver", "kind: sender_receiver"])],
    [
      "two kind: lines, different",
      doc(["name: I", "kind: sender_receiver", "kind: client_server"]),
    ],
    ["no kind: line", doc(["name: I"])],
    ["an undeclared kind", doc(["name: I", "kind: nonsense"])],
    ["a continued identity", doc(["name: ISig", "  Extra", "kind: sender_receiver"])],
    ["a continued kind:", doc(["name: ISig", "kind: sender_receiver", "  Extra"])],
    ["two identity lines", doc(["name: ISig", "name: IOther", "kind: sender_receiver"])],
  ];
  for (const [label, text] of refused) {
    assert.equal(hoverCard(text, interfaces), undefined, label);
  }
});

test("the card as Markdown: model text escaped, the excerpt fenced past its own backticks", () => {
  const markdown = hoverMarkdown({
    kind: "sender_receiver",
    identity: "I_*Sig*",
    description: "see [here](x)",
    excerpt: "name: I_*Sig*\n# ```",
  });
  assert.equal(
    markdown,
    [
      "**sender\\_receiver** I\\_\\*Sig\\*",
      "see \\[here\\]\\(x\\)",
      "````yaml\nname: I_*Sig*\n# ```\n````",
    ].join("\n\n"),
  );
  const bare = hoverMarkdown({ kind: "task", identity: "T", description: undefined, excerpt: "x" });
  assert.equal(bare, "**task** T\n\n```yaml\nx\n```");
});

// --- a finding's subject located in its element's text ---------------------------

// The writer's indentless block sequences (`yaml.safe_dump(default_flow_style=False)`):
// every sequence at its owner key's own column.
const SUBJECT_INDENTLESS = doc([
  "name: SpeedCtrlSWC",
  "ports:",
  "- name: pOut",
  "  interface: ISig",
  "- name: pIn",
  "  interface: ISig",
  "  satisfies:",
  "  - REQ-11",
  "  - REQ-12@3",
  "runnables:",
  "- name: Run",
  "  writes:",
  "  - port: pOut",
  "    element: speed",
  "  - port: pOut",
  "    element: raw",
  "  satisfies:",
  "  - REQ-12@3",
  "memory:",
  "  RAM0: 2048",
  "satisfies:",
  "- REQ-12@3",
  "- 'REQ-13'",
]);

// The same component hand-written: every sequence indented past its owner.
const SUBJECT_INDENTED = doc([
  "name: SpeedCtrlSWC",
  "ports:",
  "  - name: pOut",
  "    interface: ISig",
  "  - name: pIn",
  "    interface: ISig",
  "    satisfies:",
  "      - REQ-11",
  "      - REQ-12@3",
  "runnables:",
  "  - name: Run",
  "    writes:",
  "      - port: pOut",
  "        element: speed",
  "      - port: pOut",
  "        element: raw",
  "    satisfies:",
  "      - REQ-12@3",
  "memory:",
  "  RAM0: 2048",
  "satisfies:",
  "  - REQ-12@3",
  "  - 'REQ-13'",
]);

test("locateSubject walks fields, identity members, whole-value members and keys, both sequence styles", () => {
  const refs = shipped();
  for (const text of [SUBJECT_INDENTLESS, SUBJECT_INDENTED]) {
    const locate = (steps: Parameters<typeof locateSubject>[4]) =>
      locateSubject(refs, "swc", "swc", text, steps);
    // A field holding a block: the key's columns.
    assert.deepEqual(locate([{ field: "memory" }]), rangeOf(text, "memory:", "memory"));
    // A member named by its identity field: the identity value's columns.
    assert.deepEqual(
      locate([{ field: "ports" }, { member: "pIn" }]),
      rangeOf(text, "- name: pIn", "pIn"),
    );
    // A last field inside that member, on a scalar: its own value, not another port's.
    assert.deepEqual(
      locate([{ field: "ports" }, { member: "pOut" }, { field: "interface" }]),
      rangeOf(text, "interface: ISig", "ISig", 0),
    );
    // The component's own link, a port's and a runnable's: the member value's columns.
    assert.deepEqual(
      locate([{ field: "satisfies" }, { member: "REQ-12@3" }]),
      rangeOf(text, "- REQ-12@3", "REQ-12@3", 2),
    );
    assert.deepEqual(
      locate([
        { field: "ports" },
        { member: "pIn" },
        { field: "satisfies" },
        { member: "REQ-12@3" },
      ]),
      rangeOf(text, "- REQ-12@3", "REQ-12@3", 0),
    );
    assert.deepEqual(
      locate([
        { field: "runnables" },
        { member: "Run" },
        { field: "satisfies" },
        { member: "REQ-12@3" },
      ]),
      rangeOf(text, "- REQ-12@3", "REQ-12@3", 1),
    );
    // A quoted whole value: its columns with the quotes.
    assert.deepEqual(
      locate([{ field: "satisfies" }, { member: "REQ-13" }]),
      rangeOf(text, "- 'REQ-13'", "'REQ-13'"),
    );
    // A map key.
    assert.deepEqual(
      locate([{ field: "memory" }, { key: "RAM0" }]),
      rangeOf(text, "RAM0:", "RAM0"),
    );
    // A composite identity: the one item whose identity fields read the dict's values.
    assert.deepEqual(
      locate([
        { field: "runnables" },
        { member: "Run" },
        { field: "writes" },
        { member: { port: "pOut", element: "raw" } },
      ]),
      rangeOf(text, "- port: pOut", "pOut", 1),
    );
  }
});

test("locateSubject answers undefined where the path does not resolve", () => {
  const refs = shipped();
  const locate = (text: string, steps: Parameters<typeof locateSubject>[4]) =>
    locateSubject(refs, "swc", "swc", text, steps);
  const text = SUBJECT_INDENTLESS;
  // An empty path is the element itself: the caller's identity line.
  assert.equal(locate(text, []), undefined);
  // A flow list has no item line.
  const flow = doc([
    "name: X",
    "satisfies: [REQ-12@3]",
    "ports:",
    "- name: p",
    "  satisfies: [REQ-12]",
  ]);
  assert.equal(locate(flow, [{ field: "satisfies" }, { member: "REQ-12@3" }]), undefined);
  assert.equal(
    locate(flow, [
      { field: "ports" },
      { member: "p" },
      { field: "satisfies" },
      { member: "REQ-12" },
    ]),
    undefined,
  );
  // A member, a field or a key the text does not hold.
  assert.equal(locate(text, [{ field: "ports" }, { member: "pGone" }]), undefined);
  assert.equal(locate(text, [{ field: "satisfies" }, { member: "REQ-99" }]), undefined);
  assert.equal(locate(text, [{ field: "description" }]), undefined);
  assert.equal(locate(text, [{ field: "memory" }, { key: "ROM0" }]), undefined);
  // A port's link sought on another port: the search stays inside the member reached.
  assert.equal(
    locate(text, [{ field: "ports" }, { member: "pOut" }, { field: "satisfies" }]),
    undefined,
  );
  // A member held twice, a composite matching two items, and one matching none.
  const twice = doc(["name: X", "satisfies:", "- REQ-12@3", "- REQ-12@3"]);
  assert.equal(locate(twice, [{ field: "satisfies" }, { member: "REQ-12@3" }]), undefined);
  const writes = [{ field: "runnables" }, { member: "Run" }, { field: "writes" }];
  assert.equal(locate(text, [...writes, { member: { port: "pOut" } }]), undefined);
  assert.equal(locate(text, [...writes, { member: { port: "pOut", element: "x" } }]), undefined);
  // A mapping where the collection names its members by a field.
  assert.equal(locate(text, [{ field: "ports" }, { member: { name: "pIn" } }]), undefined);
  // A collection the artifact does not declare there: a map's members are keys.
  assert.equal(locate(text, [{ field: "memory" }, { member: "RAM0" }]), undefined);
  // A step below a whole-value member.
  assert.equal(
    locate(text, [{ field: "satisfies" }, { member: "REQ-12@3" }, { field: "x" }]),
    undefined,
  );
  // A layer or a top-level kind the collection facts do not hold.
  assert.equal(
    locateSubject(refs, "swc", "core", text, [{ field: "ports" }, { member: "pIn" }]),
    undefined,
  );
});

// A finding on a field is about its value.
const SUBJECT_VALUES = doc([
  "name: BrakeSWC",
  "ports:",
  "- name: pBrake",
  "  interface: IPermittedBrake",
  "- name: pDouble",
  '  interface: "IPermittedBrake"  # quoted',
  "- name: pSingle",
  "  interface: 'IPermittedBrake'",
  "- name: pEmpty",
  "  interface:",
  "- name: pFlow",
  "  interface: [IA, IB]",
  "- name: pFolded",
  "  interface: |",
  "    IPermittedBrake",
  "- name: pTypo",
  "  intrface: ISig",
  "- name: pCommented",
  "  interface: ISig # the signal",
  "derived___from: REQ_1",
]);

test("locateSubject: a last field step on a scalar marks the value, quotes included", () => {
  const refs = shipped();
  const locate = (steps: Parameters<typeof locateSubject>[4]) =>
    locateSubject(refs, "swc", "swc", SUBJECT_VALUES, steps);
  const iface = (port: string) => [{ field: "ports" }, { member: port }, { field: "interface" }];
  // A reference finding: the name it refers to.
  assert.deepEqual(
    locate(iface("pBrake")),
    rangeOf(SUBJECT_VALUES, "  interface: IPermittedBrake", "IPermittedBrake"),
  );
  // A quoted value: its quotes too, and never the comment after it.
  assert.deepEqual(
    locate(iface("pDouble")),
    rangeOf(SUBJECT_VALUES, '  interface: "IPermittedBrake"', '"IPermittedBrake"'),
  );
  assert.deepEqual(
    locate(iface("pSingle")),
    rangeOf(SUBJECT_VALUES, "  interface: 'IPermittedBrake'", "'IPermittedBrake'"),
  );
  assert.deepEqual(
    locate(iface("pCommented")),
    rangeOf(SUBJECT_VALUES, "  interface: ISig # the signal", "ISig"),
  );
  // A top-level field on a scalar: its value.
  assert.deepEqual(
    locate([{ field: "name" }]),
    rangeOf(SUBJECT_VALUES, "name: BrakeSWC", "BrakeSWC"),
  );
});

test("locateSubject: a block, an empty or a refused value, a key step and an inner field keep the key", () => {
  const refs = shipped();
  const locate = (steps: Parameters<typeof locateSubject>[4]) =>
    locateSubject(refs, "swc", "swc", SUBJECT_VALUES, steps);
  const iface = (port: string) => [{ field: "ports" }, { member: port }, { field: "interface" }];
  // The *occurrence*-th `interface` key line: the empty one is a prefix of the others.
  const interfaceKey = (needle: string, occurrence = 0) =>
    rangeOf(SUBJECT_VALUES, needle, "interface", occurrence);
  // A block list below the key: the field as a whole, the key.
  assert.deepEqual(locate([{ field: "ports" }]), rangeOf(SUBJECT_VALUES, "ports:", "ports"));
  // An empty value, a flow list and a multi-line scalar: the key.
  assert.deepEqual(locate(iface("pEmpty")), interfaceKey("  interface:", 3));
  assert.deepEqual(locate(iface("pFlow")), interfaceKey("  interface: [IA, IB]"));
  assert.deepEqual(locate(iface("pFolded")), interfaceKey("  interface: |"));
  // A key step on a scalar — an undeclared key, at the top and inside a member: the stray key
  // itself, never its value.
  assert.deepEqual(
    locate([{ key: "derived___from" }]),
    rangeOf(SUBJECT_VALUES, "derived___from: REQ_1", "derived___from"),
  );
  assert.deepEqual(
    locate([{ field: "ports" }, { member: "pTypo" }, { key: "intrface" }]),
    rangeOf(SUBJECT_VALUES, "  intrface: ISig", "intrface"),
  );
  // A field step that is not last: the range is the last step's, as before —
  // the member's identity value, and an endpoint's stray key below its field.
  assert.deepEqual(
    locate([{ field: "ports" }, { member: "pBrake" }]),
    rangeOf(SUBJECT_VALUES, "- name: pBrake", "pBrake"),
  );
  const connector = doc(["name: A_to_B", "from:", "  component: A", "  port: pOut", "  prt: pOut"]);
  assert.deepEqual(
    locateSubject(refs, "connectors", "connector", connector, [{ field: "from" }, { key: "prt" }]),
    rangeOf(connector, "  prt: pOut", "prt"),
  );
});

test("memberLinesOf searches the whole text, or only the item it is given", () => {
  const text = SUBJECT_INDENTLESS;
  const all = memberLinesOf(text, ["runnables", "*", "writes"], "port", "pOut");
  assert.deepEqual(all, [lineOf(text, "- port: pOut", 0), lineOf(text, "- port: pOut", 1)]);
  const first = lineOf(text, "- port: pOut", 1);
  assert.deepEqual(
    memberLinesOf(text, ["runnables", "*", "writes"], "port", "pOut", { first, last: first + 1 }),
    [first],
  );
  assert.deepEqual(memberLinesOf(text, ["satisfies"], null, "REQ-12@3"), [
    lineOf(text, "- REQ-12@3", 2),
  ]);
});

// --- the element form and the member lines -------------------------------------

function derivedFrom(member: string, dash = "  - "): string {
  return doc(["id: REQ-20", "version: 1", "derived_from:", `${dash}${member}`]);
}

const ELEMENT_FILES: Record<string, string> = {
  [at("hardware", "Core0.yaml")]: doc(["name: Core0", "kind: core", "description: First core"]),
  [at("swc", "body", "Door.yaml")]: doc(["name: Door", "type: application"]),
  [at("connectors", "X.yaml")]: doc(["name: X"]),
  [at("requirements", "hardware.yaml")]: doc(["id: hardware", "version: 1"]),
};

test("a derived_from member in the element form resolves to the element; the hover is its layer's", () => {
  const refs = shipped();
  const reader = fakeReader(ELEMENT_FILES);
  const file = at("requirements", "REQ-20.yaml");
  for (const dash of ["  - ", "- "]) {
    const text = derivedFrom("hardware:Core0", dash);
    const found = definitionTarget(refs, text, "requirements", 3, file, MODEL_ROOT, reader);
    assert.deepEqual(found, {
      target: { file: at("hardware", "Core0.yaml"), line: 0 },
      targetLayer: "hardware",
      edgeKind: "relation",
    });
    const targetText = reader.readText(at("hardware", "Core0.yaml"));
    assert.ok(found && targetText);
    const card = hoverCard(targetText, layer(refs, found.targetLayer));
    assert.equal(card?.kind, "core", "the hover's facts are the hardware layer's");
    assert.equal(card?.description, "First core");
  }
  const swc = definitionTarget(
    refs,
    derivedFrom("swc:Door"),
    "requirements",
    3,
    file,
    MODEL_ROOT,
    reader,
  );
  assert.deepEqual(swc, {
    target: { file: at("swc", "body", "Door.yaml"), line: 0 },
    targetLayer: "swc",
    edgeKind: "relation",
  });
});

test("a bare token, an unknown token and connector:X resolve nothing in the element form", () => {
  const refs = shipped();
  const reader = fakeReader(ELEMENT_FILES);
  const file = at("requirements", "REQ-20.yaml");
  for (const member of ["hardware:", "nosuch:Core0", "connector:X", "hardware:Missing"]) {
    assert.equal(
      definitionTarget(refs, derivedFrom(member), "requirements", 3, file, MODEL_ROOT, reader),
      undefined,
      member,
    );
  }
  // A bare token holds no ':' and is read as a requirement id: it names the
  // requirement `hardware`, never the layer.
  assert.deepEqual(
    definitionTarget(refs, derivedFrom("hardware"), "requirements", 3, file, MODEL_ROOT, reader),
    {
      target: { file: at("requirements", "hardware.yaml"), line: 0 },
      targetLayer: "requirements",
      edgeKind: "relation",
    },
  );
  assert.equal(
    definitionTarget(
      refs,
      derivedFrom("hardware"),
      "requirements",
      3,
      file,
      MODEL_ROOT,
      fakeReader({ [at("hardware", "Core0.yaml")]: doc(["name: Core0", "kind: core"]) }),
    ),
    undefined,
    "no requirement named hardware",
  );
  // The element form is derived_from's alone: in a satisfies list it names nothing.
  const satisfies = doc(["name: Door", "satisfies:", "  - hardware:Core0"]);
  assert.equal(
    definitionTarget(refs, satisfies, "swc", 2, at("swc", "Door.yaml"), MODEL_ROOT, reader),
    undefined,
  );
});

/** The relation paths into `requirements` published for *layerName*'s kind *topKind*. */
function requirementPaths(refs: References, layerName: string, topKind: string): string[][] {
  return refs.relations
    .filter((edge) => edge.targetLayer === "requirements" && edge.sourceLayer === layerName)
    .flatMap((edge) => edge.paths.filter((entry) => entry.topKind === topKind))
    .map((entry) => [...entry.path]);
}

function linkedComponent(indentless: boolean, own: string, port: string, runnable: string): string {
  const d = indentless ? "- " : "  - ";
  const n = indentless ? "  " : "    ";
  return doc([
    "name: Door",
    "ports:",
    `${d}name: pOut`,
    `${n}satisfies:`,
    `${n}  - ${port}`,
    `${n}  - REQ-99@1`,
    "runnables:",
    `${d}name: Run`,
    `${n}satisfies:`,
    `${n}- ${runnable}`,
    "satisfies:",
    `${d}${own}`,
    `${d}REQ-77@2`,
  ]);
}

test("requirementMemberLines: the own, a port's and a runnable's link, stated, bare or malformed", () => {
  const refs = shipped();
  const paths = requirementPaths(refs, "swc", "swc");
  assert.equal(paths.length, 3);
  for (const indentless of [false, true]) {
    for (const [own, port, runnable] of [
      ["REQ-12@3", "REQ-12", "REQ-12@x"],
      ["REQ-12", "REQ-12@x", "'REQ-12@3'"],
    ]) {
      const text = linkedComponent(indentless, own, port, runnable);
      const lines = text.split("\n");
      const on = (line: number, value: string) => {
        const start = lines[line].indexOf(value);
        assert.notEqual(start, -1);
        return { line, start, end: start + value.length };
      };
      const expected = [on(4, port), on(9, runnable), on(11, own)];
      assert.deepEqual(requirementMemberLines(text, paths, "REQ-12"), expected, text);
      assert.equal(requirementMemberLines(text, paths, "REQ-77").length, 1);
      assert.deepEqual(requirementMemberLines(text, paths, "REQ-1"), [], "a prefix is no match");
    }
  }
});

test("requirementMemberLines: a flow list, a list at no published path, and no path, find nothing", () => {
  const refs = shipped();
  const paths = requirementPaths(refs, "swc", "swc");
  const flow = doc(["name: Door", "satisfies: [REQ-12@3]"]);
  assert.deepEqual(requirementMemberLines(flow, paths, "REQ-12"), []);
  const elsewhere = doc(["name: Door", "notes:", "  - REQ-12@3"]);
  assert.deepEqual(requirementMemberLines(elsewhere, paths, "REQ-12"), []);
  const own = doc(["name: Door", "satisfies:", "  - REQ-12@3"]);
  assert.deepEqual(requirementMemberLines(own, [], "REQ-12"), []);
  // A requirement's derived_from is its layer's own path.
  const derived = derivedFrom("REQ-12@3");
  assert.deepEqual(
    requirementMemberLines(
      derived,
      requirementPaths(refs, "requirements", "requirement"),
      "REQ-12",
    ),
    [{ line: 3, start: 4, end: 12 }],
  );
});

/**
 * The `impact` document recorded verbatim from the live CLI on an unmodified scratch copy of
 * `examples/basic`: `.venv/bin/python -m swcraft_tools.cli impact --project
 * <copy>/swcraft.yaml --format json --depth 1 -- REQ_EXAMPLE_001`.
 */
function recordedRequirementImpact(): string {
  return fs.readFileSync(
    path.join(PROJECT_ROOT, "src", "fixtures", "navigation", "impact-REQ_EXAMPLE_001.json"),
    "utf8",
  );
}

test("the recorded requirement impact parses with its name, the rows under the requirement token", () => {
  const parsed = parseImpactDocument(recordedRequirementImpact());
  assert.equal(parsed.name, "REQ_EXAMPLE_001");
  assert.deepEqual(parsed.matched.get("requirement"), [
    { layer: "swc", name: "ExampleConsumerSWC" },
    { layer: "swc", name: "ExampleSWC" },
  ]);
});

test("Find All References on a requirement: one location per member line, the declaration first", () => {
  const refs = shipped();
  const declaration = { file: at("requirements", "REQ_EXAMPLE_001.yaml"), line: 0 };
  const swc = at("swc", "example", "ExampleSWC.yaml");
  const answer = referencesAnswer(
    refs,
    capture({ stdout: recordedRequirementImpact() }),
    "requirements",
    MODEL_ROOT,
    requirementDependents(),
    { ...OPTIONS, declaration },
  );
  assert.deepEqual(answer, {
    locations: [
      declaration,
      // A flow list holds no member line: the identity line is the fallback.
      { file: at("swc", "example", "ExampleConsumerSWC.yaml"), line: 0 },
      { file: swc, line: 4, start: 8, end: 23 },
      { file: swc, line: 8, start: 8, end: 25 },
      { file: swc, line: 10, start: 2, end: 19 },
    ],
  });
  // A layer no versioned relation targets keeps the identity line, whatever the name.
  const located = referenceLocations(
    refs,
    {
      name: "REQ_EXAMPLE_001",
      matched: new Map([["interface", [{ layer: "swc", name: "ExampleSWC" }]]]),
    },
    "interfaces",
    MODEL_ROOT,
    requirementDependents(),
  );
  assert.deepEqual(located.locations, [{ file: swc, line: 0 }]);
  // A document without a name: the identity lines, as before.
  const nameless = referenceLocations(
    refs,
    { matched: parseImpactDocument(recordedRequirementImpact()).matched },
    "requirements",
    MODEL_ROOT,
    requirementDependents(),
  );
  assert.deepEqual(nameless.locations, [
    { file: at("swc", "example", "ExampleConsumerSWC.yaml"), line: 0 },
    { file: swc, line: 0 },
  ]);
});

test("Find All References on a requirement reaches a requirement's derived_from, and a block list beside a flow list", () => {
  const refs = shipped();
  const derived = at("requirements", "REQ_B.yaml");
  const mixed = at("swc", "example", "MixedSWC.yaml");
  const reader = fakeReader({
    [derived]: doc([
      "id: REQ_B",
      "version: 1",
      "derived_from:",
      "- hardware:Core0",
      "- REQ_EXAMPLE_001@1",
    ]),
    // Its own flow-list link has no item line; the port's block item is its one location.
    [mixed]: doc([
      "name: MixedSWC",
      "satisfies: [REQ_EXAMPLE_001@1]",
      "ports:",
      "- name: pOut",
      "  satisfies:",
      "  - REQ_EXAMPLE_001@1",
    ]),
  });
  const located = referenceLocations(
    refs,
    {
      name: "REQ_EXAMPLE_001",
      matched: new Map([
        [
          "requirement",
          [
            { layer: "requirement", name: "REQ_B" },
            { layer: "swc", name: "MixedSWC" },
          ],
        ],
      ]),
    },
    "requirements",
    MODEL_ROOT,
    reader,
  );
  assert.deepEqual(located, {
    locations: [
      { file: derived, line: 4, start: 2, end: 2 + "REQ_EXAMPLE_001@1".length },
      { file: mixed, line: 5, start: 4, end: 4 + "REQ_EXAMPLE_001@1".length },
    ],
    unlocated: [],
  });
});
