import assert from "node:assert/strict";
import * as fs from "node:fs";
import * as os from "node:os";
import * as path from "node:path";
import { test } from "node:test";

import {
  definitionTarget,
  hoverCard,
  MAX_GROUP_DEPTH,
  memberReferenceAt,
  type Reader,
  type References,
  referencesAnswer,
  relationAt,
  requestReader,
  resolveDefinition,
  resolveElement,
  resolveMemberReference,
  resolveRelation,
} from "./navigationCore";
import { readManifestPaths } from "./project";
import {
  at,
  capture,
  doc,
  edge,
  fakeReader,
  INDENTED_MEMORY,
  INDENTLESS_MEMORY,
  impactDoc,
  layer,
  lineOf,
  MODEL_ROOT,
  OPTIONS,
  parityVector,
  shipped,
  type ToolsVector,
} from "./testSupport";

// --- resolveDefinition -----------------------------------------------------

test("a port's interface resolves to interfaces/<name>.yaml at its identity line", () => {
  const refs = shipped();
  const reader = fakeReader({
    [at("interfaces", "ISig.yaml")]: doc(["# header", "name: ISig", "kind: sender_receiver"]),
  });
  assert.deepEqual(
    resolveDefinition(refs, edge(refs, "field:swc.port.interface"), "ISig", MODEL_ROOT, reader),
    { file: at("interfaces", "ISig.yaml"), line: 1 },
  );
});

test("a task's partition resolves into hardware/", () => {
  const refs = shipped();
  const reader = fakeReader({ [at("hardware", "P1.yaml")]: doc(["name: P1", "kind: partition"]) });
  assert.deepEqual(
    resolveDefinition(refs, edge(refs, "field:tasks.task.partition"), "P1", MODEL_ROOT, reader),
    { file: at("hardware", "P1.yaml"), line: 0 },
  );
});

test("a composition member's type resolves into the swc group that holds it", () => {
  const refs = shipped();
  const reader = fakeReader({
    [at("swc", "body", "Door.yaml")]: doc(["name: Door"]),
    [at("swc", "chassis", "Speed.yaml")]: doc(["name: Speed"]),
  });
  assert.deepEqual(
    resolveDefinition(
      refs,
      edge(refs, "field:compositions.composition_member.type"),
      "Speed",
      MODEL_ROOT,
      reader,
    ),
    { file: at("swc", "chassis", "Speed.yaml"), line: 0 },
  );
});

test("a plain candidate whose identity differs: the listing, and the ~N that holds the value", () => {
  const refs = shipped();
  const interfaceEdge = edge(refs, "field:swc.port.interface");
  // The case-insensitive file system answers isig.yaml for ISig.yaml.
  const insensitive = fakeReader({
    [at("interfaces", "isig.yaml")]: doc(["name: isig"]),
    [at("interfaces", "ISig~1.yaml")]: doc(["name: ISig"]),
  });
  assert.deepEqual(resolveDefinition(refs, interfaceEdge, "ISig", MODEL_ROOT, insensitive), {
    file: at("interfaces", "ISig~1.yaml"),
    line: 0,
  });
  // The ~N candidates are tried by N.
  const ordered = fakeReader({
    [at("interfaces", "ISig.yaml")]: doc(["name: Other"]),
    [at("interfaces", "ISig~10.yaml")]: doc(["name: ISig"]),
    [at("interfaces", "ISig~2.yaml")]: doc(["name: ISig"]),
    [at("interfaces", "ISig~1.yaml")]: doc(["name: Third"]),
  });
  assert.deepEqual(resolveDefinition(refs, interfaceEdge, "ISig", MODEL_ROOT, ordered), {
    file: at("interfaces", "ISig~2.yaml"),
    line: 0,
  });
});

test("one request's reader answers every name of a listing as a fresh reader does, listing it once", () => {
  const refs = shipped();
  const interfaceEdge = edge(refs, "field:swc.port.interface");
  const files = {
    [at("interfaces", "ISig.yaml")]: doc(["name: Other"]),
    [at("interfaces", "ISig~10.yaml")]: doc(["name: ISig"]),
    [at("interfaces", "ISig~2.yaml")]: doc(["name: ISig"]),
    [at("interfaces", "ISig~1.yaml")]: doc(["name: Third"]),
    [at("interfaces", "Other.yaml")]: doc(["name: Other"]),
    [at("interfaces", "isig~5.yaml")]: doc(["name: ISig~5"]),
  };
  const values = ["ISig", "Other", "ISig~5", "isig", "Third", "Missing"];
  const expected = values.map((value) =>
    resolveDefinition(refs, interfaceEdge, value, MODEL_ROOT, fakeReader(files)),
  );
  const base = fakeReader(files);
  let listings = 0;
  const counted: Reader = {
    readText: (file) => base.readText(file),
    listDir: (directory) => {
      listings += 1;
      return base.listDir(directory);
    },
  };
  const reader = requestReader(counted);
  assert.deepEqual(
    values.map((value) => resolveDefinition(refs, interfaceEdge, value, MODEL_ROOT, reader)),
    expected,
  );
  assert.equal(listings, 1);
  assert.deepEqual(expected.slice(0, 3), [
    { file: at("interfaces", "ISig~2.yaml"), line: 0 },
    { file: at("interfaces", "Other.yaml"), line: 0 },
    { file: at("interfaces", "isig~5.yaml"), line: 0 },
  ]);
});

test("a case-sensitive file system: the differently cased occupant, and the ~N names", () => {
  const refs = shipped();
  const interfaceEdge = edge(refs, "field:swc.port.interface");
  // `isig.yaml` declaring `ISig` is the element's own file (occupied by self).
  const self = fakeReader({ [at("interfaces", "isig.yaml")]: doc(["name: ISig"]) }, true);
  assert.deepEqual(resolveDefinition(refs, interfaceEdge, "ISig", MODEL_ROOT, self), {
    file: at("interfaces", "isig.yaml"),
    line: 0,
  });
  const suffixed = fakeReader(
    {
      [at("interfaces", "isig.yaml")]: doc(["name: IOther"]),
      [at("interfaces", "ISig~1.yaml")]: doc(["name: ISig"]),
    },
    true,
  );
  assert.deepEqual(resolveDefinition(refs, interfaceEdge, "ISig", MODEL_ROOT, suffixed), {
    file: at("interfaces", "ISig~1.yaml"),
    line: 0,
  });
  const casedSuffix = fakeReader(
    {
      [at("interfaces", "isig.yaml")]: doc(["name: IOther"]),
      [at("interfaces", "isig~1.yaml")]: doc(["name: ISig"]),
    },
    true,
  );
  assert.deepEqual(resolveDefinition(refs, interfaceEdge, "ISig", MODEL_ROOT, casedSuffix), {
    file: at("interfaces", "isig~1.yaml"),
    line: 0,
  });
});

test("only a single column-0 identity line confirms a candidate", () => {
  const refs = shipped();
  const interfaceEdge = edge(refs, "field:swc.port.interface");
  // A member's indented name equal to the value is not the identity.
  const member = fakeReader({
    [at("interfaces", "ISig.yaml")]: doc(["name: Other", "data_elements:", "  - name: ISig"]),
  });
  assert.equal(resolveDefinition(refs, interfaceEdge, "ISig", MODEL_ROOT, member), undefined);
  // Two identity lines, in either order: refused, and not passed over for a
  // candidate that would confirm.
  for (const lines of [
    ["name: ISig", "name: IOther"],
    ["name: IOther", "name: ISig"],
  ]) {
    const twice = fakeReader({
      [at("interfaces", "ISig.yaml")]: doc(lines),
      [at("interfaces", "ISig~1.yaml")]: doc(["name: ISig"]),
    });
    assert.equal(
      resolveDefinition(refs, interfaceEdge, "ISig", MODEL_ROOT, twice),
      undefined,
      lines.join(" / "),
    );
  }
  // A continued identity holds another value to the loader.
  const continued = fakeReader({ [at("interfaces", "ISig.yaml")]: doc(["name: ISig", "  Extra"]) });
  assert.equal(resolveDefinition(refs, interfaceEdge, "ISig", MODEL_ROOT, continued), undefined);
});

test("an absent target, and a value that is no single path segment, resolve nothing", () => {
  const refs = shipped();
  const interfaceEdge = edge(refs, "field:swc.port.interface");
  const reader = fakeReader({ [at("interfaces", "ISig.yaml")]: doc(["name: ISig"]) });
  assert.equal(resolveDefinition(refs, interfaceEdge, "INone", MODEL_ROOT, reader), undefined);
  for (const value of ["a/b", "a\\b", "..", ".", "", "   ", "A.", "a\u0000b", "a\nb"]) {
    assert.equal(
      resolveDefinition(refs, interfaceEdge, value, MODEL_ROOT, reader),
      undefined,
      value,
    );
  }
});

test("the model root is the manifest's, read through readManifestPaths", () => {
  const refs = shipped();
  const project = fs.mkdtempSync(path.join(os.tmpdir(), "swcraft-nav-"));
  try {
    fs.writeFileSync(path.join(project, "swcraft.yaml"), "model_root: arch\n", {
      encoding: "utf8",
    });
    fs.mkdirSync(path.join(project, "arch", "interfaces"), { recursive: true });
    fs.mkdirSync(path.join(project, "model", "interfaces"), { recursive: true });
    fs.writeFileSync(path.join(project, "arch", "interfaces", "ISig.yaml"), "name: ISig\n", {
      encoding: "utf8",
    });
    fs.writeFileSync(path.join(project, "model", "interfaces", "ISig.yaml"), "name: ISig\n", {
      encoding: "utf8",
    });
    const modelRoot = readManifestPaths(path.join(project, "swcraft.yaml")).resolved.model_root;
    const reader: Reader = {
      readText: (filePath) => fs.readFileSync(filePath, "utf8"),
      listDir: (directory) => fs.readdirSync(directory),
    };
    const found = resolveDefinition(
      refs,
      edge(refs, "field:swc.port.interface"),
      "ISig",
      modelRoot,
      reader,
    );
    assert.ok(found);
    assert.equal(
      path
        .relative(fs.realpathSync(project), fs.realpathSync(found.file))
        .split(path.sep)
        .join("/"),
      "arch/interfaces/ISig.yaml",
    );
  } finally {
    fs.rmSync(project, { recursive: true, force: true });
  }
});

// --- the resolver's places and spellings ---------------------------------------

test("a component stored flat in swc/ itself, and one nested deeper than one group, resolve", () => {
  const refs = shipped();
  const memberType = edge(refs, "field:compositions.composition_member.type");
  const reader = fakeReader({
    [at("swc", "Flat.yaml")]: doc(["name: Flat"]),
    [at("swc", "body", "front", "Deep.yaml")]: doc(["name: Deep"]),
    [at("swc", "body", "Door.yaml")]: doc(["name: Door"]),
  });
  assert.deepEqual(resolveDefinition(refs, memberType, "Flat", MODEL_ROOT, reader), {
    file: at("swc", "Flat.yaml"),
    line: 0,
  });
  assert.deepEqual(resolveDefinition(refs, memberType, "Deep", MODEL_ROOT, reader), {
    file: at("swc", "body", "front", "Deep.yaml"),
    line: 0,
  });
});

test("a component deeper than MAX_GROUP_DEPTH is not reached, and is reported unlocated", () => {
  const refs = shipped();
  const groups = Array.from({ length: MAX_GROUP_DEPTH + 1 }, (_, index) => `g${index}`);
  const atLimit = Array.from({ length: MAX_GROUP_DEPTH }, (_, index) => `g${index}`);
  const reader = fakeReader({
    [at("swc", ...atLimit, "Reached.yaml")]: doc(["name: Reached"]),
    [at("swc", ...groups, "TooDeep.yaml")]: doc(["name: TooDeep"]),
  });
  const swc = layer(refs, "swc");
  assert.deepEqual(resolveElement(swc, "Reached", MODEL_ROOT, reader), {
    file: at("swc", ...atLimit, "Reached.yaml"),
    line: 0,
  });
  assert.equal(resolveElement(swc, "TooDeep", MODEL_ROOT, reader), undefined);
  const answer = referencesAnswer(
    refs,
    capture({
      stdout: impactDoc({
        interface: [
          { layer: "swc", name: "Reached" },
          { layer: "swc", name: "TooDeep" },
        ],
      }),
    }),
    "interfaces",
    MODEL_ROOT,
    reader,
    OPTIONS,
  );
  assert.deepEqual(answer.locations, [{ file: at("swc", ...atLimit, "Reached.yaml"), line: 0 }]);
  assert.deepEqual(answer.message, {
    severity: "information",
    text:
      "SWCraft: Find All References: 1 dependent the CLI named could not be located in the " +
      "model files and is not listed: TooDeep (swc).",
  });
});

test("a nesting layer: groups in code-unit order, ~N inside a group, files are no groups", () => {
  const refs = shipped();
  const swc = layer(refs, "swc");
  // The same name in two groups (an invalid model): the first group by code-unit order.
  const twice = fakeReader({
    [at("swc", "b", "Twin.yaml")]: doc(["name: Twin"]),
    [at("swc", "a", "Twin.yaml")]: doc(["name: Twin"]),
  });
  assert.deepEqual(resolveElement(swc, "Twin", MODEL_ROOT, twice), {
    file: at("swc", "a", "Twin.yaml"),
    line: 0,
  });
  // A ~N file inside a group, behind a plain occupant in another case.
  const suffixed = fakeReader(
    {
      [at("swc", "g", "door.yaml")]: doc(["name: door"]),
      [at("swc", "g", "Door~1.yaml")]: doc(["name: Door"]),
      [at("swc", "Readme.yaml")]: doc(["name: Readme"]),
    },
    true,
  );
  assert.deepEqual(resolveElement(swc, "Door", MODEL_ROOT, suffixed), {
    file: at("swc", "g", "Door~1.yaml"),
    line: 0,
  });
});

test("a refused candidate in the first group ends the resolution: no later group is tried", () => {
  const swc = layer(shipped(), "swc");
  const reader = fakeReader({
    [at("swc", "a", "Door.yaml")]: doc(["name: Door", "name: Other"]),
    [at("swc", "b", "Door.yaml")]: doc(["name: Door"]),
  });
  assert.equal(resolveElement(swc, "Door", MODEL_ROOT, reader), undefined);
});

// --- the walk is lazy, the order unchanged ---------------------------------------

test("the group walk is lazy: a directory is listed only when no earlier place answered", () => {
  const swc = layer(shipped(), "swc");
  const files = {
    [at("swc", "Flat.yaml")]: doc(["name: Flat"]),
    [at("swc", "a", "Deep.yaml")]: doc(["name: Deep"]),
    [at("swc", "b", "Other.yaml")]: doc(["name: Other"]),
  };
  const counting = (): { reader: Reader; listed: string[] } => {
    const inner = fakeReader(files);
    const listed: string[] = [];
    return {
      listed,
      reader: {
        readText: inner.readText,
        listDir: (directory) => {
          listed.push(directory);
          return inner.listDir(directory);
        },
      },
    };
  };
  // A hit in the layer directory lists no group.
  const flat = counting();
  assert.deepEqual(resolveElement(swc, "Flat", MODEL_ROOT, flat.reader), {
    file: at("swc", "Flat.yaml"),
    line: 0,
  });
  assert.deepEqual(flat.listed, [at("swc")]);
  // A hit in `swc/a/` lists nothing after it (`swc/b/` is never asked).
  const deep = counting();
  assert.deepEqual(resolveElement(swc, "Deep", MODEL_ROOT, deep.reader), {
    file: at("swc", "a", "Deep.yaml"),
    line: 0,
  });
  assert.deepEqual(deep.listed, [at("swc"), at("swc", "Flat.yaml"), at("swc", "a")]);
  // A miss walks every place, in the documented order: the layer directory,
  // then each group before its siblings' (code-unit order), depth first.
  const miss = counting();
  assert.equal(resolveElement(swc, "Absent", MODEL_ROOT, miss.reader), undefined);
  assert.deepEqual(miss.listed, [
    at("swc"),
    at("swc", "Flat.yaml"),
    at("swc", "a"),
    at("swc", "a", "Deep.yaml"),
    at("swc", "b"),
    at("swc", "b", "Other.yaml"),
  ]);
});

// --- relations -------------------------------------------------------------------

function relationTarget(
  refs: References,
  text: string,
  layerName: string,
  line: number,
  reader: Reader,
) {
  const hit = relationAt(refs, text, layerName, line);
  return hit === undefined
    ? undefined
    : resolveRelation(refs, hit.edge, hit.value, MODEL_ROOT, reader);
}

/**
 * The id column of the trace leaf's split table, from the parity vector Python writes: the text
 * before the first `@`, and nothing for a member holding `:` — element rows included.
 */
const SPLIT_TABLE_IDS: ReadonlyArray<[string, string | undefined]> = (
  parityVector("tools.json") as ToolsVector
).trace.splitTable.map(([member, id]) => [member, id ?? undefined]);

function requirementReader() {
  return fakeReader({
    [at("requirements", "REQ-12.yaml")]: doc(["id: REQ-12", "version: 3"]),
    [at("requirements", "REQ_EXAMPLE_001.yaml")]: doc(["id: REQ_EXAMPLE_001", "version: 12"]),
  });
}

test("a component's satisfies item resolves to the requirement, version stripped, in both styles", () => {
  const refs = shipped();
  const reader = requirementReader();
  for (const dash of ["  - ", "- "]) {
    const text = doc([
      "name: Door",
      "satisfies:",
      `${dash}REQ-12@3`,
      `${dash}REQ-12`,
      `${dash}REQ-99@1`,
    ]);
    const hit = relationAt(refs, text, "swc", 2);
    assert.equal(hit?.edge.field, "field:swc.swc.satisfies");
    assert.equal(hit?.edge.resolution, "versioned-list-values");
    assert.equal(hit?.value, "REQ-12@3");
    const target = { file: at("requirements", "REQ-12.yaml"), line: 0 };
    assert.deepEqual(relationTarget(refs, text, "swc", 2, reader), target);
    assert.deepEqual(relationTarget(refs, text, "swc", 3, reader), target, "a bare id");
    assert.equal(relationTarget(refs, text, "swc", 4, reader), undefined, "no such requirement");
    // The same list in a layer that declares none is no relation.
    assert.equal(relationAt(refs, text, "connectors", 2), undefined);
  }
});

test("a port's and a runnable's satisfies item resolve at depth four", () => {
  const refs = shipped();
  const reader = requirementReader();
  const target = { file: at("requirements", "REQ-12.yaml"), line: 0 };
  for (const owner of ["ports", "runnables"]) {
    const text = doc([
      "name: Door",
      `${owner}:`,
      "  - name: pIn",
      "    satisfies:",
      "      - REQ-12@3",
    ]);
    const hit = relationAt(refs, text, "swc", 4);
    assert.equal(hit?.edge.field, `field:swc.${owner === "ports" ? "port" : "runnable"}.satisfies`);
    assert.deepEqual(relationTarget(refs, text, "swc", 4, reader), target, owner);
  }
});

test("the versioned strip agrees with test_trace.py's SPLIT_TABLE id column", () => {
  const refs = shipped();
  const reader = requirementReader();
  const satisfies = refs.relations.find((edge) => edge.field === "field:swc.swc.satisfies");
  const derived = refs.relations.find((edge) => edge.field.endsWith("requirement.derived_from"));
  assert.ok(satisfies && derived && SPLIT_TABLE_IDS.length > 0);
  for (const edge of [satisfies, derived]) {
    for (const [member, id] of SPLIT_TABLE_IDS) {
      const expected =
        id === undefined ? undefined : { file: at("requirements", `${id}.yaml`), line: 0 };
      assert.deepEqual(
        resolveRelation(refs, edge, member, MODEL_ROOT, reader),
        expected,
        `${edge.field}: ${member}`,
      );
    }
  }
  // A plain list-values relation strips nothing: `@` is part of its value.
  const accessible = refs.relations.find((edge) => edge.field.endsWith("memory.accessible"));
  assert.ok(accessible);
  const hardware = fakeReader({
    [at("hardware", "Core0.yaml")]: doc(["name: Core0", "kind: core"]),
  });
  assert.ok(resolveRelation(refs, accessible, "Core0", MODEL_ROOT, hardware));
  assert.equal(resolveRelation(refs, accessible, "Core0@1", MODEL_ROOT, hardware), undefined);
});

test("a memory's accessible core resolves; a processor of the same name does not", () => {
  const refs = shipped();
  const reader = fakeReader({
    [at("hardware", "Core0.yaml")]: doc(["name: Core0", "kind: core"]),
    [at("hardware", "CPU.yaml")]: doc(["name: CPU", "kind: processor"]),
  });
  for (const text of [INDENTED_MEMORY, INDENTLESS_MEMORY]) {
    assert.deepEqual(relationTarget(refs, text, "hardware", lineOf(text, "Core0"), reader), {
      file: at("hardware", "Core0.yaml"),
      line: 0,
    });
    const cpu = text.replace("Core0", "CPU");
    assert.equal(relationAt(refs, cpu, "hardware", lineOf(cpu, "CPU"))?.value, "CPU");
    assert.equal(relationTarget(refs, cpu, "hardware", lineOf(cpu, "CPU"), reader), undefined);
  }
  // A hardware file of another kind holds no accessible relation.
  const processor = INDENTLESS_MEMORY.replace("kind: memory", "kind: processor");
  assert.equal(relationAt(refs, processor, "hardware", lineOf(processor, "Core0")), undefined);
});

const COMPONENT_MEMORY = doc([
  "name: Brake",
  "memory:",
  "  RAM: 2048",
  "  'Flash': 10",
  "data_type_mappings:",
  "- BrakeMaps",
  "ports: []",
]);

test("a component's memory key and its mapping set resolve", () => {
  const refs = shipped();
  const reader = fakeReader({
    [at("hardware", "RAM.yaml")]: doc(["name: RAM", "kind: memory"]),
    [at("data_types", "mapping_sets", "BrakeMaps.yaml")]: doc(["name: BrakeMaps"]),
  });
  const ram = lineOf(COMPONENT_MEMORY, "RAM: 2048");
  assert.deepEqual(relationAt(refs, COMPONENT_MEMORY, "swc", ram)?.value, "RAM");
  assert.deepEqual(relationTarget(refs, COMPONENT_MEMORY, "swc", ram, reader), {
    file: at("hardware", "RAM.yaml"),
    line: 0,
  });
  // A quoted key is not one the key pattern reads.
  assert.equal(
    relationAt(refs, COMPONENT_MEMORY, "swc", lineOf(COMPONENT_MEMORY, "Flash")),
    undefined,
  );
  assert.equal(
    relationAt(refs, COMPONENT_MEMORY, "swc", lineOf(COMPONENT_MEMORY, "memory:")),
    undefined,
  );
  assert.deepEqual(
    relationTarget(refs, COMPONENT_MEMORY, "swc", lineOf(COMPONENT_MEMORY, "- BrakeMaps"), reader),
    { file: at("data_types", "mapping_sets", "BrakeMaps.yaml"), line: 0 },
  );
});

test("a relation whose target field is not the target's identity resolves nothing", () => {
  const refs = shipped();
  const reader = fakeReader({ [at("hardware", "Core0.yaml")]: doc(["name: Core0", "kind: core"]) });
  const accessible = refs.relations.find((edge) => edge.field.endsWith("memory.accessible"));
  assert.ok(accessible);
  assert.ok(resolveRelation(refs, accessible, "Core0", MODEL_ROOT, reader));
  assert.equal(
    resolveRelation(refs, { ...accessible, targetField: "kind" }, "Core0", MODEL_ROOT, reader),
    undefined,
  );
});

test("Go to Definition on a relation, and the hover's card of its target", () => {
  const refs = shipped();
  const reader = fakeReader({
    [at("hardware", "Core0.yaml")]: doc(["name: Core0", "kind: core", "description: First core"]),
  });
  const file = at("hardware", "RAM.yaml");
  const found = definitionTarget(
    refs,
    INDENTLESS_MEMORY,
    "hardware",
    lineOf(INDENTLESS_MEMORY, "Core0"),
    file,
    MODEL_ROOT,
    reader,
  );
  assert.deepEqual(found, {
    target: { file: at("hardware", "Core0.yaml"), line: 0 },
    targetLayer: "hardware",
    edgeKind: "relation",
  });
  const text = reader.readText(at("hardware", "Core0.yaml"));
  assert.ok(text);
  const card = hoverCard(text, layer(refs, "hardware"));
  assert.equal(card?.kind, "core");
  assert.equal(card?.description, "First core");
});

// --- member references -------------------------------------------------------

const COMPONENT_INDENTLESS = [
  "name: Brake",
  "ports:",
  "- name: pOut",
  "  direction: provide",
  "  interface: ISig",
  "- name: pStub",
  "  interface: IStub",
  "- name: pCs",
  "  interface: ICs",
  "- name: pLost",
  "  interface: INowhere",
  "- name: pBare",
  "runnables:",
  "- name: Run",
  "  writes:",
  "  - port: pOut",
  "    element: speed",
  "  - port: pStub",
  "    element: raw",
  "  reads:",
  "  - element: speed",
  "    port: pOut",
  "  calls:",
  "  - port: pCs",
  "    operation: Get",
  "  - port: pLost",
  "    operation: Get",
  "  - port: pBare",
  "    operation: Get",
];

// The same component hand-written: every sequence indented two columns past its owner.
const COMPONENT_INDENTED = [
  "name: Brake",
  "ports:",
  "  - name: pOut",
  "    direction: provide",
  "    interface: ISig",
  "  - name: pStub",
  "    interface: IStub",
  "  - name: pCs",
  "    interface: ICs",
  "  - name: pLost",
  "    interface: INowhere",
  "  - name: pBare",
  "runnables:",
  "  - name: Run",
  "    writes:",
  "      - port: pOut",
  "        element: speed",
  "      - port: pStub",
  "        element: raw",
  "    reads:",
  "      - element: speed",
  "        port: pOut",
  "    calls:",
  "      - port: pCs",
  "        operation: Get",
  "      - port: pLost",
  "        operation: Get",
  "      - port: pBare",
  "        operation: Get",
];

function component(indentless: boolean): string {
  return doc(indentless ? COMPONENT_INDENTLESS : COMPONENT_INDENTED);
}

const INTERFACE_FILES: Record<string, string> = {
  [at("interfaces", "ISig.yaml")]: doc([
    "name: ISig",
    "kind: sender_receiver",
    "data_elements:",
    "- name: speed",
    "  type: Speed_T",
    "- name: torque",
  ]),
  [at("interfaces", "IStub.yaml")]: doc([
    "name: IStub",
    "kind: external_interface",
    "data_elements:",
    "- raw",
    "- other",
    "operations:",
    "- raw",
  ]),
  [at("interfaces", "ICs.yaml")]: doc([
    "name: ICs",
    "kind: client_server",
    "operations:",
    "- name: Get",
    "  arguments:",
    "  - name: speed",
    "    direction: out",
  ]),
};

function memberTarget(text: string, line: number, reader: Reader = fakeReader(INTERFACE_FILES)) {
  const refs = shipped();
  const file = at("swc", "Brake.yaml");
  return definitionTarget(refs, text, "swc", line, file, MODEL_ROOT, reader);
}

test("a port: member reference resolves in the same buffer, to its ports item, in both styles", () => {
  for (const indentless of [true, false]) {
    const text = component(indentless);
    const line = lineOf(text, "- port: pOut");
    const hit = memberReferenceAt(shipped(), text, "swc", line);
    assert.equal(hit?.edge.field, "field:swc.data_write.port");
    assert.equal(hit?.value, "pOut");
    assert.deepEqual(memberTarget(text, line), {
      target: { file: at("swc", "Brake.yaml"), line: lineOf(text, "- name: pOut") },
      targetLayer: "swc",
      edgeKind: "memberReference",
    });
    // The read's port, on the item's second line.
    assert.equal(memberTarget(text, lineOf(text, "port: pOut", 1))?.target.line, 2);
  }
  // Two ports items of that name: none.
  const twice = doc([
    "name: Brake",
    "ports:",
    "- name: pOut",
    "- name: pOut",
    "runnables:",
    "- name: Run",
    "  writes:",
    "  - port: pOut",
  ]);
  assert.equal(memberTarget(twice, lineOf(twice, "- port: pOut")), undefined);
});

// A runnable's two exclusive area lists: each entry is `{area: X}`, a member reference ending
// at a key, into the component's own `exclusive_areas`; the edge comes from references.json.
const AREA_COMPONENT_INDENTLESS = [
  "name: SpeedEstimator",
  "runnables:",
  "- name: FilterSpeed",
  "  runs_inside:",
  "  - area: SpeedState",
  "- name: CalibrateOffsets",
  "  can_enter:",
  "  - area: OffsetTable",
  "  - area: Nowhere",
  "exclusive_areas:",
  "- name: SpeedState",
  "  description: Guards the filtered speed.",
  "- name: OffsetTable",
];

const AREA_COMPONENT_INDENTED = [
  "name: SpeedEstimator",
  "runnables:",
  "  - name: FilterSpeed",
  "    runs_inside:",
  "      - area: SpeedState",
  "  - name: CalibrateOffsets",
  "    can_enter:",
  "      - area: OffsetTable",
  "      - area: Nowhere",
  "exclusive_areas:",
  "  - name: SpeedState",
  "    description: Guards the filtered speed.",
  "  - name: OffsetTable",
];

test("an area: in runs_inside and in can_enter lands on its exclusive_areas item, in both styles", () => {
  for (const indentless of [true, false]) {
    const text = doc(indentless ? AREA_COMPONENT_INDENTLESS : AREA_COMPONENT_INDENTED);
    const refs = shipped();
    const file = at("swc", "SpeedEstimator.yaml");
    const reader = fakeReader({});
    const inside = lineOf(text, "- area: SpeedState");
    const hit = memberReferenceAt(refs, text, "swc", inside);
    assert.equal(hit?.edge.field, "field:swc.runs_inside_area.area");
    assert.equal(hit?.value, "SpeedState");
    assert.deepEqual(definitionTarget(refs, text, "swc", inside, file, MODEL_ROOT, reader), {
      target: { file, line: lineOf(text, "- name: SpeedState") },
      targetLayer: "swc",
      edgeKind: "memberReference",
    });
    const enter = lineOf(text, "- area: OffsetTable");
    assert.equal(
      memberReferenceAt(refs, text, "swc", enter)?.edge.field,
      "field:swc.can_enter_area.area",
    );
    assert.deepEqual(definitionTarget(refs, text, "swc", enter, file, MODEL_ROOT, reader)?.target, {
      file,
      line: lineOf(text, "- name: OffsetTable"),
    });
    // An area the component does not declare answers nothing.
    const nowhere = lineOf(text, "- area: Nowhere");
    assert.equal(definitionTarget(refs, text, "swc", nowhere, file, MODEL_ROOT, reader), undefined);
  }
});

// A data-received event names `port` and `element`, the pair a read names, as member
// references into the component's ports and through the port into its interface's data
// elements. The edges come from references.json, which matches by key path, not by the
// member's `type`, so an operation event's `port:` is navigable too (its field declares no
// memberReference).
const DATA_EVENT_COMPONENT_INDENTLESS = [
  "name: Brake",
  "ports:",
  "- name: rSpeed",
  "  direction: require",
  "  interface: ISig",
  "- name: rStub",
  "  direction: require",
  "  interface: IStub",
  "- name: pServe",
  "  interface: ICs",
  "runnables:",
  "- name: Filter",
  "  events:",
  "  - type: data",
  "    port: rSpeed",
  "    element: speed",
  "  - type: data",
  "    port: rStub",
  "    element: raw",
  "- name: Serve",
  "  events:",
  "  - type: operation",
  "    port: pServe",
  "    operation: Get",
];

const DATA_EVENT_COMPONENT_INDENTED = [
  "name: Brake",
  "ports:",
  "  - name: rSpeed",
  "    direction: require",
  "    interface: ISig",
  "  - name: rStub",
  "    direction: require",
  "    interface: IStub",
  "  - name: pServe",
  "    interface: ICs",
  "runnables:",
  "  - name: Filter",
  "    events:",
  "      - type: data",
  "        port: rSpeed",
  "        element: speed",
  "      - type: data",
  "        port: rStub",
  "        element: raw",
  "  - name: Serve",
  "    events:",
  "      - type: operation",
  "        port: pServe",
  "        operation: Get",
];

test("a data-received event's element: and port: land on the data element and the port, in both styles", () => {
  for (const indentless of [true, false]) {
    const text = doc(indentless ? DATA_EVENT_COMPONENT_INDENTLESS : DATA_EVENT_COMPONENT_INDENTED);
    const refs = shipped();
    const element = lineOf(text, "element: speed");
    const hit = memberReferenceAt(refs, text, "swc", element);
    assert.equal(hit?.edge.field, "field:swc.data_event.element");
    assert.equal(hit?.value, "speed");
    assert.deepEqual(memberTarget(text, element), {
      target: { file: at("interfaces", "ISig.yaml"), line: 3 },
      targetLayer: "interfaces",
      edgeKind: "memberReference",
    });
    // Through an external interface stub: the `- raw` line of its data_elements.
    assert.deepEqual(memberTarget(text, lineOf(text, "element: raw"))?.target, {
      file: at("interfaces", "IStub.yaml"),
      line: 3,
    });
    const port = lineOf(text, "port: rSpeed");
    assert.equal(
      memberReferenceAt(refs, text, "swc", port)?.edge.field,
      "field:swc.data_event.port",
    );
    assert.deepEqual(memberTarget(text, port)?.target, {
      file: at("swc", "Brake.yaml"),
      line: lineOf(text, "- name: rSpeed"),
    });
    // The stated side effect: an operation event's `port:` follows the same edge.
    assert.deepEqual(memberTarget(text, lineOf(text, "port: pServe"))?.target, {
      file: at("swc", "Brake.yaml"),
      line: lineOf(text, "- name: pServe"),
    });
    // An element the interface does not hold answers nothing.
    const missing = text.replace("element: speed", "element: brake");
    assert.equal(memberTarget(missing, lineOf(missing, "element: brake")), undefined);
  }
});

test("an element: resolves through the port's interface to its data element's name line", () => {
  for (const indentless of [true, false]) {
    const text = component(indentless);
    const reader = fakeReader(INTERFACE_FILES);
    assert.deepEqual(memberTarget(text, lineOf(text, "element: speed"), reader), {
      target: { file: at("interfaces", "ISig.yaml"), line: 3 },
      targetLayer: "interfaces",
      edgeKind: "memberReference",
    });
    // The read item names its element before its port.
    assert.equal(memberTarget(text, lineOf(text, "- element: speed"), reader)?.target.line, 3);
    // Through an external interface stub: the `- raw` line of its data_elements, not its operations.
    assert.deepEqual(memberTarget(text, lineOf(text, "element: raw"), reader)?.target, {
      file: at("interfaces", "IStub.yaml"),
      line: 3,
    });
  }
});

test("an operation: resolves to the client-server operation's name line, not an argument", () => {
  for (const indentless of [true, false]) {
    const text = component(indentless);
    assert.deepEqual(memberTarget(text, lineOf(text, "operation: Get"))?.target, {
      file: at("interfaces", "ICs.yaml"),
      line: 3,
    });
  }
});

test("a member reference that cannot be followed answers nothing, in both styles", () => {
  for (const indentless of [true, false]) {
    const text = component(indentless);
    const style = indentless ? "indentless" : "indented";
    // The write item `- port: pOut` / `element: speed`, whatever its indentation.
    const write = /- port: pOut\n( +)element: speed/;
    const rewrite = (replacement: string): string => {
      const changed = text.replace(write, replacement);
      assert.notEqual(changed, text, style);
      return changed;
    };
    // A port whose interface does not resolve, and a port with no interface line.
    assert.equal(memberTarget(text, lineOf(text, "operation: Get", 1)), undefined, style);
    assert.equal(memberTarget(text, lineOf(text, "operation: Get", 2)), undefined, style);
    // An element the interface does not hold.
    const missing = text.replace("element: speed", "element: brake");
    assert.equal(memberTarget(missing, lineOf(missing, "element: brake")), undefined, style);
    // The interface's kind holds no listed collection: an element through a client-server port.
    const wrongKind = rewrite("- port: pCs\n$1element: speed");
    assert.equal(memberTarget(wrongKind, lineOf(wrongKind, "element: speed")), undefined, style);
    // The same, the client-server interface carrying a stray `data_elements:` that
    // holds the name: the target's kind decides, not the key it happens to hold.
    const stray = fakeReader({
      ...INTERFACE_FILES,
      [at("interfaces", "ICs.yaml")]: doc([
        "name: ICs",
        "kind: client_server",
        "data_elements:",
        "- name: speed",
        "operations:",
        "- name: Get",
      ]),
    });
    assert.equal(
      memberTarget(wrongKind, lineOf(wrongKind, "element: speed"), stray),
      undefined,
      style,
    );
    // A sibling port: repeated in the item.
    const repeated = rewrite("- port: pOut\n$1element: speed\n$1port: pOut");
    assert.equal(memberTarget(repeated, lineOf(repeated, "element: speed")), undefined, style);
    // An item with no port: at all.
    const portless = rewrite("- element: speed");
    assert.equal(memberTarget(portless, lineOf(portless, "- element: speed")), undefined, style);
    // The interface's data element name repeated: two members, none.
    const doubled = fakeReader({
      ...INTERFACE_FILES,
      [at("interfaces", "ISig.yaml")]: doc([
        "name: ISig",
        "kind: sender_receiver",
        "data_elements:",
        "- name: speed",
        "- name: speed",
      ]),
    });
    assert.equal(memberTarget(text, lineOf(text, "element: speed"), doubled), undefined, style);
  }
});

test("resolveMemberReference is what definitionTarget answers through", () => {
  const refs = shipped();
  const text = component(true);
  const line = lineOf(text, "element: speed");
  const hit = memberReferenceAt(refs, text, "swc", line);
  assert.ok(hit);
  assert.deepEqual(
    resolveMemberReference(
      refs,
      hit,
      { text, line, file: at("swc", "Brake.yaml"), layer: "swc" },
      MODEL_ROOT,
      fakeReader(INTERFACE_FILES),
    ),
    { target: { file: at("interfaces", "ISig.yaml"), line: 3 }, targetLayer: "interfaces" },
  );
});

test("definitionTarget: a reference is still a reference, and a plain key is nothing", () => {
  const refs = shipped();
  const text = component(true);
  const reader = fakeReader(INTERFACE_FILES);
  assert.deepEqual(
    definitionTarget(
      refs,
      text,
      "swc",
      lineOf(text, "interface: ISig"),
      at("swc", "Brake.yaml"),
      MODEL_ROOT,
      reader,
    ),
    {
      target: { file: at("interfaces", "ISig.yaml"), line: 0 },
      targetLayer: "interfaces",
      edgeKind: "reference",
    },
  );
  assert.equal(
    definitionTarget(
      refs,
      text,
      "swc",
      lineOf(text, "direction"),
      at("swc", "Brake.yaml"),
      MODEL_ROOT,
      reader,
    ),
    undefined,
  );
});
