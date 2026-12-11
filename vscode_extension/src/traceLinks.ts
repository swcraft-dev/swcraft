// The Trace Links view's state and flows: the proposals file it shows, the panel's decision
// edits and their write queue, the two document sets, and the CLI runs of the search, Apply and
// *Choose Another Element…*, behind `TraceLinksHost`; traceAdapter.ts holds the tree and the
// file watcher.
//
// Every decision of the tree's look and every edit of the file is traceCore.ts's; this module
// reads and writes the one file, keeps the context keys and the document sets, and runs the
// CLI. The proposals file lives in the experiment's report directory, which the CLI refuses to
// put inside `model_root`. Does not reach two windows on one project: nothing is locked, and
// the byte comparison before each write stops a window that read an older file, not two writes
// that compare the same bytes before either renames.

import { randomBytes } from "node:crypto";
import * as fs from "node:fs";
import * as path from "node:path";
import {
  describeRunning,
  EXPERIMENT_KINDS,
  experimentSettingRefusal,
  type ImportReport,
  type RunOutput,
  SPAWNING_COMMAND_LABELS,
  withImportReportFile,
} from "./commandCore";
import {
  type ImportReportRendering,
  type ImportTabs,
  type TraceApplyOutcome,
  traceApplyFlow,
} from "./importTabCore";
import { type References, resolveElement } from "./navigationCore";
import { fsRequestReader } from "./navigationFlow";
import { isFile, readBytesOrUndefined } from "./project";
import {
  BUSY_REFUSAL,
  buildTraceApplyArgv,
  buildTraceDocumentsArgv,
  buildTraceSearchArgv,
  CHANGED_ON_DISK,
  type ChoiceItem,
  choose,
  chooseCandidates,
  chooseDocuments,
  clearDecisions,
  clearQuestion,
  componentMembers,
  confirmLink,
  DIRTY_REFUSAL,
  DISCARD_THEM_BUTTON,
  DROPPED_STILL_PENDING,
  droppedQuestion,
  droppedWithDecisions,
  type EditResult,
  GROUP_LEFT_OUT,
  holdingTraceBusy,
  isDirtyRefusal,
  isRefusal,
  labellingArgumentOf,
  MODE_LABELS,
  type ModePickItem,
  markStrong,
  modePickerTitle,
  modePickItems,
  modesInScope,
  notFoundMessage,
  PENDING_APPLY_BUTTON,
  PENDING_DISCARD_BUTTON,
  type ProposalsFile,
  parseTraceDocuments,
  pendingCount,
  pendingQuestion,
  proposalsPathOf,
  readMode,
  readModes,
  readProposals,
  reject,
  removeChoice,
  requirementLocation,
  SEARCH_REFUSED_PENDING,
  STILL_PENDING,
  searchNeeded,
  searchRefusedPending,
  serializeProposals,
  TRACE_MODES,
  type TraceDocuments,
  type TraceLine,
  type TraceMode,
  type TraceModes,
  type TraceNode,
  tick,
  traceChildren,
  traceDocuments,
  traceElementLocation,
  traceModeNodes,
  traceMoreChildren,
  traceRequirements,
  traceViewDescription,
  traceViewRoot,
  unconfirmLink,
  undoReject,
  untick,
} from "./traceCore";
import type {
  Disposal,
  ListResult,
  NodeCommand,
  PickItem,
  ResolvedProject,
  SpawnCliResult,
  ViewMethodReach,
} from "./viewRunHost";

/** `workspaceState` key: the proposals file shown, relative to the manifest's directory, POSIX. */
export const TRACE_FILE_KEY = "swcraft.trace.proposals";
/** `workspaceState` key: the two document sets, one per mode; a view preference. */
export const TRACE_MODES_KEY = "swcraft.trace.modes";
/** `workspaceState` key: the mode the Trace Links view shows. */
export const TRACE_MODE_KEY = "swcraft.trace.mode";
/** The write queue's coalescing interval: a run of ticks is one write. */
export const TRACE_WRITE_DELAY_MS = 250;
/** The Trace Links view's id, as `package.json` contributes it. */
export const TRACE_VIEW_ID = "swcraftTrace";

/** *Clear Decisions* with nothing to clear. */
export const NOTHING_TO_CLEAR = "SWCraft: there is no decision to clear.";
/** *Open Report* after the search's `report.md` was removed. */
export const REPORT_GONE = "SWCraft: the search's report.md is not on disk any more.";
/** Apply with no proposals file shown. */
export const NO_PROPOSALS_FILE = "SWCraft: there is no proposals file yet; run a search first.";
/** A search asked for with no document chosen in either mode. */
export const CHOOSE_DOCUMENTS_FIRST =
  "SWCraft: choose the documents first: click Labelling or Review under Trace Links.";
/** The channel line of a search whose output named no proposals file. */
export const NO_PROPOSALS_PRINTED =
  "SWCraft: the search printed no proposals file, so there is nothing to show";
/** *Choose Another Element…* when `swcraft list` gave no answer. */
export const ELEMENTS_NOT_LISTED =
  "SWCraft: the model's elements could not be listed; see the SWCraft output channel.";

/** The panel's write failed; the view reloads from disk. */
export function writeFailedLine(error: unknown): string {
  return `SWCraft: the proposals file could not be written (${error instanceof Error ? error.message : String(error)}); the view was reloaded.`;
}

/** A decision edit traceCore.ts refused, with its reason. */
export function editRefusedLine(refusal: string): string {
  return `SWCraft: ${refusal}`;
}

/** *Mark Strong*'s answer: how many rows it preselected. */
export function markStrongLine(count: number): string {
  return count === 0
    ? "SWCraft: no strong, undecided row to preselect."
    : `SWCraft: ${count} strong row${count === 1 ? "" : "s"} preselected; untick any you do not accept.`;
}

/** The CLI's `--documents` answer could not be read, with the reason. */
export function documentsUnreadableLine(detail: string): string {
  return `SWCraft: ${detail}`;
}

/** A requirement row's click when its file is not found. */
export function requirementNotFoundLine(requirement: string): string {
  return `SWCraft: the file of requirement ${requirement} was not found.`;
}

/** One element of the tree: a descriptor, or the one line shown for a file that cannot be read. */
export type TraceElement = TraceNode | TraceLine;

/** Where a preview tab opens: the active editor group, at *line*, the focus kept in the view. */
export interface PreviewTabOptions {
  preview: true;
  preserveFocus: true;
  line: number;
  column: "active";
}

/**
 * The options of every file the Trace Links view and the Resources view open: one preview tab
 * in the active editor group, the focus kept in the view, so the next click replaces it. Never
 * a split.
 */
export function previewTabOptions(line: number): PreviewTabOptions {
  return { preview: true, preserveFocus: true, line, column: "active" };
}

/** A row's click: Apply, a mode's document picker, or the row's requirement or element. */
export function traceNodeCommand(element: TraceElement): NodeCommand | undefined {
  if (element.kind === "message") {
    return undefined;
  }
  if (element.kind === "apply") {
    return { command: "swcraft.traceApply", title: "Apply…", arguments: [] };
  }
  if (element.kind === "mode" && element.mode !== undefined) {
    return { command: "swcraft.traceChooseMode", title: "Choose Documents…", arguments: [element] };
  }
  if (element.kind === "requirement") {
    // The requirement's text beside the tree; the row still expands by its arrow.
    return {
      command: "swcraft.traceOpenRequirement",
      title: "Open Requirement",
      arguments: [element],
    };
  }
  if (element.kind === "other") {
    return { command: "swcraft.traceOtherElement", title: "Other Element…", arguments: [element] };
  }
  // The click opens the element; the checkbox is the decision.
  return element.item === undefined
    ? undefined
    : { command: "swcraft.traceOpenElement", title: "Open Element", arguments: [element] };
}

/** The window's `workspaceState`, as the Trace Links view reads and writes it. */
export interface TraceWorkspaceState {
  get(key: string): unknown;
  update(key: string, value: unknown): PromiseLike<void>;
}

/** What the Trace Links view needs from VS Code and the window. */
export interface TraceLinksHost {
  /** The manifest's directory, which every remembered or answered proposals name is relative to. */
  projectDir(): string | undefined;
  /** The open project's model root, or `undefined`. */
  modelRoot(): string | undefined;
  /** The extension's reference table, read now. */
  references(): References;
  /** The open project, or `undefined` once the refusal is shown. */
  resolveManifestOrNotify(): ResolvedProject | undefined;
  /** The `swcraft` executable to spawn. */
  executable(): string;
  /** The window's `workspaceState`. */
  readonly workspaceState: TraceWorkspaceState;
  /** Set a context key the menus read. */
  setContext(key: string, value: unknown): void;
  /** Reveal and focus the view *id*. */
  focusView(id: string): Promise<void>;
  /** Redraw the SWCraft panel's tree, which holds the two mode nodes. */
  refreshTree(): void;
  /** Redraw the Trace Links view's tree. */
  treeChanged(): void;
  /** The Trace Links view's description. */
  setDescription(text: string): void;
  /** Whether *file* is open in an editor with unsaved changes. */
  dirtyDocument(file: string): boolean;
  /** Whether two paths name one file. */
  sameFile(left: string, right: string): boolean;
  /** Watch *file*: *onChange* on each change, creation or deletion. */
  watchFile(file: string, onChange: () => void): Disposal;
  /** An information notification. */
  inform(message: string): void;
  /** A warning notification. */
  warn(message: string): void;
  /** An error notification. */
  showError(message: string): void;
  /** A modal warning with *buttons*: the button pressed, or `undefined`. */
  ask(message: string, buttons: readonly string[]): Promise<string | undefined>;
  /** A quick pick of one item. */
  pick<T extends PickItem>(
    items: readonly T[],
    options: { title: string; matchOnDescription?: boolean },
  ): Promise<T | undefined>;
  /** A quick pick of many items. */
  pickMany<T extends PickItem>(
    items: readonly T[],
    options: { title: string; placeHolder: string },
  ): Promise<T[] | undefined>;
  /** The workspace folder's value of *setting*, read for *workspaceRoot*. */
  configuration(workspaceRoot: string, setting: string): unknown;
  /** Reveal the SWCraft output channel, keeping the editor's focus. */
  showChannel(): void;
  /** One line in the SWCraft output channel. */
  sharedChannelLine(line: string): void;
  /** Run *task* under the run indicator of *commandId*, showing *text*. */
  withRunIndicator<T>(
    commandId: string,
    text: string,
    task: (report: (text: string) => void) => Promise<T>,
  ): Promise<T>;
  /** Spawn *executable* with *argv* in *cwd*, its command line and output echoed. */
  spawn(
    executable: string,
    argv: string[],
    cwd: string,
    options?: { echoStdout?: boolean },
  ): Promise<SpawnCliResult>;
  /** `swcraft list --format json` for the project, bounded, its failures on the channel. */
  listModel(
    executable: string,
    workspaceRoot: string,
    manifestRelPath: string,
  ): Promise<ListResult>;
  /** *run*'s outcome on *commandId*'s panel item; whether it succeeded. */
  recordCliOutcome(commandId: string, label: string, run: RunOutput): boolean;
  /** The imports' tabs, which Trace Apply's report shares. */
  importTabs(): ImportTabs;
  /** *report* rendered for its tab. */
  renderImportReport(report: ImportReport): Promise<ImportReportRendering>;
  /** *file* at *line* in the view's one preview tab ({@link previewTabOptions}). */
  openPreviewTab(file: string, line: number): Promise<void>;
  /** *file* in a normal editor, not a preview. */
  openDocument(file: string): Promise<void>;
  /** *file* in the Markdown preview. */
  markdownPreview(file: string): Promise<void>;
}

interface TraceState {
  /** The proposals file shown, absolute; `undefined` before any search. */
  file?: string;
  /** The bytes last read from or written to *file*: the write's comparison and the watcher's echo filter. */
  bytes?: Uint8Array;
  /** The file as read, with the edits not yet written applied. */
  proposals?: ProposalsFile;
  /** Why *file* cannot be read, when it cannot. */
  refusal?: string;
  /** A search or an Apply of the panel is running. */
  busy: boolean;
  /** The edited file waiting for the queue's timer. */
  queued?: ProposalsFile;
  timer?: ReturnType<typeof setTimeout>;
  /** The documents chosen per mode. */
  modes: TraceModes;
  /** The mode the Trace Links view shows: the one clicked last. */
  mode: TraceMode;
  /** Raised on each reload from disk, never on the panel's own edits: part of every trace id. */
  generation: number;
}

/** What each public method of {@link TraceLinks} reaches through its host. */
export const TRACE_LINKS_REACH: Readonly<Record<keyof TraceLinks, ViewMethodReach>> = {
  restoreModes: { spawns: false, needsProject: false, showsIndicator: false },
  available: { spawns: false, needsProject: false, showsIndicator: false },
  setTraceBusy: { spawns: false, needsProject: false, showsIndicator: false },
  refreshTraceView: { spawns: false, needsProject: false, showsIndicator: false },
  dispose: { spawns: false, needsProject: false, showsIndicator: false },
  proposals: { spawns: false, needsProject: false, showsIndicator: false },
  traceRootChildren: { spawns: false, needsProject: false, showsIndicator: false },
  traceViewChildren: { spawns: false, needsProject: false, showsIndicator: false },
  traceElementChildren: { spawns: false, needsProject: false, showsIndicator: false },
  flushTraceWrites: { spawns: false, needsProject: false, showsIndicator: false },
  traceCheckboxChanged: { spawns: false, needsProject: false, showsIndicator: false },
  traceAcceptCommand: { spawns: false, needsProject: true, showsIndicator: false },
  traceRejectCommand: { spawns: false, needsProject: true, showsIndicator: false },
  traceUndoRejectCommand: { spawns: false, needsProject: true, showsIndicator: false },
  traceRemoveChoiceCommand: { spawns: false, needsProject: true, showsIndicator: false },
  traceMarkStrongCommand: { spawns: false, needsProject: true, showsIndicator: false },
  traceClearCommand: { spawns: false, needsProject: true, showsIndicator: false },
  traceOpenProposalsCommand: { spawns: false, needsProject: true, showsIndicator: false },
  traceOpenReportCommand: { spawns: false, needsProject: true, showsIndicator: false },
  traceOpenElementCommand: { spawns: false, needsProject: true, showsIndicator: false },
  traceOpenRequirementCommand: { spawns: false, needsProject: true, showsIndicator: false },
  traceApplyCommand: { spawns: true, needsProject: true, showsIndicator: true },
  traceSearchCommand: { spawns: true, needsProject: true, showsIndicator: true },
  traceChooseModeCommand: { spawns: true, needsProject: true, showsIndicator: true },
  traceNewSearchCommand: { spawns: true, needsProject: true, showsIndicator: true },
  traceOtherElementCommand: { spawns: true, needsProject: true, showsIndicator: true },
  traceChooseElementCommand: { spawns: true, needsProject: true, showsIndicator: true },
};

function sameBytes(left: Uint8Array | undefined, right: Uint8Array | undefined): boolean {
  return left !== undefined && right !== undefined && Buffer.from(left).equals(Buffer.from(right));
}

/** The node a view command was invoked on, or `undefined` for anything else. */
function traceNodeOf(node: unknown): TraceNode | undefined {
  const element = traceElementOf(node);
  return element !== undefined && "item" in element ? element : undefined;
}

/**
 * The trace node a command was invoked on: a context menu hands over the panel's
 * own element (`{kind: "trace", element}`), a click the node itself.
 */
function traceElementOf(node: unknown): TraceNode | undefined {
  if (typeof node !== "object" || node === null) {
    return undefined;
  }
  const candidate =
    (node as { kind?: unknown }).kind === "trace" ? (node as { element: unknown }).element : node;
  return typeof candidate === "object" &&
    candidate !== null &&
    (candidate as { kind?: unknown }).kind !== "message" &&
    typeof (candidate as { id?: unknown }).id === "string"
    ? (candidate as TraceNode)
    : undefined;
}

/**
 * The Trace Links view of one window: its state, its edits and its runs.
 */
export class TraceLinks {
  private readonly state: TraceState = {
    busy: false,
    modes: readModes(undefined),
    mode: "review",
    generation: 0,
  };

  private watcher: Disposal | undefined;

  /** *randomSuffix*: the `.partial` file's name part, a seam for the tests. */
  constructor(
    private readonly host: TraceLinksHost,
    private readonly randomSuffix: () => string = () => randomBytes(8).toString("hex"),
  ) {}

  /** Read the two document sets and the mode shown back from `workspaceState`. */
  readonly restoreModes = (): void => {
    this.state.modes = readModes(this.host.workspaceState.get(TRACE_MODES_KEY));
    this.state.mode = readMode(this.host.workspaceState.get(TRACE_MODE_KEY));
  };

  /**
   * `swcraft.trace.available` from the project's detection, and the remembered proposals file
   * shown again when nothing is shown yet and it is still on disk.
   */
  readonly available = (): void => {
    const projectDir = this.host.projectDir();
    this.host.setContext("swcraft.trace.available", projectDir !== undefined);
    const remembered = this.host.workspaceState.get(TRACE_FILE_KEY);
    if (
      projectDir !== undefined &&
      typeof remembered === "string" &&
      this.state.file === undefined
    ) {
      const file = path.resolve(projectDir, remembered);
      if (fs.existsSync(file)) {
        this.loadTraceFile(file);
      }
    }
  };

  /** The proposals file as shown, the edits not yet written applied. */
  readonly proposals = (): ProposalsFile | undefined => this.state.proposals;

  /** Stop watching the proposals file. */
  readonly dispose = (): void => {
    this.watcher?.dispose();
  };

  /** Redraw the tree and set the two context keys the menus read. */
  readonly refreshTraceView = (): void => {
    const proposals = this.state.proposals;
    this.host.setContext(
      "swcraft.trace.pending",
      proposals !== undefined && pendingCount(proposals) > 0,
    );
    this.host.setContext("swcraft.trace.loaded", proposals !== undefined);
    this.host.setContext("swcraft.trace.mode", this.state.mode);
    this.host.setDescription(traceViewDescription(this.state.modes, this.state.mode));
    this.host.refreshTree();
    this.host.treeChanged();
  };

  /** Show *mode* in the Trace Links view, remembered per workspace, and reveal the view. */
  private async showTraceMode(mode: TraceMode): Promise<void> {
    this.state.mode = mode;
    void this.host.workspaceState.update(TRACE_MODE_KEY, mode);
    this.refreshTraceView();
    await this.host.focusView(TRACE_VIEW_ID);
  }

  /** Keep *modes* as the two document sets, remembered per workspace, and redraw. */
  private setTraceModes(modes: TraceModes): void {
    this.state.modes = modes;
    void this.host.workspaceState.update(TRACE_MODES_KEY, modes);
    this.refreshTraceView();
  }

  readonly setTraceBusy = (busy: boolean): void => {
    this.state.busy = busy;
    this.host.setContext("swcraft.trace.busy", busy);
  };

  /** Watch *file* for a search, an Apply or a hand edit; the panel's own write is recognised by its bytes. */
  private watchTraceFile(file: string): void {
    this.watcher?.dispose();
    const changed = (): void => {
      if (!sameBytes(readBytesOrUndefined(file), this.state.bytes)) {
        const lost = this.state.queued !== undefined;
        this.loadTraceFile(file);
        if (lost) {
          this.host.warn(CHANGED_ON_DISK);
        }
      }
    };
    this.watcher = this.host.watchFile(file, changed);
  }

  /**
   * Show *file*: read it, remember it per workspace (relative to the manifest's
   * directory) and watch it. A queued edit is dropped: the file on disk wins.
   */
  private loadTraceFile(file: string): void {
    if (this.state.timer !== undefined) {
      clearTimeout(this.state.timer);
      this.state.timer = undefined;
    }
    this.state.queued = undefined;
    if (this.state.file !== file) {
      this.watchTraceFile(file);
    }
    this.state.file = file;
    // A reload from disk is a new tree: VS Code fetches every node afresh rather than keeping
    // children it holds under an unchanged id.
    this.state.generation += 1;
    const bytes = readBytesOrUndefined(file);
    this.state.bytes = bytes;
    this.state.proposals = undefined;
    this.state.refusal = undefined;
    if (bytes !== undefined) {
      const read = readProposals(bytes);
      if (isRefusal(read)) {
        this.state.refusal = read.error;
      } else {
        this.state.proposals = read;
      }
    }
    const projectDir = this.host.projectDir();
    if (projectDir !== undefined) {
      const relative = path.relative(projectDir, file).split(path.sep).join("/");
      void this.host.workspaceState.update(TRACE_FILE_KEY, relative);
    }
    this.refreshTraceView();
  }

  /** Whether the proposals file is open in an editor with unsaved changes. */
  private traceFileIsDirty(): boolean {
    const file = this.state.file;
    return file !== undefined && this.host.dirtyDocument(file);
  }

  /**
   * Write *proposals* now: only over the bytes the panel last read or wrote —
   * otherwise the view is reloaded from disk and the change is not saved — into
   * a `.partial` sibling created exclusively, renamed into place.
   */
  private writeTraceFile(proposals: ProposalsFile): void {
    const file = this.state.file;
    if (file === undefined) {
      return;
    }
    if (this.traceFileIsDirty()) {
      this.loadTraceFile(file);
      this.host.warn(DIRTY_REFUSAL);
      return;
    }
    if (!sameBytes(readBytesOrUndefined(file), this.state.bytes)) {
      this.loadTraceFile(file);
      this.host.warn(CHANGED_ON_DISK);
      return;
    }
    const bytes = Buffer.from(serializeProposals(proposals), "utf8");
    const partial = `${file}.${this.randomSuffix()}.partial`;
    try {
      fs.writeFileSync(partial, bytes, { flag: "wx" });
      fs.renameSync(partial, file);
    } catch (error) {
      fs.rmSync(partial, { force: true });
      this.host.showError(writeFailedLine(error));
      this.loadTraceFile(file);
      return;
    }
    this.state.bytes = bytes;
  }

  /**
   * Write the queued edit now and cancel the timer. Every flow that hands the
   * file to the CLI or to an editor flushes first, and so does `deactivate()`.
   */
  readonly flushTraceWrites = (): Promise<void> => {
    if (this.state.timer !== undefined) {
      clearTimeout(this.state.timer);
      this.state.timer = undefined;
    }
    const queued = this.state.queued;
    this.state.queued = undefined;
    if (queued !== undefined) {
      this.writeTraceFile(queued);
    }
    return Promise.resolve();
  };

  /**
   * Apply one decision edit: refused while a run is in progress or while the file
   * has unsaved changes in an editor; otherwise shown at once and written by the
   * queue, one write per burst of clicks.
   */
  private applyTraceEdit(edit: (proposals: ProposalsFile) => EditResult, reserved = false): void {
    const proposals = this.state.proposals;
    if (proposals === undefined) {
      return;
    }
    // *reserved*: a flow that holds busy itself makes this edit.
    const refusal =
      this.state.busy && !reserved ? BUSY_REFUSAL : isDirtyRefusal(this.traceFileIsDirty());
    if (refusal !== undefined) {
      this.host.warn(refusal);
      this.refreshTraceView();
      return;
    }
    const result = edit(proposals);
    if (!result.ok) {
      this.host.inform(editRefusedLine(result.refusal));
      this.refreshTraceView();
      return;
    }
    this.queueTraceWrite(result.file);
  }

  private queueTraceWrite(proposals: ProposalsFile): void {
    this.state.proposals = proposals;
    this.state.queued = proposals;
    if (this.state.timer !== undefined) {
      clearTimeout(this.state.timer);
    }
    this.state.timer = setTimeout(() => {
      void this.flushTraceWrites();
    }, TRACE_WRITE_DELAY_MS);
    this.refreshTraceView();
  }

  /** A checkbox flipped (*checked* its new state): the tick, untick, confirm or choice removal it means. */
  readonly traceCheckboxChanged = (items: ReadonlyArray<[TraceElement, boolean]>): void => {
    for (const [element, checked] of items) {
      if (element.kind === "message" || element.kind === "apply" || element.item === undefined) {
        continue;
      }
      const item = element.item;
      this.applyTraceEdit((proposals) => {
        if (item.slot === "candidates") {
          return (checked ? tick : untick)(proposals, item.requirement, item.target);
        }
        if (item.slot === "chosen") {
          return checked
            ? { ok: true, file: proposals }
            : removeChoice(proposals, item.requirement, item.target);
        }
        return (checked ? confirmLink : unconfirmLink)(
          proposals,
          item.requirement,
          item.index,
          item.target,
        );
      });
    }
  };

  /** The children of the panel's *Trace Links*: Labelling and Review. */
  readonly traceRootChildren = (): TraceElement[] => {
    return traceModeNodes(this.state.proposals, this.state.modes, this.state.generation);
  };

  /** The Trace Links view's root: the documents of the mode clicked last, or the file's refusal. */
  readonly traceViewChildren = (): TraceElement[] => {
    return traceViewRoot(
      this.state.proposals,
      this.state.refusal,
      this.state.modes,
      this.state.mode,
      this.state.generation,
    );
  };

  /** The children of one trace element, read from the file as it is now. */
  readonly traceElementChildren = (element: TraceElement): TraceElement[] => {
    const proposals = this.state.proposals;
    if (element.kind === "message" || element.kind === "apply" || element.mode === undefined) {
      return [];
    }
    const { mode } = element;
    if (element.kind === "mode") {
      return traceDocuments(proposals, this.state.modes, mode, this.state.generation);
    }
    if (proposals === undefined) {
      return [];
    }
    if (element.kind === "document") {
      return traceRequirements(proposals, mode, element.document ?? null, this.state.generation);
    }
    if (element.kind === "requirement" || element.kind === "more") {
      const entry = proposals.requirements.find(
        (candidate) => candidate.id === element.requirement,
      );
      if (entry === undefined) {
        return [];
      }
      return element.kind === "more"
        ? traceMoreChildren(entry, mode, this.state.generation)
        : traceChildren(entry, mode, this.state.generation);
    }
    return [];
  };

  /** `swcraft.traceAccept`: tick a row from the context menu. */
  readonly traceAcceptCommand = (node: unknown): void => {
    if (this.host.resolveManifestOrNotify() === undefined) {
      return;
    }
    const item = traceNodeOf(node)?.item;
    if (item?.slot === "candidates") {
      this.applyTraceEdit((proposals) => tick(proposals, item.requirement, item.target));
    }
  };

  /** `swcraft.traceReject`: reject a row (the context menu and the inline ✕). */
  readonly traceRejectCommand = (node: unknown): void => {
    if (this.host.resolveManifestOrNotify() === undefined) {
      return;
    }
    const item = traceNodeOf(node)?.item;
    if (item?.slot === "candidates") {
      this.applyTraceEdit((proposals) => reject(proposals, item.requirement, item.target));
    }
  };

  /** `swcraft.traceUndoReject`: undo a rejection (the context menu and the inline ↺). */
  readonly traceUndoRejectCommand = (node: unknown): void => {
    if (this.host.resolveManifestOrNotify() === undefined) {
      return;
    }
    const item = traceNodeOf(node)?.item;
    if (item?.slot === "candidates") {
      this.applyTraceEdit((proposals) => undoReject(proposals, item.requirement, item.target));
    }
  };

  /** `swcraft.traceRemoveChoice`: remove a `chosen` entry. */
  readonly traceRemoveChoiceCommand = (node: unknown): void => {
    if (this.host.resolveManifestOrNotify() === undefined) {
      return;
    }
    const item = traceNodeOf(node)?.item;
    if (item?.slot === "chosen") {
      this.applyTraceEdit((proposals) => removeChoice(proposals, item.requirement, item.target));
    }
  };

  /** `swcraft.traceMarkStrong`: preselect every strong, undecided row of the Review documents. */
  readonly traceMarkStrongCommand = (): void => {
    if (this.host.resolveManifestOrNotify() === undefined) {
      return;
    }
    this.applyTraceEdit((proposals) => {
      const { file, count } = markStrong(proposals, this.state.modes.review);
      this.host.inform(markStrongLine(count));
      return { ok: true, file };
    });
  };

  /** `swcraft.traceClear`: undo every decision not yet applied, after a modal. */
  readonly traceClearCommand = async (): Promise<void> => {
    if (this.host.resolveManifestOrNotify() === undefined || this.state.proposals === undefined) {
      return;
    }
    const { count } = clearDecisions(this.state.proposals);
    if (count === 0) {
      this.host.inform(NOTHING_TO_CLEAR);
      return;
    }
    const answer = await this.host.ask(clearQuestion(count), ["Clear"]);
    if (answer === "Clear") {
      this.applyTraceEdit((proposals) => ({ ok: true, file: clearDecisions(proposals).file }));
    }
  };

  /** `swcraft.traceOpenProposals`: the proposals file in a normal editor, the queue flushed first. */
  readonly traceOpenProposalsCommand = async (): Promise<void> => {
    if (this.host.resolveManifestOrNotify() === undefined || this.state.file === undefined) {
      return;
    }
    await this.flushTraceWrites();
    await this.host.openDocument(this.state.file);
  };

  /** `swcraft.traceOpenReport`: the search's `report.md`, the proposals file's sibling, in the preview. */
  readonly traceOpenReportCommand = async (): Promise<void> => {
    if (this.host.resolveManifestOrNotify() === undefined || this.state.file === undefined) {
      return;
    }
    const report = path.join(path.dirname(this.state.file), "report.md");
    if (!isFile(report)) {
      this.host.warn(REPORT_GONE);
      return;
    }
    await this.host.markdownPreview(report);
  };

  /**
   * `swcraft.traceOpenElement` and a row's click: the element's file at its line,
   * nothing else. A lexical reading of the saved files, navigation's own.
   */
  readonly traceOpenElementCommand = async (node: unknown): Promise<void> => {
    const resolved = this.host.resolveManifestOrNotify();
    const item = traceNodeOf(node)?.item;
    const modelRoot = this.host.modelRoot();
    if (resolved === undefined || item === undefined || modelRoot === undefined) {
      return;
    }
    const refs = this.host.references();
    const element = traceElementLocation(refs, item.target, modelRoot, fsRequestReader());
    if (element === undefined) {
      this.host.warn(notFoundMessage(item.target));
      return;
    }
    await this.host.openPreviewTab(element.file, element.line);
  };

  /**
   * The Apply flow, in the imports' dry-run sequence: flush, then `traceApplyFlow()`: the dry
   * run's report in the *Trace Apply Report* tab with **Write** and **Cancel**, the applied run
   * on Write bound to the previewed plan by `--expect-plan`, then the proposals reloaded. Each
   * run writes its Markdown report to a temporary `--report` file. Busy is held from before
   * the flush through the wait for Write, unless *reserved* (the calling search flow already
   * holds it). The CLI re-checks every decision.
   */
  private async traceApplyCommandFlow(
    resolved: { workspaceRoot: string; manifestRelPath: string },
    reserved = false,
  ): Promise<TraceApplyOutcome> {
    const file = this.state.file;
    if (file === undefined) {
      this.host.inform(NO_PROPOSALS_FILE);
      return "stopped";
    }
    const refusal =
      this.state.busy && !reserved ? BUSY_REFUSAL : isDirtyRefusal(this.traceFileIsDirty());
    if (refusal !== undefined) {
      this.host.warn(refusal);
      return "stopped";
    }
    const { workspaceRoot, manifestRelPath } = resolved;
    const executable = this.host.executable();
    const commandId = "swcraft.traceApply";
    const label = SPAWNING_COMMAND_LABELS[commandId];
    const log = (line: string) => this.host.sharedChannelLine(line);
    // Busy is taken before the flush: a second Apply or search started while it is awaited is refused.
    return holdingTraceBusy(this.setTraceBusy, reserved, async () => {
      await this.flushTraceWrites();
      return traceApplyFlow(
        {
          tabs: this.host.importTabs(),
          executable,
          render: (report) => this.host.renderImportReport(report),
          record: (run) => {
            this.host.recordCliOutcome(commandId, label, run);
          },
          reload: () => this.loadTraceFile(file),
          log,
          refuse: (message) => {
            this.host.warn(message);
          },
          writeRefusal: () => isDirtyRefusal(this.traceFileIsDirty()),
        },
        file,
        (options) => {
          this.host.showChannel();
          return this.host.withRunIndicator(commandId, describeRunning(commandId), () =>
            withImportReportFile(
              workspaceRoot,
              (report) =>
                this.host.spawn(
                  executable,
                  buildTraceApplyArgv(manifestRelPath, file, { ...options, report }),
                  workspaceRoot,
                  { echoStdout: false },
                ),
              fs,
              { log },
            ),
          );
        },
      );
    });
  }

  /** `swcraft.traceApply`: the view's *Apply…*. */
  readonly traceApplyCommand = async (): Promise<void> => {
    const resolved = this.host.resolveManifestOrNotify();
    if (resolved === undefined) {
      return;
    }
    await this.traceApplyCommandFlow(resolved);
  };

  /**
   * The trace kind of `ReportRuns.experiment`, the palette's *Trace Link Search…*: which mode,
   * then that mode's picker.
   */
  readonly traceSearchCommand = async (): Promise<void> => {
    const picked = await this.host.pick(
      TRACE_MODES.map((mode) => ({ label: MODE_LABELS[mode], mode })),
      { title: "Trace links: which mode?" },
    );
    if (picked !== undefined) {
      await this.traceChooseModeCommand(picked.mode);
    }
  };

  /** Run *flow* holding busy for its whole length, so a second search, an Apply or a decision cannot start in between. */
  private async withTraceBusy(flow: () => Promise<void>): Promise<void> {
    if (this.state.busy) {
      this.host.warn(BUSY_REFUSAL);
      return;
    }
    this.setTraceBusy(true);
    try {
      await flow();
    } finally {
      this.setTraceBusy(false);
    }
  }

  /** The configuration setting's file, or `null` after showing its refusal. */
  private traceConfigFile(workspaceRoot: string): string | undefined | null {
    const { setting } = EXPERIMENT_KINDS.trace;
    const config = this.host.configuration(workspaceRoot, setting);
    const settingRefusal = experimentSettingRefusal(setting, config);
    if (settingRefusal !== undefined) {
      this.host.sharedChannelLine(settingRefusal);
      this.host.warn(settingRefusal);
      return null;
    }
    return typeof config === "string" ? config : undefined;
  }

  /** `--documents`: each document's links and the proposals file a search would replace, which is loaded. */
  private async traceDocumentsAnswer(
    resolved: { workspaceRoot: string; manifestRelPath: string },
    projectDir: string,
    configFile: string | undefined,
  ): Promise<TraceDocuments | undefined> {
    const { commandId, label } = EXPERIMENT_KINDS.trace;
    await this.flushTraceWrites();
    const listed = await this.host.withRunIndicator(commandId, describeRunning(commandId), () =>
      this.host.spawn(
        this.host.executable(),
        buildTraceDocumentsArgv(resolved.manifestRelPath, configFile),
        resolved.workspaceRoot,
        { echoStdout: false },
      ),
    );
    if (!this.host.recordCliOutcome(commandId, label, listed)) {
      return undefined;
    }
    let answer: TraceDocuments;
    try {
      answer = parseTraceDocuments(listed.stdout);
    } catch (error) {
      const detail = error instanceof Error ? error.message : String(error);
      this.host.sharedChannelLine(documentsUnreadableLine(detail));
      this.host.warn(documentsUnreadableLine(detail));
      return undefined;
    }
    if (answer.proposals !== null) {
      const previous = path.resolve(projectDir, answer.proposals);
      if (this.state.file === undefined || !this.host.sameFile(this.state.file, previous)) {
        this.loadTraceFile(previous);
      }
    }
    return answer;
  }

  /**
   * `swcraft.traceChooseMode`, a click on *Labelling* or *Review*: `--documents`, that mode's
   * picker, the question when the choice would hide unapplied decisions, then a search only
   * when the proposals file does not already give every chosen document its mode.
   */
  readonly traceChooseModeCommand = async (node: unknown): Promise<void> => {
    const mode: TraceMode | undefined =
      node === "labelling" || node === "review" ? node : traceElementOf(node)?.mode;
    const resolved = this.host.resolveManifestOrNotify();
    const projectDir = this.host.projectDir();
    if (mode === undefined || resolved === undefined || projectDir === undefined) {
      return;
    }
    // The click switches the Trace Links view to this mode at once.
    await this.showTraceMode(mode);
    await this.withTraceBusy(async () => {
      const configFile = this.traceConfigFile(resolved.workspaceRoot);
      if (configFile === null) {
        return;
      }
      this.host.showChannel();
      const answer = await this.traceDocumentsAnswer(resolved, projectDir, configFile);
      if (answer === undefined) {
        return;
      }
      // The modes as remembered, before the scope filters them: a document that left the
      // scope still counts as dropped when it holds decisions.
      const remembered = this.state.modes;
      const before = modesInScope(remembered, answer);
      const picked = await this.host.pickMany<ModePickItem>(modePickItems(answer, before, mode), {
        title: modePickerTitle(mode),
        placeHolder: "Documents with no link yet are listed first; press Enter to confirm",
      });
      if (picked === undefined) {
        return;
      }
      const { modes, leftOut } = chooseDocuments(
        before,
        mode,
        picked.map((item) => item.document),
        answer,
      );
      if (leftOut) {
        this.host.inform(GROUP_LEFT_OUT);
      }
      const dropped = droppedWithDecisions(this.state.proposals, remembered, modes);
      if (dropped.length > 0) {
        const choice = await this.host.ask(droppedQuestion(dropped), [
          PENDING_APPLY_BUTTON,
          DISCARD_THEM_BUTTON,
        ]);
        if (choice === PENDING_APPLY_BUTTON) {
          if ((await this.traceApplyCommandFlow(resolved, true)) !== "applied") {
            return;
          }
        } else if (choice === DISCARD_THEM_BUTTON) {
          const documents = dropped.map((item) => item.document);
          this.applyTraceEdit(
            (proposals) => ({ ok: true, file: clearDecisions(proposals, documents).file }),
            true,
          );
          await this.flushTraceWrites();
        } else {
          return;
        }
        // The documents leave the view only once nothing of theirs waits: a refused or failed
        // edit, or a link Apply left to a hand edit, keeps them.
        if (droppedWithDecisions(this.state.proposals, remembered, modes).length > 0) {
          this.host.warn(DROPPED_STILL_PENDING);
          return;
        }
      }
      if (!searchNeeded(this.state.proposals, modes, answer)) {
        this.setTraceModes(modes);
        return;
      }
      if (await this.traceSearchRun(resolved, projectDir, answer, modes, configFile)) {
        this.setTraceModes(modes);
      }
    });
  };

  /** `swcraft.traceNewSearch`: search again for the documents both modes hold. */
  readonly traceNewSearchCommand = async (): Promise<void> => {
    const resolved = this.host.resolveManifestOrNotify();
    const projectDir = this.host.projectDir();
    if (resolved === undefined || projectDir === undefined) {
      return;
    }
    await this.withTraceBusy(async () => {
      const configFile = this.traceConfigFile(resolved.workspaceRoot);
      if (configFile === null) {
        return;
      }
      this.host.showChannel();
      const answer = await this.traceDocumentsAnswer(resolved, projectDir, configFile);
      if (answer === undefined) {
        return;
      }
      const modes = modesInScope(this.state.modes, answer);
      if (modes.labelling.length === 0 && modes.review.length === 0) {
        this.host.inform(CHOOSE_DOCUMENTS_FIRST);
        return;
      }
      if (await this.traceSearchRun(resolved, projectDir, answer, modes, configFile)) {
        this.setTraceModes(modes);
      }
    });
  };

  /**
   * One search for *modes*, its labelled documents as `--labelling`: the pending question
   * when the file holds unapplied decisions (*Apply…*, *Discard and Search*, Cancel), then the
   * search, whose proposals file is then shown. Answers whether the search ran and its file
   * was loaded. After *Apply…* the search continues only when the applied run succeeded and
   * nothing is pending, so the question cannot loop.
   */
  private async traceSearchRun(
    resolved: { workspaceRoot: string; manifestRelPath: string },
    projectDir: string,
    answer: TraceDocuments,
    modes: TraceModes,
    configFile: string | undefined,
  ): Promise<boolean> {
    const { workspaceRoot, manifestRelPath } = resolved;
    const { commandId, label } = EXPERIMENT_KINDS.trace;
    const executable = this.host.executable();
    let discardPending = false;
    if (answer.proposals !== null) {
      const previous = path.resolve(projectDir, answer.proposals);
      if (this.traceFileIsDirty()) {
        this.host.warn(DIRTY_REFUSAL);
        return false;
      }
      const bytes = readBytesOrUndefined(previous);
      const read = bytes === undefined ? undefined : readProposals(bytes);
      const count = read === undefined ? 0 : isRefusal(read) ? undefined : pendingCount(read);
      if (count === undefined || count > 0) {
        const buttons =
          count === undefined
            ? [PENDING_DISCARD_BUTTON]
            : [PENDING_APPLY_BUTTON, PENDING_DISCARD_BUTTON];
        const choice = await this.host.ask(pendingQuestion(count), buttons);
        if (choice === PENDING_APPLY_BUTTON) {
          const outcome = await this.traceApplyCommandFlow(resolved, true);
          const after = this.state.proposals;
          if (outcome !== "applied" || after === undefined || pendingCount(after) > 0) {
            this.host.warn(STILL_PENDING);
            return false;
          }
        } else if (choice === PENDING_DISCARD_BUTTON) {
          discardPending = true;
        } else {
          return false;
        }
      }
    }
    const labelling = labellingArgumentOf(modes);
    const search = async (discard: boolean) => {
      await this.flushTraceWrites();
      // Again here: the buffer may have been edited during the questions and the picker.
      if (this.traceFileIsDirty()) {
        this.host.warn(DIRTY_REFUSAL);
        return undefined;
      }
      const argv = buildTraceSearchArgv(manifestRelPath, {
        config: configFile,
        labelling,
        discardPending: discard,
      });
      return this.host.withRunIndicator(commandId, describeRunning(commandId), () =>
        this.host.spawn(executable, argv, workspaceRoot),
      );
    };
    let ran = await search(discardPending);
    if (ran === undefined) {
      return false;
    }
    // The panel's reader is a subset of the CLI's: a file it read as holding nothing pending can
    // still be refused by the CLI. That refusal is answered here, once.
    if (ran.exitCode !== 0 && !discardPending && searchRefusedPending(ran.stderr)) {
      const choice = await this.host.ask(SEARCH_REFUSED_PENDING, [PENDING_DISCARD_BUTTON]);
      if (choice === PENDING_DISCARD_BUTTON) {
        ran = await search(true);
        if (ran === undefined) {
          return false;
        }
      }
    }
    if (!this.host.recordCliOutcome(commandId, label, ran)) {
      return false;
    }
    const written = proposalsPathOf(ran.stdout, workspaceRoot);
    if (written === undefined) {
      this.host.sharedChannelLine(NO_PROPOSALS_PRINTED);
      return false;
    }
    this.loadTraceFile(written);
    await this.host.focusView(TRACE_VIEW_ID);
    return true;
  }

  /**
   * `swcraft.traceOtherElement`, the *Any element of the model…* row: straight to the model's
   * elements. The search's other proposals are rows under *More candidates (N)*.
   */
  readonly traceOtherElementCommand = (node: unknown): Promise<void> =>
    this.traceChooseElementCommand(node);

  /**
   * `swcraft.traceOpenRequirement`, a requirement row's click: its file in the
   * view's one preview tab (`openPreviewTab`). The file holds the whole text.
   */
  readonly traceOpenRequirementCommand = async (node: unknown): Promise<void> => {
    const requirement = traceElementOf(node)?.requirement;
    const modelRoot = this.host.modelRoot();
    if (
      this.host.resolveManifestOrNotify() === undefined ||
      requirement === undefined ||
      modelRoot === undefined
    ) {
      return;
    }
    const refs = this.host.references();
    const found = requirementLocation(refs, requirement, modelRoot, fsRequestReader());
    if (found === undefined) {
      this.host.warn(requirementNotFoundLine(requirement));
      return;
    }
    await this.host.openPreviewTab(found.file, found.line);
  };

  /**
   * `swcraft.traceChooseElement`: an element outside the requirement's list, from `swcraft
   * list` (the five linkable layers) or a component's ports and runnables read lexically from
   * its file, appended as a `chosen` entry.
   */
  readonly traceChooseElementCommand = async (node: unknown): Promise<void> => {
    const resolved = this.host.resolveManifestOrNotify();
    const requirement = traceElementOf(node)?.requirement;
    const modelRoot = this.host.modelRoot();
    if (resolved === undefined || requirement === undefined || modelRoot === undefined) {
      return;
    }
    const commandId = "swcraft.traceChooseElement";
    const executable = this.host.executable();
    const listing = await this.host.withRunIndicator(commandId, describeRunning(commandId), () =>
      this.host.listModel(executable, resolved.workspaceRoot, resolved.manifestRelPath),
    );
    if (listing.kind !== "listed") {
      this.host.warn(ELEMENTS_NOT_LISTED);
      return;
    }
    const refs = this.host.references();
    const reader = fsRequestReader();
    const picked = await this.host.pick<ChoiceItem>(
      chooseCandidates(listing.listings, refs, modelRoot, reader),
      {
        title: `Choose an element for ${requirement}`,
        matchOnDescription: true,
      },
    );
    if (picked === undefined) {
      return;
    }
    let address = picked.address;
    if (address.kind === "swc") {
      const facts = refs.layers.get("swc");
      const found =
        facts === undefined ? undefined : resolveElement(facts, address.name, modelRoot, reader);
      const text = found === undefined ? undefined : reader.readText(found.file);
      const member = await this.host.pick<ChoiceItem>(
        text === undefined ? [] : componentMembers(refs, address.name, text),
        { title: `${address.name}: the component itself, or one of its ports and runnables` },
      );
      if (member === undefined) {
        return;
      }
      address = member.address;
    }
    this.applyTraceEdit((proposals) => choose(proposals, requirement, address));
  };
}
