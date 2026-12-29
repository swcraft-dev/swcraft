// Build driven through a recording fake host: the refusal while a toolchain run is in flight, the
// one queued run with each step announced as it starts, the check-model step through Check Model's
// run, the one status, the warning with the failing step's run, the record of what was generated,
// the ending and the Resources refresh outside the queue.
//
// What these do not reach: the host's VS Code implementation in commands.ts (one expression per
// member: which spawn echoes, which queue, which preview, which refresh), and the run indicator's
// own behaviour, which runServices.test.ts drives.

import assert from "node:assert/strict";
import { test } from "node:test";

import { BUILD_REACH, BuildFlow } from "./buildFlow";
import {
  BUILD_WAITING_TEXT,
  type BuildRunResult,
  type BuildStep,
  buildBuildSteps,
  buildRunMessage,
  describeBuildProgress,
  toolchainRunningRefusal,
} from "./commandCore";
import { helpTopicForRun, PIN_REFUSAL_PREFIX } from "./helpLinks";
import { BASIC_PROJECT, exited, FakeBuildHost, ran, settle } from "./testSupport";
import type { SpawnCliResult } from "./viewRunHost";

const MANIFEST = "swcraft.yaml";
const BUILD = "swcraft.build";
const STEPS = buildBuildSteps(MANIFEST);
const REPORT_STDOUT = "Generated report: dist/build-report.md\n";

function flowOf() {
  const host = new FakeBuildHost();
  return { host, flow: new BuildFlow(host) };
}

function stepNamed(label: string): BuildStep {
  const step = STEPS.find((each) => each.label === label);
  assert.ok(step !== undefined, `Build has a ${label} step`);
  return step;
}

/** What the fake logs for *step*'s run: Check Model's run for check-model, a spawn otherwise. */
function stepRun(host: FakeBuildHost, step: BuildStep): string {
  return step.feedsDiagnostics === true
    ? `check-model ${host.executablePath} ${step.argv.join(" ")} @ ${BASIC_PROJECT} ${MANIFEST}`
    : `spawn ${host.executablePath} ${step.argv.join(" ")} @ ${BASIC_PROJECT}`;
}

/** The queued part of a run that ends at step *last* (by index): each step announced, then run. */
function queuedSteps(host: FakeBuildHost, last = STEPS.length - 1): string[] {
  return STEPS.slice(0, last + 1).flatMap((step, index) => [
    `report ${describeBuildProgress(STEPS, index)}`,
    stepRun(host, step),
  ]);
}

/** The events of a run that ends at step *last*, from the channel to the indicator's end. */
function runEvents(host: FakeBuildHost, last = STEPS.length - 1): string[] {
  return [
    "channel shown",
    `stamp ${host.clock}`,
    `indicator ${BUILD} ${BUILD_WAITING_TEXT}`,
    "queue",
    ...queuedSteps(host, last),
    "queue end",
    `indicator end ${BUILD}`,
  ];
}

/** The failure *runBuildSteps* answers when *label* fails with *run*. */
function failureAt(label: string, run: SpawnCliResult): BuildRunResult {
  const { exitCode, stderr, spawnFailed } = run;
  return { kind: "failure", step: stepNamed(label), run: { exitCode, stderr, spawnFailed } };
}

/** The status, the warning and its topic a failed run records. */
function failureEvents(result: BuildRunResult): string[] {
  assert.equal(result.kind, "failure");
  const message = buildRunMessage(result);
  assert.ok(message !== undefined);
  return [
    `status ${BUILD} failure :: ${message}`,
    `notify warning ${result.kind === "failure" ? helpTopicForRun(result.run) : ""} :: ${message}`,
  ];
}

function statuses(host: FakeBuildHost): string[] {
  return host.events.filter((event) => event.startsWith(`status ${BUILD} `));
}

// --- the refusal ---------------------------------------------------------------

test("Build refuses while a toolchain run is in flight, in the turn it resolves the project: one status, an error, nothing queued", async () => {
  const { host, flow } = flowOf();
  host.inFlight = true;
  const refusal = toolchainRunningRefusal("Build");
  const pending = flow.buildCommand();
  // Read before the first await: an await between the resolution and the flag would let a
  // toolchain run start in between.
  assert.equal(host.queries.get("resolveManifestOrNotify"), 1);
  assert.equal(host.queries.get("toolchainRunning"), 1);
  assert.deepEqual(host.events, [`status ${BUILD} failure :: ${refusal}`, `error ${refusal}`]);
  await pending;
  assert.deepEqual(host.events, [`status ${BUILD} failure :: ${refusal}`, `error ${refusal}`]);
  assert.equal(host.queue.busy, false);
});

test("Build with no project reads no flag and runs, records and shows nothing", async () => {
  const { host, flow } = flowOf();
  host.project = undefined;
  host.inFlight = true;
  await flow.buildCommand();
  assert.deepEqual(host.events, []);
  assert.equal(host.queries.has("toolchainRunning"), false);
});

// --- the run ---------------------------------------------------------------------

test("a green Build: the channel and the stamp before the queue, each step announced as it starts inside the queued run, then the record, the status, the preview and the refresh", async () => {
  const { host, flow } = flowOf();
  host.runs.set("validate", ran(REPORT_STDOUT));
  await flow.buildCommand();
  assert.equal(host.traceStartedAt, host.clock, "the trace tab's re-read takes the run's start");
  assert.deepEqual(host.events, [
    ...runEvents(host),
    `record-build ${BASIC_PROJECT} ${host.clock} arxml=true views=true`,
    "reload trace",
    "reload views",
    `status ${BUILD} success`,
    `preview ${BASIC_PROJECT} :: ${REPORT_STDOUT}`,
    `refresh resources ${BASIC_PROJECT}`,
  ]);
});

test("Build's check-model step runs through checkModelRun with its own argv, and no report runs inside the Build", async () => {
  const { host, flow } = flowOf();
  await flow.buildCommand();
  const checkModel = stepNamed("check-model");
  assert.deepEqual(
    host.events.filter((event) => event.startsWith("check-model ")),
    [stepRun(host, checkModel)],
  );
  assert.equal(
    host.events.some((event) => event.startsWith("spawn ") && event.includes(" check-model ")),
    false,
    "the check-model step is not spawned a second time",
  );
  assert.deepEqual(
    host.events.filter((event) => event.startsWith("spawn ")),
    STEPS.filter((step) => step.feedsDiagnostics !== true).map((step) => stepRun(host, step)),
    "every other step is spawned, in order",
  );
  assert.equal(
    host.events.some((event) => event.includes("resource-report")),
    false,
    "no step runs a report",
  );
  assert.ok(
    host.events.indexOf(`refresh resources ${BASIC_PROJECT}`) > host.events.indexOf("queue end"),
    "the one Resources run is after the queued run",
  );
});

test("a failing step's run is handed to helpTopicForRun, beside buildRunMessage's warning, and the run stops there", async () => {
  const pinRefused = {
    ...exited(1),
    stderr: `${PIN_REFUSAL_PREFIX} 9.9.9, but 1.0.0 is installed\n`,
  };
  assert.equal(helpTopicForRun(pinRefused), "pin", "the first case offers Learn more");
  for (const run of [
    pinRefused,
    exited(null),
    exited(null, { stderr: `${PIN_REFUSAL_PREFIX} 9.9.9\n`, spawnFailed: true }),
  ] satisfies SpawnCliResult[]) {
    const { host, flow } = flowOf();
    host.runs.set("generate arxml", run);
    await flow.buildCommand();
    const failedAt = STEPS.indexOf(stepNamed("generate arxml"));
    assert.deepEqual(host.events, [
      ...runEvents(host, failedAt),
      `record-build ${BASIC_PROJECT} ${host.clock} arxml=false views=false`,
      "reload trace",
      ...failureEvents(failureAt("generate arxml", run)),
    ]);
  }
});

test("a Build failing at check-model ends in Problems: no preview, no refresh", async () => {
  const { host, flow } = flowOf();
  host.runs.set("check-model", exited(1));
  await flow.buildCommand();
  assert.deepEqual(host.events, [
    ...runEvents(host, STEPS.indexOf(stepNamed("check-model"))),
    `record-build ${BASIC_PROJECT} ${host.clock} arxml=false views=false`,
    "reload trace",
    ...failureEvents(failureAt("check-model", exited(1))),
    "focus problems",
  ]);
});

test("a Build failing at validate reloads the views it generated and previews its report, awaited, with no refresh", async () => {
  const { host, flow } = flowOf();
  const failed = { ...exited(1), stdout: REPORT_STDOUT };
  host.runs.set("validate", failed);
  const release = host.hold("previewReport");
  let done = false;
  const pending = flow.buildCommand().then(() => {
    done = true;
  });
  await settle();
  assert.equal(done, false, "the run waits for the preview");
  release();
  await pending;
  assert.deepEqual(host.events, [
    ...runEvents(host),
    `record-build ${BASIC_PROJECT} ${host.clock} arxml=false views=true`,
    "reload trace",
    "reload views",
    ...failureEvents(failureAt("validate", failed)),
    `preview ${BASIC_PROJECT} :: ${REPORT_STDOUT}`,
  ]);
});

test("a Build failing after the diagrams and before validate reloads the views and ends at the warning", async () => {
  const { host, flow } = flowOf();
  host.runs.set("generate needs", exited(2));
  await flow.buildCommand();
  assert.deepEqual(host.events, [
    ...runEvents(host, STEPS.indexOf(stepNamed("generate needs"))),
    `record-build ${BASIC_PROJECT} ${host.clock} arxml=false views=true`,
    "reload trace",
    "reload views",
    ...failureEvents(failureAt("generate needs", exited(2))),
  ]);
});

test("a Build failing at generate trace reloads the views and the trace tab and ends at the warning", async () => {
  const { host, flow } = flowOf();
  host.runs.set("generate trace", exited(1));
  await flow.buildCommand();
  assert.deepEqual(host.events, [
    ...runEvents(host, STEPS.indexOf(stepNamed("generate trace"))),
    `record-build ${BASIC_PROJECT} ${host.clock} arxml=false views=true`,
    "reload trace",
    "reload views",
    ...failureEvents(failureAt("generate trace", exited(1))),
  ]);
});

test("Build records exactly one status per run, under swcraft.build", async () => {
  for (const [label, run] of [
    [undefined, undefined],
    ["clean-outputs", exited(1)],
    ["check-model", exited(1)],
    ["validate", exited(1)],
  ] as const) {
    const { host, flow } = flowOf();
    if (label !== undefined) {
      host.runs.set(label, run);
    }
    await flow.buildCommand();
    assert.equal(statuses(host).length, 1, `${label ?? "green"}: one status`);
    assert.ok(
      host.events.findIndex((event) => event.startsWith("status ")) >
        host.events.indexOf(`indicator end ${BUILD}`),
      "after the run has ended",
    );
  }
});

// --- the queue -------------------------------------------------------------------

test("the whole Build run is one queued task: a second Build is stamped at once and waits for the first", async () => {
  const { host, flow } = flowOf();
  const release = host.hold("spawn");
  const first = flow.buildCommand();
  await settle();
  host.clock = 2000;
  const second = flow.buildCommand();
  await settle();
  assert.deepEqual(
    host.events.filter((event) => /^(spawn|check-model) /.test(event)),
    [stepRun(host, STEPS[0])],
    "the second Build runs no step while the first holds the queue",
  );
  assert.ok(host.events.includes("stamp 2000"), "stamped before it waits its turn");
  release();
  await Promise.all([first, second]);
  const firstEnd = host.events.indexOf("queue end");
  const secondSteps = host.events.findIndex(
    (event, index) => index > firstEnd && /^report /.test(event),
  );
  assert.ok(secondSteps > firstEnd, "the second run's steps start after the first run's end");
  assert.deepEqual(
    host.events.filter((event) => event.startsWith("record-build ")),
    [
      `record-build ${BASIC_PROJECT} 1000 arxml=true views=true`,
      `record-build ${BASIC_PROJECT} 2000 arxml=true views=true`,
    ],
    "each run records the stamp it took before it was queued",
  );
});

test("a green Build refreshes the Resources view after its status, outside the queue: a second Build runs while the refresh is held", async () => {
  const { host, flow } = flowOf();
  const release = host.hold("refreshResources");
  let done = false;
  const first = flow.buildCommand().then(() => {
    done = true;
  });
  await settle();
  assert.equal(done, false, "the refresh is awaited");
  assert.ok(
    host.events.indexOf(`status ${BUILD} success`) <
      host.events.indexOf(`refresh resources ${BASIC_PROJECT}`),
    "Build's status is recorded first, so a failed refresh leaves Build green",
  );
  const before = host.events.length;
  const second = flow.buildCommand();
  await settle();
  assert.deepEqual(
    host.events.slice(before).filter((event) => /^(spawn|check-model) /.test(event)),
    STEPS.map((step) => stepRun(host, step)),
    "the second Build's steps run while the first's refresh is held",
  );
  release();
  await Promise.all([first, second]);
});

test("a rejecting refresh rejects the Build with its error, its status already recorded green", async () => {
  const { host, flow } = flowOf();
  const failure = new Error("the resource report failed");
  host.refreshError = failure;
  await assert.rejects(flow.buildCommand(), failure);
  assert.deepEqual(statuses(host), [`status ${BUILD} success`]);
  assert.equal(host.events.at(-1), `refresh resources ${BASIC_PROJECT}`);
});

// --- the instance ----------------------------------------------------------------

test("a method taken off the instance keeps it", async () => {
  const { host, flow } = flowOf();
  const { buildCommand } = flow;
  await buildCommand();
  assert.equal(statuses(host).length, 1);
});

test("BUILD_REACH is what each public method does: which spawn, which resolve the project, which show the indicator", async () => {
  // The guards over commands.ts' commands (spawning, the run indicator, needing a project) read a
  // call on the flow from this table, so every method is driven here against it.
  const drives: Record<keyof BuildFlow, (flow: BuildFlow) => unknown> = {
    buildCommand: (flow) => flow.buildCommand(),
  };
  for (const [method, reach] of Object.entries(BUILD_REACH)) {
    const { host, flow } = flowOf();
    await drives[method as keyof BuildFlow](flow);
    assert.equal(
      host.events.some((event) => /^(spawn|check-model) /.test(event)),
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
