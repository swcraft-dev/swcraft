// The editor's navigation core: the key path under the cursor, the one scalar reader, the
// reference lookup and the definition resolver — every decision Go to Definition makes, tested
// on text and a fake file system. No `vscode` import: this runs under plain `node --test`.
import assert from "node:assert/strict";
import * as fs from "node:fs";
import * as os from "node:os";
import * as path from "node:path";
import { test } from "node:test";

import {
  decodeModelText,
  hoverCard,
  itemExtent,
  itemScalarAt,
  keyPathAt,
  lineShapes,
  loadReferences,
  type Reader,
  ReferencesArtifactError,
  referenceAt,
  resolveDefinition,
  resolveElement,
  scalarValueAt,
  topLevelScalar,
} from "./navigationCore";
import {
  at,
  doc,
  edge,
  fakeReader,
  INDENTED_MEMORY,
  INDENTLESS_MEMORY,
  layer,
  lineOf,
  MODEL_ROOT,
  shipped,
  shippedText,
} from "./testSupport";

// --- loadReferences --------------------------------------------------------

test("the shipped references.json loads: every layer and every edge", () => {
  const refs = shipped();
  const raw = JSON.parse(shippedText()) as { layers: object; references: unknown[] };
  assert.equal(refs.layers.size, Object.keys(raw.layers).length);
  assert.equal(refs.references.length, raw.references.length);
  assert.ok(refs.references.length > 0);
  assert.equal(refs.layers.get("swc")?.nesting, "group");
  assert.equal(refs.layers.get("interfaces")?.discriminator, "kind");
  // The UUID metadata the lens reads, kept field by field.
  assert.equal(refs.layers.get("swc")?.topLevelKinds[0].carriesUuid, true);
  assert.equal(refs.layers.get("requirements")?.topLevelKinds[0].carriesUuid, false);
  const ports = refs.collections.find(
    (row) => row.layer === "swc" && row.paths.some((p) => p.path.join("/") === "ports"),
  );
  assert.deepEqual(ports?.uuidMemberKinds, ["port"]);
});

test("a malformed artifact is a refusal naming the key", () => {
  const base = JSON.parse(shippedText()) as {
    layers: Record<string, Record<string, unknown>>;
    references: Array<Record<string, unknown>>;
  };
  const cases: Array<[string, (document: typeof base) => unknown, RegExp]> = [
    ["no layers", (d) => ({ references: d.references }), /layers must be a non-empty object/],
    [
      "a layer without a token",
      (d) => {
        delete d.layers.swc.token;
        return d;
      },
      /layers\.swc\.token must be a non-empty string/,
    ],
    [
      "a layer without a guide page",
      (d) => {
        delete d.layers.interfaces.guidePage;
        return d;
      },
      /layers\.interfaces\.guidePage must be a non-empty string/,
    ],
    [
      "a guide page that is not a string",
      (d) => {
        d.layers.tasks.guidePage = ["reference/model/tasks"];
        return d;
      },
      /layers\.tasks\.guidePage must be a non-empty string/,
    ],
    [
      "a kind without a guide anchor",
      (d) => {
        delete (d.layers.interfaces.topLevelKinds as Array<Record<string, unknown>>)[1].guideAnchor;
        return d;
      },
      /layers\.interfaces\.topLevelKinds\[1\]\.guideAnchor must be a non-empty string/,
    ],
    [
      "a guide anchor that is not a string",
      (d) => {
        (d.layers.swc.topLevelKinds as Array<Record<string, unknown>>)[0].guideAnchor = 3;
        return d;
      },
      /layers\.swc\.topLevelKinds\[0\]\.guideAnchor must be a non-empty string/,
    ],
    [
      "a kind without its uuid flag",
      (d) => {
        delete (d.layers.swc.topLevelKinds as Array<Record<string, unknown>>)[0].carriesUuid;
        return d;
      },
      /layers\.swc\.topLevelKinds\[0\]\.carriesUuid must be true or false/,
    ],
    [
      "a uuid flag that is not a boolean",
      (d) => {
        (d.layers.swc.topLevelKinds as Array<Record<string, unknown>>)[0].carriesUuid = "yes";
        return d;
      },
      /layers\.swc\.topLevelKinds\[0\]\.carriesUuid must be true or false/,
    ],
    [
      "a discriminator value on a single-kind layer",
      (d) => {
        (d.layers.swc.topLevelKinds as Array<Record<string, unknown>>)[0].discriminatorValue = "x";
        return d;
      },
      /layers\.swc\.topLevelKinds\[0\]\.discriminatorValue/,
    ],
    [
      "no discriminator value on a multi-kind layer",
      (d) => {
        (
          d.layers.interfaces.topLevelKinds as Array<Record<string, unknown>>
        )[0].discriminatorValue = null;
        return d;
      },
      /layers\.interfaces\.topLevelKinds\[0\]\.discriminatorValue must be null exactly when/,
    ],
    [
      "references not an array",
      (d) => ({ layers: d.layers, references: {} }),
      /references must be an array/,
    ],
    [
      "an edge to an undeclared layer",
      (d) => {
        d.references[0].targetLayer = "nowhere";
        return d;
      },
      /references\[0\]\.targetLayer names 'nowhere', which is no layer/,
    ],
    [
      "an edge with no path",
      (d) => {
        d.references[0].paths = [];
        return d;
      },
      /references\[0\]\.paths must be a non-empty array/,
    ],
    [
      "a path step that is not a string",
      (d) => {
        d.references[0].paths = [{ topKind: "swc", path: ["ports", 1] }];
        return d;
      },
      /references\[0\]\.paths\[0\]\.path must hold non-empty strings only/,
    ],
  ];
  for (const [label, damage, message] of cases) {
    const copy = structuredClone(base);
    assert.throws(
      () => loadReferences(JSON.stringify(damage(copy))),
      (error: unknown) => error instanceof ReferencesArtifactError && message.test(error.message),
      label,
    );
  }
  assert.throws(() => loadReferences("{not json"), /references\.json: not JSON/);
  assert.throws(() => loadReferences("[]"), /the document must be an object/);
});

test("a row's sourceKind and sourceField are not read, so a damaged one leaves navigation on", () => {
  const base = JSON.parse(shippedText()) as { references: Array<Record<string, unknown>> };
  delete base.references[0].sourceKind;
  base.references[0].sourceField = 7;
  const refs = loadReferences(JSON.stringify(base));
  assert.equal(refs.references.length, base.references.length);
  assert.throws(() => loadReferences("[]"), /the document must be an object/);
});

// --- keyPathAt and scalarValueAt ------------------------------------------

const INDENTED_PORTS = doc([
  "name: C",
  "ports:",
  "  - name: rIn",
  "    direction: require",
  "    interface: ISig",
  "  - interface: IOther",
  "    name: rOut",
]);

const INDENTLESS_PORTS = doc([
  "name: C",
  "ports:",
  "- name: rIn",
  "  direction: require",
  "  interface: ISig",
  "- interface: IOther",
  "  name: rOut",
  "runnables: []",
]);

test("the key path of a key in a sequence item, in both sequence styles", () => {
  for (const text of [INDENTED_PORTS, INDENTLESS_PORTS]) {
    const line = lineOf(text, "interface: ISig");
    assert.deepEqual(keyPathAt(text, line), ["ports", "*", "interface"]);
    assert.equal(scalarValueAt(text, line), "ISig");
    // The key on the item's first line.
    const first = lineOf(text, "- interface: IOther");
    assert.deepEqual(keyPathAt(text, first), ["ports", "*", "interface"]);
    assert.equal(scalarValueAt(text, first), "IOther");
    assert.deepEqual(keyPathAt(text, lineOf(text, "- name: rIn")), ["ports", "*", "name"]);
    // A top-level key.
    assert.deepEqual(keyPathAt(text, 0), ["name"]);
  }
  // The sibling after an indentless sequence is a top-level key again.
  assert.deepEqual(keyPathAt(INDENTLESS_PORTS, lineOf(INDENTLESS_PORTS, "runnables")), [
    "runnables",
  ]);
});

test("a nested mapping: a connector end's swc", () => {
  const text = doc([
    "name: Conn",
    "from:",
    "  swc: A",
    "  port: p",
    "to:",
    "  swc: B",
    "  port: q",
  ]);
  assert.deepEqual(keyPathAt(text, lineOf(text, "swc: A")), ["from", "swc"]);
  assert.deepEqual(keyPathAt(text, lineOf(text, "swc: B")), ["to", "swc"]);
  assert.equal(scalarValueAt(text, lineOf(text, "swc: B")), "B");
});

test("two levels of sequences, in both styles", () => {
  const indented = doc([
    "name: I",
    "kind: client_server",
    "operations:",
    "  - name: op",
    "    arguments:",
    "      - name: a",
    "        application_type: T",
  ]);
  const indentless = doc([
    "name: I",
    "kind: client_server",
    "operations:",
    "- name: op",
    "  arguments:",
    "  - name: a",
    "    application_type: T",
  ]);
  for (const text of [indented, indentless]) {
    assert.deepEqual(keyPathAt(text, lineOf(text, "application_type")), [
      "operations",
      "*",
      "arguments",
      "*",
      "application_type",
    ]);
  }
});

test("blank, comment, flow and block-scalar lines answer nothing", () => {
  const text = doc([
    "name: C",
    "",
    "# a comment",
    "ports: []",
    "interface: [a, b]",
    "description: |",
    "  interface: ISig",
    "type: >",
    "  folded",
  ]);
  assert.equal(keyPathAt(text, 1), undefined);
  assert.equal(keyPathAt(text, 2), undefined);
  assert.equal(scalarValueAt(text, lineOf(text, "ports: []")), undefined);
  assert.equal(scalarValueAt(text, lineOf(text, "interface: [a, b]")), undefined);
  // A line inside a block scalar is text, not a key.
  assert.equal(keyPathAt(text, lineOf(text, "  interface: ISig")), undefined);
  assert.equal(scalarValueAt(text, lineOf(text, "description: |")), undefined);
  assert.equal(scalarValueAt(text, lineOf(text, "type: >")), undefined);
  // Out of range.
  assert.equal(keyPathAt(text, -1), undefined);
  assert.equal(keyPathAt(text, 99), undefined);
  assert.equal(scalarValueAt(text, 99), undefined);
});

test("value spelling: plain, quoted, a trailing comment, '#' inside quotes", () => {
  const cases: Array<[string, string | undefined]> = [
    ["interface: ISig", "ISig"],
    ["interface: 'ISig'", "ISig"],
    ['interface: "ISig"', "ISig"],
    ["interface: ISig # the port's interface", "ISig"],
    ['interface: "a#b"', "a#b"],
    ["interface: 'a#b' # c", "a#b"],
    ["interface: a#b", "a#b"],
    ['interface: "ISig" trailing', undefined],
    ['interface: "a\\"b"', undefined],
    ["interface: 'a''b'", undefined],
    ['interface: "open', undefined],
    ["interface:", undefined],
    ["interface: # only a comment", undefined],
    ["interface: &a ISig", undefined],
    ["interface: *a", undefined],
    ["interface: !!str ISig", undefined],
    ["interface: {a: b}", undefined],
    ["interface: - x", undefined],
    ["interface: a: b", undefined],
  ];
  for (const [line, expected] of cases) {
    assert.equal(scalarValueAt(doc(["name: C", line]), 1), expected, line);
  }
});

test("a plain scalar continued on a deeper line is not the line's text", () => {
  const text = doc(["ports:", "  - name: rIn", "    interface: ISig", "      Extra"]);
  assert.equal(scalarValueAt(text, 2), undefined);
  // A comment or a blank line between does not hide the continuation.
  const spaced = doc(["name: ISig", "", "  Extra"]);
  assert.equal(scalarValueAt(spaced, 0), undefined);
  // The next key of the same mapping is no continuation.
  assert.equal(scalarValueAt(INDENTED_PORTS, lineOf(INDENTED_PORTS, "- name: rIn")), "rIn");
});

test("the reference key repeated in its own mapping, before or after the line, answers nothing", () => {
  for (const text of [
    doc(["ports:", "  - name: rIn", "    interface: IOther", "    interface: ISig"]),
    doc(["ports:", "- name: rIn", "  interface: IOther", "  interface: ISig"]),
  ]) {
    assert.equal(keyPathAt(text, lineOf(text, "IOther")), undefined, "a repeat after");
    assert.equal(keyPathAt(text, lineOf(text, "ISig")), undefined, "a repeat before");
  }
  // The item's first key repeated further down the same item.
  const first = doc(["ports:", "  - interface: IOther", "    interface: ISig"]);
  assert.equal(keyPathAt(first, 1), undefined);
});

test("a repeated top-level ancestor, before or after the cursor's block, in both styles", () => {
  for (const text of [
    doc([
      "name: C",
      "ports:",
      "  - name: a",
      "    interface: X",
      "ports:",
      "  - name: b",
      "    interface: Y",
    ]),
    doc([
      "name: C",
      "ports:",
      "- name: a",
      "  interface: X",
      "ports:",
      "- name: b",
      "  interface: Y",
    ]),
  ]) {
    assert.equal(keyPathAt(text, lineOf(text, "interface: X")), undefined, "a second block after");
    assert.equal(keyPathAt(text, lineOf(text, "interface: Y")), undefined, "a first block before");
  }
});

test("a repeated nested parent answers nothing", () => {
  const connector = doc(["name: Conn", "from:", "  swc: A", "from:", "  swc: B"]);
  assert.equal(keyPathAt(connector, lineOf(connector, "swc: A")), undefined);
  assert.equal(keyPathAt(connector, lineOf(connector, "swc: B")), undefined);
  // A parent repeated inside one sequence item, in both styles.
  for (const text of [
    doc([
      "operations:",
      "  - name: op",
      "    arguments:",
      "      - application_type: T",
      "    arguments:",
      "      - application_type: U",
    ]),
    doc([
      "operations:",
      "- name: op",
      "  arguments:",
      "  - application_type: T",
      "  arguments:",
      "  - application_type: U",
    ]),
  ]) {
    assert.equal(keyPathAt(text, lineOf(text, "application_type: T")), undefined);
    assert.equal(keyPathAt(text, lineOf(text, "application_type: U")), undefined);
  }
});

test("the same key in two separate items: two mappings, both answer", () => {
  for (const text of [
    doc(["ports:", "  - name: a", "    interface: X", "  - name: b", "    interface: Y"]),
    doc(["ports:", "- name: a", "  interface: X", "- name: b", "  interface: Y"]),
  ]) {
    for (const [needle, value] of [
      ["interface: X", "X"],
      ["interface: Y", "Y"],
    ]) {
      assert.deepEqual(keyPathAt(text, lineOf(text, needle)), ["ports", "*", "interface"]);
      assert.equal(scalarValueAt(text, lineOf(text, needle)), value);
    }
  }
});

test("shapes the scanner does not read answer nothing", () => {
  // An indented top-level key, a top-level sequence, a document marker above
  // the path, a scalar-valued parent, a tab in the indentation.
  assert.equal(keyPathAt(doc([" name: C"]), 0), undefined);
  assert.equal(keyPathAt(doc(["- name: C"]), 0), undefined);
  assert.equal(keyPathAt(doc(["---", "name: C"]), 1), undefined);
  assert.equal(keyPathAt(doc(["ports: x", "  interface: ISig"]), 1), undefined);
  assert.equal(keyPathAt(doc(["ports:", "\tinterface: ISig"]), 1), undefined);
  assert.equal(scalarValueAt(doc(["name: ISig", "\tExtra"]), 0), undefined);
  // A bare `-` item and a nested `- -` sequence.
  assert.equal(keyPathAt(doc(["ports:", "  -", "    interface: ISig"]), 2), undefined);
  assert.equal(keyPathAt(doc(["ports:", "  - - interface: ISig"]), 1), undefined);
});

// --- topLevelScalar and referenceAt ----------------------------------------

test("a column-0 key: absent, one, two (refused), continued (refused), indented (not it)", () => {
  assert.deepEqual(topLevelScalar(doc(["kind: a"]), "kind"), {
    status: "one",
    line: 0,
    value: "a",
  });
  assert.deepEqual(topLevelScalar(doc(["name: x"]), "kind"), { status: "absent" });
  assert.deepEqual(topLevelScalar(doc(["kind: a", "kind: a"]), "kind"), { status: "refused" });
  assert.deepEqual(topLevelScalar(doc(["kind: a", "  Extra"]), "kind"), { status: "refused" });
  assert.deepEqual(topLevelScalar(doc(["ports:", "  - kind: a"]), "kind"), { status: "absent" });
});

test("the reference under the cursor: the edge its key path names", () => {
  const refs = shipped();
  const line = lineOf(INDENTLESS_PORTS, "interface: ISig");
  const path0 = keyPathAt(INDENTLESS_PORTS, line);
  assert.ok(path0);
  assert.equal(
    referenceAt(refs, INDENTLESS_PORTS, "swc", path0)?.field,
    "field:swc.port.interface",
  );
  // A key that is no reference.
  assert.equal(referenceAt(refs, INDENTLESS_PORTS, "swc", ["ports", "*", "direction"]), undefined);
  // An undeclared layer.
  assert.equal(referenceAt(refs, INDENTLESS_PORTS, "nowhere", path0), undefined);
});

test("the top-level discriminator decides between two edges of one field name", () => {
  const refs = shipped();
  const value = doc(["name: T", "kind: value_type", "base: uint8"]);
  const reference = doc(["name: T", "kind: reference_type", "base: Other"]);
  assert.equal(
    referenceAt(refs, value, "implementation_types", ["base"])?.targetLayer,
    "base_types",
  );
  assert.equal(
    referenceAt(refs, reference, "implementation_types", ["base"])?.targetLayer,
    "implementation_types",
  );
});

test("a multi-kind file answers only with exactly one readable discriminator line", () => {
  const refs = shipped();
  for (const [label, text] of [
    ["no kind line", doc(["name: T", "base: uint8"])],
    [
      "two equal kind lines",
      doc(["name: T", "kind: value_type", "kind: value_type", "base: uint8"]),
    ],
    ["two kind lines", doc(["name: T", "kind: value_type", "kind: reference_type", "base: uint8"])],
    ["a continued kind", doc(["name: T", "kind: value_type", "  Extra", "base: uint8"])],
    ["an undeclared kind", doc(["name: T", "kind: no_such_kind", "base: uint8"])],
  ]) {
    assert.equal(referenceAt(refs, text, "implementation_types", ["base"]), undefined, label);
  }
});

// --- a model file's bytes are decoded strictly ---------------------------------

test("decodeModelText refuses bytes that are not UTF-8 and keeps a byte-order mark", () => {
  assert.equal(decodeModelText(Buffer.from("name: ISig\n", "utf8")), "name: ISig\n");
  assert.equal(decodeModelText(Buffer.from([0x6e, 0x61, 0x6d, 0x65, 0x3a, 0x20, 0xff])), undefined);
  assert.equal(decodeModelText(Buffer.from("﻿name: ISig\n", "utf8")), "﻿name: ISig\n");
});

test("a target file that is not UTF-8 is unreadable: no definition, as for a missing file", () => {
  const refs = shipped();
  const project = fs.mkdtempSync(path.join(os.tmpdir(), "swcraft-nav-"));
  try {
    const interfaces = path.join(project, "interfaces");
    fs.mkdirSync(interfaces, { recursive: true });
    // `name: ISig` followed by a lone 0xFF byte: a loose decode would read the
    // identity line and answer; the loader refuses the file.
    fs.writeFileSync(
      path.join(interfaces, "ISig.yaml"),
      Buffer.concat([Buffer.from("name: ISig\n# ", "utf8"), Buffer.from([0xff, 0x0a])]),
    );
    const reader: Reader = {
      readText: (filePath) => decodeModelText(fs.readFileSync(filePath)),
      listDir: (directory) => fs.readdirSync(directory),
    };
    assert.equal(
      resolveDefinition(refs, edge(refs, "field:swc.port.interface"), "ISig", project, reader),
      undefined,
    );
  } finally {
    fs.rmSync(project, { recursive: true, force: true });
  }
});

test("a case-insensitive file system: the location carries the name on disk", () => {
  const refs = shipped();
  const reader = fakeReader({ [at("interfaces", "isig.yaml")]: doc(["name: ISig"]) });
  assert.deepEqual(
    resolveDefinition(refs, edge(refs, "field:swc.port.interface"), "ISig", MODEL_ROOT, reader),
    { file: at("interfaces", "isig.yaml"), line: 0 },
  );
});

test("several plain names in other cases: the exact spelling first, then code-unit order", () => {
  const interfaces = layer(shipped(), "interfaces");
  const files = {
    [at("interfaces", "isig.yaml")]: doc(["name: ISig"]),
    [at("interfaces", "ISIG.yaml")]: doc(["name: ISig"]),
  };
  // Neither is the exact spelling: `ISIG.yaml` sorts before `isig.yaml`.
  assert.deepEqual(resolveElement(interfaces, "ISig", MODEL_ROOT, fakeReader(files, true)), {
    file: at("interfaces", "ISIG.yaml"),
    line: 0,
  });
  // The exact spelling wins over both.
  const exact = { ...files, [at("interfaces", "ISig.yaml")]: doc(["name: ISig"]) };
  assert.deepEqual(resolveElement(interfaces, "ISig", MODEL_ROOT, fakeReader(exact, true)), {
    file: at("interfaces", "ISig.yaml"),
    line: 0,
  });
});

// --- CRLF text (a Windows-saved file) ------------------------------------------

test("CRLF text reads as LF text: key paths, values, the column-0 scalar and the hover", () => {
  const refs = shipped();
  const crlf = (text: string) => text.split("\n").join("\r\n");
  for (const ports of [INDENTED_PORTS, INDENTLESS_PORTS]) {
    const line = lineOf(ports, "interface: ISig");
    assert.deepEqual(keyPathAt(crlf(ports), line), keyPathAt(ports, line));
    assert.ok(keyPathAt(crlf(ports), line));
    assert.equal(scalarValueAt(crlf(ports), line), "ISig");
  }
  assert.deepEqual(topLevelScalar(crlf(doc(["name: T", "kind: a"])), "kind"), {
    status: "one",
    line: 1,
    value: "a",
  });
  const target = doc(["name: T10ms", "description: Runs every", "  10 ms", "period: 10"]);
  assert.equal(hoverCard(crlf(target), layer(refs, "tasks"))?.description, "Runs every 10 ms");
});

// --- the three sections of references.json -----------------------------------

test("the shipped artifact's relations, collections and member references load", () => {
  const refs = shipped();
  const raw = JSON.parse(shippedText()) as {
    relations: unknown[];
    collections: unknown[];
    memberReferences: unknown[];
  };
  assert.equal(refs.relations.length, raw.relations.length);
  assert.equal(refs.collections.length, raw.collections.length);
  assert.equal(refs.memberReferences.length, raw.memberReferences.length);
  assert.ok(refs.relations.length > 0 && refs.collections.length > 0);
  assert.ok(refs.memberReferences.length > 0);
  const accessible = refs.relations.find((edge) => edge.field.endsWith("memory.accessible"));
  assert.equal(accessible?.targetKind, "core");
  assert.equal(accessible?.resolution, "list-values");
  const element = refs.memberReferences.find((edge) => edge.field.endsWith("data_write.element"));
  assert.equal(element?.via, "port");
  assert.deepEqual(
    element?.collections.map((target) => [target.kind, target.identityField]),
    [
      ["sender_receiver", "name"],
      ["external_interface", null],
    ],
  );
});

test("a malformed relation, collection or member-reference row is a refusal naming the key", () => {
  type Rows = Array<Record<string, unknown>>;
  const base = JSON.parse(shippedText()) as {
    relations: Rows;
    collections: Rows;
    memberReferences: Rows;
  };
  const cases: Array<[string, (document: typeof base) => unknown, RegExp]> = [
    [
      "no relations section",
      (d) => {
        delete (d as Partial<typeof base>).relations;
        return d;
      },
      /relations must be an array/,
    ],
    [
      "no memberReferences section",
      (d) => {
        delete (d as Partial<typeof base>).memberReferences;
        return d;
      },
      /memberReferences must be an array/,
    ],
    [
      "a resolution no reader knows",
      (d) => {
        d.relations[0].resolution = "values";
        return d;
      },
      /relations\[0\]\.resolution must be one of list-values, map-keys, versioned-list-values/,
    ],
    [
      "a target kind the target layer does not hold",
      (d) => {
        d.relations[0].targetKind = "nowhere";
        return d;
      },
      /relations\[0\]\.targetKind names 'nowhere', which is no top-level kind of hardware/,
    ],
    [
      "a relation into no layer",
      (d) => {
        d.relations[0].targetLayer = "nowhere";
        return d;
      },
      /relations\[0\]\.targetLayer names 'nowhere', which is no layer/,
    ],
    [
      "a collection's collectionKind that is neither list nor map",
      (d) => {
        d.collections[0].collectionKind = "set";
        return d;
      },
      /collections\[0\]\.collectionKind must be one of list, map/,
    ],
    [
      "member kinds that are not strings",
      (d) => {
        d.collections[0].memberKinds = [1];
        return d;
      },
      /collections\[0\]\.memberKinds must be an array of non-empty strings/,
    ],
    [
      "a collection without its uuid member kinds",
      (d) => {
        delete d.collections[0].uuidMemberKinds;
        return d;
      },
      /collections\[0\]\.uuidMemberKinds must be an array of non-empty strings/,
    ],
    [
      "a collection with no path",
      (d) => {
        d.collections[0].paths = [];
        return d;
      },
      /collections\[0\]\.paths must be a non-empty array/,
    ],
    [
      "a member reference with no collection",
      (d) => {
        d.memberReferences[0].collections = [];
        return d;
      },
      /memberReferences\[0\]\.collections must be a non-empty array/,
    ],
    [
      "a member-reference collection on no layer",
      (d) => {
        (d.memberReferences[1].collections as Rows)[0].layer = "nowhere";
        return d;
      },
      /memberReferences\[1\]\.collections\[0\]\.layer names 'nowhere', which is no layer/,
    ],
    [
      "a via that is not a string or null",
      (d) => {
        d.memberReferences[1].via = 3;
        return d;
      },
      /memberReferences\[1\]\.via must be a non-empty string or null/,
    ],
  ];
  for (const [label, damage, message] of cases) {
    const copy = structuredClone(base);
    assert.throws(
      () => loadReferences(JSON.stringify(damage(copy))),
      (error: unknown) => error instanceof ReferencesArtifactError && message.test(error.message),
      label,
    );
  }
});

// --- the scalar item reader --------------------------------------------------

test("a scalar sequence item: its owner's path plus '*', and its value, in both styles", () => {
  for (const text of [INDENTED_MEMORY, INDENTLESS_MEMORY]) {
    assert.deepEqual(itemScalarAt(text, lineOf(text, "Core0")), {
      path: ["accessible", "*"],
      value: "Core0",
    });
    assert.equal(itemScalarAt(text, lineOf(text, "Core1"))?.value, "Core1");
    assert.equal(itemScalarAt(text, lineOf(text, "Core#2"))?.value, "Core#2");
    // A key line, the owner itself and a line past the list are no item.
    assert.equal(itemScalarAt(text, lineOf(text, "accessible:")), undefined);
    assert.equal(itemScalarAt(text, lineOf(text, "size: 1")), undefined);
    assert.equal(itemScalarAt(text, 99), undefined);
  }
});

test("a scalar item the reader refuses answers nothing", () => {
  for (const dash of ["  - ", "- "]) {
    const item = (value: string, ...after: string[]) =>
      doc(["name: RAM", "accessible:", `${dash}${value}`, ...after]);
    const cases: Array<[string, string]> = [
      ["an escaped double quote", item('"Co\\"re"')],
      ["a doubled single quote", item("'Co''re'")],
      ["an unclosed quote", item('"Core')],
      ["an anchor", item("&a Core0")],
      ["an alias", item("*a")],
      ["a tag", item("!t Core0")],
      ["a flow list", item("[A, B]")],
      ["a nested sequence", item("- Core0")],
      ["an empty item", item("")],
      ["a continued plain item", item("Core0", `${" ".repeat(dash.length + 2)}more`)],
    ];
    for (const [label, text] of cases) {
      assert.equal(itemScalarAt(text, 2), undefined, `${label} (${JSON.stringify(dash)})`);
    }
  }
  // A flow list has no item line; the owner's line is a key with a value.
  const flow = doc(["id: R1", "links: [A, B]"]);
  assert.equal(itemScalarAt(flow, 1), undefined);
});

test("the owner key repeated in its mapping, before or after the list, answers nothing", () => {
  for (const dash of ["  - ", "- "]) {
    const after = doc(["name: RAM", "accessible:", `${dash}Core0`, "accessible:", `${dash}Core1`]);
    assert.equal(itemScalarAt(after, 2), undefined);
    assert.equal(itemScalarAt(after, 4), undefined);
    const nested = doc(["name: M", "ports:", "- name: p", "  measures:", "  - x", "ports: []"]);
    assert.equal(itemScalarAt(nested, 4), undefined, "a repeated ancestor");
  }
});

test("lineShapes and itemExtent: an item runs to the line before the next at its dash column", () => {
  for (const text of [INDENTED_PORTS, INDENTLESS_PORTS]) {
    const shapes = lineShapes(text);
    const first = lineOf(text, "- name: rIn");
    assert.deepEqual(itemExtent(shapes, first), {
      first,
      last: lineOf(text, "interface: ISig"),
    });
    const second = lineOf(text, "- interface: IOther");
    assert.deepEqual(itemExtent(shapes, second), { first: second, last: lineOf(text, "rOut") });
    assert.equal(itemExtent(shapes, 0), undefined, "no dash");
  }
  const trailing = doc(["ports:", "- name: a", "", "  # note", "- name: b"]);
  assert.deepEqual(itemExtent(lineShapes(trailing), 1), { first: 1, last: 1 });
  assert.equal(itemExtent(lineShapes(doc(["x:", "- - a"])), 1), undefined);
});
