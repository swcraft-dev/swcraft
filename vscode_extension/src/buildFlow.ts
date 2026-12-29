// Build: the seven steps `moon run :build` runs in the template, one after another, as one queued
// run with one status, its warning, its record of what it generated and its ending.
// vscode-free behind `BuildHost`, so it runs under plain `node --test`; commands.ts builds the one
// host, each member one existing expression.

import {
  BUILD_WAITING_TEXT,
  type BuildRunGenerations,
  buildBuildSteps,
  buildRunEnding,
  buildRunGenerations,
  buildRunMessage,
  buildRunRefreshesResources,
  describeBuildProgress,
  runBuildSteps,
  toolchainRunningRefusal,
} from "./commandCore";
import { type HelpTopic, helpTopicForRun } from "./helpLinks";
import type { CommandOutcome } from "./treeView";
import type { ResolvedProject, RunProject, SpawnCliResult, ViewMethodReach } from "./viewRunHost";

/** What Build needs from VS Code. */
export interface BuildHost {
  /** The open project, or `undefined` once the refusal is shown. */
  resolveManifestOrNotify(): ResolvedProject | undefined;
  /** Whether a toolchain install or update is running in this window. */
  toolchainRunning(): boolean;
  /** Record *outcome* as *commandId*'s last run. */
  recordCommandStatus(commandId: string, outcome: CommandOutcome): void;
  /** An error notification; not awaited. */
  showError(message: string): void;
  /** Reveal the SWCraft output channel, keeping the editor's focus. */
  showChannel(): void;
  /** The `swcraft` executable to spawn. */
  executable(): string;
  /** The time now, in milliseconds. */
  now(): number;
  /** Run *task* under the run indicator of *commandId*, showing *text* until `report()` moves it. */
  withRunIndicator<T>(
    commandId: string,
    text: string,
    task: (report: (text: string) => void) => Promise<T>,
  ): Promise<T>;
  /** Run *task* in the window's one queue of `views_root` writers. */
  queueViewsRootWrite<T>(task: () => Promise<T>): Promise<T>;
  /** Spawn *executable* with *argv* in *cwd*, its command line and output echoed. */
  spawn(executable: string, argv: string[], cwd: string): Promise<SpawnCliResult>;
  /** Check Model's run of the `check-model` step, filling the Problems panel. */
  checkModelRun(
    executable: string,
    workspaceRoot: string,
    baseArgv: readonly string[],
    manifestRelPath: string,
  ): Promise<SpawnCliResult>;
  /** Record what a run started at *startedAt* generated in *root*. */
  recordBuild(root: string, startedAt: number, generations: BuildRunGenerations): void;
  /** Re-read the diagrams' tab's page and redraw the diagram lenses. */
  reloadViews(): void;
  /**
   * Re-read the traceability tab's page, if it is open: every run removes or rewrites it. A change
   * made after *startedAt*, the run's start, is not on a page the run wrote.
   */
  reloadTrace(startedAt: number): void;
  /** Show *message* at *severity*, with *Learn more* for *topic*. */
  notifyWithHelp(
    severity: "warning" | "error",
    message: string,
    topic: HelpTopic | undefined,
  ): void;
  /** Move the focus to the Problems panel; not awaited. */
  focusProblems(): void;
  /** Open the report whose path *stdout* names, resolved against *root*. */
  previewReport(stdout: string, root: string): Promise<void>;
  /** Refresh the Resources view after a green Build. */
  refreshResources(resolved: RunProject): Promise<void>;
}

/** What each public method of {@link BuildFlow} reaches through its host. */
export const BUILD_REACH: Readonly<Record<keyof BuildFlow, ViewMethodReach>> = {
  buildCommand: { spawns: true, needsProject: true, showsIndicator: true },
};

/**
 * Build, of one window. It holds no state between runs. Every method is an arrow-function
 * field, so a method taken off the instance keeps it.
 */
export class BuildFlow {
  constructor(private readonly host: BuildHost) {}

  /**
   * `SWCraft: Build`: run, one after another, the seven commands `moon run :build` runs in the
   * template (`clean-outputs`, `check-model`, `generate arxml`, `generate diagrams`, `generate
   * needs`, `generate trace`, `validate`), so every artifact comes out of the editor with no moon
   * and no terminal.
   *
   * Steps, order and stop rule are `buildBuildSteps()`/`runBuildSteps()`'s; the first step
   * that does not exit 0 ends the run. **One status is recorded for the whole run**, and one
   * warning names the step that failed. A run that stops before the generation leaves
   * `views_root` absent; when the views were generated, the diagrams' tab re-reads its page
   * and the diagram lenses are redrawn. The whole run goes through the `views_root` queue, and
   * it refuses while a toolchain run is in flight. What it generated is recorded for the panel,
   * stamped before the run waited its turn: the views once `generate diagrams` succeeded, the
   * ARXML only when the whole run did. The traceability tab, when open, re-reads its page after
   * every run.
   *
   * **How the run ends** (`buildRunEnding()`): a failure at `check-model` moves the focus to
   * Problems; a run whose `validate` step ran, passed or failed, opens the build report its
   * `--report` wrote; any other failure ends at the warning. A green run then refreshes the
   * Resources view outside the queue, so a failed refresh leaves Build green.
   */
  readonly buildCommand = async (): Promise<void> => {
    const resolved = this.host.resolveManifestOrNotify();
    if (resolved === undefined) {
      return;
    }
    if (this.host.toolchainRunning()) {
      const refusal = toolchainRunningRefusal("Build");
      this.host.recordCommandStatus("swcraft.build", { kind: "failure", message: refusal });
      this.host.showError(refusal);
      return;
    }
    const { workspaceRoot, manifestRelPath } = resolved;
    const executable = this.host.executable();
    this.host.showChannel();

    const startedAt = this.host.now();
    const steps = buildBuildSteps(manifestRelPath);
    // The `validate` step's stdout, kept for the report's preview.
    let validateStdout: string | undefined;
    const result = await this.host.withRunIndicator("swcraft.build", BUILD_WAITING_TEXT, (report) =>
      this.host.queueViewsRootWrite(() =>
        runBuildSteps(steps, async (step, index) => {
          report(describeBuildProgress(steps, index));
          // The `check-model` step fills the Problems panel; its exit code still decides.
          if (step.feedsDiagnostics === true) {
            return this.host.checkModelRun(executable, workspaceRoot, step.argv, manifestRelPath);
          }
          const run = await this.host.spawn(executable, [...step.argv], workspaceRoot);
          if (step.writesReport === true) {
            validateStdout = run.stdout;
          }
          return run;
        }),
      ),
    );
    const generations = buildRunGenerations(result);
    this.host.recordBuild(workspaceRoot, startedAt, generations);
    // `clean-outputs` removed the trace page and `generate trace` may have written it again.
    this.host.reloadTrace(startedAt);
    if (generations.views) {
      // The pages were rewritten: the open tab re-reads its page, and the diagram lenses
      // read the new index whether or not a tab is open.
      this.host.reloadViews();
    }

    const message = buildRunMessage(result);
    this.host.recordCommandStatus(
      "swcraft.build",
      message === undefined ? { kind: "success" } : { kind: "failure", message },
    );
    if (message !== undefined && result.kind === "failure") {
      this.host.notifyWithHelp("warning", message, helpTopicForRun(result.run));
    }
    const ending = buildRunEnding(result, validateStdout);
    if (ending.kind === "problems") {
      this.host.focusProblems();
    } else if (ending.kind === "report") {
      await this.host.previewReport(ending.stdout, workspaceRoot);
    }
    if (buildRunRefreshesResources(result)) {
      await this.host.refreshResources(resolved);
    }
  };
}
