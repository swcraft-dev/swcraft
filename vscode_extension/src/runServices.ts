// The services every command runs on: the commands' last-run statuses and their clearing timers,
// the run indicator, a CLI run's recorded outcome, *Learn more*, and the project's resolution with
// its refusals. vscode-free behind `RunServicesHost`, so it runs under plain `node --test`;
// commands.ts builds the one host, each member one existing expression.

import {
  type DetailsAt,
  type ManifestResolution,
  mapExitCodeToOutcome,
  outcomeMessage,
  type RunOutput,
} from "./commandCore";
import { HELP_TOPICS, type HelpTopic, helpTopicForRun } from "./helpLinks";
import {
  type CommandOutcome,
  type CommandStatus,
  RunningCommands,
  STATUS_WINDOW_MS,
} from "./treeView";
import type { ResolvedProject } from "./viewRunHost";

/** The part of VS Code's progress handle the indicator moves. */
export interface ProgressReporter {
  report(value: { message?: string }): void;
}

/** Where a progress is shown, as `vscode.window.withProgress` takes it: a view's id or *L*. */
export interface ProgressSite<L> {
  location: { viewId: string } | L;
}

/**
 * What the run services need from VS Code. *G* is the guide *Learn more* opens, opaque here;
 * *L* is the window's progress location.
 */
export interface RunServicesHost<G, L> {
  /** The first workspace folder's path, `undefined` with no folder open. */
  workspaceRoot(): string | undefined;
  /** The manifest of *folder*, or why there is none. */
  resolveManifest(folder: string): ManifestResolution;
  /** An error notification with *items* as its buttons; the press, once made. */
  showError(message: string, ...items: string[]): PromiseLike<string | undefined>;
  /** A warning notification with *items* as its buttons; the press, once made. */
  showWarning(message: string, ...items: string[]): PromiseLike<string | undefined>;
  /** The window's guide, `undefined` before it is set up. */
  helpGuide(): G | undefined;
  /** Open *page* at *anchor* in *guide*; not awaited. */
  openHelp(guide: G, page: string, anchor: string): void;
  /** Redraw the panel's tree. */
  refreshTree(): void;
  /** Run *task* with a progress shown at *options*' location. */
  withProgress<T>(
    options: ProgressSite<L>,
    task: (progress: ProgressReporter) => PromiseLike<T>,
  ): PromiseLike<T>;
}

/** The button a refusal whose answer is a guide section carries. */
export const LEARN_MORE = "Learn more";

/**
 * The run services of one window. Every method is an arrow-function field, so a method taken
 * off the instance keeps it.
 */
export class RunServices<G, L> {
  /** The last-run status of each command, keyed by command id, shown on its tree item. */
  readonly commandStatuses = new Map<string, CommandStatus>();

  /**
   * The command ids with a run in flight, which the tree renders as `running…`; every command
   * that spawns the toolchain enters it (`SPAWNING_COMMAND_LABELS`). Counted per id, because
   * two presses of one command overlap while the second waits in `viewsRootWrites`.
   */
  readonly runningCommands = new RunningCommands();

  // One pending clearing timer per command id, so a re-run replaces its timer instead of
  // stacking one that would clear the newer status early.
  private readonly statusTimers = new Map<string, ReturnType<typeof setTimeout>>();

  /**
   * @param host the VS Code side.
   * @param viewId the panel's view, whose own bar the indicator shows.
   * @param windowLocation the window's progress location (`vscode.ProgressLocation.Window`).
   */
  constructor(
    private readonly host: RunServicesHost<G, L>,
    private readonly viewId: string,
    private readonly windowLocation: L,
  ) {}

  private readonly clearStatusTimer = (commandId: string): void => {
    const pending = this.statusTimers.get(commandId);
    if (pending !== undefined) {
      clearTimeout(pending);
      this.statusTimers.delete(commandId);
    }
  };

  /** Cancel every pending clearing timer; the tree provider's `dispose()` calls it. */
  readonly clearStatusTimers = (): void => {
    for (const pending of this.statusTimers.values()) {
      clearTimeout(pending);
    }
    this.statusTimers.clear();
  };

  /**
   * Record what a command run did and when, and refresh the TreeView. The one place the
   * completion time is stamped.
   *
   * The status clears itself after `STATUS_WINDOW_MS`: the renderer already hides an old
   * status, but a tree nobody touches never re-renders, so the timer makes the clear prompt.
   */
  readonly recordCommandStatus = (commandId: string, outcome: CommandOutcome): void => {
    this.commandStatuses.set(commandId, { ...outcome, at: new Date() });
    this.clearStatusTimer(commandId);
    this.statusTimers.set(
      commandId,
      setTimeout(() => {
        this.statusTimers.delete(commandId);
        this.commandStatuses.delete(commandId);
        this.host.refreshTree();
      }, STATUS_WINDOW_MS),
    );
    this.host.refreshTree();
  };

  /**
   * Run *task* while the panel says so, with no popup: the view's progress bar, a status-bar
   * text that each `report()` moves, and the item's `running…`. Neither location offers
   * cancellation or a fraction, so a `Build`'s steps are carried by the status-bar text.
   *
   * It wraps the **spawning** part of a command, never a prompt before it: a picker or dialog
   * is the user's turn, not a run's. The flag is dropped in `finally` before the caller
   * records the outcome, so the outcome replaces `running…` rather than racing it.
   */
  readonly withRunIndicator = async <T>(
    commandId: string,
    text: string,
    task: (report: (text: string) => void) => Promise<T>,
  ): Promise<T> => {
    this.runningCommands.start(commandId);
    this.host.refreshTree();
    try {
      return await this.host.withProgress({ location: { viewId: this.viewId } }, () =>
        this.host.withProgress({ location: this.windowLocation }, (statusBar) => {
          statusBar.report({ message: text });
          return task((next) => statusBar.report({ message: next }));
        }),
      );
    } finally {
      this.runningCommands.finish(commandId);
      this.host.refreshTree();
    }
  };

  /**
   * Record a CLI run's outcome under *commandId* from its exit code, and on a failure show
   * the warning `outcomeMessage()` words for *label*, with the help topic read from what the
   * CLI said (`helpTopicForRun()`). Answers whether the run succeeded, so a caller's own
   * success step runs only then. *detailsAt* is where the warning sends the user;
   * `outcomeMessage()`'s default when left out.
   */
  readonly recordCliOutcome = (
    commandId: string,
    label: string,
    run: RunOutput,
    detailsAt?: DetailsAt,
  ): boolean => {
    const outcome = mapExitCodeToOutcome(run.exitCode);
    const message = outcomeMessage(label, outcome, detailsAt);
    this.recordCommandStatus(
      commandId,
      outcome.kind === "success"
        ? { kind: "success" }
        : { kind: "failure", message: message ?? "failed" },
    );
    if (message !== undefined) {
      this.notifyWithHelp("warning", message, helpTopicForRun(run));
      return false;
    }
    return true;
  };

  /**
   * Show *message* at *severity*, with *Learn more* when *topic* names a guide section; a
   * press opens that section in the served guide. The one place the button is offered.
   */
  readonly notifyWithHelp = (
    severity: "warning" | "error",
    message: string,
    topic: HelpTopic | undefined,
  ): void => {
    const guide = this.host.helpGuide();
    if (topic === undefined || guide === undefined) {
      if (severity === "error") {
        void this.host.showError(message);
      } else {
        void this.host.showWarning(message);
      }
      return;
    }
    const shown =
      severity === "error"
        ? this.host.showError(message, LEARN_MORE)
        : this.host.showWarning(message, LEARN_MORE);
    void shown.then((choice) => {
      if (choice === LEARN_MORE) {
        const { page, anchor } = HELP_TOPICS[topic];
        this.host.openHelp(guide, page, anchor);
      }
    });
  };

  /** The refusal a command needing a project shows when no folder is open. */
  readonly showNoWorkspaceError = (): void => {
    this.notifyWithHelp(
      "error",
      "SWCraft: no workspace folder is open. Open a SWCraft project workspace to use this command.",
      "project",
    );
  };

  /** Resolve the manifest for the current workspace, surfacing an error notification on failure. */
  readonly resolveManifestOrNotify = (): ResolvedProject | undefined => {
    const workspaceRoot = this.host.workspaceRoot();
    if (workspaceRoot === undefined) {
      this.showNoWorkspaceError();
      return undefined;
    }
    const resolution = this.host.resolveManifest(workspaceRoot);
    if (!resolution.ok) {
      this.notifyWithHelp("error", resolution.message, "project");
      return undefined;
    }
    return {
      workspaceRoot,
      manifestPath: resolution.manifestPath,
      manifestRelPath: resolution.manifestRelPath,
    };
  };
}
