// The report runs driven through a recording fake host over temporary workspaces: the
// experiments (the trace kind's hand-over, the setting read for the project folder and refused
// before the run), Change Report and Architecture Metrics (one click, the run, the record, then
// the preview), and the report tail Build and Resource Report share (the report line, the file
// on disk, the workspace folder, the preview and its refresh).
//
// What these do not reach: the host's VS Code implementation in commands.ts (one expression per
// member: which setting scope, which channel, which spawn, which Markdown command), the
// registrations (each id bound to its call and kind is commandTable.test.ts's; the registered set
// is packageCommands.test.ts's) and the preview as VS Code draws it.

import assert from "node:assert/strict";
import * as fs from "node:fs";
import * as path from "node:path";
import { type TestContext, test } from "node:test";

import {
  buildCliArgv,
  buildExperimentArgv,
  COMMAND_IDS,
  describeRunning,
  EXPERIMENT_KINDS,
  experimentSettingRefusal,
  METRICS_SINCE_SETTING,
  metricsArgv,
  metricsSinceRefusal,
  SPAWNING_COMMAND_LABELS,
} from "./commandCore";
import { FakeReportRunsHost, temporaryDirectories } from "./hostFakes";
import {
  NO_REPORT_PATH_LINE,
  previewRefusedLine,
  REPORT_RUNS_REACH,
  ReportRuns,
  reportGoneLine,
  reportOutsideLine,
} from "./reportRuns";
import { exited, ran, settle } from "./testSupport";

const MANIFEST = "swcraft.yaml";
const EXECUTABLE = "/opt/swcraft/bin/swcraft";

/** A fresh temporary directory, removed after the file's tests. */
const tempDir = temporaryDirectories("swcraft-report-runs-");

/** A temporary workspace with a fake host on it, whose run writes *report* and prints its line. */
function setup(report = path.join("dist", "report.md")): {
  root: string;
  host: FakeReportRunsHost;
  runs: ReportRuns;
  file: string;
} {
  const root = tempDir();
  const host = new FakeReportRunsHost({
    workspaceRoot: root,
    manifestPath: path.join(root, MANIFEST),
    manifestRelPath: MANIFEST,
  });
  const file = path.join(root, report);
  host.onSpawn = () => {
    fs.mkdirSync(path.dirname(file), { recursive: true });
    fs.writeFileSync(file, "# report\n", { encoding: "utf8" });
  };
  host.run = ran(`Generated report: ${report}\n`);
  return { root, host, runs: new ReportRuns(host), file };
}

/** The events of one successful run of *commandId* spawning *argv*, through its preview. */
function successfulRun(
  commandId: string,
  label: string,
  argv: readonly string[],
  root: string,
  file: string,
): string[] {
  return [
    "channel shown",
    `indicator ${commandId} ${describeRunning(commandId)}`,
    `spawn ${EXECUTABLE} ${argv.join(" ")} @ ${root}`,
    `indicator end ${commandId}`,
    `outcome ${commandId} ${label} 0`,
    `preview ${fs.realpathSync.native(file)}`,
    "refresh",
  ];
}

test("experiment resolves the project, reads its setting for the project folder, shows the run, then opens the preview", async () => {
  const { root, host, runs, file } = setup();
  const { commandId, label, setting } = EXPERIMENT_KINDS.allocation;
  host.settings.set(setting, "experiments/try.yaml");
  await runs.experiment("allocation");
  assert.deepEqual(
    host.events,
    successfulRun(
      commandId,
      label,
      buildExperimentArgv("allocation", MANIFEST, "experiments/try.yaml"),
      root,
      file,
    ),
  );
  assert.equal(host.queries.get("resolveManifestOrNotify"), 1);
  assert.equal(host.queries.get(`setting ${root} ${setting}`), 1, "read for the project folder");
});

test("experiment with its setting unset runs the kind's defaults", async () => {
  const { root, host, runs, file } = setup();
  const { commandId, label } = EXPERIMENT_KINDS.allocation;
  await runs.experiment("allocation");
  assert.deepEqual(
    host.events,
    successfulRun(commandId, label, buildExperimentArgv("allocation", MANIFEST), root, file),
  );
});

test("experiment returns on a failed run and refuses a bad setting before the run", async () => {
  const failed = setup();
  const { commandId, label, setting } = EXPERIMENT_KINDS.allocation;
  failed.host.run = exited(1);
  await failed.runs.experiment("allocation");
  assert.equal(failed.host.events.at(-1), `outcome ${commandId} ${label} 1`, "nothing after");
  assert.equal(
    failed.host.events.some((event) => event.startsWith("preview")),
    false,
  );

  const refused = setup();
  refused.host.settings.set(setting, 123);
  await refused.runs.experiment("allocation");
  const refusal = experimentSettingRefusal(setting, 123);
  assert.ok(refusal !== undefined);
  assert.deepEqual(refused.host.events, [`channel ${refusal}`, `warn ${refusal}`]);
  assert.equal(refused.host.queries.get(`setting ${refused.root} ${setting}`), 1);
});

test("experiment hands the trace kind to the trace search before anything else", async () => {
  const { host, runs } = setup();
  await runs.experiment("trace");
  assert.deepEqual(host.events, ["traceSearch"]);
  assert.equal(host.queries.size, 0, "no project resolved, no setting read");
});

test("an unresolved project ends each run before anything else", async () => {
  for (const run of ["experiment", "changeReport", "metrics"] as const) {
    const host = new FakeReportRunsHost();
    const runs = new ReportRuns(host);
    await (run === "experiment" ? runs.experiment("allocation") : runs[run]());
    assert.deepEqual(host.events, [], run);
    assert.deepEqual([...host.queries.keys()], ["resolveManifestOrNotify"], run);
  }
});

test("changeReport: one click, no question — spawn change-report, record, then preview", async () => {
  // No prompt is possible: the host has no pick, input or dialog member (tsc).
  const { root, host, runs, file } = setup();
  const commandId = COMMAND_IDS["change-report"];
  await runs.changeReport();
  assert.deepEqual(
    host.events,
    successfulRun(
      commandId,
      SPAWNING_COMMAND_LABELS[commandId],
      buildCliArgv("change-report", MANIFEST),
      root,
      file,
    ),
  );
  assert.equal(SPAWNING_COMMAND_LABELS["swcraft.changeReport"], "Change Report");
  assert.equal(SPAWNING_COMMAND_LABELS["swcraft.diff"], undefined);
  assert.equal(
    [...host.queries.keys()].some((query) => query.startsWith("setting")),
    false,
  );
});

test("metrics: one click — read the setting for the project folder, refuse a bad one, spawn, record, then preview", async () => {
  const commandId = COMMAND_IDS.metrics;
  const label = SPAWNING_COMMAND_LABELS[commandId];
  assert.equal(label, "Architecture Metrics");

  const since = setup();
  since.host.settings.set(METRICS_SINCE_SETTING, ["v1", "HEAD~1"]);
  await since.runs.metrics();
  assert.deepEqual(
    since.host.events,
    successfulRun(
      commandId,
      label,
      metricsArgv(buildCliArgv("metrics", MANIFEST), ["v1", "HEAD~1"]),
      since.root,
      since.file,
    ),
  );
  assert.equal(since.host.queries.get(`setting ${since.root} ${METRICS_SINCE_SETTING}`), 1);

  const head = setup();
  await head.runs.metrics();
  assert.equal(
    head.host.events[2],
    `spawn ${EXECUTABLE} ${metricsArgv(buildCliArgv("metrics", MANIFEST), []).join(" ")} @ ${head.root}`,
  );

  const refused = setup();
  refused.host.settings.set(METRICS_SINCE_SETTING, "HEAD");
  await refused.runs.metrics();
  const refusal = metricsSinceRefusal("HEAD");
  assert.ok(refusal !== undefined);
  assert.deepEqual(refused.host.events, [`channel ${refusal}`, `warn ${refusal}`]);
  assert.equal(refused.host.queries.get("executable"), undefined, "refused before the run");

  const failed = setup();
  failed.host.run = exited(2);
  await failed.runs.metrics();
  assert.equal(failed.host.events.at(-1), `outcome ${commandId} ${label} 2`);
});

test("a failed experiment, Change Report or metrics run stops at its outcome, even when its stdout names a report on disk", async () => {
  // The host has no status member of its own (tsc): the record is recordCliOutcome's alone.
  const cases = [
    ["experiment", EXPERIMENT_KINDS.allocation.commandId, EXPERIMENT_KINDS.allocation.label],
    ["changeReport", COMMAND_IDS["change-report"], "Change Report"],
    ["metrics", COMMAND_IDS.metrics, "Architecture Metrics"],
  ] as const;
  for (const [run, commandId, label] of cases) {
    const { host, runs, file } = setup();
    host.run = { ...host.run, exitCode: 1 };
    await (run === "experiment" ? runs.experiment("allocation") : runs[run]());
    assert.ok(fs.existsSync(file), `${run}: the named report is on disk`);
    assert.deepEqual(
      host.events.slice(-2),
      [`indicator end ${commandId}`, `outcome ${commandId} ${label} 1`],
      `${run} records after its run and stops there`,
    );
  }
});

test("previewGeneratedReport: no report line, a report not on disk, a directory at its path, a report outside the folder — one channel line each and no preview", async () => {
  const { root, host, runs } = setup();
  await runs.previewGeneratedReport("no line here\n", root);
  const gone = path.join(root, "dist", "gone.md");
  await runs.previewGeneratedReport(`Generated report: ${gone}\n`, root);
  const directory = path.join(root, "dist", "folder.md");
  fs.mkdirSync(directory, { recursive: true });
  await runs.previewGeneratedReport(`Generated report: ${directory}\n`, root);
  const outside = path.join(tempDir(), "elsewhere.md");
  fs.writeFileSync(outside, "# elsewhere\n", { encoding: "utf8" });
  await runs.previewGeneratedReport(`Generated report: ${outside}\n`, root);
  assert.deepEqual(host.events, [
    `channel ${NO_REPORT_PATH_LINE}`,
    `channel ${reportGoneLine(gone)}`,
    `channel ${reportGoneLine(directory)}`,
    `channel ${reportOutsideLine(outside)}`,
  ]);
});

/**
 * A link at *link* to the directory *target*, else the test skipped (a probe): a junction on
 * Windows, which needs no privilege; the type is ignored elsewhere.
 */
function directoryLinkOrSkip(t: TestContext, target: string, link: string): boolean {
  try {
    fs.symlinkSync(target, link, "junction");
    return true;
  } catch (error) {
    t.skip(`symlinks are not available here: ${String(error)}`);
    return false;
  }
}

test("previewGeneratedReport: a report reached through a link out of the folder is outside it", async (t) => {
  const { root, host, runs } = setup();
  const target = tempDir();
  fs.writeFileSync(path.join(target, "report.md"), "# out\n", { encoding: "utf8" });
  if (!directoryLinkOrSkip(t, target, path.join(root, "linked"))) {
    return;
  }
  const report = path.join(root, "linked", "report.md");
  await runs.previewGeneratedReport(`Generated report: ${report}\n`, root);
  assert.deepEqual(host.events, [`channel ${reportOutsideLine(report)}`]);
});

test("previewGeneratedReport: a report inside the folder opens one preview of its real path, resolved against the folder", async () => {
  const { root, host, runs } = setup();
  const report = path.join(root, "dist", "metrics", "metrics.md");
  fs.mkdirSync(path.dirname(report), { recursive: true });
  fs.writeFileSync(report, "# metrics\n", { encoding: "utf8" });
  await runs.previewGeneratedReport("Generated report: dist/metrics/metrics.md\n", root);
  assert.deepEqual(host.events, [`preview ${fs.realpathSync.native(report)}`, "refresh"]);
});

test("the preview is refreshed after it opens; a refused preview or refresh is one channel line naming the report", async () => {
  const opened = setup();
  const release = opened.host.hold("showMarkdownPreview");
  const pending = opened.runs.changeReport();
  await settle();
  assert.ok(opened.host.events.at(-1)?.startsWith("preview "), "the refresh waits on the preview");
  release();
  await pending;
  assert.equal(opened.host.events.at(-1), "refresh");

  const report = path.join("dist", "report.md");
  const refused = setup(report);
  refused.host.previewError = new Error("the Markdown extension is disabled");
  await refused.runs.changeReport();
  const name = path.resolve(refused.root, report);
  assert.deepEqual(refused.host.events.slice(-2), [
    `preview ${fs.realpathSync.native(refused.file)}`,
    `channel ${previewRefusedLine(name, "the Markdown extension is disabled")}`,
  ]);

  const refreshRefused = setup(report);
  refreshRefused.host.refreshError = "no preview";
  await refreshRefused.runs.changeReport();
  assert.deepEqual(refreshRefused.host.events.slice(-2), [
    "refresh",
    `channel ${previewRefusedLine(path.resolve(refreshRefused.root, report), "no preview")}`,
  ]);
});

test("every public method reaches what REPORT_RUNS_REACH says", async () => {
  const drive: Record<keyof ReportRuns, (runs: ReportRuns, root: string) => Promise<void>> = {
    experiment: (runs) => runs.experiment("allocation"),
    changeReport: (runs) => runs.changeReport(),
    metrics: (runs) => runs.metrics(),
    previewGeneratedReport: (runs, root) =>
      runs.previewGeneratedReport("Generated report: dist/report.md\n", root),
  };
  for (const [method, reach] of Object.entries(REPORT_RUNS_REACH)) {
    const { root, host, runs, file } = setup();
    // The tail previews a report already written, as after a run.
    fs.mkdirSync(path.dirname(file), { recursive: true });
    fs.writeFileSync(file, "# report\n", { encoding: "utf8" });
    await drive[method as keyof ReportRuns](runs, root);
    assert.equal(
      host.events.some((event) => event.startsWith("spawn ")),
      reach.spawns,
      `${method} spawns`,
    );
    assert.equal(
      host.events.some((event) => event.startsWith("indicator ")),
      reach.showsIndicator,
      `${method} shows the indicator`,
    );
    assert.equal(
      host.queries.has("resolveManifestOrNotify"),
      reach.needsProject,
      `${method} needs a project`,
    );
  }
});

test("a method taken off its instance keeps it", async () => {
  const { root, host, runs, file } = setup();
  const { metrics } = runs;
  await metrics();
  const commandId = COMMAND_IDS.metrics;
  assert.deepEqual(
    host.events,
    successfulRun(
      commandId,
      SPAWNING_COMMAND_LABELS[commandId],
      metricsArgv(buildCliArgv("metrics", MANIFEST), []),
      root,
      file,
    ),
  );
});
