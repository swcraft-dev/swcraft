// The report runs: the experiments, Change Report and Architecture Metrics, each one `swcraft`
// run whose report opens in the Markdown preview, and the report tail Build and Resource Report
// share. vscode-free behind `ReportRunsHost`, so it runs under plain `node --test`; commands.ts
// builds the one host, each member one expression.

import * as fs from "node:fs";
import {
  buildCliArgv,
  buildExperimentArgv,
  COMMAND_IDS,
  describeRunning,
  EXPERIMENT_KINDS,
  type ExperimentKind,
  experimentReportPath,
  experimentSettingRefusal,
  METRICS_SINCE_SETTING,
  metricsArgv,
  metricsSinceRefusal,
  type RunOutput,
  reportInsideWorkspace,
} from "./commandCore";
import { isFile } from "./project";
import type { ResolvedProject, SpawnCliResult, ViewMethodReach } from "./viewRunHost";

/** The channel line of a run that printed no `Generated report:` line. */
export const NO_REPORT_PATH_LINE =
  "SWCraft: the run printed no report path, so there is nothing to preview";

/** The channel line of a *report* the run named that is no longer on disk. */
export function reportGoneLine(report: string): string {
  return `SWCraft: the report ${report} is not on disk any more, so there is nothing to preview`;
}

/** The channel line of a *report* path outside the workspace folder. */
export function reportOutsideLine(report: string): string {
  return `SWCraft: the report path ${report} the run printed is outside the workspace folder, so nothing is previewed`;
}

/** The channel line of a preview of *name* that could not open, for *reason*. */
export function previewRefusedLine(name: string, reason: string): string {
  return `SWCraft: the report ${name} could not be opened in the Markdown preview: ${reason}`;
}

/** What the report runs need from VS Code and the window. */
export interface ReportRunsHost {
  /** The open project, or `undefined` once the refusal is shown. */
  resolveManifestOrNotify(): ResolvedProject | undefined;
  /** The `swcraft` executable to spawn. */
  executable(): string;
  /** *setting*'s effective value with the folder *root* as its resource. */
  folderSetting(root: string, setting: string): unknown;
  /** Reveal the SWCraft output channel, keeping the editor's focus. */
  showChannel(): void;
  /** One line in the SWCraft output channel. */
  sharedChannelLine(line: string): void;
  /** A warning notification; not awaited. */
  warn(message: string): void;
  /** Run *task* under the run indicator of *commandId*, showing *text*. */
  withRunIndicator<T>(commandId: string, text: string, task: () => Promise<T>): Promise<T>;
  /** Spawn *executable* with *argv* in *cwd*, its command line and output echoed. */
  spawn(executable: string, argv: string[], cwd: string): Promise<SpawnCliResult>;
  /** *run*'s outcome on *commandId*'s panel item; whether it succeeded. */
  recordCliOutcome(commandId: string, label: string, run: RunOutput): boolean;
  /** The Trace Links view's search, the trace kind's flow. */
  traceSearch(): Promise<void>;
  /** Open *file* in the built-in Markdown preview. */
  showMarkdownPreview(file: string): Promise<void>;
  /** Refresh the Markdown preview, so a report rewritten in place shows its new text. */
  refreshMarkdownPreview(): Promise<void>;
}

/** What each public method of {@link ReportRuns} reaches through its host. */
export const REPORT_RUNS_REACH: Readonly<Record<keyof ReportRuns, ViewMethodReach>> = {
  experiment: { spawns: true, needsProject: true, showsIndicator: true },
  changeReport: { spawns: true, needsProject: true, showsIndicator: true },
  metrics: { spawns: true, needsProject: true, showsIndicator: true },
  previewGeneratedReport: { spawns: false, needsProject: false, showsIndicator: false },
};

/**
 * The report runs of one window. Every public method is an arrow-function field, so a method
 * taken off the instance keeps it.
 */
export class ReportRuns {
  constructor(private readonly host: ReportRunsHost) {}

  /**
   * An experiment's panel item and palette command: spawn `swcraft experiment <kind>
   * --project <manifest>`, with `--config=<file>` when the kind's setting names a file, and
   * on success open the report it wrote in the Markdown preview.
   *
   * The setting (`swcraft.experiments.<kind>.config`) is read with the project folder as its
   * resource; it names an input file the CLI reads as data, never a program. Empty or unset
   * runs the kind's defaults. A missing report or preview is one channel line and the run
   * stays a success: the CLI succeeded.
   */
  readonly experiment = async (kind: ExperimentKind): Promise<void> => {
    // The trace kind's flow is the view's: the documents, the pending question and the search.
    if (kind === "trace") {
      return this.host.traceSearch();
    }
    const resolved = this.host.resolveManifestOrNotify();
    if (resolved === undefined) {
      return;
    }
    const { workspaceRoot, manifestRelPath } = resolved;
    const executable = this.host.executable();
    const { commandId, label, setting } = EXPERIMENT_KINDS[kind];
    const config = this.host.folderSetting(workspaceRoot, setting);
    const refusal = experimentSettingRefusal(setting, config);
    if (refusal !== undefined) {
      this.host.sharedChannelLine(refusal);
      this.host.warn(refusal);
      return;
    }
    const argv = buildExperimentArgv(
      kind,
      manifestRelPath,
      typeof config === "string" ? config : undefined,
    );
    this.host.showChannel();
    const run = await this.host.withRunIndicator(commandId, describeRunning(commandId), () =>
      this.host.spawn(executable, argv, workspaceRoot),
    );

    if (!this.host.recordCliOutcome(commandId, label, run)) {
      return;
    }
    await this.previewGeneratedReport(run.stdout, workspaceRoot);
  };

  /**
   * `SWCraft: Change Report`: one click, no question. Spawns `swcraft change-report` with no
   * revisions (the working tree against `HEAD`) and on success opens the `change-report.md`
   * it wrote in the Markdown preview. The CLI prints the report's absolute path, so the
   * spawn's cwd does not move it. It writes nothing into the model.
   */
  readonly changeReport = async (): Promise<void> => {
    const resolved = this.host.resolveManifestOrNotify();
    if (resolved === undefined) {
      return;
    }
    const { workspaceRoot, manifestRelPath } = resolved;
    const executable = this.host.executable();
    const argv = buildCliArgv("change-report", manifestRelPath);
    this.host.showChannel();
    const commandId = COMMAND_IDS["change-report"];
    const run = await this.host.withRunIndicator(commandId, describeRunning(commandId), () =>
      this.host.spawn(executable, argv, workspaceRoot),
    );
    if (!this.host.recordCliOutcome(commandId, "Change Report", run)) {
      return;
    }
    await this.previewGeneratedReport(run.stdout, workspaceRoot);
  };

  /**
   * `SWCraft: Architecture Metrics`: one click, no question. Reads `swcraft.metricsSince` (a
   * value that is not a list of revisions is refused before the run), spawns `swcraft metrics
   * --report` with one `--since=<rev>` per entry, or `--since-head` when empty, and on success
   * opens the `metrics.md` it wrote. The command exits 0 whenever it could read the project,
   * so a non-zero exit is a project or a named revision it could not read. It writes nothing
   * into the model.
   */
  readonly metrics = async (): Promise<void> => {
    const resolved = this.host.resolveManifestOrNotify();
    if (resolved === undefined) {
      return;
    }
    const { workspaceRoot, manifestRelPath } = resolved;
    const since = this.host.folderSetting(workspaceRoot, METRICS_SINCE_SETTING);
    const refusal = metricsSinceRefusal(since);
    if (refusal !== undefined) {
      this.host.sharedChannelLine(refusal);
      this.host.warn(refusal);
      return;
    }
    const executable = this.host.executable();
    const argv = metricsArgv(
      buildCliArgv("metrics", manifestRelPath),
      Array.isArray(since) ? (since as string[]) : [],
    );
    this.host.showChannel();
    const commandId = COMMAND_IDS.metrics;
    const run = await this.host.withRunIndicator(commandId, describeRunning(commandId), () =>
      this.host.spawn(executable, argv, workspaceRoot),
    );
    if (!this.host.recordCliOutcome(commandId, "Architecture Metrics", run)) {
      return;
    }
    await this.previewGeneratedReport(run.stdout, workspaceRoot);
  };

  /**
   * The report tail of the commands that write a Markdown report: read the report's path off
   * *output* (the `Generated report:` line, resolved against *workspaceRoot*; Resource Report
   * hands in its stderr, since its stdout is the view's document) and open it in the
   * Markdown preview. Called only after the outcome is recorded, so nothing here changes it:
   * no path printed, a report no longer on disk (a Build removes `dist/`; none of the others is
   * serialised with it), a path outside the workspace folder (not the run's own, so nothing
   * opens) and a preview that cannot open are each one channel line.
   */
  readonly previewGeneratedReport = async (
    output: string,
    workspaceRoot: string,
  ): Promise<void> => {
    const report = experimentReportPath(output, workspaceRoot);
    if (report === undefined) {
      this.host.sharedChannelLine(NO_REPORT_PATH_LINE);
      return;
    }
    if (!isFile(report)) {
      this.host.sharedChannelLine(reportGoneLine(report));
      return;
    }
    const inside = reportInsideWorkspace(report, workspaceRoot, fs.realpathSync.native);
    if (inside === undefined) {
      this.host.sharedChannelLine(reportOutsideLine(report));
      return;
    }
    await this.openMarkdownPreview(inside, report);
  };

  /**
   * Open *file* in the built-in Markdown preview, then refresh it: the Markdown extension
   * caches a document's rendering, so a report rewritten in place would otherwise show the
   * first run's text in a reopened preview. A preview that cannot open (that extension
   * disabled) is one channel line naming *name*.
   */
  private async openMarkdownPreview(file: string, name: string): Promise<void> {
    try {
      await this.host.showMarkdownPreview(file);
      await this.host.refreshMarkdownPreview();
    } catch (error) {
      const reason = error instanceof Error ? error.message : String(error);
      this.host.sharedChannelLine(previewRefusedLine(name, reason));
    }
  }
}
