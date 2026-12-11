// The run services driven through a recording fake host: the statuses and their timers, the run
// indicator, a CLI run's recorded outcome, *Learn more* and the project's resolution.
//
// What these do not reach: the host's VS Code implementation in commands.ts (one expression per
// member), so neither that `vscode.ProgressLocation.Window` is the location passed in, nor how
// VS Code renders a notification, a progress bar or a status-bar text.

import assert from "node:assert/strict";
import { type TestContext, test } from "node:test";

import { mapExitCodeToOutcome, outcomeMessage, PROBLEMS_PANEL_DETAILS } from "./commandCore";
import { HELP_TOPICS, PIN_REFUSAL_PREFIX } from "./helpLinks";
import { LEARN_MORE, RunServices } from "./runServices";
import { exited, FAKE_WINDOW_LOCATION, FakeRunServicesHost, settle } from "./testSupport";
import { STATUS_WINDOW_MS } from "./treeView";

const VIEW_ID = "swcraftView";

/** A fresh host and services, whose pending clearing timers end with the test. */
function services(t: TestContext) {
  const host = new FakeRunServicesHost();
  const run = new RunServices(host, VIEW_ID, FAKE_WINDOW_LOCATION);
  t.after(() => run.clearStatusTimers());
  return { host, run };
}

const PIN_REFUSAL = `${PIN_REFUSAL_PREFIX} 9.9.9, but 1.0.0 is installed`;

function opened(topic: keyof typeof HELP_TOPICS): string {
  const { page, anchor } = HELP_TOPICS[topic];
  return `open guide ${page}#${anchor}`;
}

// --- Learn more ------------------------------------------------------------

test("notifyWithHelp adds Learn more only for a help topic, and shows the notification as it was otherwise", async (t) => {
  const { host, run } = services(t);
  run.notifyWithHelp("warning", "w", undefined);
  run.notifyWithHelp("error", "e", undefined);
  host.guide = undefined;
  run.notifyWithHelp("warning", "no guide", "pin");
  host.guide = { name: "guide" };
  run.notifyWithHelp("error", "with topic", "project");
  run.notifyWithHelp("warning", "with topic", "pin");
  await settle();
  assert.deepEqual(host.events, [
    "warning w []",
    "error e []",
    "warning no guide []",
    `error with topic [${LEARN_MORE}]`,
    `warning with topic [${LEARN_MORE}]`,
  ]);
});

test("a press of Learn more opens the topic's page and anchor in the window's guide; a dismissal opens nothing", async (t) => {
  const { host, run } = services(t);
  host.choice = undefined;
  run.notifyWithHelp("error", "dismissed", "project");
  await settle();
  assert.equal(host.events.filter((event) => event.startsWith("open ")).length, 0);
  host.choice = LEARN_MORE;
  run.notifyWithHelp("error", "pressed", "project");
  run.notifyWithHelp("warning", "pressed", "pin");
  await settle();
  assert.deepEqual(
    host.events.filter((event) => event.startsWith("open ")),
    [opened("project"), opened("pin")],
  );
});

// --- the help sites: no folder, no project, a failed run -------------------

test("Learn more is offered at the help sites: no folder, a refused manifest and a failed run's pin refusal", async (t) => {
  const { host, run } = services(t);
  host.choice = LEARN_MORE;

  host.root = undefined;
  assert.equal(run.resolveManifestOrNotify(), undefined);
  assert.equal(
    [...host.queries.keys()].some((query) => query.startsWith("resolveManifest")),
    false,
    "no folder resolves no manifest",
  );
  await settle();
  assert.equal(host.events.length, 2);
  assert.match(host.events[0] as string, new RegExp(`^error .*\\[${LEARN_MORE}\\]$`));
  assert.equal(host.events[1], opened("project"));

  host.events.length = 0;
  host.root = "/w";
  host.resolution = { ok: false, message: "the folder holds no manifest" };
  assert.equal(run.resolveManifestOrNotify(), undefined);
  await settle();
  assert.deepEqual(host.events, [
    `error the folder holds no manifest [${LEARN_MORE}]`,
    opened("project"),
  ]);

  host.events.length = 0;
  assert.equal(
    run.recordCliOutcome("swcraft.validate", "Validate", exited(2, { stderr: PIN_REFUSAL })),
    false,
  );
  await settle();
  assert.deepEqual(host.events, [
    "refresh",
    `warning ${outcomeMessage("Validate", mapExitCodeToOutcome(2))} [${LEARN_MORE}]`,
    opened("pin"),
  ]);
});

test("a resolved project is answered and shows nothing", (t) => {
  const { host, run } = services(t);
  assert.deepEqual(run.resolveManifestOrNotify(), {
    workspaceRoot: "/w",
    manifestPath: host.resolution.ok ? host.resolution.manifestPath : "",
    manifestRelPath: "swcraft.yaml",
  });
  assert.equal(host.queries.get("resolveManifest /w"), 1);
  assert.deepEqual(host.events, []);
});

// --- recordCliOutcome --------------------------------------------------------

test("recordCliOutcome records the exit code's outcome, warns on a failure and answers success", async (t) => {
  const { host, run } = services(t);
  assert.equal(run.recordCliOutcome("swcraft.validate", "Validate", exited(0)), true);
  assert.equal(run.commandStatuses.get("swcraft.validate")?.kind, "success");
  await settle();
  assert.deepEqual(host.events, ["refresh"], "a success shows nothing");

  host.events.length = 0;
  const message = outcomeMessage("Check Model", mapExitCodeToOutcome(1), PROBLEMS_PANEL_DETAILS);
  assert.equal(
    run.recordCliOutcome("swcraft.checkModel", "Check Model", exited(1), PROBLEMS_PANEL_DETAILS),
    false,
  );
  const status = run.commandStatuses.get("swcraft.checkModel");
  assert.equal(status?.kind, "failure");
  assert.equal(status?.kind === "failure" ? status.message : undefined, message);
  await settle();
  assert.deepEqual(host.events, ["refresh", `warning ${message} []`]);
});

test("recordCliOutcome reads the exit code and the help topic from the run it is passed", async (t) => {
  const { host, run } = services(t);
  host.choice = LEARN_MORE;
  // A timed-out run: no exit code, started.
  run.recordCliOutcome("swcraft.build", "Build", exited(null));
  // A run that could not launch carries no topic, whatever its stderr says.
  run.recordCliOutcome(
    "swcraft.build",
    "Build",
    exited(null, { stderr: PIN_REFUSAL, spawnFailed: true }),
  );
  // A refusal's stderr names the pin.
  run.recordCliOutcome("swcraft.build", "Build", exited(3, { stderr: PIN_REFUSAL }));
  await settle();
  const unknown = outcomeMessage("Build", mapExitCodeToOutcome(null));
  assert.deepEqual(
    host.events.filter((event) => event !== "refresh"),
    [
      `warning ${unknown} []`,
      `warning ${unknown} []`,
      `warning ${outcomeMessage("Build", mapExitCodeToOutcome(3))} [${LEARN_MORE}]`,
      opened("pin"),
    ],
  );
});

test("notifyWithHelp and recordCliOutcome return before a held warning is answered", async (t) => {
  const { host, run } = services(t);
  host.choice = LEARN_MORE;
  const release = host.hold("notify");
  const answered = run.recordCliOutcome(
    "swcraft.build",
    "Build",
    exited(1, { stderr: PIN_REFUSAL }),
  );
  assert.equal(answered, false, "the boolean is answered in the call's own turn");
  await settle();
  assert.equal(host.events.includes(opened("pin")), false, "the press waits for the answer");
  release();
  await settle();
  assert.equal(host.events.at(-1), opened("pin"));
});

test("a method taken off the instance keeps it", async (t) => {
  const { host, run } = services(t);
  const { recordCliOutcome, resolveManifestOrNotify, commandStatuses } = run;
  assert.equal(recordCliOutcome("swcraft.validate", "Validate", exited(0)), true);
  assert.equal(commandStatuses.get("swcraft.validate")?.kind, "success");
  host.root = undefined;
  assert.equal(resolveManifestOrNotify(), undefined);
  await settle();
  assert.equal(host.events.filter((event) => event.startsWith("error ")).length, 1);
});

// --- the run indicator -------------------------------------------------------

test("withRunIndicator: the view's own bar and a status-bar text, no notification, no cancel", async (t) => {
  const { host, run } = services(t);
  const answer = await run.withRunIndicator("swcraft.build", "waiting", async (report) => {
    host.events.push(`task running=${run.runningCommands.has("swcraft.build")}`);
    report("step 2");
    return 7;
  });
  assert.equal(answer, 7);
  assert.equal(run.runningCommands.has("swcraft.build"), false);
  assert.deepEqual(host.events, [
    "refresh",
    `progress ${JSON.stringify({ location: { viewId: VIEW_ID } })}`,
    `progress ${JSON.stringify({ location: FAKE_WINDOW_LOCATION })}`,
    "report waiting",
    "task running=true",
    "report step 2",
    "refresh",
  ]);
});

test("withRunIndicator leaves the running set in finally when the task rejects", async (t) => {
  const { host, run } = services(t);
  await assert.rejects(
    run.withRunIndicator("swcraft.build", "waiting", async () => {
      throw new Error("the run broke");
    }),
    /the run broke/,
  );
  assert.equal(run.runningCommands.has("swcraft.build"), false);
  assert.deepEqual(
    host.events.filter((event) => event === "refresh"),
    ["refresh", "refresh"],
  );
});

// --- the statuses' clearing timers ------------------------------------------

test("a status clears after STATUS_WINDOW_MS, a re-run replaces its timer, and clearStatusTimers clears every timer", (t) => {
  t.mock.timers.enable({ apis: ["setTimeout"] });
  const { host, run } = services(t);
  run.recordCommandStatus("swcraft.build", { kind: "success" });
  t.mock.timers.tick(STATUS_WINDOW_MS - 1);
  assert.equal(run.commandStatuses.has("swcraft.build"), true);
  t.mock.timers.tick(1);
  assert.equal(run.commandStatuses.has("swcraft.build"), false);
  assert.deepEqual(host.events, ["refresh", "refresh"], "the clear redraws the tree");

  run.recordCommandStatus("swcraft.build", { kind: "success" });
  t.mock.timers.tick(STATUS_WINDOW_MS / 2);
  run.recordCommandStatus("swcraft.build", { kind: "failure", message: "again" });
  t.mock.timers.tick(STATUS_WINDOW_MS / 2);
  assert.equal(run.commandStatuses.get("swcraft.build")?.kind, "failure", "the old timer is gone");
  t.mock.timers.tick(STATUS_WINDOW_MS / 2);
  assert.equal(run.commandStatuses.has("swcraft.build"), false);

  run.recordCommandStatus("swcraft.build", { kind: "success" });
  run.recordCommandStatus("swcraft.validate", { kind: "success" });
  run.clearStatusTimers();
  t.mock.timers.tick(STATUS_WINDOW_MS);
  assert.deepEqual([...run.commandStatuses.keys()].sort(), ["swcraft.build", "swcraft.validate"]);
});
