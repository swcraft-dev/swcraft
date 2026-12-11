// Check Model driven through a recording fake host: the run, its argv and its indicator, the
// recorded outcome and the focus on Problems, the reference table read per run, the latest run
// alone publishing, and the plain entries, their publish order and the findings' item.
//
// What these do not reach: the host's VS Code implementation in commands.ts (one expression per
// member), problemsAdapter.ts's conversion of an entry into a `vscode.Diagnostic` and its
// target's one-expression members, and the alignment commands.ts's item factory passes.

import assert from "node:assert/strict";
import * as path from "node:path";
import { test } from "node:test";

import {
  CHECK_MODEL_REACH,
  CheckModelFlow,
  createFindingsItem,
  FINDINGS_ITEM,
  findingsStatus,
  problemEntries,
  publishProblems,
} from "./checkModelFlow";
import {
  buildBuildSteps,
  buildCliArgv,
  COMMAND_IDS,
  describeRunning,
  PROBLEMS_PANEL_DETAILS,
} from "./commandCore";
import {
  CHECK_MODEL_SUCCESS_LINE,
  CHECK_SCHEMA_VERSION,
  DIAGNOSTIC_SOURCE,
  describeFindingCounts,
  FINDING_COUNTS_TOOLTIP,
  type Placement,
  PROBLEMS_FOCUS_COMMAND,
  readCheckRun,
} from "./diagnosticsCore";
import {
  BASIC_MODEL,
  BASIC_PROJECT,
  exited,
  FakeCheckModelHost,
  RecordingProblemsTarget,
  ran,
  settle,
  shippedReferences,
} from "./testSupport";
import type { SpawnCliResult } from "./viewRunHost";

const MANIFEST = "swcraft.yaml";
const MANIFEST_FILE = path.join(BASIC_PROJECT, MANIFEST);
const SWC_FILE = path.join(BASIC_MODEL, "swc", "example", "ExampleSWC.yaml");
const CHECK_MODEL = COMMAND_IDS["check-model"];
const LINK_RULE = "trace.link-needs-confirmation";
const ERROR_RULE = "model.unknown-key";

/** A finding on `examples/basic`'s `ExampleSWC`, with *rule*, *severity* and *message*. */
function swcFinding(rule: string, severity: "error" | "warning", message: string) {
  return {
    rule,
    severity,
    message,
    subjects: [{ layer: "swc", element: "ExampleSWC", path: [] }],
    target: "REQ_EXAMPLE_001",
  };
}

/** A `check-model --format json` document of *findings*. */
function checkDocument(...findings: unknown[]): string {
  return JSON.stringify({ schemaVersion: CHECK_SCHEMA_VERSION, findings });
}

/** A fresh host with the shipped reference table, and its flow. */
function flowOf() {
  const host = new FakeCheckModelHost();
  host.refs = shippedReferences();
  return { host, flow: new CheckModelFlow(host) };
}

/** The `check-model` argv for *base*: the JSON document asked for. */
function jsonArgv(base: readonly string[]): string {
  return [...base, "--format", "json"].join(" ");
}

function spawned(host: FakeCheckModelHost, base: readonly string[]): string {
  return `spawn ${host.executablePath} ${jsonArgv(base)} @ ${BASIC_PROJECT}`;
}

/** The events from the first `clear` on: what the run published, in order. */
function publishing(host: FakeCheckModelHost): string[] {
  return host.events.filter(
    (event) => event === "clear" || event === "clearTargets" || /^(target|set|status) /.test(event),
  );
}

// --- the command ---------------------------------------------------------------

test("Check Model runs check-model --format json, captured, under the indicator, then records and focuses Problems", async () => {
  const { host, flow } = flowOf();
  const run = ran(checkDocument(swcFinding(LINK_RULE, "warning", "w1")));
  host.runs.push(run);
  await flow.checkModelCommand();
  const status = findingsStatus([
    { file: SWC_FILE, line: 0, start: 0, end: 0, severity: "warning", message: "w1", related: [] },
  ]);
  assert.deepEqual(host.events, [
    `indicator ${CHECK_MODEL} ${describeRunning(CHECK_MODEL)}`,
    spawned(host, buildCliArgv("check-model", MANIFEST)),
    `channel ${CHECK_MODEL_SUCCESS_LINE}`,
    `links ${LINK_RULE}`,
    "clear",
    "clearTargets",
    `target ${SWC_FILE} ${LINK_RULE} REQ_EXAMPLE_001 :: w1`,
    `set ${SWC_FILE} 1`,
    `status ${status.text} | ${status.tooltip}`,
    `indicator end ${CHECK_MODEL}`,
    `outcome ${CHECK_MODEL} Check Model 0 ${PROBLEMS_PANEL_DETAILS}`,
    "focus problems",
  ]);
  assert.equal(host.queries.get("executable"), 1);
});

test("Check Model ends in Problems: the outcome worded for the Problems panel, then the focus, on every finished run", async () => {
  // A failure, a refusal, a launch failure and a success the outcome answers as a failure: the
  // focus follows the outcome every time, gated by nothing. No member reveals the channel.
  const runs: SpawnCliResult[] = [
    { ...ran(checkDocument(swcFinding(ERROR_RULE, "error", "e1"))), exitCode: 1 },
    exited(1, { stderr: "Error: the manifest is refused" }),
    exited(null, { spawnFailed: true }),
    ran(checkDocument()),
  ];
  for (const run of runs) {
    const { host, flow } = flowOf();
    host.succeeded = false;
    host.runs.push(run);
    await flow.checkModelCommand();
    assert.deepEqual(host.events.slice(-2), [
      `outcome ${CHECK_MODEL} Check Model ${run.exitCode} ${PROBLEMS_PANEL_DETAILS}`,
      "focus problems",
    ]);
    assert.equal(host.events.filter((event) => event.startsWith("outcome ")).length, 1);
    assert.equal(publishing(host)[0], "clear", "every finished run publishes");
  }
});

test("Check Model with no project runs, records and focuses nothing", async () => {
  const { host, flow } = flowOf();
  host.project = undefined;
  await flow.checkModelCommand();
  assert.deepEqual(host.events, []);
  assert.equal(host.queries.has("executable"), false);
});

test("Build's check-model step runs through checkModelRun: its own argv, no focus, no outcome, the run untouched", async () => {
  const { host, flow } = flowOf();
  const step = buildBuildSteps(MANIFEST).find((each) => each.feedsDiagnostics === true);
  assert.ok(step !== undefined, "Build has a check-model step");
  const run = { ...ran(checkDocument(swcFinding(ERROR_RULE, "error", "e1"))), exitCode: 1 };
  host.runs.push(run);
  const answered = await flow.checkModelRun(
    host.executablePath,
    BASIC_PROJECT,
    step.argv,
    MANIFEST,
  );
  assert.equal(answered, run, "the run's exit code and stderr, untouched");
  assert.equal(host.events[0], spawned(host, step.argv));
  assert.equal(
    host.events.some((event) => /^(indicator|outcome|focus) /.test(event)),
    false,
    "the step's indicator, outcome and ending are Build's own",
  );
  assert.equal(
    host.events.filter((event) => event.startsWith("spawn ")).length,
    1,
    "no report is run",
  );
});

// --- the reference table, the reader, the latest run ---------------------------

test("the reference table is read per run, and a throwing read places every finding at the manifest's line with one channel line", async () => {
  const { host, flow } = flowOf();
  const document = checkDocument(swcFinding(LINK_RULE, "warning", "w1"));
  host.runs.push(ran(document), ran(document));
  await flow.checkModelRun(host.executablePath, BASIC_PROJECT, [], MANIFEST);
  assert.deepEqual([...host.target.published.keys()], [SWC_FILE], "placed on the element's file");
  host.refsError = new Error("the table is damaged");
  await flow.checkModelRun(host.executablePath, BASIC_PROJECT, [], MANIFEST);
  assert.equal(host.queries.get("references"), 2, "read per run");
  assert.deepEqual([...host.target.published.keys()], [MANIFEST_FILE]);
  assert.deepEqual(
    host.target.published.get(MANIFEST_FILE)?.map((entry) => entry.range.line),
    [0],
  );
  assert.equal(
    host.events.filter(
      (event) => event.startsWith("channel ") && event.includes("the table is damaged"),
    ).length,
    1,
  );
});

test("a run with no finding reads no reference table, and a refused run is placed at the manifest", async () => {
  const { host, flow } = flowOf();
  const refused: SpawnCliResult = {
    exitCode: 1,
    stdout: "",
    stderr: "Error: the manifest is refused",
    spawnFailed: false,
  };
  host.runs.push(ran(checkDocument()), refused);
  await flow.checkModelRun(host.executablePath, BASIC_PROJECT, [], MANIFEST);
  assert.equal(host.queries.has("references"), false);
  await flow.checkModelRun(host.executablePath, BASIC_PROJECT, [], MANIFEST);
  assert.equal(host.queries.has("references"), false);
  assert.deepEqual([...host.target.published.keys()], [MANIFEST_FILE]);
  assert.equal(readCheckRun(refused, host.executablePath).summary, undefined);
  assert.deepEqual(
    host.events.filter((event) => event.startsWith("channel ")),
    [`channel ${CHECK_MODEL_SUCCESS_LINE}`],
    "a refusal whose stderr says why adds no closing line",
  );
});

test("a refused run's file is placed under the model root as the manifest spells it, through the host's realpath", async () => {
  // The CLI names the file by its real path; the entry goes on the spelling the editor opened.
  const { host, flow } = flowOf();
  const real = path.resolve(path.sep, "real", "model");
  host.realpaths.set(BASIC_MODEL, real);
  const printed = path.join(real, "swc", "example", "ExampleSWC.yaml");
  host.runs.push({
    exitCode: 1,
    stdout: "",
    stderr: `Error: Invalid swc YAML in ${printed}: line 5, column 1: a problem\n`,
    spawnFailed: false,
  });
  await flow.checkModelRun(host.executablePath, BASIC_PROJECT, [], MANIFEST);
  assert.deepEqual([...host.target.published.keys()], [SWC_FILE]);
  assert.deepEqual(
    host.target.published.get(SWC_FILE)?.map((entry) => entry.range.line),
    [4],
  );
});

test("an unreadable model_root reads no reference table and places every finding at the manifest's line with one channel line", async () => {
  const { host, flow } = flowOf();
  host.modelRootPath = undefined;
  host.runs.push(ran(checkDocument(swcFinding(LINK_RULE, "warning", "w1"))));
  await flow.checkModelRun(host.executablePath, BASIC_PROJECT, [], MANIFEST);
  assert.equal(host.queries.has("references"), false);
  assert.deepEqual([...host.target.published.keys()], [MANIFEST_FILE]);
  assert.deepEqual(
    host.target.published.get(MANIFEST_FILE)?.map((entry) => entry.range.line),
    [0],
  );
  assert.equal(
    host.events.filter((event) => event.startsWith("channel ") && event.includes("model_root"))
      .length,
    1,
  );
});

test("one reader per run places every finding", async () => {
  const { host, flow } = flowOf();
  host.runs.push(
    ran(
      checkDocument(
        swcFinding(LINK_RULE, "warning", "w1"),
        swcFinding(LINK_RULE, "warning", "w2"),
        swcFinding(ERROR_RULE, "error", "e1"),
      ),
    ),
    exited(1),
  );
  await flow.checkModelRun(host.executablePath, BASIC_PROJECT, [], MANIFEST);
  assert.equal(host.queries.get("createReader"), 1);
  await flow.checkModelRun(host.executablePath, BASIC_PROJECT, [], MANIFEST);
  assert.equal(host.queries.get("createReader"), 2);
});

test("only the latest-started of two overlapping runs publishes", async () => {
  const { host, flow } = flowOf();
  host.runs.push(
    ran(checkDocument(swcFinding(LINK_RULE, "warning", "older"))),
    ran(checkDocument(swcFinding(LINK_RULE, "warning", "newer"))),
  );
  const releaseOlder = host.hold("spawnCaptured");
  const releaseNewer = host.hold("spawnCaptured");
  const older = flow.checkModelRun(host.executablePath, BASIC_PROJECT, [], MANIFEST);
  const newer = flow.checkModelRun(host.executablePath, BASIC_PROJECT, [], MANIFEST);
  releaseNewer();
  await newer;
  releaseOlder();
  await older;
  assert.equal(publishing(host).filter((event) => event === "clear").length, 1);
  assert.deepEqual(
    host.target.published.get(SWC_FILE)?.map((entry) => entry.message),
    ["newer"],
  );
});

test("a rule's link reaches its entry's code, and the links are resolved before the latest-run check", async () => {
  const { host, flow } = flowOf();
  host.ruleLinks.set(LINK_RULE, "guide-link");
  host.runs.push(
    ran(checkDocument(swcFinding(LINK_RULE, "warning", "older"))),
    ran(checkDocument(swcFinding(ERROR_RULE, "error", "newer"))),
  );
  const releaseLinks = host.hold("resolveRuleLinks");
  const older = flow.checkModelRun(host.executablePath, BASIC_PROJECT, [], MANIFEST);
  await settle();
  assert.equal(host.events.at(-1), `links ${LINK_RULE}`, "the older run waits for its links");
  await flow.checkModelRun(host.executablePath, BASIC_PROJECT, [], MANIFEST);
  releaseLinks();
  await older;
  assert.equal(publishing(host).filter((event) => event === "clear").length, 1);
  assert.deepEqual(
    host.target.published.get(SWC_FILE)?.map((entry) => entry.code),
    [ERROR_RULE],
    "the newer run's entry, its rule with no link",
  );

  const linked = flowOf();
  linked.host.ruleLinks.set(LINK_RULE, "guide-link");
  linked.host.runs.push(ran(checkDocument(swcFinding(LINK_RULE, "warning", "w1"))));
  await linked.flow.checkModelRun(linked.host.executablePath, BASIC_PROJECT, [], MANIFEST);
  assert.deepEqual(
    linked.host.target.published.get(SWC_FILE)?.map((entry) => entry.code),
    [{ value: LINK_RULE, target: "guide-link" }],
  );
});

// --- the entries, the publish, the item -----------------------------------------

const PLACEMENTS: Placement[] = [
  {
    file: "/m/a.yaml",
    line: 3,
    start: 2,
    end: 9,
    severity: "error",
    message: "e1",
    code: "rule.a",
    target: "REQ_1",
    related: [{ file: "/m/b.yaml", line: 1, start: 0, end: 4 }],
  },
  {
    file: "/m/b.yaml",
    line: 0,
    start: 0,
    end: 5,
    severity: "warning",
    message: "w1",
    code: "rule.b",
    related: [],
  },
  {
    file: "/m/a.yaml",
    line: 5,
    start: 0,
    end: 1,
    severity: "warning",
    message: "w2",
    target: "REQ_2",
    related: [],
  },
];

test("problemEntries: per file, the severity, the source, the rule or its link, the related places and the target", () => {
  const entries = problemEntries(PLACEMENTS, new Map([["rule.a", "link-a"]]));
  assert.deepEqual(
    [...entries],
    [
      [
        "/m/a.yaml",
        [
          {
            range: { line: 3, start: 2, end: 9 },
            message: "e1",
            severity: "error",
            source: DIAGNOSTIC_SOURCE,
            code: { value: "rule.a", target: "link-a" },
            related: [{ file: "/m/b.yaml", line: 1, start: 0, end: 4 }],
            target: "REQ_1",
          },
          // No rule: no code, and no target for the quick fixes.
          {
            range: { line: 5, start: 0, end: 1 },
            message: "w2",
            severity: "warning",
            source: DIAGNOSTIC_SOURCE,
          },
        ],
      ],
      [
        "/m/b.yaml",
        [
          {
            range: { line: 0, start: 0, end: 5 },
            message: "w1",
            severity: "warning",
            source: DIAGNOSTIC_SOURCE,
            code: "rule.b",
          },
        ],
      ],
    ],
  );
});

test("findingsStatus: the counts of the placements and the item's tooltip", () => {
  assert.deepEqual(findingsStatus(PLACEMENTS), {
    text: describeFindingCounts(PLACEMENTS),
    tooltip: FINDING_COUNTS_TOOLTIP,
  });
});

test("publishProblems: the entries and the targets cleared, every target and file set, then the item shown", () => {
  const target = new RecordingProblemsTarget<string>();
  const status = findingsStatus(PLACEMENTS);
  publishProblems(target, problemEntries(PLACEMENTS, new Map([["rule.a", "link-a"]])), status);
  assert.deepEqual(target.events, [
    "clear",
    "clearTargets",
    "target /m/a.yaml rule.a REQ_1 :: e1",
    "set /m/a.yaml 2",
    "set /m/b.yaml 1",
    `status ${status.text} | ${status.tooltip}`,
  ]);
});

test("createFindingsItem: created with its id, named, opening Problems, pushed and never shown", () => {
  const created: string[] = [];
  const subscriptions: unknown[] = [];
  let shown = 0;
  const item = createFindingsItem((id: string) => {
    created.push(id);
    return {
      name: undefined as string | undefined,
      command: undefined as string | object | undefined,
      show: () => {
        shown += 1;
      },
    };
  }, subscriptions);
  assert.deepEqual(created, [FINDINGS_ITEM.id]);
  assert.equal(item.name, FINDINGS_ITEM.name);
  assert.equal(item.command, PROBLEMS_FOCUS_COMMAND);
  assert.deepEqual(subscriptions, [item]);
  assert.equal(shown, 0, "hidden until the first publish");
});

// --- the class ---------------------------------------------------------------

test("a method taken off the instance keeps it", async () => {
  const { host, flow } = flowOf();
  host.runs.push(ran(checkDocument()), ran(checkDocument()));
  const { checkModelCommand, checkModelRun } = flow;
  await checkModelCommand();
  await checkModelRun(host.executablePath, BASIC_PROJECT, [], MANIFEST);
  assert.equal(host.events.filter((event) => event === "clear").length, 2);
});

test("CHECK_MODEL_REACH is what each public method does: which spawn, which resolve the project, which show the indicator", async () => {
  // The guards over commands.ts' commands (spawning, the run indicator, needing a project) read a
  // call on the flow from this table, so every method is driven here against it.
  const drives: Record<keyof CheckModelFlow<string>, (flow: CheckModelFlow<string>) => unknown> = {
    checkModelCommand: (flow) => flow.checkModelCommand(),
    checkModelRun: (flow) =>
      flow.checkModelRun("/opt/swcraft/bin/swcraft", BASIC_PROJECT, [], MANIFEST),
  };
  for (const [method, reach] of Object.entries(CHECK_MODEL_REACH)) {
    const { host, flow } = flowOf();
    host.runs.push(ran(checkDocument()));
    await drives[method as keyof CheckModelFlow<string>](flow);
    assert.equal(
      host.events.some((event) => event.startsWith("spawn ")),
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
