// The Trace Links view driven through a recording fake host over a temporary copy of the trace
// fixture project, its proposals file the panel fixtures' own: the write (the dirty check, the
// byte check, the exclusive `.partial`, the rename, the error path's reload), the queue and its
// flush, busy around a flow, Apply in the imports' dry-run sequence, Choose Mode and the search
// with their questions, the opens, the rows' click commands, and the reach table.
//
// What these do not reach: the host's VS Code implementation in commands.ts (one expression per
// member), the adapter's tree items, checkbox states, file watcher and `showPreviewTab`'s mapping
// of `previewTabOptions` onto `showTextDocument`, and the imports' tab as VS Code draws it.

import assert from "node:assert/strict";
import * as fs from "node:fs";
import * as os from "node:os";
import * as path from "node:path";
import { after, type TestContext, test } from "node:test";

import { describeRunning, EXPERIMENT_KINDS } from "./commandCore";
import { exited, FakeTraceLinksHost, PROJECT_ROOT, ran } from "./testSupport";
import {
  APPLY_REPORT_TITLE,
  BUSY_REFUSAL,
  buildTraceApplyArgv,
  buildTraceDocumentsArgv,
  buildTraceSearchArgv,
  CHANGED_ON_DISK,
  clearDecisions,
  DIRTY_REFUSAL,
  DISCARD_THEM_BUTTON,
  DROPPED_STILL_PENDING,
  droppedQuestion,
  notFoundMessage,
  PENDING_APPLY_BUTTON,
  PENDING_DISCARD_BUTTON,
  type ProposalsFile,
  pendingCount,
  pendingInDocument,
  pendingQuestion,
  readProposals,
  SEARCH_REFUSED_PENDING,
  STILL_PENDING,
  serializeProposals,
  type TraceAddress,
  tick,
} from "./traceCore";
import {
  NO_PROPOSALS_FILE,
  previewTabOptions,
  TRACE_FILE_KEY,
  TRACE_LINKS_REACH,
  TRACE_MODE_KEY,
  TRACE_MODES_KEY,
  TRACE_VIEW_ID,
  TRACE_WRITE_DELAY_MS,
  type TraceElement,
  TraceLinks,
  traceNodeCommand,
  writeFailedLine,
} from "./traceLinks";

const PANEL_FIXTURES = path.join(
  PROJECT_ROOT,
  "..",
  "packages",
  "tools",
  "tests",
  "fixtures",
  "trace_panel",
);
const PROPOSALS = "dist/experiments/trace/proposals.json";
const MANIFEST = "swcraft.yaml";
const BRK5: TraceAddress = { kind: "port", name: "pBrakeCmd", owner: "BrakeController" };

interface CliAnswers {
  documents: { stdout: string };
  applyDryRun: { stdout: string };
  applyNoChange: { stdout: string };
}
const ANSWERS = JSON.parse(
  fs.readFileSync(path.join(PANEL_FIXTURES, "cli_answers.json"), "utf8"),
) as CliAnswers;

const roots: string[] = [];
after(() => {
  for (const root of roots) {
    fs.rmSync(root, { recursive: true, force: true });
  }
});

function proposalsOf(name: string): ProposalsFile {
  const read = readProposals(fs.readFileSync(path.join(PANEL_FIXTURES, name)));
  assert.ok(!("error" in read));
  return read as ProposalsFile;
}

/** The canonical file with every decision cleared: nothing pending. */
function settledFile(): ProposalsFile {
  return clearDecisions(proposalsOf("canonical_proposals.json")).file;
}

interface Setup {
  root: string;
  file: string;
  host: FakeTraceLinksHost;
  links: TraceLinks;
}

/**
 * A copy of the trace fixture project with *proposals* as its proposals file (`null`: none), and the view on
 * it: the remembered file and *modes* read back, as `registerTraceView` does; *randomSuffix*
 * names the `.partial` file when given.
 */
function setup(
  proposals: ProposalsFile | null = proposalsOf("canonical_proposals.json"),
  modes?: { labelling: (string | null)[]; review: (string | null)[] },
  randomSuffix?: () => string,
): Setup {
  const root = fs.mkdtempSync(path.join(os.tmpdir(), "swcraft-trace-links-"));
  roots.push(root);
  fs.cpSync(path.join(PROJECT_ROOT, "src", "fixtures", "trace"), root, { recursive: true });
  const file = path.join(root, PROPOSALS);
  if (proposals !== null) {
    fs.mkdirSync(path.dirname(file), { recursive: true });
    fs.writeFileSync(file, serializeProposals(proposals), { encoding: "utf8" });
  }
  const host = new FakeTraceLinksHost({
    workspaceRoot: root,
    manifestPath: path.join(root, MANIFEST),
    manifestRelPath: MANIFEST,
  });
  host.model = path.join(root, "model");
  host.stored.set(TRACE_FILE_KEY, PROPOSALS);
  if (modes !== undefined) {
    host.stored.set(TRACE_MODES_KEY, modes);
  }
  const links = new TraceLinks(host, randomSuffix);
  links.restoreModes();
  links.available();
  host.events.length = 0;
  return { root, file, host, links };
}

/** A candidate row's node, as a context menu hands it over. */
function candidate(requirement: string, target: TraceAddress): unknown {
  return {
    kind: "trace",
    element: {
      kind: "row",
      id: `row:${requirement}`,
      item: { slot: "candidates", requirement, target },
    },
  };
}

function onDisk(file: string): string {
  return fs.readFileSync(file, "utf8");
}

/** Wait turn by turn until *ready* holds; fails rather than hangs. */
async function until(ready: () => boolean, what: string): Promise<void> {
  for (let turn = 0; turn < 500; turn += 1) {
    if (ready()) {
      return;
    }
    await new Promise((resolve) => setImmediate(resolve));
  }
  assert.fail(`never: ${what}`);
}

/** The document sets saved to `workspaceState`, in order. */
function savedModes(host: FakeTraceLinksHost): unknown[] {
  const prefix = `state ${TRACE_MODES_KEY} `;
  return host.events
    .filter((event) => event.startsWith(prefix))
    .map((event) => JSON.parse(event.slice(prefix.length)));
}

/** *host*'s events, a saved document set spelled without its value. */
function withModesUnspelled(host: FakeTraceLinksHost): string[] {
  const prefix = `state ${TRACE_MODES_KEY} `;
  return host.events.map((event) => (event.startsWith(prefix) ? prefix.trim() : event));
}

/** The busy key's values, in order. */
function busy(host: FakeTraceLinksHost): string[] {
  return host.events
    .filter((event) => event.startsWith("context swcraft.trace.busy "))
    .map((event) => event.slice("context swcraft.trace.busy ".length));
}

function spawns(host: FakeTraceLinksHost): string[] {
  return host.events.filter((event) => event.startsWith("spawn "));
}

function asks(host: FakeTraceLinksHost): string[] {
  return host.events.filter((event) => event.startsWith("ask "));
}

/** The CLI's answers: `--documents`, Apply's dry run and applied run, a search. */
function answering(
  host: FakeTraceLinksHost,
  answers: { apply?: string; search?: (argv: readonly string[]) => ReturnType<typeof ran> } = {},
): void {
  host.onSpawn = (argv) => {
    if (argv.includes("--documents")) {
      return ran(ANSWERS.documents.stdout);
    }
    if (argv.some((token) => token.startsWith("--apply="))) {
      return ran(answers.apply ?? ANSWERS.applyNoChange.stdout);
    }
    return answers.search?.(argv) ?? ran(`Generated proposals: ${PROPOSALS}\n`);
  };
}

// --- The write and its queue ----------------------------------------------------

test("a panel write compares the bytes on disk first and renames an exclusive .partial", async (t: TestContext) => {
  t.mock.timers.enable({ apis: ["setTimeout"] });
  // The rename: the edit lands whole, and no `.partial` is left beside it.
  const written = setup();
  written.links.traceAcceptCommand(candidate("BRK-5", BRK5));
  await written.links.flushTraceWrites();
  const expected = serializeProposals(
    (tick(proposalsOf("canonical_proposals.json"), "BRK-5", BRK5) as { file: ProposalsFile }).file,
  );
  assert.equal(onDisk(written.file), expected);
  assert.deepEqual(
    fs.readdirSync(path.dirname(written.file)).filter((name) => name.endsWith(".partial")),
    [],
  );
  assert.deepEqual(
    written.host.events.filter((event) => /^(warn|error) /.test(event)),
    [],
  );

  // The byte check: a file changed on disk is reloaded, warned about and not written over.
  const changed = setup();
  changed.links.traceAcceptCommand(candidate("BRK-5", BRK5));
  const theirs = serializeProposals(settledFile());
  fs.writeFileSync(changed.file, theirs, { encoding: "utf8" });
  await changed.links.flushTraceWrites();
  assert.equal(onDisk(changed.file), theirs);
  assert.ok(changed.host.events.includes(`warn ${CHANGED_ON_DISK}`));
  assert.equal(changed.links.proposals()?.requirements.length, settledFile().requirements.length);
  assert.equal(serializeProposals(changed.links.proposals() as ProposalsFile), theirs, "reloaded");

  // The dirty check: a buffer with unsaved changes is never written over.
  const dirty = setup();
  dirty.links.traceAcceptCommand(candidate("BRK-5", BRK5));
  const before = onDisk(dirty.file);
  dirty.host.dirty = true;
  await dirty.links.flushTraceWrites();
  assert.equal(onDisk(dirty.file), before);
  assert.ok(dirty.host.events.includes(`warn ${DIRTY_REFUSAL}`));

  // The exclusive `.partial`: a stale file of the same name is refused, and the view reloads.
  // The error path's cleanup removes that stale file too: it can only be an earlier write's
  // leftover, its name this writer's own pattern.
  const suffix = "0123456789abcdef";
  const stale = setup(undefined, undefined, () => suffix);
  const partial = `${stale.file}.${suffix}.partial`;
  fs.writeFileSync(partial, "stale", { encoding: "utf8" });
  let refused: unknown;
  try {
    fs.writeFileSync(partial, "", { flag: "wx" });
  } catch (error) {
    refused = error;
  }
  assert.ok(refused instanceof Error && /EEXIST/.test(refused.message));
  stale.links.traceAcceptCommand(candidate("BRK-5", BRK5));
  const kept = onDisk(stale.file);
  await stale.links.flushTraceWrites();
  assert.equal(onDisk(stale.file), kept, "nothing renamed over the file");
  assert.deepEqual(
    stale.host.events.filter((event) => event.startsWith("error ")),
    [`error ${writeFailedLine(refused)}`],
  );
  assert.ok(!fs.existsSync(partial), "the stale .partial is removed");
  assert.equal(
    serializeProposals(stale.links.proposals() as ProposalsFile),
    kept,
    "the view reloaded from disk, the edit dropped",
  );
});

test("an edit waits TRACE_WRITE_DELAY_MS, a second restarts the wait, and the flush writes at once and cancels it", async (t: TestContext) => {
  t.mock.timers.enable({ apis: ["setTimeout"] });
  const { file, links } = setup();
  const before = onDisk(file);
  links.traceAcceptCommand(candidate("BRK-5", BRK5));
  t.mock.timers.tick(TRACE_WRITE_DELAY_MS - 1);
  assert.equal(onDisk(file), before, "nothing written before the delay");
  links.traceRejectCommand(candidate("BRK-5", BRK5));
  t.mock.timers.tick(TRACE_WRITE_DELAY_MS - 1);
  assert.equal(onDisk(file), before, "the second edit restarted the wait");
  t.mock.timers.tick(1);
  assert.equal(onDisk(file), serializeProposals(links.proposals() as ProposalsFile));
  assert.notEqual(onDisk(file), before);

  const flushed = setup();
  const scheduled = t.mock.method(globalThis, "setTimeout");
  const cleared = t.mock.method(globalThis, "clearTimeout");
  flushed.links.traceAcceptCommand(candidate("BRK-5", BRK5));
  const timer = scheduled.mock.calls.at(-1)?.result;
  assert.notEqual(timer, undefined, "the edit scheduled its write");
  const calls = cleared.mock.callCount();
  await flushed.links.flushTraceWrites();
  assert.equal(
    onDisk(flushed.file),
    serializeProposals(flushed.links.proposals() as ProposalsFile),
    "written at once",
  );
  assert.equal(cleared.mock.callCount(), calls + 1, "the flush cancels one timer");
  assert.equal(cleared.mock.calls.at(-1)?.arguments[0], timer, "the one the edit scheduled");
});

// --- Busy around a flow --------------------------------------------------------------

test("busy holds for a whole flow, refuses a second start, and is dropped after a rejection", async () => {
  const { host, links } = setup(settledFile(), { labelling: [], review: ["Brake Spec"] });
  answering(host);
  const release = host.hold("spawn");
  const flow = links.traceNewSearchCommand();
  await until(() => spawns(host).length === 1, "the documents run");
  assert.deepEqual(busy(host), ["true"]);
  assert.ok(
    host.events.indexOf("context swcraft.trace.busy true") <
      host.events.findIndex((event) => event.startsWith("spawn ")),
  );
  // A second search, an Apply and a decision are refused while it runs.
  await links.traceNewSearchCommand();
  await links.traceApplyCommand();
  links.traceAcceptCommand(candidate("BRK-5", BRK5));
  assert.equal(host.events.filter((event) => event === `warn ${BUSY_REFUSAL}`).length, 3);
  assert.equal(spawns(host).length, 1);
  release();
  await flow;
  // Dropped once, at the end, by the hold alone.
  assert.deepEqual(busy(host), ["true", "false"]);
  assert.equal(host.events.at(-1), "context swcraft.trace.busy false");

  const failing = setup(settledFile(), { labelling: [], review: ["Brake Spec"] });
  failing.host.spawnError = new Error("spawn failed");
  await assert.rejects(failing.links.traceNewSearchCommand(), /spawn failed/);
  assert.deepEqual(busy(failing.host), ["true", "false"]);
});

// --- Apply ---------------------------------------------------------------------------------

test("traceApplyCommand: busy, the flush, then the imports' dry-run sequence in the Trace Apply Report tab, with no modal and no Show Report", async (t: TestContext) => {
  t.mock.timers.enable({ apis: ["setTimeout"] });
  const { root, file, host, links } = setup();
  links.traceAcceptCommand(candidate("BRK-5", BRK5));
  const edited = serializeProposals(links.proposals() as ProposalsFile);
  const argvs: string[][] = [];
  const atSpawn: string[] = [];
  answering(host, { apply: ANSWERS.applyDryRun.stdout });
  const answer = host.onSpawn;
  host.onSpawn = (argv) => {
    argvs.push([...argv]);
    atSpawn.push(onDisk(file));
    return answer(argv);
  };
  const flow = links.traceApplyCommand();
  // The tab's Write and Cancel page, or the flow's end without one: never a count of turns.
  const tab = await Promise.race([
    host.pageWhere((panel) => panel.live.includes("apply")),
    flow.then(() => assert.fail("never: Write and Cancel")),
  ]);
  assert.equal(tab, host.tabPanels[0]);
  assert.equal(tab.title, APPLY_REPORT_TITLE);
  assert.deepEqual(tab.live, ["apply", "cancel"]);
  assert.equal(atSpawn[0], edited, "the queued edit was flushed before the dry run");
  const report = argvs[0].at(-1) ?? "";
  assert.match(report, /^--report=/);
  assert.deepEqual(
    argvs[0],
    buildTraceApplyArgv(MANIFEST, file, { dryRun: true, report: report.slice("--report=".length) }),
  );
  const commandId = "swcraft.traceApply";
  const dryRun = [
    "context swcraft.trace.busy true",
    "channel shown",
    `indicator ${commandId} ${describeRunning(commandId)}`,
    `spawn ${argvs[0].join(" ")} @ ${root} quiet`,
    `indicator end ${commandId}`,
    `tab open ${APPLY_REPORT_TITLE}`,
  ];
  assert.deepEqual(
    host.events.filter((event) => dryRun.includes(event)),
    dryRun,
  );
  tab.click("apply");
  await flow;
  assert.equal(argvs.length, 2);
  assert.match(argvs[1].join(" "), /--expect-plan=sha256:/);
  assert.ok(host.events.some((event) => event.startsWith(`outcome ${commandId} `)));
  assert.deepEqual(asks(host), [], "no modal");
  // Only the dry run's Write and Cancel were ever offered; the applied report has no button.
  assert.deepEqual([...new Set(tab.offered)], ["apply", "cancel"]);
  assert.deepEqual(tab.live, []);
  assert.deepEqual(busy(host), ["true", "false"]);

  // No proposals file: nothing runs. A buffer with unsaved changes: refused before any run.
  const none = setup(null);
  await none.links.traceApplyCommand();
  assert.deepEqual(spawns(none.host), []);
  assert.deepEqual(
    none.host.events.filter((event) => event.startsWith("inform ")),
    [`inform ${NO_PROPOSALS_FILE}`],
  );
  const dirty = setup();
  dirty.host.dirty = true;
  await dirty.links.traceApplyCommand();
  assert.deepEqual(dirty.host.events, [`warn ${DIRTY_REFUSAL}`]);
});

// --- Choose Mode and the search ------------------------------------------------------

test("traceChooseModeCommand: the documents, the mode's picker, then no search when none is needed", async () => {
  const { root, host, links } = setup();
  answering(host);
  host.onPickMany = (items) => items.filter((item) => item.label === "Brake Spec");
  await links.traceChooseModeCommand("review");
  const { commandId, label } = EXPERIMENT_KINDS.trace;
  const steps = [
    `state ${TRACE_MODE_KEY} "review"`,
    `focus ${TRACE_VIEW_ID}`,
    "context swcraft.trace.busy true",
    "channel shown",
    `indicator ${commandId} ${describeRunning(commandId)}`,
    `spawn ${buildTraceDocumentsArgv(MANIFEST).join(" ")} @ ${root} quiet`,
    `outcome ${commandId} ${label} 0`,
    host.events.find((event) => event.startsWith("pickMany ")) ?? "pickMany",
    `state ${TRACE_MODES_KEY}`,
    "context swcraft.trace.busy false",
  ];
  assert.deepEqual(
    withModesUnspelled(host).filter((event) => steps.includes(event)),
    steps,
  );
  assert.deepEqual(savedModes(host), [{ labelling: [], review: ["Brake Spec"] }]);
  assert.equal(spawns(host).length, 1, "no search: the file already holds Brake Spec in review");
  assert.deepEqual(asks(host), []);
});

test("traceChooseModeCommand: a search when the file does not give the documents their mode", async () => {
  const { root, host, links } = setup(settledFile());
  answering(host);
  host.onPickMany = (items) => items.filter((item) => item.label === "Brake Spec");
  await links.traceChooseModeCommand("labelling");
  assert.deepEqual(spawns(host), [
    `spawn ${buildTraceDocumentsArgv(MANIFEST).join(" ")} @ ${root} quiet`,
    `spawn ${buildTraceSearchArgv(MANIFEST, { labelling: ["Brake Spec"], discardPending: false }).join(" ")} @ ${root}`,
  ]);
  assert.deepEqual(savedModes(host), [{ labelling: ["Brake Spec"], review: [] }]);
  assert.deepEqual(busy(host), ["true", "false"], "held through the search, dropped at the end");
});

test("traceChooseModeCommand: the dropped documents' question, and the re-check after either answer", async () => {
  const modes = { labelling: [], review: ["Brake Spec"] };
  const ticked = proposalsOf("ticked_proposals.json");
  const question = `ask ${droppedQuestion([{ document: "Brake Spec", count: pendingInDocument(ticked, "Brake Spec") }])} [${PENDING_APPLY_BUTTON}|${DISCARD_THEM_BUTTON}]`;
  const pickBody = (items: readonly { label: string }[]) =>
    items.filter((item) => item.label === "Body Spec");

  // Cancel: nothing changes.
  const cancel = setup(ticked, modes);
  answering(cancel.host);
  cancel.host.onPickMany = pickBody;
  await cancel.links.traceChooseModeCommand("review");
  assert.deepEqual(asks(cancel.host), [question]);
  assert.deepEqual(
    cancel.host.events.filter((event) => event.startsWith("warn ")),
    [],
    "a cancel ends the choice",
  );
  assert.deepEqual(savedModes(cancel.host), []);

  // Discard Them: the dropped document's decisions cleared and written, then the choice kept.
  const discard = setup(ticked, modes);
  answering(discard.host);
  discard.host.onPickMany = pickBody;
  discard.host.answers = [DISCARD_THEM_BUTTON];
  await discard.links.traceChooseModeCommand("review");
  const written = readProposals(fs.readFileSync(discard.file)) as ProposalsFile;
  assert.equal(pendingInDocument(written, "Brake Spec"), 0);
  assert.deepEqual(savedModes(discard.host), [{ labelling: [], review: ["Body Spec"] }]);

  // Discard Them refused (unsaved buffer): the re-check keeps the documents.
  const refused = setup(ticked, modes);
  answering(refused.host);
  refused.host.onPickMany = pickBody;
  refused.host.answers = [DISCARD_THEM_BUTTON];
  refused.host.dirty = true;
  await refused.links.traceChooseModeCommand("review");
  assert.ok(refused.host.events.includes(`warn ${DROPPED_STILL_PENDING}`));
  assert.deepEqual(savedModes(refused.host), []);

  // Apply…: the Apply flow under the held busy; what it left pending keeps the documents.
  const apply = setup(ticked, modes);
  answering(apply.host);
  apply.host.onPickMany = pickBody;
  apply.host.answers = [PENDING_APPLY_BUTTON];
  await apply.links.traceChooseModeCommand("review");
  assert.ok(spawns(apply.host).some((event) => event.includes("--apply=")));
  assert.ok(apply.host.events.includes(`warn ${DROPPED_STILL_PENDING}`));
  assert.deepEqual(savedModes(apply.host), []);
  assert.deepEqual(busy(apply.host), ["true", "true", "false"], "never dropped inside the flow");
});

test("traceSearchRun: the pending question, then the search; the question cannot loop", async () => {
  const modes = { labelling: [], review: ["Brake Spec"] };
  const ticked = proposalsOf("ticked_proposals.json");
  const searchArgv = (discard: boolean) =>
    buildTraceSearchArgv(MANIFEST, { labelling: [], discardPending: discard }).join(" ");

  // Apply… that leaves decisions pending: the search does not run, and nothing asks again.
  const apply = setup(ticked, modes);
  answering(apply.host);
  apply.host.answers = [PENDING_APPLY_BUTTON];
  await apply.links.traceNewSearchCommand();
  assert.deepEqual(asks(apply.host), [
    `ask ${pendingQuestion(pendingCount(ticked))} [${PENDING_APPLY_BUTTON}|${PENDING_DISCARD_BUTTON}]`,
  ]);
  assert.ok(apply.host.events.includes(`warn ${STILL_PENDING}`));
  assert.equal(spawns(apply.host).filter((event) => event.includes(searchArgv(false))).length, 0);

  // Discard and Search: one search with --discard-pending, its file shown, the view focused last.
  const discard = setup(ticked, modes);
  answering(discard.host);
  discard.host.answers = [PENDING_DISCARD_BUTTON];
  await discard.links.traceNewSearchCommand();
  assert.equal(asks(discard.host).length, 1);
  assert.equal(spawns(discard.host)[1], `spawn ${searchArgv(true)} @ ${discard.root}`);
  const focus = discard.host.events.lastIndexOf(`focus ${TRACE_VIEW_ID}`);
  const outcome = discard.host.events.reduce(
    (last, event, index) => (event.startsWith("outcome ") ? index : last),
    -1,
  );
  const remembered = discard.host.events.lastIndexOf(`state ${TRACE_FILE_KEY} "${PROPOSALS}"`);
  assert.ok(outcome < remembered && remembered < focus, "the file loaded, then the focus");

  // Cancel: no search.
  const cancel = setup(ticked, modes);
  answering(cancel.host);
  await cancel.links.traceNewSearchCommand();
  assert.equal(spawns(cancel.host).length, 1);

  // The CLI refuses a file the panel read as settled: asked once more, then never again.
  const refused = setup(settledFile(), modes);
  const refusal = exited(1, { stderr: "1 decision is not applied. Apply it first" });
  answering(refused.host, { search: () => refusal });
  refused.host.answers = [PENDING_DISCARD_BUTTON];
  await refused.links.traceNewSearchCommand();
  assert.deepEqual(asks(refused.host), [
    `ask ${SEARCH_REFUSED_PENDING} [${PENDING_DISCARD_BUTTON}]`,
  ]);
  assert.deepEqual(spawns(refused.host).slice(1), [
    `spawn ${searchArgv(false)} @ ${refused.root}`,
    `spawn ${searchArgv(true)} @ ${refused.root}`,
  ]);
  assert.ok(!refused.host.events.includes(`focus ${TRACE_VIEW_ID}`));
});

// --- The opens ------------------------------------------------------------------------------

test("the Trace Links view never splits the editor: every open is the active group's preview tab", async () => {
  assert.deepEqual(previewTabOptions(7), {
    preview: true,
    preserveFocus: true,
    line: 7,
    column: "active",
  });
  const { root, host, links } = setup();
  const brake: TraceAddress = { kind: "swc", owner: null, name: "Brake" };
  await links.traceOpenElementCommand(candidate("SR-1", brake));
  await links.traceOpenRequirementCommand({
    kind: "requirement",
    id: "req:SR-2",
    requirement: "SR-2",
  });
  const brakeFile = path.join(root, "model", "swc", "app", "Brake.yaml");
  const brakeLine = onDisk(brakeFile)
    .split("\n")
    .findIndex((line) => line.includes("name: Brake"));
  assert.deepEqual(host.events, [
    `preview ${brakeFile} ${brakeLine}`,
    `preview ${path.join(root, "model", "requirements", "SR-2.yaml")} 0`,
  ]);
  const gone: TraceAddress = { kind: "swc", owner: null, name: "Gone" };
  await links.traceOpenElementCommand(candidate("SR-1", gone));
  assert.equal(host.events.at(-1), `warn ${notFoundMessage(gone)}`);
});

test("traceNodeCommand: a row's click by its kind, and none for a message or a bare row", () => {
  const apply: TraceElement = { kind: "apply", text: "Apply" };
  const mode = { id: "mode:review", kind: "mode", mode: "review" } as TraceElement;
  const document = { id: "doc:review:Brake Spec", kind: "document" } as TraceElement;
  const requirement = { id: "req:SR-1", kind: "requirement", requirement: "SR-1" } as TraceElement;
  const other = { id: "other:SR-1", kind: "other", requirement: "SR-1" } as TraceElement;
  const row = (candidate("BRK-5", BRK5) as { element: TraceElement }).element;
  assert.deepEqual(
    [apply, mode, document, requirement, other, row].map((element) => {
      const command = traceNodeCommand(element);
      return command === undefined ? undefined : [command.command, command.arguments.length];
    }),
    [
      ["swcraft.traceApply", 0],
      ["swcraft.traceChooseMode", 1],
      undefined,
      ["swcraft.traceOpenRequirement", 1],
      ["swcraft.traceOtherElement", 1],
      ["swcraft.traceOpenElement", 1],
    ],
  );
  assert.deepEqual(traceNodeCommand(row)?.arguments, [row], "the row itself is the argument");
  assert.equal(traceNodeCommand({ kind: "message", text: "unreadable" }), undefined);
});

// --- The reach ---------------------------------------------------------------------------

test("each method works taken off its instance, and the reach is TRACE_LINKS_REACH", async () => {
  const requirementNode = { kind: "requirement", id: "req:SR-1", requirement: "SR-1" };
  const reviewNode = setup().links.traceRootChildren()[1];
  const drivers: Record<
    keyof TraceLinks,
    (links: TraceLinks, host: FakeTraceLinksHost) => unknown
  > = {
    restoreModes: (links) => links.restoreModes(),
    available: (links) => links.available(),
    setTraceBusy: (links) => links.setTraceBusy(false),
    refreshTraceView: (links) => links.refreshTraceView(),
    dispose: (links) => links.dispose(),
    proposals: (links) => links.proposals(),
    traceRootChildren: (links) => links.traceRootChildren(),
    traceViewChildren: (links) => links.traceViewChildren(),
    traceElementChildren: (links) => links.traceElementChildren(reviewNode),
    flushTraceWrites: (links) => links.flushTraceWrites(),
    traceCheckboxChanged: (links) => links.traceCheckboxChanged([]),
    traceAcceptCommand: (links) => links.traceAcceptCommand(candidate("BRK-5", BRK5)),
    traceRejectCommand: (links) => links.traceRejectCommand(candidate("BRK-5", BRK5)),
    traceUndoRejectCommand: (links) => links.traceUndoRejectCommand(candidate("BRK-5", BRK5)),
    traceRemoveChoiceCommand: (links) => links.traceRemoveChoiceCommand(candidate("BRK-5", BRK5)),
    traceMarkStrongCommand: (links) => links.traceMarkStrongCommand(),
    traceClearCommand: (links) => links.traceClearCommand(),
    traceOpenProposalsCommand: (links) => links.traceOpenProposalsCommand(),
    traceOpenReportCommand: (links) => links.traceOpenReportCommand(),
    traceOpenElementCommand: (links) => links.traceOpenElementCommand(candidate("SR-1", BRK5)),
    traceOpenRequirementCommand: (links) => links.traceOpenRequirementCommand(requirementNode),
    traceApplyCommand: (links) => links.traceApplyCommand(),
    traceSearchCommand: (links, host) => {
      host.onPick = (items) => items[0];
      return links.traceSearchCommand();
    },
    traceChooseModeCommand: (links) => links.traceChooseModeCommand("review"),
    traceNewSearchCommand: (links) => links.traceNewSearchCommand(),
    traceOtherElementCommand: (links) => links.traceOtherElementCommand(requirementNode),
    traceChooseElementCommand: (links) => links.traceChooseElementCommand(requirementNode),
  };
  for (const [name, reach] of Object.entries(TRACE_LINKS_REACH)) {
    const { host, links } = setup();
    answering(host, { apply: ANSWERS.applyNoChange.stdout });
    const method = name as keyof TraceLinks;
    // Taken off the instance: an arrow field keeps it.
    const detached = { [method]: links[method] } as unknown as TraceLinks;
    await drivers[method](detached, host);
    const spawned = host.events.some((event) => /^(spawn|list) /.test(event));
    const indicated = host.events.some((event) => event.startsWith("indicator "));
    const resolved = (host.queries.get("resolveManifestOrNotify") ?? 0) > 0;
    assert.deepEqual(
      { spawns: spawned, needsProject: resolved, showsIndicator: indicated },
      reach,
      name,
    );
  }
});
