// The Resources view's state and flows: `swcraft resource-report --format json` drawn as a
// tree, in the Trace Links view's manner: one preview tab per click, nothing re-run on its own
// but the one refresh after a green Build. Every label, icon, colour and click target is
// resourceCore.ts's; this half runs the report through its host and keeps the last document.
// vscode-free: reportViewsAdapter.ts draws the tree, commands.ts builds the host.

import { buildCliArgv, COMMAND_IDS, resourceReportJsonArgv } from "./commandCore";
import { placeSubject } from "./diagnosticsCore";
import { resolveElement } from "./navigationCore";
import {
  isResourceRefusal,
  parseResourceDocument,
  type ResourceDocument,
  type ResourceNode,
  type ResourceReportOptions,
  type ResourceTree,
  resourceLine,
  resourceNodeOf,
  resourceNodes,
  resourceNotFoundMessage,
  resourceRunLine,
} from "./resourceCore";
import { BUSY_REFUSAL } from "./traceCore";
import { type ArtifactState, decideResourceReportState, isOutOfDate } from "./treeView";
import type { NodeCommand, RunProject, ViewMethodReach, ViewRunHost } from "./viewRunHost";

export const RESOURCES_VIEW_ID = "swcraftResources";

/** The click of a row that names what it opens; a row with children still expands by its arrow. */
export function resourceNodeCommand(node: ResourceNode): NodeCommand | undefined {
  return node.open === undefined
    ? undefined
    : { command: "swcraft.resourcesOpen", title: "Open Element", arguments: [node] };
}

interface ResourceState {
  /** The last document the view could read; kept across a failed run. */
  document?: ResourceDocument;
  /**
   * When the run that read *document* started: a change stamped after it marks the
   * document, even one made during the run.
   */
  readAt?: number;
  /** The newest model change the watch stamped, whatever is shown. */
  newestChangeAt?: number;
  /**
   * The workspace folder the view's state belongs to, so a folder change drops it: a run
   * answers only in the folder open when it ends.
   */
  root?: string;
  /** The last run failed: a non-zero exit, or a document the view could not read. */
  failed: boolean;
  /** A run of the report is in progress. */
  busy: boolean;
}

/** What each public method of {@link ResourceView} reaches through its host. */
export const RESOURCE_VIEW_REACH: Readonly<Record<keyof ResourceView, ViewMethodReach>> = {
  tree: { spawns: false, needsProject: false, showsIndicator: false },
  onChanged: { spawns: false, needsProject: false, showsIndicator: false },
  start: { spawns: false, needsProject: false, showsIndicator: false },
  refreshing: { spawns: false, needsProject: false, showsIndicator: false },
  reportState: { spawns: false, needsProject: false, showsIndicator: false },
  markOutOfDate: { spawns: false, needsProject: false, showsIndicator: false },
  updateAvailable: { spawns: false, needsProject: false, showsIndicator: false },
  foldersChanged: { spawns: false, needsProject: false, showsIndicator: false },
  press: { spawns: true, needsProject: true, showsIndicator: true },
  refreshAfterBuild: { spawns: true, needsProject: false, showsIndicator: true },
  open: { spawns: false, needsProject: true, showsIndicator: false },
};

export class ResourceView {
  private readonly state: ResourceState = { failed: false, busy: false };
  /**
   * The refresh a green Build ends with, set for its length; it never rejects. A press of
   * Resource Report and the view's Refresh await it rather than meeting `BUSY_REFUSAL`, and
   * the toolchain command refuses while it is set, since it runs outside `viewsRootWrites`.
   */
  private refreshRun: Promise<void> | undefined;
  /** The tree as last drawn. */
  private shown: ResourceTree = { description: "", nodes: [] };
  private readonly listeners: (() => void)[] = [];

  constructor(private readonly host: ViewRunHost) {}

  /** The tree as last drawn. */
  tree(): ResourceTree {
    return this.shown;
  }

  /** Call *listener* after each redraw, before the panel's artifacts are redrawn. */
  onChanged(listener: () => void): void {
    this.listeners.push(listener);
  }

  /** The view's first state, once its tree exists: not busy, its `when` set, the tree drawn. */
  start(): void {
    this.setBusy(false);
    void this.updateAvailable();
    this.redraw();
  }

  /** Whether the post-Build refresh is running, read in the toolchain command's refusal turn. */
  refreshing(): boolean {
    return this.refreshRun !== undefined;
  }

  /**
   * The shown report's state, by the artifacts' rule: the one state the view's description,
   * the Model item and the badge read.
   */
  reportState(): ArtifactState | undefined {
    return decideResourceReportState({
      readAt: this.state.readAt,
      newestChangeAt: this.state.newestChangeAt,
    });
  }

  /**
   * A change under the model root or to the manifest, stamped at *changedAt*. The newest
   * stamp is kept whether or not a report is shown, so a change made during a run marks the
   * document that run shows. Nothing re-runs: a save regenerates nothing.
   */
  markOutOfDate(changedAt: number): void {
    const before = this.reportState();
    if (this.state.newestChangeAt === undefined || changedAt > this.state.newestChangeAt) {
      this.state.newestChangeAt = changedAt;
    }
    if (this.reportState() !== before) {
      this.redraw();
    }
  }

  /** `swcraft.resources.available`: whether the window holds a project, the view's `when`. */
  async updateAvailable(): Promise<void> {
    await this.host.setContext("swcraft.resources.available", this.host.projectDetected());
  }

  /**
   * A workspace-folder change: the view's `when` follows the project, and a report read in a
   * folder no longer open first is dropped with its stamp (it is another project's). A report
   * of the folder still open first stays.
   */
  foldersChanged(): void {
    void this.updateAvailable();
    if (this.state.root === undefined || this.state.root === this.host.workspaceRoot()) {
      return;
    }
    this.state.document = undefined;
    this.state.readAt = undefined;
    this.state.root = undefined;
    this.state.failed = false;
    this.redraw();
  }

  /**
   * `swcraft.resourceReport` (*report* true) and `swcraft.resourcesRefresh` (the view's ↻,
   * *report* false): run the report and reveal the view; a press then opens the report in a
   * tab, last, so the focus ends on it. A failed run, or one from a folder no longer open
   * first, opens no tab. During the post-Build refresh neither is refused: both wait for it;
   * Refresh then starts no second run, while a press runs its own, since that refresh wrote no
   * report.
   */
  async press({ report }: ResourceReportOptions): Promise<void> {
    const resolved = this.host.resolveProject();
    if (resolved === undefined) {
      return;
    }
    if (this.refreshRun !== undefined) {
      await this.refreshRun;
      if (!report) {
        await this.reveal();
        return;
      }
    }
    await this.withBusy(async () => {
      const stderr = await this.run(resolved, { report });
      await this.reveal();
      if (report && stderr !== undefined) {
        await this.host.previewReport(stderr, resolved.workspaceRoot);
      }
    });
  }

  /**
   * The refresh a green Build ends with: one report run, writing no file and revealing
   * nothing (Build's ending owns the focus). Skipped silently while a report holds busy, while
   * a refresh is in hand (busy is released a few turns before its `finally`, and a second one
   * would erase its promise), while a toolchain run is in flight (it could report a failure
   * from the installation being replaced), and when the Build's folder is no longer open
   * first. The view's `when` is set first, for a manifest created outside onboarding. Holds
   * the refresh, which never rejects: a failed refresh ends in the channel, and Build stays
   * green.
   */
  async refreshAfterBuild(resolved: RunProject): Promise<void> {
    if (
      this.state.busy ||
      this.refreshRun !== undefined ||
      this.host.toolchainRunning() ||
      resolved.workspaceRoot !== this.host.workspaceRoot()
    ) {
      return;
    }
    const run = async (): Promise<void> => {
      try {
        await this.withBusy(async () => {
          await this.updateAvailable();
          await this.run(resolved, { report: false });
        });
      } catch (error: unknown) {
        this.host.channelLine(
          `SWCraft: the Resources refresh failed: ${error instanceof Error ? error.message : String(error)}`,
        );
      } finally {
        this.refreshRun = undefined;
      }
    };
    // `run()` holds busy and returns at its first await, so the assignment lands in the guard's
    // turn; `finally` follows a real await, so it can never run before it.
    this.refreshRun = run();
    await this.refreshRun;
  }

  /**
   * `swcraft.resourcesOpen`, a row's click: the file of the node's subject (a core's or
   * memory's `hardware/` file at its limit's line, a consumer's `tasks/` or `swc/` file at its
   * budget's line, a finding's first subject at its place) in the one preview tab. An element
   * the storage rule does not find is a warning naming it.
   */
  async open(node: unknown): Promise<void> {
    const resource = resourceNodeOf(node);
    const subject = resource?.open;
    const resolved = this.host.resolveProject();
    const modelRoot = this.host.modelRoot();
    if (subject === undefined || resolved === undefined || modelRoot === undefined) {
      return;
    }
    const refs = this.host.references();
    const reader = this.host.createReader();
    const facts = refs.layers.get(subject.layer);
    const element = subject.element;
    const found =
      facts === undefined || element === undefined
        ? undefined
        : resolveElement(facts, element, modelRoot, reader);
    if (element !== undefined && found === undefined) {
      this.host.warn(resourceNotFoundMessage({ layer: subject.layer, element }));
      return;
    }
    const lineKeys = resource?.lineKeys;
    const text =
      lineKeys === undefined || found === undefined ? undefined : reader.readText(found.file);
    const place =
      lineKeys === undefined || found === undefined
        ? placeSubject(refs, subject, modelRoot, resolved.manifestPath, reader)
        : { file: found.file, line: text === undefined ? 0 : resourceLine(text, lineKeys) };
    await this.host.openPreviewTab(place.file, place.line);
  }

  /** Redraw the view from the state; the Model section's item and the badge read the same state. */
  private redraw(): void {
    this.shown = resourceNodes(
      this.state.document,
      isOutOfDate(this.reportState()),
      this.state.failed,
    );
    for (const listener of this.listeners) {
      listener();
    }
    this.host.artifactsChanged();
  }

  private setBusy(busy: boolean): void {
    this.state.busy = busy;
    void this.host.setContext("swcraft.resources.busy", busy);
  }

  /** Run *flow* holding busy for its whole length, as the Trace Links view does. */
  private async withBusy(flow: () => Promise<void>): Promise<void> {
    if (this.state.busy) {
      this.host.warn(BUSY_REFUSAL);
      return;
    }
    this.setBusy(true);
    try {
      await flow();
    } finally {
      this.setBusy(false);
    }
  }

  /** Reveal the view, the focus left on it. */
  private async reveal(): Promise<void> {
    // The view's `when` is set, and awaited, before the focus, which a still-hidden view
    // would refuse (a project onboarded after activation).
    await this.updateAvailable();
    await this.host.focusView(RESOURCES_VIEW_ID);
  }

  /**
   * One run of `swcraft resource-report --format json`, with `--report` when *options* ask
   * for the file, recorded under `swcraft.resourceReport` whichever command started it. The
   * stdout is the document, never echoed; the channel gets the echo, the stderr and one
   * closing line. A non-zero exit or an unreadable document keeps the last good tree, marked
   * failed. A shown document is stamped with the run's start, so a change made during the run
   * keeps it *out of date*. A run that ends after the first folder changed is shown nowhere.
   * Answers the run's stderr (where a `--report` run's `Generated report:` line is) when the
   * document was shown, else `undefined`, so no failure opens a tab. The caller holds busy.
   */
  private async run(
    resolved: RunProject,
    options: ResourceReportOptions,
  ): Promise<string | undefined> {
    const commandId = COMMAND_IDS["resource-report"];
    const argv = resourceReportJsonArgv(
      buildCliArgv("resource-report", resolved.manifestRelPath),
      options,
    );
    const startedAt = this.host.now();
    const run = await this.host.runCaptured(commandId, argv, resolved.workspaceRoot);
    const read = run.exitCode === 0 ? parseResourceDocument(run.stdout) : undefined;
    this.host.channelLine(resourceRunLine(run.exitCode, read, options));
    if (resolved.workspaceRoot !== this.host.workspaceRoot()) {
      // The first folder changed during the run: its answer is the project
      // `foldersChanged()` dropped, so the view keeps the state that change left.
      this.host.recordOutcome(commandId, run);
      return undefined;
    }
    if (read === undefined || isResourceRefusal(read)) {
      if (read === undefined) {
        this.host.recordOutcome(commandId, run);
      } else {
        this.host.recordFailure(commandId, `SWCraft: ${read.error}`);
        this.host.warn(`SWCraft: ${read.error}`);
      }
      this.state.failed = true;
      // The failure belongs to this folder, as a shown document does: a folder change drops it.
      this.state.root = resolved.workspaceRoot;
      this.redraw();
      return undefined;
    }
    this.host.recordOutcome(commandId, run);
    this.state.document = read;
    this.state.readAt = startedAt;
    this.state.root = resolved.workspaceRoot;
    this.state.failed = false;
    this.redraw();
    return run.stderr;
  }
}
