import assert from "node:assert/strict";
import * as fs from "node:fs";
import * as path from "node:path";
import { test } from "node:test";
import * as commandCore from "./commandCore";
import {
  BUILD_WAITING_TEXT,
  type BuildStep,
  buildBuildSteps,
  buildCliArgv,
  buildExportComponentArgv,
  buildGenerateDiagramsArgv,
  buildRunEnding,
  buildRunGenerations,
  buildRunMessage,
  buildRunRefreshesResources,
  checkModelJsonArgv,
  DIAGRAMS_PROGRESS_TEXT,
  describeBuildProgress,
  describeRunning,
  type RunOutput,
  runBuildSteps,
  SerialRunner,
  SPAWNING_COMMAND_LABELS,
  toolchainRunningRefusal,
  viewsRootWriteRunningRefusal,
} from "./commandCore";
import { DIAGRAM_EDITOR_COMMANDS } from "./diagramsTab";
import { IMPACT_NON_SPAWNING_COMMANDS } from "./impactCore";
import { RESOURCE_NON_SPAWNING_COMMANDS } from "./resourceCore";
import { REVIEW_VIEW_COMMANDS } from "./reviewCore";
import {
  importedModules,
  PROJECT_ROOT,
  readSource,
  tableReach,
  withoutCommentLines,
} from "./testSupport";
import { TRACE_TAB_COMMANDS } from "./tracePageTab";

// --- Build: the seven steps of the build graph ---------------------------------
//
// `Build` is a pure step list run by one loop in the adapter, and not seven more `CliCommandKind`
// members: a kind is 1:1 with a VS Code command id and with the key its status is recorded under,
// and a step records none of its own.

const MANIFEST = "examples/basic/swcraft.yaml";

test("buildBuildSteps: the seven argv in order, each with --project <manifest>, validate's then --report", () => {
  assert.deepEqual(
    buildBuildSteps(MANIFEST).map((step) => step.argv),
    [
      ["clean-outputs", "--project", MANIFEST],
      ["check-model", "--project", MANIFEST],
      ["generate", "arxml", "--project", MANIFEST],
      ["generate", "diagrams", "--project", MANIFEST],
      ["generate", "needs", "--project", MANIFEST],
      ["generate", "trace", "--project", MANIFEST],
      ["validate", "--project", MANIFEST, "--report"],
    ],
  );
});

test("buildBuildSteps: only the validate step asks for the build report, after --project", () => {
  const steps = buildBuildSteps(MANIFEST);
  assert.deepEqual(
    steps.filter((step) => step.argv.includes("--report")).map((step) => step.label),
    ["validate"],
  );
  const validate = steps.find((step) => step.label === "validate");
  assert.deepEqual(validate?.argv.slice(-1), ["--report"]);
});

test("buildBuildSteps: only check-model feeds the Problems panel, its argv the moon task's", () => {
  const steps = buildBuildSteps(MANIFEST);
  assert.deepEqual(
    steps.filter((step) => step.feedsDiagnostics === true).map((step) => step.label),
    ["check-model"],
  );
  const check = steps.find((step) => step.label === "check-model");
  assert.deepEqual(check?.argv, ["check-model", "--project", MANIFEST], "no --format in the step");
});

test("checkModelJsonArgv appends --format json to the caller's argv and changes nothing else", () => {
  const base = buildCliArgv("check-model", MANIFEST);
  assert.deepEqual(checkModelJsonArgv(base), [
    "check-model",
    "--project",
    MANIFEST,
    "--format",
    "json",
  ]);
  assert.deepEqual(base, ["check-model", "--project", MANIFEST], "the base argv is not mutated");
  const step = buildBuildSteps(MANIFEST).find((found) => found.feedsDiagnostics === true);
  assert.ok(step);
  assert.deepEqual(checkModelJsonArgv(step.argv), [...step.argv, "--format", "json"]);
});

test("buildBuildSteps: every step carries a distinct label spelled like its subcommand", () => {
  const steps = buildBuildSteps(MANIFEST);
  const labels = steps.map((step) => step.label);
  assert.deepEqual(labels, [
    "clean-outputs",
    "check-model",
    "generate arxml",
    "generate diagrams",
    "generate needs",
    "generate trace",
    "validate",
  ]);
  for (const step of steps) {
    // The label is what the warning names ("Build (generate needs) failed"), so it
    // is the words a reader can find in the `$ swcraft …` echo above it.
    assert.equal(step.argv.slice(0, step.argv.indexOf("--project")).join(" "), step.label);
  }
});

test("buildBuildSteps: the needs.json and trace steps come after the diagrams and before the gate", () => {
  const labels = buildBuildSteps(MANIFEST).map((step) => step.label);
  const needs = labels.indexOf("generate needs");
  assert.ok(
    needs > labels.indexOf("generate diagrams"),
    "generate needs follows generate diagrams",
  );
  assert.equal(labels[needs + 1], "generate trace", "generate trace follows generate needs");
  assert.equal(labels[needs + 2], "validate", "validate, the gate, follows generate trace");
});

test("no argv builder emits the retired rst format: generate rst is the CLI's usage error", () => {
  const argvs: Record<string, readonly string[]> = {
    ...Object.fromEntries(
      buildBuildSteps("swcraft.yaml").map((step) => [`build: ${step.label}`, step.argv]),
    ),
    "generate diagrams (Diagrams)": buildGenerateDiagramsArgv("swcraft.yaml"),
    "generate arxml --component": buildExportComponentArgv("swcraft.yaml", "SpeedSensor"),
  };
  for (const [label, argv] of Object.entries(argvs)) {
    assert.ok(!argv.includes("rst"), `${label}'s argv names the retired rst format`);
  }
});

test("buildRunMessage: a failing needs.json step is named generate needs in the warning", async () => {
  const result = await runBuildSteps(
    buildBuildSteps(MANIFEST),
    scriptedRunner(new Map([["generate needs", 1]])).run,
  );
  assert.equal(
    buildRunMessage(result),
    "SWCraft: Build (generate needs) failed (exit code 1). See the SWCraft output channel for details.",
  );
});

test("buildGenerateDiagramsArgv: Diagrams' generation is Build's own generate diagrams step, spelled once", () => {
  const generate = buildBuildSteps(MANIFEST).find((step) => step.label === "generate diagrams");
  assert.ok(generate, "Build carries a generate diagrams step");
  assert.deepEqual(buildGenerateDiagramsArgv(MANIFEST), [...generate.argv]);
});

test("commandCore.ts names no c4 argv symbol: `generate diagrams` is Build's fourth step and Diagrams' first", () => {
  // The CLI's argparse refuses `generate c4`, so a symbol still named for it would describe a
  // command nothing can run.
  const exported = Object.keys(commandCore);
  assert.deepEqual(
    exported.filter((name) => /c4/i.test(name)),
    [],
    `commandCore.ts still exports ${exported.join(", ")}`,
  );
  const steps = buildBuildSteps(MANIFEST);
  assert.equal(steps[3].label, "generate diagrams");
  assert.deepEqual(buildGenerateDiagramsArgv(MANIFEST), [...steps[3].argv]);
  for (const step of steps) {
    assert.ok(!step.argv.includes("c4"), `Build step '${step.label}' still spells c4`);
  }
});

// --- SerialRunner: one writer of views_root at a time ------------------------

function nextTurn(): Promise<void> {
  return new Promise((resolve) => setImmediate(resolve));
}

test("SerialRunner: a task handed in during another waits for it, and tasks run in order", async () => {
  const runner = new SerialRunner();
  const events: string[] = [];
  let releaseFirst: () => void = () => {};
  const first = runner.run(
    () =>
      new Promise<string>((resolve) => {
        events.push("first started");
        releaseFirst = () => {
          events.push("first finished");
          resolve("a");
        };
      }),
  );
  const second = runner.run(async () => {
    events.push("second started");
    return "b";
  });
  const third = runner.run(async () => {
    events.push("third started");
    return "c";
  });

  await nextTurn();
  assert.deepEqual(events, ["first started"], "nothing starts while the first task runs");
  releaseFirst();
  assert.deepEqual(await Promise.all([first, second, third]), ["a", "b", "c"]);
  assert.deepEqual(events, ["first started", "first finished", "second started", "third started"]);
});

test("SerialRunner: a rejected task hands its rejection to its caller and does not wedge the chain", async () => {
  const runner = new SerialRunner();
  const failed = runner.run(() => Promise.reject(new Error("clean-outputs failed")));
  const thrown = runner.run((): Promise<string> => {
    throw new Error("thrown before a promise existed");
  });
  const next = runner.run(async () => "ran");
  await assert.rejects(failed, /clean-outputs failed/);
  await assert.rejects(thrown, /thrown before a promise existed/);
  assert.equal(await next, "ran");
  assert.equal(await runner.run(async () => "after an idle chain"), "after an idle chain");
});

test("SerialRunner.busy: true from the call that queues a task until the last task has settled", async () => {
  // The toolchain run reads it to refuse while a Build or a generation is
  // running, so it must turn true in the same synchronous turn as `run()` — a
  // click between the call and the task's start must already see it — and turn
  // false before the last caller resumes, rejection included.
  const runner = new SerialRunner();
  assert.equal(runner.busy, false, "an idle runner is not busy");
  let releaseFirst = (): void => {};
  const first = runner.run(
    () =>
      new Promise<string>((resolve) => {
        releaseFirst = () => resolve("a");
      }),
  );
  assert.equal(runner.busy, true, "busy in the same turn as run(), before the task has started");
  const second = runner.run(() => Promise.reject(new Error("refused")));
  await nextTurn();
  releaseFirst();
  assert.equal(await first, "a");
  assert.equal(runner.busy, true, "still busy while a queued task has not settled");
  await assert.rejects(second, /refused/);
  assert.equal(
    runner.busy,
    false,
    "idle again before the last caller resumes, after a rejection too",
  );
  const thrown = runner.run((): Promise<string> => {
    throw new Error("thrown before a promise existed");
  });
  await assert.rejects(thrown, /thrown before a promise existed/);
  assert.equal(
    runner.busy,
    false,
    "a task that throws synchronously does not leave the runner busy",
  );
});

test("toolchainRunningRefusal and viewsRootWriteRunningRefusal name the command, the wait and the repair", () => {
  for (const title of ["Build", "Diagrams"]) {
    const sentence = toolchainRunningRefusal(title);
    assert.match(sentence, new RegExp(`^SWCraft: ${title} was not started`));
    assert.match(sentence, /a toolchain install is running in this window/);
    assert.match(sentence, new RegExp(`run ${title} again when it has finished`));
  }
  const sentence = viewsRootWriteRunningRefusal();
  assert.match(sentence, /^SWCraft: the toolchain run was not started/);
  assert.match(sentence, /a Build or a diagram generation is running in this window/);
  assert.match(sentence, /run the toolchain command again when it has finished/);
});

/** One task of the template's moon.yml, as far as the order test reads it. */
interface MoonTask {
  name: string;
  args: string[];
  deps: string[];
}

/**
 * The `tasks:` block of the template's `moon.yml`, read by line.
 *
 * The extension carries no YAML parser and the file's shape is fixed by the template's own tests,
 * so this reads exactly that shape: a task at two spaces, a key at four, a list item at six, each
 * single-quoted. What it does **not** reach: flow sequences (`deps: ['a']`), other indentations,
 * and anything outside `tasks:`; a task spelled another way reads as one with no `args` and no
 * `deps`, which the coverage assertions below report as a step with no task.
 */
function templateMoonTasks(): MoonTask[] {
  const moonYml = path.join(
    PROJECT_ROOT,
    "..",
    "packages",
    "tools",
    "src",
    "swcraft_tools",
    "templates",
    "vehicle-architecture",
    "moon.yml",
  );
  const lines = fs.readFileSync(moonYml, "utf8").split(/\r?\n/);
  const start = lines.indexOf("tasks:");
  assert.notEqual(start, -1, "the template moon.yml has no top-level `tasks:` block");
  const tasks: MoonTask[] = [];
  let task: MoonTask | undefined;
  let list: string[] | undefined;
  for (const line of lines.slice(start + 1)) {
    if (/^\S/.test(line)) {
      break;
    }
    const taskHeader = /^ {2}([a-z][a-z0-9-]*):\s*$/.exec(line);
    if (taskHeader !== null) {
      task = { name: taskHeader[1], args: [], deps: [] };
      tasks.push(task);
      list = undefined;
      continue;
    }
    const key = /^ {4}([a-zA-Z]+):/.exec(line);
    if (key !== null && task !== undefined) {
      list = key[1] === "args" ? task.args : key[1] === "deps" ? task.deps : undefined;
      continue;
    }
    const item = /^ {6}- '([^']*)'\s*$/.exec(line);
    if (item !== null && list !== undefined) {
      list.push(item[1]);
    }
  }
  return tasks;
}

test("buildBuildSteps: the order is a topological order of the template moon.yml's task graph", () => {
  // The four generators are siblings in the graph, so the order is *a* linearisation, not *the*
  // one: every edge is asserted, never the literal list a second time. A step is matched to its
  // moon task by argv (the template's manifest is `swcraft.yaml`), not by name: the gate task is
  // `validate-arxml` and the step is `validate`, and a name mapping here would be a second truth.
  const steps = buildBuildSteps("swcraft.yaml");
  const tasks = templateMoonTasks();
  const byName = new Map(tasks.map((task) => [task.name, task]));
  const stepIndexOf = new Map<string, number>();
  for (const task of tasks.filter((candidate) => candidate.args.length > 0)) {
    const matches = steps
      .map((step, index) => ({ step, index }))
      .filter(({ step }) => JSON.stringify(step.argv) === JSON.stringify(task.args));
    assert.equal(
      matches.length,
      1,
      `moon task '${task.name}' (${task.args.join(" ")}) must be exactly one Build step`,
    );
    stepIndexOf.set(task.name, matches[0].index);
  }
  assert.equal(stepIndexOf.size, steps.length, "every Build step must be one moon task");

  let edges = 0;
  for (const [name, index] of stepIndexOf) {
    for (const dep of byName.get(name)?.deps ?? []) {
      const depIndex = stepIndexOf.get(dep);
      assert.ok(depIndex !== undefined, `'${name}' depends on '${dep}', which Build does not run`);
      assert.ok(
        depIndex < index,
        `Build runs '${steps[index].label}' before its dependency '${dep}'`,
      );
      edges += 1;
    }
  }
  assert.ok(edges >= 5, `only ${edges} dependency edges were read — the parser has gone blind`);
  // The generator the template names `generate-diagrams` is the fourth step; no task runs the
  // retired `generate c4`.
  assert.equal(stepIndexOf.get("generate-diagrams"), 3);
  assert.equal(
    byName.has("generate-c4"),
    false,
    "the template moon.yml still declares generate-c4",
  );
});

test("buildBuildSteps: Build runs exactly what `moon run :build` reaches", () => {
  const tasks = templateMoonTasks();
  const byName = new Map(tasks.map((task) => [task.name, task]));
  const build = byName.get("build");
  assert.ok(build, "the template moon.yml declares a `build` task");
  const reached = new Set<string>();
  const pending = [...build.deps];
  while (pending.length > 0) {
    const name = pending.pop() as string;
    if (reached.has(name)) {
      continue;
    }
    reached.add(name);
    pending.push(...(byName.get(name)?.deps ?? []));
  }
  const reachedArgv = [...reached]
    .map((name) => byName.get(name))
    .filter((task): task is MoonTask => task !== undefined && task.args.length > 0)
    .map((task) => JSON.stringify(task.args))
    .sort();
  const stepArgv = buildBuildSteps("swcraft.yaml")
    .map((step) => JSON.stringify(step.argv))
    .sort();
  assert.deepEqual(stepArgv, reachedArgv);
});

/**
 * A step runner that answers from a table of exit codes and records what it was
 * asked; every step's stderr names the step, so a result shows whose it carries.
 */
function scriptedRunner(exitCodes: ReadonlyMap<string, number | null>) {
  const ran: string[] = [];
  return {
    ran,
    run: async (step: BuildStep): Promise<RunOutput> => {
      ran.push(step.label);
      // `has`, not `?? 0`: a scripted `null` (could not be started) must stay null.
      const exitCode = exitCodes.has(step.label) ? (exitCodes.get(step.label) as number | null) : 0;
      return { exitCode, stderr: `stderr of ${step.label}\n`, spawnFailed: exitCode === null };
    },
  };
}

test("runBuildSteps: every step succeeding runs all seven in order and is one success", async () => {
  const runner = scriptedRunner(new Map());
  const steps = buildBuildSteps(MANIFEST);
  const result = await runBuildSteps(steps, runner.run);
  assert.deepEqual(result, { kind: "success" });
  assert.deepEqual(
    runner.ran,
    steps.map((step) => step.label),
  );
  assert.equal(buildRunMessage(result), undefined, "a successful Build shows no warning");
});

test("runBuildSteps: the first failing step ends the run, and it is one failure naming that step", async () => {
  const runner = scriptedRunner(new Map([["generate arxml", 1]]));
  const steps = buildBuildSteps(MANIFEST);
  const result = await runBuildSteps(steps, runner.run);
  assert.deepEqual(runner.ran, ["clean-outputs", "check-model", "generate arxml"]);
  assert.equal(result.kind, "failure");
  assert.equal(result.kind === "failure" ? result.step.label : undefined, "generate arxml");
  assert.equal(result.kind === "failure" ? result.run.exitCode : undefined, 1);
  assert.equal(
    buildRunMessage(result),
    "SWCraft: Build (generate arxml) failed (exit code 1). See the SWCraft output channel for details.",
  );
});

test("runBuildSteps: the failure carries the failing step's run and no earlier step's", async () => {
  const runner = scriptedRunner(new Map([["clean-outputs", 1]]));
  const result = await runBuildSteps(buildBuildSteps(MANIFEST), runner.run);
  assert.deepEqual(result, {
    kind: "failure",
    step: buildBuildSteps(MANIFEST)[0],
    run: { exitCode: 1, stderr: "stderr of clean-outputs\n", spawnFailed: false },
  });
  const later = await runBuildSteps(
    buildBuildSteps(MANIFEST),
    scriptedRunner(new Map([["generate needs", 2]])).run,
  );
  assert.equal(
    later.kind === "failure" ? later.run.stderr : undefined,
    "stderr of generate needs\n",
  );
});

test("runBuildSteps: the failure keeps the step's own spawnFailed — a timed-out step was started", async () => {
  // `spawnCli` answers a timeout as `exitCode: null, spawnFailed: false`: the
  // failure says what the run said, never `exitCode === null` read as "not started".
  const steps = buildBuildSteps(MANIFEST);
  const timedOut = await runBuildSteps(steps, async () => ({
    exitCode: null,
    stderr: "timed out\n",
    spawnFailed: false,
  }));
  assert.deepEqual(timedOut.kind === "failure" ? timedOut.run : undefined, {
    exitCode: null,
    stderr: "timed out\n",
    spawnFailed: false,
  });
  const notStarted = await runBuildSteps(
    steps,
    scriptedRunner(new Map([["clean-outputs", null]])).run,
  );
  assert.equal(notStarted.kind === "failure" ? notStarted.run.spawnFailed : undefined, true);
});

test("runBuildSteps: a success carries no stderr, whatever the steps printed", async () => {
  const result = await runBuildSteps(buildBuildSteps(MANIFEST), scriptedRunner(new Map()).run);
  assert.deepEqual(result, { kind: "success" });
  assert.equal("stderr" in result, false);
});

test("runBuildSteps: a failing gate is the last step and still a failure", async () => {
  const runner = scriptedRunner(new Map([["validate", 1]]));
  const result = await runBuildSteps(buildBuildSteps(MANIFEST), runner.run);
  assert.equal(runner.ran.length, 7);
  assert.match(buildRunMessage(result) ?? "", /Build \(validate\) failed \(exit code 1\)/);
});

test("runBuildSteps: a step that could not be started stops the run like a failing one", async () => {
  // `spawnCli` answers `null` when the executable could not be launched at all;
  // the next step would fail the same way, six more times.
  const runner = scriptedRunner(new Map([["clean-outputs", null]]));
  const result = await runBuildSteps(buildBuildSteps(MANIFEST), runner.run);
  assert.deepEqual(runner.ran, ["clean-outputs"]);
  assert.match(
    buildRunMessage(result) ?? "",
    /Build \(clean-outputs\) failed \(exit code unknown\)/,
  );
});

// --- how a Build ends: Problems, the report, or nothing more -----------------------

function buildStep(label: string) {
  const step = buildBuildSteps(MANIFEST).find((candidate) => candidate.label === label);
  assert.ok(step, label);
  return step;
}

const VALIDATE_STDOUT = "Validation passed.\nGenerated report: dist/build-report.md\n";

test("buildRunEnding: a failure at check-model ends in Problems, whatever else was kept", () => {
  const result = {
    kind: "failure",
    step: buildStep("check-model"),
    run: { exitCode: 1, stderr: "", spawnFailed: false },
  } as const;
  assert.deepEqual(buildRunEnding(result, undefined), { kind: "problems" });
  assert.deepEqual(
    buildRunEnding(
      { ...result, run: { exitCode: null, stderr: "", spawnFailed: true } },
      undefined,
    ),
    { kind: "problems" },
  );
});

test("buildRunEnding: a run whose validate step ran opens the report, passed or failed", () => {
  const report = { kind: "report", stdout: VALIDATE_STDOUT };
  assert.deepEqual(buildRunEnding({ kind: "success" }, VALIDATE_STDOUT), report);
  assert.deepEqual(
    buildRunEnding(
      {
        kind: "failure",
        step: buildStep("validate"),
        run: { exitCode: 1, stderr: "", spawnFailed: false },
      },
      VALIDATE_STDOUT,
    ),
    report,
  );
  // A validate run that printed no report line still reaches the preview tail,
  // which says so in one channel line.
  assert.deepEqual(buildRunEnding({ kind: "success" }, ""), { kind: "report", stdout: "" });
});

test("buildRunEnding: a failure at clean-outputs or a generator ends at the warning", () => {
  for (const label of ["clean-outputs", "generate arxml", "generate diagrams", "generate needs"]) {
    assert.deepEqual(
      buildRunEnding(
        {
          kind: "failure",
          step: buildStep(label),
          run: { exitCode: 1, stderr: "", spawnFailed: false },
        },
        undefined,
      ),
      { kind: "none" },
      label,
    );
  }
});

test("buildRunEnding: the ending follows the kept stdout, not the result: none kept is no report", () => {
  // A success always ran validate, the last step, so its glue always kept a
  // stdout; the ending still opens no preview of a stdout it was never given.
  assert.deepEqual(buildRunEnding({ kind: "success" }, undefined), { kind: "none" });
  const steps = buildBuildSteps(MANIFEST);
  assert.equal(steps.at(-1)?.label, "validate");
  assert.deepEqual(
    steps.filter((step) => step.writesReport === true).map((step) => step.label),
    ["validate"],
  );
  assert.deepEqual(steps.at(-1)?.argv, ["validate", "--project", MANIFEST, "--report"]);
});

test("buildRunRefreshesResources: a green Build refreshes the view, a failure at any step does not", () => {
  assert.equal(buildRunRefreshesResources({ kind: "success" }), true);
  const [step] = buildBuildSteps(MANIFEST);
  assert.equal(
    buildRunRefreshesResources({
      kind: "failure",
      step,
      run: { exitCode: 1, stderr: "", spawnFailed: false },
    }),
    false,
  );
});

// --- what a running Build or Diagrams says -----------------------------------------
//
// Only what is known is shown: Build is seven steps the extension starts itself,
// so its text names the step and its place; Diagrams is one command that prints
// nothing until it has rendered every view, so it gets words and no fraction.

test("describeBuildProgress: 'Build — <k>/7 <step>' for each step, in the derived order", () => {
  const steps = buildBuildSteps(MANIFEST);
  assert.deepEqual(
    steps.map((_, index) => describeBuildProgress(steps, index)),
    [
      "Build — 1/7 clean-outputs",
      "Build — 2/7 check-model",
      "Build — 3/7 generate arxml",
      "Build — 4/7 generate diagrams",
      "Build — 5/7 generate needs",
      "Build — 6/7 generate trace",
      "Build — 7/7 validate",
    ],
  );
});

test("runBuildSteps: the progress advances by step — each step is announced as it starts", async () => {
  const steps = buildBuildSteps(MANIFEST);
  const shown: string[] = [];
  const ran: string[] = [];
  await runBuildSteps(steps, async (step, index) => {
    shown.push(describeBuildProgress(steps, index));
    ran.push(step.label);
    return { exitCode: 0, stderr: "", spawnFailed: false };
  });
  assert.equal(shown.length, 7);
  assert.deepEqual(
    shown,
    ran.map((label, index) => `Build — ${index + 1}/7 ${label}`),
  );
});

test("runBuildSteps: a failed step is the last one announced", async () => {
  const steps = buildBuildSteps(MANIFEST);
  const shown: string[] = [];
  await runBuildSteps(steps, async (step, index) => {
    shown.push(describeBuildProgress(steps, index));
    return { exitCode: step.label === "generate arxml" ? 1 : 0, stderr: "", spawnFailed: false };
  });
  assert.deepEqual(shown, [
    "Build — 1/7 clean-outputs",
    "Build — 2/7 check-model",
    "Build — 3/7 generate arxml",
  ]);
});

test("DIAGRAMS_PROGRESS_TEXT: 'generating diagrams…' and no fraction", () => {
  assert.equal(DIAGRAMS_PROGRESS_TEXT, "generating diagrams…");
  assert.doesNotMatch(DIAGRAMS_PROGRESS_TEXT, /\d|%|\//);
});

test("BUILD_WAITING_TEXT: before its first step a Build names no step", () => {
  assert.match(BUILD_WAITING_TEXT, /^Build — /);
  assert.doesNotMatch(BUILD_WAITING_TEXT, /\d\/\d/);
});

// --- which artifacts a Build run generated -----------------------------------------
//
// The panel marks the ARXML and the views *out of date* rather than regenerating them on a save,
// and a Build is the one run that generates both. Its first step removes both roots, so a run
// answers, per artifact, whether it left a successful generation behind: the views once
// `generate diagrams` exited 0, the ARXML only once the whole run did (`validate`, the gate, is
// its last step).

test("buildRunGenerations: a successful Build generated both artifacts", () => {
  assert.deepEqual(buildRunGenerations({ kind: "success" }), { arxml: true, views: true });
});

test("buildRunGenerations: a failure at or before generate diagrams generated neither", () => {
  for (const label of ["clean-outputs", "check-model", "generate arxml", "generate diagrams"]) {
    const step = buildBuildSteps(MANIFEST).find((candidate) => candidate.label === label);
    assert.ok(step, label);
    assert.deepEqual(
      buildRunGenerations({
        kind: "failure",
        step,
        run: { exitCode: 1, stderr: "", spawnFailed: false },
      }),
      { arxml: false, views: false },
      label,
    );
  }
});

test("buildRunGenerations: a failure after generate diagrams generated the views and not the ARXML", () => {
  // A Build that failed at `validate` leaves the ARXML on disk (the writer's rule; `validate`
  // checks after writing) with no success recorded, so the panel reads it *out of date*.
  for (const label of ["generate needs", "validate"]) {
    const step = buildBuildSteps(MANIFEST).find((candidate) => candidate.label === label);
    assert.ok(step, label);
    assert.deepEqual(
      buildRunGenerations({
        kind: "failure",
        step,
        run: { exitCode: 1, stderr: "", spawnFailed: false },
      }),
      { arxml: false, views: true },
      label,
    );
  }
});

test("buildRunGenerations: the diagrams step is found by its words, not by its index", () => {
  // The order of the four generators is a choice; if it moved, the rule must move with it rather
  // than read a stale index.
  const steps = buildBuildSteps(MANIFEST);
  const diagramsAt = steps.findIndex((step) => step.label === "generate diagrams");
  assert.notEqual(diagramsAt, -1);
  for (const [index, step] of steps.entries()) {
    assert.equal(
      buildRunGenerations({
        kind: "failure",
        step,
        run: { exitCode: 2, stderr: "", spawnFailed: false },
      }).views,
      index > diagramsAt,
      step.label,
    );
  }
});

// --- a running Build or Diagrams: the command table's half -------------
//
// The texts are commandCore.ts's and the item's `running…` treeView.ts's, pinned above and in
// treeView.test.ts; that the tree draws the running set is activityTree.test.ts's; the indicator's
// places, no popup and no cancel are runServices.test.ts's and adapterBoundary.test.ts's. None
// reaches how VS Code renders the bar or the status-bar entry, or in a remote window.

test("every command that spawns the toolchain shows that it is running, and only those", async () => {
  // Every command that spawns shows the indicator: `Check Model` on a large model takes many
  // seconds. The set is written once, in `SPAWNING_COMMAND_LABELS`; both halves below are derived
  // from the command table, each command's one controller call and that method's `showsIndicator`
  // (`tableReach()`, over the controllers' reach tables, which their own tests hold), so a command
  // added to the table and not wrapped (or wrapped and not added) fails, and so does a new command
  // classified as neither.
  //
  // What it does not reach: that the indicator *renders* in a real VS Code window, and that a
  // wrapped call covers the spawn rather than a prompt before it (the ordering guards above say
  // that, per command).
  const reach = await tableReach();
  assert.ok(reach.size > 5, "expected the command table's entries");
  const covered = [...reach]
    .filter(([, { reach: method }]) => method.showsIndicator)
    .map(([id]) => id);
  assert.deepEqual(
    covered.slice().sort(),
    Object.keys(SPAWNING_COMMAND_LABELS).slice().sort(),
    "SPAWNING_COMMAND_LABELS must name exactly the commands whose call shows the indicator",
  );
  // The commands that show nothing: the guide server, which is not
  // expected to exit, so there is no run to be in flight; the
  // Pending Change Sets view's two, which re-read the reviews directory and open a
  // review tab; the Resources view's Clear and row click; Show in Diagram, which
  // reads the diagrams' index and shows a page; and Show Traceability, which shows the last
  // written trace page, its tab's buttons running `generate trace` — stated lists, so a
  // new command that spawns without the indicator still fails.
  assert.deepEqual(
    [...reach.keys()].filter((id) => !covered.includes(id)).sort(),
    [
      "swcraft.openGuide",
      ...REVIEW_VIEW_COMMANDS,
      ...RESOURCE_NON_SPAWNING_COMMANDS,
      ...IMPACT_NON_SPAWNING_COMMANDS,
      ...DIAGRAM_EDITOR_COMMANDS,
      ...TRACE_TAB_COMMANDS,
    ].sort(),
  );
});

test("describeRunning: '<Command> — running…', the grammar the Build text uses", () => {
  assert.equal(describeRunning("swcraft.checkModel"), "Check Model — running…");
  assert.equal(describeRunning("swcraft.updateToolchain"), "Update Toolchain — running…");
  for (const id of Object.keys(SPAWNING_COMMAND_LABELS)) {
    assert.match(describeRunning(id), / — running…$/);
    assert.doesNotMatch(describeRunning(id), /\d|%|\//, "no fraction, no percentage of time");
  }
  assert.match(BUILD_WAITING_TEXT, / — /, "one grammar for both");
});

test("the import tab is not the review channel: its host and core write no record, no digest, no audit", () => {
  // The imports reuse the review tab's page and CSS, never its channel. The flows' own
  // module reads the needs file (`fs.promises.readFile`), so `fs.` is banned in the core alone;
  // that a full import writes nothing but the CLI's report file is exchangeFlows.test.ts's.
  const host = withoutCommentLines(readSource("src/exchangeFlows.ts"));
  const core = readSource("src/importTabCore.ts");
  const channel =
    /writeDecision|decisionRecord|decisionFileName|pendingFileName|PENDING_SUFFIX|DECISION_SUFFIX|reviewsDir|currentReviewsDir|REVIEWS_DIRNAME|textDigest|checkApproval|answerPlan|readReviewEntry|rereadReviews|reviewTabs|audit|writeFile/;
  assert.doesNotMatch(host, channel);
  assert.doesNotMatch(withoutCommentLines(core), channel);
  assert.doesNotMatch(withoutCommentLines(core), /\bfs\./);
  // Of reviewCore the core takes the page helper and the escape, nothing else.
  const imported = withoutCommentLines(core).match(/import \{([^}]*)\} from "\.\/reviewCore";/);
  assert.ok(imported !== null, "importTabCore imports reviewCore once");
  assert.deepEqual(
    imported[1]
      .split(",")
      .map((name) => name.trim())
      .filter((name) => name !== ""),
    ["escapeHtml", "reviewTabPage"],
  );
  // No file system module (not reached: a file system function the host passes in).
  const modules = importedModules(core);
  assert.ok(modules.includes("./reviewCore"), "the import declarations are read");
  assert.deepEqual(
    modules.filter((name) => /^(node:)?fs(\/|$)/.test(name)),
    [],
    "importTabCore imports no file system module",
  );
});
