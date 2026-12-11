// The command table: which controller call each command id makes, with which arguments, read when
// the command runs. Driven over recorders (`recordingControllers()`), so no `vscode` is loaded.
//
// What this file does not reach: the loop line in commands.ts that hands each entry to
// `vscode.commands.registerCommand` (the activation smoke runs it, and adapterBoundary.test.ts
// holds that `registerCommand(` is written once), and what each controller then does, which is
// its own test's.

import assert from "node:assert/strict";
import { test } from "node:test";

import { EXPERIMENT_KINDS } from "./commandCore";
import { commandTable } from "./commandTable";
import { recordingControllers, runToTheEnd, tableCommandIds } from "./testSupport";

/** The entry of *id* in a table built over *controllers*. */
function entryOf(
  controllers: ReturnType<typeof recordingControllers>,
  id: string,
): (...args: unknown[]) => unknown {
  const entry = commandTable(controllers).find((candidate) => candidate.id === id);
  assert.ok(entry !== undefined, `the table holds ${id}`);
  return entry.run;
}

/** The calls *id* makes, run to its end with *args* over fresh recorders, as `member(args…)` lines. */
async function callsOf(id: string, ...args: unknown[]): Promise<string[]> {
  const controllers = recordingControllers();
  await runToTheEnd(entryOf(controllers, id), ...args);
  return controllers.calls.map(({ member, args: passed }) => `${member}(${passed.join(", ")})`);
}

test("each experiment kind's command runs reportRuns.experiment with that kind", async () => {
  // Every other binding is the row test's below; this one holds the table against EXPERIMENT_KINDS, so
  // a kind added there without its entry here fails.
  const kinds = Object.entries(EXPERIMENT_KINDS);
  assert.ok(kinds.length > 0);
  for (const [kind, entry] of kinds) {
    assert.deepEqual(await callsOf(entry.commandId), [`reportRuns.experiment(${kind})`], kind);
  }
});

test("a command reads its controller when it runs, never when the table is built", async () => {
  // commands.ts builds every controller before the loop today; the read at run time keeps a
  // later reordering from capturing an unassigned singleton.
  const controllers = recordingControllers();
  const table = commandTable(controllers);
  const later = recordingControllers();
  controllers.reportRuns = later.reportRuns;
  controllers.traceLinks = later.traceLinks;
  for (const id of ["swcraft.metrics", "swcraft.traceApply"]) {
    const entry = table.find((candidate) => candidate.id === id);
    assert.ok(entry !== undefined);
    await runToTheEnd(entry.run);
  }
  assert.deepEqual(controllers.calls, [], "the recorders the table was built over saw nothing");
  assert.deepEqual(
    later.calls.map(({ member }) => member),
    ["reportRuns.metrics", "traceLinks.traceApplyCommand"],
  );
  // Before registerCommands() builds it, `traceLinks` is undefined and its commands do nothing.
  controllers.traceLinks = undefined;
  assert.equal(table.find((entry) => entry.id === "swcraft.traceApply")?.run(), undefined);
});

test("every entry of the table calls its one member with what it is handed, by identity", async () => {
  // One row per command, so two entries that share a controller (exportComponent and
  // importComponent, the trace node commands) cannot swap unseen, and each makes exactly one call:
  // the table has no logic of its own; each runs to its end (`runToTheEnd()`), so a second call
  // after an `await` counts. FIRST and SECOND stand for the
  // two arguments VS Code hands the command, SESSION and CHANNEL for the guide's; any other value
  // is a literal the entry passes. What this does not reach: which arguments VS Code actually
  // hands each command (the menus and lenses, navigationFlow.test.ts's).
  const FIRST = { argument: "first" };
  const SECOND = { argument: "second" };
  const SESSION = Symbol("session");
  const CHANNEL = Symbol("channel");
  const node = (member: string): [string, ...unknown[]] => [member, FIRST];
  const none = (member: string): [string, ...unknown[]] => [member];
  const expected: Record<string, [string, ...unknown[]]> = {
    "swcraft.build": none("buildFlow.buildCommand"),
    "swcraft.checkModel": none("checkModelFlow.checkModelCommand"),
    "swcraft.diagrams": node("diagramsPress.press"),
    "swcraft.showInDiagram": node("diagramsPress.showInDiagram"),
    "swcraft.testTables": none("testTablesPress.press"),
    "swcraft.assignUuids": none("uuidHelp.assignAll"),
    "swcraft.assignElementUuids": node("uuidHelp.assignElement"),
    "swcraft.renewElementUuids": node("uuidHelp.renewElement"),
    "swcraft.exportComponent": none("exchangeFlows.exportComponent"),
    "swcraft.importComponent": none("exchangeFlows.importComponent"),
    "swcraft.importRequirements": none("exchangeFlows.importRequirements"),
    "swcraft.experimentAllocation": ["reportRuns.experiment", "allocation"],
    "swcraft.experimentTrace": ["reportRuns.experiment", "trace"],
    "swcraft.traceMarkStrong": none("traceLinks.traceMarkStrongCommand"),
    "swcraft.traceClear": none("traceLinks.traceClearCommand"),
    "swcraft.traceApply": none("traceLinks.traceApplyCommand"),
    "swcraft.traceOpenReport": none("traceLinks.traceOpenReportCommand"),
    "swcraft.traceOpenProposals": none("traceLinks.traceOpenProposalsCommand"),
    "swcraft.traceAccept": node("traceLinks.traceAcceptCommand"),
    "swcraft.traceReject": node("traceLinks.traceRejectCommand"),
    "swcraft.traceUndoReject": node("traceLinks.traceUndoRejectCommand"),
    "swcraft.traceOpenElement": node("traceLinks.traceOpenElementCommand"),
    "swcraft.traceChooseElement": node("traceLinks.traceChooseElementCommand"),
    "swcraft.traceNewSearch": none("traceLinks.traceNewSearchCommand"),
    "swcraft.traceChooseMode": node("traceLinks.traceChooseModeCommand"),
    "swcraft.traceOtherElement": node("traceLinks.traceOtherElementCommand"),
    "swcraft.traceOpenRequirement": node("traceLinks.traceOpenRequirementCommand"),
    "swcraft.traceRemoveChoice": node("traceLinks.traceRemoveChoiceCommand"),
    "swcraft.changeReport": none("reportRuns.changeReport"),
    "swcraft.impact": ["impactView.ask", FIRST, SECOND],
    "swcraft.impactRefresh": none("impactView.refresh"),
    "swcraft.impactOpen": node("impactView.open"),
    "swcraft.resourceReport": ["resourceView.press", { report: true }],
    "swcraft.metrics": none("reportRuns.metrics"),
    "swcraft.resourcesRefresh": ["resourceView.press", { report: false }],
    "swcraft.resourcesOpen": node("resourceView.open"),
    "swcraft.onboardProject": none("onboardProject.run"),
    "swcraft.checkEditorTooling": none("editorHealth.checkEditorTooling"),
    "swcraft.openGuide": ["extensionLinks.openGuide", SESSION, CHANNEL, FIRST],
    "swcraft.installToolchain": ["toolchainRun.run", "install"],
    "swcraft.updateToolchain": ["toolchainRun.run", "update"],
    "swcraft.reviewOpen": node("reviewTabs.reviewOpenCommand"),
    "swcraft.reviewRefresh": none("reviewTabs.reviewRefreshCommand"),
  };
  const ids = tableCommandIds();
  assert.deepEqual([...ids].sort(), Object.keys(expected).sort(), "one row per command");
  for (const id of ids) {
    const controllers = recordingControllers();
    await runToTheEnd(entryOf(controllers, id), FIRST, SECOND);
    const [member, ...args] = expected[id];
    const byIdentity = new Map<unknown, unknown>([
      [FIRST, FIRST],
      [SECOND, SECOND],
      [SESSION, controllers.guide.session],
      [CHANNEL, controllers.guide.channel],
    ]);
    assert.equal(controllers.calls.length, 1, id);
    assert.equal(controllers.calls[0].member, member, id);
    assert.equal(controllers.calls[0].args.length, args.length, `${id}: the argument count`);
    args.forEach((arg, index) => {
      const passed = controllers.calls[0].args[index];
      if (byIdentity.has(arg)) {
        assert.equal(passed, byIdentity.get(arg), `${id}: argument ${index}, by identity`);
      } else {
        assert.deepEqual(passed, arg, `${id}: argument ${index}`);
      }
    });
  }
});
