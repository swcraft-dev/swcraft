// UUID help: the lexical scan that decides the *assign UUIDs* lens, the element a file names, the
// argv of each run, the unsaved-file refusal, the dry run's count, and the three commands' runs over
// a recording fake host; then the duplicate-UUID quick fix on both files and the missing-UUID
// quick fix, each placed from a recorded `check-model` document.
//
// The fixtures under `src/fixtures/uuid/` are the product's own output, recorded from a copy of
// `examples/basic`:
//
//   .venv/bin/swcraft uuid assign --project swcraft.yaml        (every UUID of the model)
//
// whose `swc/example/ExampleSWC.yaml` is `ExampleSWC.yaml` here; then `uint8_base.yaml` copied as
// `uint8_copy_base.yaml` with its `name` changed and its `uuid` kept, and
//
//   .venv/bin/swcraft check-model --project swcraft.yaml --format json
//
// whose stdout is `check-model-duplicate.json`; and `check-model-missing.json`, that command's stdout
// over a copy of `examples/basic` as it ships (its UUIDs given by `swcraft uuid assign`) whose
// `swc/example/ExampleConsumerSWC.yaml` had every `uuid:` line removed by hand (held to a fresh run by
// packages/tools/tests/test_uuid_panel_fixtures.py). The dry run's sentences are the parity vector's
// (`uuidAssignDryRuns`, real CLI runs). Re-record them the same way when the CLI's output moves.
//
// What these do not reach: commands.ts's host (one expression per member), the VS Code objects
// navigationAdapter.ts makes of the records, and the CLI run itself, which is the CLI's tests'.

import assert from "node:assert/strict";
import * as fs from "node:fs";
import * as os from "node:os";
import * as path from "node:path";
import { after, test } from "node:test";

import { describeRunning } from "./commandCore";
import {
  DIAGNOSTIC_SOURCE,
  DUPLICATE_UUID_RULE,
  MISSING_UUID_RULE,
  parseCheckDocument,
  placeFinding,
} from "./diagnosticsCore";
import { codeLensRecords, fsRequestReader, quickFixRecords } from "./navigationFlow";
import {
  type DiagramsProject,
  diagramsProject,
  documentOf,
  FakeNavigationHost,
  HostRecorder,
  PROJECT_ROOT,
  parityVector,
  shippedReferences,
  type ToolsVector,
} from "./testSupport";
import {
  ASSIGN_ELEMENT_UUIDS_COMMAND,
  ASSIGN_UUIDS_BUTTON,
  ASSIGN_UUIDS_COMMAND,
  ASSIGN_UUIDS_FIX_TITLE,
  ASSIGN_UUIDS_LENS_TITLE,
  assignConfirmation,
  assignDryRunCount,
  bufferElement,
  decodeElement,
  fileSystemSpelling,
  lacksUuid,
  type PathSpelling,
  probeFoldsCase,
  RENEW_ELEMENT_UUIDS_COMMAND,
  RENEW_UUIDS_FIX_TITLE,
  UUID_HELP_REACH,
  UuidHelp,
  type UuidHelpHost,
  unsavedRefusal,
  uuidAssignArgv,
  uuidLensElement,
  uuidRenewArgv,
} from "./uuidHelp";
import type { ResolvedProject, SpawnCliResult } from "./viewRunHost";

const REFS = shippedReferences();
const FIXTURES = path.join(PROJECT_ROOT, "src", "fixtures", "uuid");
const ASSIGNED_SWC = fs.readFileSync(path.join(FIXTURES, "ExampleSWC.yaml"), "utf8");

const projects: DiagramsProject[] = [];
after(() => {
  for (const project of projects) {
    fs.rmSync(project.root, { recursive: true, force: true });
  }
});

function project(): DiagramsProject {
  const made = diagramsProject();
  projects.push(made);
  return made;
}

/** *text* without the one line that holds *needle*. */
function without(text: string, needle: string): string {
  const lines = text.split("\n");
  const at = lines.findIndex((line) => line.includes(needle));
  assert.ok(at >= 0, `the text holds ${needle}`);
  return [...lines.slice(0, at), ...lines.slice(at + 1)].join("\n");
}

/** *text* without any `uuid:` line, at any indent: a file written before the field existed. */
function withoutUuidLines(text: string): string {
  return text
    .split("\n")
    .filter((line) => !/^ *uuid: /.test(line))
    .join("\n");
}

/** The `uuid:` line at *indent* spaces that follows the line holding *anchor*. */
function uuidLineAfter(text: string, anchor: string, indent: number): string {
  const lines = text.split("\n");
  const from = lines.findIndex((line) => line.includes(anchor));
  const found = lines
    .slice(from)
    .find((line) => line.startsWith(`${" ".repeat(indent)}uuid: `) && line.trim().length > 6);
  assert.ok(found !== undefined, `a uuid line at ${indent} after ${anchor}`);
  return found;
}

// --- the scan ------------------------------------------------------------------

test("an element the CLI gave every UUID lacks none; one missing at any level is found", () => {
  assert.equal(lacksUuid(REFS, ASSIGNED_SWC, "swc"), false);
  assert.equal(uuidLensElement(REFS, ASSIGNED_SWC, "swc"), undefined);
  const missing: Record<string, string> = {
    element: ASSIGNED_SWC.split("\n").find((line) => line.startsWith("uuid: ")) ?? "",
    port: uuidLineAfter(ASSIGNED_SWC, "- name: pOut", 4),
    runnable: uuidLineAfter(ASSIGNED_SWC, "events:", 4),
    event: uuidLineAfter(ASSIGNED_SWC, "- type: timing", 8),
  };
  for (const [where, line] of Object.entries(missing)) {
    const text = without(ASSIGNED_SWC, line);
    assert.equal(lacksUuid(REFS, text, "swc"), true, where);
    assert.deepEqual(
      uuidLensElement(REFS, text, "swc"),
      { layer: "swc", identity: "ExampleSWC" },
      where,
    );
  }
});

test("examples/basic's component and task lack UUIDs once their uuid lines are removed; a kind carrying none never does", () => {
  const made = project();
  for (const [layer, file] of [
    ["swc", path.join("swc", "example", "ExampleSWC.yaml")],
    ["tasks", path.join("tasks", "Task_10ms.yaml")],
  ]) {
    const text = fs.readFileSync(path.join(made.modelRoot, file), "utf8");
    assert.equal(lacksUuid(REFS, text, layer), false, `${layer} as it ships`);
    assert.equal(lacksUuid(REFS, withoutUuidLines(text), layer), true, layer);
  }
  for (const [layer, file] of [
    ["requirements", path.join("requirements", "REQ_EXAMPLE_001.yaml")],
    ["sequences", path.join("sequences", "task10ms_consumer_cycle.yaml")],
    ["hardware", path.join("hardware", "CORE0.yaml")],
  ]) {
    const text = fs.readFileSync(path.join(made.modelRoot, file), "utf8");
    assert.equal(lacksUuid(REFS, withoutUuidLines(text), layer), false, layer);
  }
});

test("a uuid key nested deeper than the item, or in another item, does not count for it", () => {
  const nested = without(ASSIGNED_SWC, uuidLineAfter(ASSIGNED_SWC, "- name: pOut", 4)).replace(
    "    description: Example output port providing data",
    "    description: Example output port providing data\n    extra:\n      uuid: deeper",
  );
  assert.equal(lacksUuid(REFS, nested, "swc"), true);
});

test("the element is its identity line's, never the file name's", () => {
  assert.deepEqual(bufferElement(REFS, "name: Other\ntype: application\n", "swc"), {
    layer: "swc",
    identity: "Other",
  });
  assert.equal(bufferElement(REFS, "type: application\n", "swc"), undefined);
  assert.equal(bufferElement(REFS, "name: A\nname: B\n", "swc"), undefined);
  assert.deepEqual(bufferElement(REFS, "id: REQ-7\n", "requirements"), {
    layer: "requirements",
    identity: "REQ-7",
  });
});

// --- the argv, the refusal, the count ---------------------------------------------

test("each run's argv", () => {
  const element = { layer: "swc", identity: "ExampleSWC" };
  assert.deepEqual(uuidAssignArgv("swcraft.yaml", { element }), [
    "uuid",
    "assign",
    "--element",
    "swc:ExampleSWC",
    "--project",
    "swcraft.yaml",
  ]);
  assert.deepEqual(uuidAssignArgv("swcraft.yaml"), ["uuid", "assign", "--project", "swcraft.yaml"]);
  assert.deepEqual(uuidAssignArgv("swcraft.yaml", { dryRun: true }), [
    "uuid",
    "assign",
    "--dry-run",
    "--project",
    "swcraft.yaml",
  ]);
  assert.deepEqual(uuidRenewArgv("swcraft.yaml", element), [
    "uuid",
    "renew",
    "--element",
    "swc:ExampleSWC",
    "--project",
    "swcraft.yaml",
  ]);
});

/** A spelling that resolves no link and folds case as *folds* says. */
function spelling(folds: boolean, links: Record<string, string> = {}): PathSpelling {
  return { realpath: (candidate) => links[candidate] ?? candidate, foldsCase: () => folds };
}

test("an unsaved file under the model root refuses, named by its model-root-relative name", () => {
  const root = path.join("/w", "model");
  assert.equal(
    unsavedRefusal(
      [path.join("/w", "notes.md"), path.join(root, "swc", "example", "ExampleSWC.yaml")],
      root,
      spelling(false),
    ),
    "SWCraft: save or revert swc/example/ExampleSWC.yaml first; it has unsaved changes, and " +
      "swcraft uuid reads and writes the saved model files.",
  );
  assert.equal(unsavedRefusal([path.join("/w", "notes.md")], root, spelling(false)), undefined);
  assert.equal(unsavedRefusal([], root, spelling(false)), undefined);
});

test("a file spelled in another case is under the model root exactly where the file system folds case", () => {
  const root = path.join("/w", "model");
  const dirty = [path.join("/W", "Model", "swc", "example", "ExampleSWC.yaml")];
  if (process.platform === "win32") {
    // Windows' own path.relative compares case-insensitively and keeps the file's spelling, so the
    // file is under the root before the probe is asked, and named as it is spelled on disk.
    const named = /save or revert swc\/example\/ExampleSWC\.yaml first/;
    assert.match(unsavedRefusal(dirty, root, spelling(true)) ?? "", named);
    assert.match(unsavedRefusal(dirty, root, spelling(false)) ?? "", named);
    return;
  }
  // POSIX path.relative is case-sensitive: only the probe's answer puts the file under the root,
  // through the case-folded comparison, which names it in folded case.
  assert.match(
    unsavedRefusal(dirty, root, spelling(true)) ?? "",
    /save or revert swc\/example\/exampleswc\.yaml first/,
  );
  assert.equal(unsavedRefusal(dirty, root, spelling(false)), undefined);
});

test("a file reached through a link is judged by its real path", () => {
  const root = path.join("/w", "model");
  const linked = path.join("/elsewhere", "ExampleSWC.yaml");
  const real = path.join(root, "swc", "example", "ExampleSWC.yaml");
  assert.match(
    unsavedRefusal([linked], root, spelling(false, { [linked]: real })) ?? "",
    /save or revert swc\/example\/ExampleSWC\.yaml first/,
  );
  const unresolvable: PathSpelling = {
    realpath: () => {
      throw new Error("ENOENT");
    },
    foldsCase: () => false,
  };
  assert.match(unsavedRefusal([real], root, unresolvable) ?? "", /ExampleSWC\.yaml/);
});

test("the case probe answers what the temporary directory's own file system does", () => {
  const directory = fs.realpathSync.native(fs.mkdtempSync(path.join(os.tmpdir(), "swcraft-case-")));
  try {
    const upper = path.join(directory, "PROBE");
    fs.writeFileSync(upper, "", { encoding: "utf8" });
    const folds = fs.existsSync(path.join(directory, "probe"));
    assert.equal(probeFoldsCase(directory), folds);
    assert.equal(fileSystemSpelling().foldsCase(directory), folds);
  } finally {
    fs.rmSync(directory, { recursive: true, force: true });
  }
  assert.equal(probeFoldsCase(path.join(os.tmpdir(), "swcraft-no-such-directory-ÿ")), false);
});

test("the dry run's count is read from the CLI's own sentences", () => {
  const [would, nothing] = (parityVector("tools.json") as ToolsVector).cli.uuidAssignDryRuns;
  assert.deepEqual(assignDryRunCount(`${would}\n  swc:ExampleSWC\n`), {
    values: 47,
    elements: 31,
  });
  assert.equal(assignDryRunCount(`${nothing}\n`), undefined);
  assert.equal(
    assignConfirmation({ values: 47, elements: 31 }),
    "SWCraft: assign 47 UUID(s) in 31 element(s)? No existing UUID is replaced.",
  );
});

test("a command argument is an element only with a non-empty layer and identity", () => {
  assert.deepEqual(decodeElement({ layer: "swc", identity: "A" }), { layer: "swc", identity: "A" });
  for (const bad of [undefined, null, "swc:A", { layer: "swc" }, { layer: "", identity: "A" }]) {
    assert.equal(decodeElement(bad), undefined);
  }
});

// --- the runs --------------------------------------------------------------------

const RESOLVED: ResolvedProject = {
  workspaceRoot: "/w",
  manifestPath: path.join("/w", "swcraft.yaml"),
  manifestRelPath: "swcraft.yaml",
};

function result(exitCode: number, stdout = ""): SpawnCliResult {
  return { exitCode, stdout, stderr: "", spawnFailed: false };
}

/** A UUID host that records every act as one line of `events`, answering from its fields. */
class FakeUuidHelpHost extends HostRecorder<never> implements UuidHelpHost {
  project: ResolvedProject | undefined = RESOLVED;
  dirty: string[] = [];
  /** The unsaved files a spawn leaves behind, as a file edited while a run is awaited. */
  dirtiedBySpawn: string[] = [];
  runs: SpawnCliResult[] = [];
  answer = true;

  resolveManifestOrNotify(): ResolvedProject | undefined {
    this.count("resolveManifestOrNotify");
    return this.project;
  }
  resolveModelRoot(manifestPath: string): string | undefined {
    return path.join(path.dirname(manifestPath), "model");
  }
  dirtyFiles(): string[] {
    return this.dirty;
  }
  readonly spelling = spelling(false);
  executable(): string {
    return "/opt/swcraft";
  }
  showChannel(): void {
    this.events.push("channel");
  }
  async withRunIndicator<T>(commandId: string, text: string, task: () => Promise<T>): Promise<T> {
    this.events.push(`indicator ${commandId} ${text}`);
    return task();
  }
  async spawn(executable: string, argv: string[], cwd: string): Promise<SpawnCliResult> {
    this.events.push(`spawn ${executable} ${argv.join(" ")} @ ${cwd}`);
    this.dirty.push(...this.dirtiedBySpawn);
    return this.runs.shift() ?? result(0);
  }
  recordCliOutcome(commandId: string, label: string, run: SpawnCliResult): boolean {
    this.events.push(`outcome ${commandId} ${label} ${run.exitCode}`);
    return run.exitCode === 0;
  }
  inform(message: string): void {
    this.events.push(`inform ${message}`);
  }
  warn(message: string): void {
    this.events.push(`warn ${message}`);
  }
  async confirm(message: string, button: string): Promise<boolean> {
    this.events.push(`confirm ${message} [${button}]`);
    return this.answer;
  }
  async recheck(executable: string, workspaceRoot: string, manifestRelPath: string): Promise<void> {
    this.events.push(`recheck ${executable} ${workspaceRoot} ${manifestRelPath}`);
  }
}

const ELEMENT = { layer: "swc", identity: "ExampleSWC" };

test("the lens's run: assign for the element, under the indicator, then the model check", async () => {
  const host = new FakeUuidHelpHost();
  await new UuidHelp(host).assignElement(ELEMENT);
  assert.deepEqual(host.events, [
    "channel",
    `indicator ${ASSIGN_ELEMENT_UUIDS_COMMAND} ${describeRunning(ASSIGN_ELEMENT_UUIDS_COMMAND)}`,
    "spawn /opt/swcraft uuid assign --element swc:ExampleSWC --project swcraft.yaml @ /w",
    `outcome ${ASSIGN_ELEMENT_UUIDS_COMMAND} Assign UUIDs 0`,
    "recheck /opt/swcraft /w swcraft.yaml",
  ]);
});

test("the quick fix's run: renew for the element; a failed run is not followed by the model check", async () => {
  const host = new FakeUuidHelpHost();
  host.runs = [result(1)];
  await new UuidHelp(host).renewElement(ELEMENT);
  assert.deepEqual(host.events, [
    "channel",
    `indicator ${RENEW_ELEMENT_UUIDS_COMMAND} ${describeRunning(RENEW_ELEMENT_UUIDS_COMMAND)}`,
    "spawn /opt/swcraft uuid renew --element swc:ExampleSWC --project swcraft.yaml @ /w",
    `outcome ${RENEW_ELEMENT_UUIDS_COMMAND} Give New UUIDs 1`,
  ]);
});

test("an unsaved model file refuses every command before anything runs", async () => {
  for (const run of [
    (help: UuidHelp) => help.assignElement(ELEMENT),
    (help: UuidHelp) => help.renewElement(ELEMENT),
    (help: UuidHelp) => help.assignAll(),
  ]) {
    const host = new FakeUuidHelpHost();
    host.dirty = [path.join("/w", "model", "interfaces", "IExample.yaml")];
    await run(new UuidHelp(host));
    assert.deepEqual(host.events, [
      "warn SWCraft: save or revert interfaces/IExample.yaml first; it has unsaved changes, and " +
        "swcraft uuid reads and writes the saved model files.",
    ]);
  }
});

test("no project, or no element in the argument: nothing runs", async () => {
  const none = new FakeUuidHelpHost();
  none.project = undefined;
  await new UuidHelp(none).assignAll();
  assert.deepEqual(none.events, []);
  const junk = new FakeUuidHelpHost();
  await new UuidHelp(junk).assignElement("swc:ExampleSWC");
  assert.deepEqual(junk.events, []);
});

test("Assign UUIDs asks once with the dry run's count, then writes the whole model", async () => {
  const [would] = (parityVector("tools.json") as ToolsVector).cli.uuidAssignDryRuns;
  const host = new FakeUuidHelpHost();
  host.runs = [result(0, `${would}\n  swc:ExampleSWC\n`), result(0)];
  await new UuidHelp(host).assignAll();
  const indicator = `indicator ${ASSIGN_UUIDS_COMMAND} ${describeRunning(ASSIGN_UUIDS_COMMAND)}`;
  assert.deepEqual(host.events, [
    "channel",
    indicator,
    "spawn /opt/swcraft uuid assign --dry-run --project swcraft.yaml @ /w",
    `outcome ${ASSIGN_UUIDS_COMMAND} Assign UUIDs 0`,
    `confirm SWCraft: assign 47 UUID(s) in 31 element(s)? No existing UUID is replaced. [${ASSIGN_UUIDS_BUTTON}]`,
    "channel",
    indicator,
    "spawn /opt/swcraft uuid assign --project swcraft.yaml @ /w",
    `outcome ${ASSIGN_UUIDS_COMMAND} Assign UUIDs 0`,
    "recheck /opt/swcraft /w swcraft.yaml",
  ]);
});

test("Assign UUIDs: a model file left unsaved during the dry run refuses the write", async () => {
  const [would] = (parityVector("tools.json") as ToolsVector).cli.uuidAssignDryRuns;
  const host = new FakeUuidHelpHost();
  host.runs = [result(0, `${would}\n`)];
  host.dirtiedBySpawn = [path.join("/w", "model", "interfaces", "IExample.yaml")];
  await new UuidHelp(host).assignAll();
  assert.equal(host.events.filter((event) => event.startsWith("spawn ")).length, 1);
  assert.equal(
    host.events.at(-1),
    "warn SWCraft: save or revert interfaces/IExample.yaml first; it has unsaved changes, and " +
      "swcraft uuid reads and writes the saved model files.",
  );
});

test("Assign UUIDs: a declined question writes nothing; nothing to assign asks nothing", async () => {
  const [would, nothing] = (parityVector("tools.json") as ToolsVector).cli.uuidAssignDryRuns;
  const declined = new FakeUuidHelpHost();
  declined.answer = false;
  declined.runs = [result(0, `${would}\n`)];
  await new UuidHelp(declined).assignAll();
  assert.equal(declined.events.filter((event) => event.startsWith("spawn ")).length, 1);
  assert.equal(declined.events.at(-1)?.startsWith("confirm "), true);
  const done = new FakeUuidHelpHost();
  done.runs = [result(0, `${nothing}\n`)];
  await new UuidHelp(done).assignAll();
  assert.equal(done.events.at(-1), `inform SWCraft: ${nothing}`);
  assert.equal(done.events.filter((event) => event.startsWith("confirm ")).length, 0);
  // A refused dry run (a duplicated model) stops at its outcome.
  const refused = new FakeUuidHelpHost();
  refused.runs = [result(1)];
  await new UuidHelp(refused).assignAll();
  assert.equal(refused.events.at(-1), `outcome ${ASSIGN_UUIDS_COMMAND} Assign UUIDs 1`);
});

test("each method works taken off its instance, and its reach is UUID_HELP_REACH", async () => {
  const host = new FakeUuidHelpHost();
  const { assignAll, assignElement, renewElement } = new UuidHelp(host);
  await assignElement(ELEMENT);
  await renewElement(ELEMENT);
  await assignAll();
  assert.equal(host.queries.get("resolveManifestOrNotify"), 3, "each needs a project");
  assert.equal(host.events.filter((event) => event.startsWith("indicator ")).length, 3);
  assert.deepEqual(UUID_HELP_REACH, {
    assignAll: { spawns: true, needsProject: true, showsIndicator: true },
    assignElement: { spawns: true, needsProject: true, showsIndicator: true },
    renewElement: { spawns: true, needsProject: true, showsIndicator: true },
  });
});

// --- the lens and the quick fix in navigationFlow ------------------------------------

/** A navigation host over *made*. */
function navigationHost(made: DiagramsProject): FakeNavigationHost {
  const host = new FakeNavigationHost();
  host.root = made.root;
  host.model = made.modelRoot;
  return host;
}

test("the lens sits on the identity line and names the identity line's element under a ~N file name", () => {
  const made = project();
  const copy = path.join(made.modelRoot, "swc", "example", "ExampleSWC~2.yaml");
  const portUuid = uuidLineAfter(ASSIGNED_SWC, "- name: pOut", 4);
  fs.writeFileSync(
    copy,
    without(ASSIGNED_SWC, portUuid).replace(/^name: ExampleSWC$/m, "name: Other"),
    { encoding: "utf8" },
  );
  const lenses = codeLensRecords(navigationHost(made), REFS, documentOf(copy), (line) => line);
  assert.deepEqual(
    lenses.filter((lens) => lens.command.title === ASSIGN_UUIDS_LENS_TITLE),
    [
      {
        line: 0,
        command: {
          title: ASSIGN_UUIDS_LENS_TITLE,
          command: ASSIGN_ELEMENT_UUIDS_COMMAND,
          arguments: [{ layer: "swc", identity: "Other" }],
        },
      },
    ],
  );
  // The file the CLI gave every UUID: no such lens.
  const assigned = path.join(made.modelRoot, "swc", "example", "ExampleSWC.yaml");
  fs.writeFileSync(assigned, ASSIGNED_SWC, { encoding: "utf8" });
  assert.equal(
    codeLensRecords(navigationHost(made), REFS, documentOf(assigned), (line) => line).some(
      (lens) => lens.command.title === ASSIGN_UUIDS_LENS_TITLE,
    ),
    false,
  );
});

test("the duplicate-UUID quick fix is offered on both files, a command for each file's element and no edit", () => {
  const made = project();
  const base = path.join(made.modelRoot, "data_types", "base");
  for (const name of ["uint8_base.yaml", "uint8_copy_base.yaml"]) {
    fs.copyFileSync(path.join(FIXTURES, name), path.join(base, name));
  }
  const document = parseCheckDocument(
    fs.readFileSync(path.join(FIXTURES, "check-model-duplicate.json"), "utf8"),
  );
  assert.equal(document.findings.length, 2);
  const reader = fsRequestReader();
  const manifest = path.join(made.root, "swcraft.yaml");
  const placements = document.findings.map((finding) =>
    placeFinding(REFS, finding, made.modelRoot, manifest, reader),
  );
  assert.deepEqual(
    placements.map((placement) => path.basename(placement.file)).sort(),
    ["uint8_base.yaml", "uint8_copy_base.yaml"],
    "one entry in each file",
  );
  for (const placement of placements) {
    assert.equal(placement.code, DUPLICATE_UUID_RULE);
    const diagnostic = {
      source: DIAGNOSTIC_SOURCE,
      code: placement.code,
      message: placement.message,
      range: { start: { line: placement.line } },
    };
    const host = navigationHost(made);
    const fixes = quickFixRecords(host, REFS, documentOf(placement.file), [diagnostic], true);
    const identity = path.basename(placement.file, ".yaml");
    assert.deepEqual(fixes, [
      {
        title: RENEW_UUIDS_FIX_TITLE,
        command: {
          title: RENEW_UUIDS_FIX_TITLE,
          command: RENEW_ELEMENT_UUIDS_COMMAND,
          arguments: [{ layer: "base_types", identity }],
        },
        diagnostic,
      },
    ]);
    assert.deepEqual(host.targetsAsked, [], "no finding target is asked for a UUID entry");
    assert.deepEqual(host.events, [], "the fix runs nothing until it is picked");
    // Not invoked (the light bulb, a save): no fix.
    assert.deepEqual(
      quickFixRecords(host, REFS, documentOf(placement.file), [diagnostic], false),
      [],
    );
  }
});

test("the missing-UUID quick fix is offered on the warned file, the assign command for its element and no edit", () => {
  const made = project();
  const file = path.join(made.modelRoot, "swc", "example", "ExampleConsumerSWC.yaml");
  fs.writeFileSync(file, withoutUuidLines(fs.readFileSync(file, "utf8")), { encoding: "utf8" });
  const document = parseCheckDocument(
    fs.readFileSync(path.join(FIXTURES, "check-model-missing.json"), "utf8"),
  );
  assert.equal(document.findings.length, 1);
  const placement = placeFinding(
    REFS,
    document.findings[0],
    made.modelRoot,
    path.join(made.root, "swcraft.yaml"),
    fsRequestReader(),
  );
  assert.equal(placement.file, file);
  assert.equal(placement.code, MISSING_UUID_RULE);
  const diagnostic = {
    source: DIAGNOSTIC_SOURCE,
    code: placement.code,
    message: placement.message,
    range: { start: { line: placement.line } },
  };
  const host = navigationHost(made);
  assert.deepEqual(quickFixRecords(host, REFS, documentOf(file), [diagnostic], true), [
    {
      title: ASSIGN_UUIDS_FIX_TITLE,
      command: {
        title: ASSIGN_UUIDS_FIX_TITLE,
        command: ASSIGN_ELEMENT_UUIDS_COMMAND,
        arguments: [{ layer: "swc", identity: "ExampleConsumerSWC" }],
      },
      diagnostic,
    },
  ]);
  // The quick fix keeps its capital; the lens is lowercase like its neighbours.
  assert.equal(ASSIGN_UUIDS_FIX_TITLE, "Assign UUIDs");
  assert.equal(ASSIGN_UUIDS_LENS_TITLE, "assign UUIDs");
  assert.deepEqual(host.targetsAsked, [], "no finding target is asked for a UUID entry");
  assert.deepEqual(host.events, [], "the fix runs nothing until it is picked");
  assert.deepEqual(quickFixRecords(host, REFS, documentOf(file), [diagnostic], false), []);
  // The argv the fix's command runs is the lens's: assign for that element alone.
  assert.deepEqual(
    uuidAssignArgv("swcraft.yaml", { element: { layer: "swc", identity: "ExampleConsumerSWC" } }),
    ["uuid", "assign", "--element", "swc:ExampleConsumerSWC", "--project", "swcraft.yaml"],
  );
});
