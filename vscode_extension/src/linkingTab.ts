// The Link Requirements tab: one webview tab per window over the project's links store. It runs
// `swcraft links view` on four occasions: on open, on reopen (the command while the tab is open),
// after the write's applied run whatever it came to, and when the store watcher finds a file
// another program changed, unless only proposals files changed: an agent's part is read from those
// files alone (the store's `rereadProposals`), the undo steps and *Moved to* marks kept. It reads each document's store files through linkingStore.ts, applies
// the page's messages through linkingPage.ts and the core, and writes the approved links into the
// model through the imports' dry-run sequence over `swcraft links apply` (`applyFlow()` with
// `LINKS_APPLY_FLOW_WORDS`, this module's words). The approvals file is written by linkingStore.ts alone; this module
// writes no file.
//
// No `vscode` import: commands.ts builds the host, one expression per member, and the store
// folder's watcher is linkingAdapter.ts's.
//
// The queue of approvals is flushed before every CLI run, when the tab closes and on deactivation;
// a refused or failed write of a timed flush or one before a run is a line in the tab's status
// line, one at close a line in the channel and a warning, one on deactivation a line in the
// channel. A write that meets a held lock keeps the change and tries again (the store's `flush`),
// so a line comes only once the tries are spent; after the tab closed, that line is in the channel,
// and on deactivation nothing tries again. While a run is under way every action of the page is refused with one line. A read
// again keeps the open document, its view while that still shows something, its rendered rows,
// unfolded rows, an open pick and the status line; its undo steps go. Only the open and reopen
// record a link view run that succeeded on the panel's item: the other two record only a failure,
// so a write's outcome stays the item's. The model is not watched, so a model edited outside is
// read at the next of those four.

import * as fs from "node:fs";
import * as path from "node:path";

import { type AgentClient, type ClientTable, chatName, clientsSetUp } from "./agentClients";
import type { ApplyRunOptions, ApplySummary } from "./applyCore";
import { BUSY_REFUSAL } from "./busyRefusal";
import {
  type AppliedRunWording,
  describeRunning,
  errorText,
  type ImportReport,
  importReportOption,
  LINK_REQUIREMENTS_COMMAND,
  LINKS_APPLY_TITLE,
  mapExitCodeToOutcome,
  ONBOARD_PROJECT_COMMAND,
  type RunOutput,
  withImportReportFile,
} from "./commandCore";
import {
  type ApplyFlowWords,
  applyFlow,
  type ImportReportRendering,
  type ImportTabs,
} from "./importTabCore";
import { proposePrompt } from "./linkingAgent";
import {
  APPROVALS_SUFFIX,
  keepPlace,
  LINKS_STORE_DIRECTORY,
  LinkingReadError,
  type LinkingState,
  type LinkView,
  openDocument,
  parseLinkView,
  pendingLinks,
  pendingLinksLine,
} from "./linkingCore";
import {
  acceptLinkingMessage,
  applyLinkingMessage,
  LINKING_TAB_TITLE,
  linkingPage,
  linkingRender,
} from "./linkingPage";
import { LinkingStore } from "./linkingStore";
import { linkingWriteNames, writePreviewPage, writeResultPage } from "./linkingWritePage";
import { newNonce } from "./reviewCore";
import type {
  CreateTabPanel,
  Disposal,
  ResolvedProject,
  SpawnCliResult,
  TabPanel,
  ViewMethodReach,
} from "./viewRunHost";

/** The tab's webview view type. */
export const LINKING_TAB_VIEW_TYPE = "swcraft.linkRequirements";
/** How long the store folder must stay quiet before an outside change reloads the tab. */
export const LINKING_WATCH_DELAY_MS = 500;

/** The tab's line when the link view could not be read; the CLI's own words are in the channel. */
export const LINK_VIEW_UNREAD_LINE =
  "SWCraft: the link view could not be read; see the SWCraft output channel.";

/** The tab's line when the write failed outside the CLI; the error itself is in the channel. */
export const LINKS_NOT_WRITTEN_LINE =
  "SWCraft: the links were not written; see the SWCraft output channel.";

/** The `workspaceState` key of the AI agent chosen to propose, when the project is set up for several. */
export const LINKING_AGENT_KEY = "swcraft.linkRequirements.agent";

/** The quick pick's title when the project is set up for several AI agents. */
export const AGENT_PICK_TITLE = "SWCraft: which AI agent should propose the links?";

/**
 * The pick's last entry: it runs *Onboard Project* to set up a client the project lacks. Its name
 * is no client's (every row's name is non-empty).
 */
export const SET_UP_ANOTHER_AGENT = { label: "Set up another agent…", name: "" } as const;

/** The pick's word beside the agent remembered for the workspace, the one listed first. */
export const LAST_CHOSEN = "last chosen";

/** The line when that pick was cancelled. */
export const NO_AGENT_CHOSEN_LINE = "No AI agent was chosen, so no chat was opened.";

/**
 * How a client's chat is opened: the command and its arguments for *prompt*, and whether that
 * command puts the prompt in the chat's input (`prefills`); one that does not opens the chat and
 * the prompt goes to the clipboard. The prompt is never sent: no argument submits it (Copilot's
 * `isPartialQuery: true` is what keeps its query unsent), so the person presses Enter, since a run
 * costs the quota. A client this table does not name gets the clipboard alone.
 */
export interface ChatOpener {
  command: string;
  args(prompt: string): unknown[];
  prefills: boolean;
}

/**
 * Copilot's chat mode *Propose links* opens: the SWCraft Architect agent, by the `name` its profile
 * gives itself (the template's `.github/agents/swcraft-architect.agent.md`).
 */
export const ARCHITECT_CHAT_MODE = "SWCraft Architect";

/** The chat openers by client name, as probed on the real hosts (Codex: no command takes text). */
export const CHAT_OPENERS: Readonly<Record<string, ChatOpener>> = {
  copilot: {
    command: "workbench.action.chat.open",
    // Prefilled in the SWCraft Architect agent, whose tools have no edit and no terminal.
    args: (prompt) => [{ query: prompt, isPartialQuery: true, mode: ARCHITECT_CHAT_MODE }],
    prefills: true,
  },
  claude: {
    command: "claude-vscode.editor.open",
    args: (prompt) => [undefined, prompt],
    prefills: true,
  },
  codex: { command: "chatgpt.openSidebar", args: () => [], prefills: false },
  kiro: {
    command: "kiroAgent.focusChatInput",
    args: (prompt) => [{ prompt, clear: true }],
    prefills: true,
  },
};

/** The line once the prompt is in *name*'s chat. */
export function promptPrefilledLine(name: string): string {
  return `The prompt is in ${name}'s chat: press Enter there to start.`;
}

/** The line when the prompt is on the clipboard for *name*'s chat. */
export function pasteLine(name: string): string {
  return `Paste this into ${name}'s chat.`;
}

/** The line when the clipboard refused the prompt: it is in the channel. */
export function promptInChannelLine(name: string): string {
  return `Copy the prompt from the SWCraft output channel into ${name}'s chat.`;
}

/** `swcraft links view --project <manifest> --format json`. */
export function buildLinksViewArgv(manifestRelPath: string): string[] {
  return ["links", "view", "--project", manifestRelPath, "--format", "json"];
}

function plural(count: number, noun: string): string {
  return `${count} ${noun}${count === 1 ? "" : "s"}`;
}

/**
 * `swcraft links apply`'s lines in the dry-run sequence; the applied-before-the-report line is
 * recognised by the CLI's `Error: the approved links were written` (`cli/links_command.py`).
 */
export const LINKS_APPLY_WORDING: AppliedRunWording = {
  stopped: "Writing the links stopped without a word (stopped by a signal).",
  incomplete:
    "Writing the links did not complete. Check what it changed with Change Report or git status.",
  reportFailed:
    "The links were written, but the report could not be shown. Check what they changed with Change Report or git status.",
  appliedError: /^Error: the approved links were written\b/m,
};

/**
 * The links' done line from the applied run's counts (its document's summary). The file count covers the written links and the
 * moved versions together, so it follows both. A stale item is named, not called marked: some
 * leave no mark (the report says which). The counts no links run has, rejections and undecided, are
 * left out.
 */
export function linksDoneMessage(summary: ApplySummary): string {
  const parts: string[] = [];
  const wrote = `wrote ${plural(summary.written, "link")}`;
  const files = plural(summary.files, "file");
  if (summary.confirmed > 0) {
    const moved = `moved ${plural(summary.confirmed, "link")} to the requirement's version`;
    parts.push(`${summary.written > 0 ? `${wrote} and ${moved}` : moved}, in ${files}`);
  } else if (summary.written > 0) {
    parts.push(`${wrote} into ${files}`);
  }
  if (summary.alreadyDone > 0) {
    parts.push(`${summary.alreadyDone} already in the model`);
  }
  if (summary.stale > 0) {
    parts.push(`${summary.stale} stale (see the report)`);
  }
  if (summary.notWritten > 0) {
    parts.push(`left ${plural(summary.notWritten, "link")} to add by hand`);
  }
  return `SWCraft: ${parts.length === 0 ? "nothing was written" : parts.join("; ")}.`;
}

/** The Link Requirements tab's write: `swcraft links apply`'s words. */
export const LINKS_APPLY_FLOW_WORDS: ApplyFlowWords = {
  title: LINKS_APPLY_TITLE,
  runLines: LINKS_APPLY_WORDING,
  done: linksDoneMessage,
  plainDone: "SWCraft: the approved links were written.",
};

/**
 * `swcraft links apply --project <manifest>` and `--dry-run --format json`, the document the preview
 * is built from, or `--expect-plan=<digest> --format json`, the document of what was written, which
 * the result page and the done line read; then `--report=<report>` when given
 * (`importReportOption()`'s absolute `.md` file, the full list either way). It takes every approvals
 * file of the store in one plan.
 */
export function buildLinksApplyArgv(
  manifestRelPath: string,
  options: ApplyRunOptions & { report?: string },
): string[] {
  const argv = ["links", "apply", "--project", manifestRelPath];
  argv.push(
    options.dryRun ? "--dry-run" : `--expect-plan=${options.expectPlan}`,
    "--format",
    "json",
  );
  if (options.report !== undefined) {
    argv.push(importReportOption(options.report));
  }
  return argv;
}

/** What the tab needs from VS Code and the window. */
export interface LinkingTabHost {
  createPanel: CreateTabPanel;
  /** VS Code's active column, where the tab opens. */
  readonly activeColumn: number;
  /** The open project, or `undefined` once the refusal is shown. */
  resolveManifestOrNotify(): ResolvedProject | undefined;
  /** The `swcraft` executable to spawn. */
  executable(): string;
  /** Reveal the SWCraft output channel, keeping the editor's focus. */
  showChannel(): void;
  /** One line in the SWCraft output channel. */
  sharedChannelLine(line: string): void;
  /** Run *task* under the run indicator of *commandId*, showing *text*. */
  withRunIndicator<T>(commandId: string, text: string, task: () => Promise<T>): Promise<T>;
  /** Spawn *executable* with *argv* in *cwd*, its command line and output echoed. */
  spawn(
    executable: string,
    argv: string[],
    cwd: string,
    options?: { echoStdout?: boolean },
  ): Promise<SpawnCliResult>;
  /** *run*'s outcome on *commandId*'s panel item; whether it succeeded. */
  recordCliOutcome(commandId: string, label: string, run: RunOutput): boolean;
  /** A warning notification. */
  warn(message: string): void;
  /** The imports' tabs, which the write's preview shares. */
  importTabs(): ImportTabs;
  /** *report* rendered for its tab. */
  renderImportReport(report: ImportReport): Promise<ImportReportRendering>;
  /** Watch every file of the store folder in *projectDir*: *onChange* on each change, creation or deletion. */
  watchStore(projectDir: string, onChange: () => void): Disposal;
  /** The bundled client table; throws when it cannot be read. */
  clientTable(): ClientTable;
  /** Whether the entry *relative* (POSIX, from *projectDir*) is present. */
  entryPresent(projectDir: string, relative: string): boolean;
  /** Run VS Code's command *command* with *args*; rejects when it fails or is unknown. */
  executeCommand(command: string, ...args: unknown[]): PromiseLike<unknown>;
  /** Put *text* on the clipboard. */
  writeClipboard(text: string): PromiseLike<void>;
  /** A quick pick of one of *items* under *title*, the first one active: the chosen name, or `undefined`. */
  pickClient(
    items: { label: string; name: string; description?: string }[],
    title: string,
  ): Promise<string | undefined>;
  /** The AI agent remembered for this workspace, by client name. */
  rememberedClient(): string | undefined;
  /** Remember *name* as this workspace's AI agent. */
  rememberClient(name: string): PromiseLike<void>;
  /** The open project, or `undefined` without a word: for the read when the window opens. */
  projectQuietly(): ResolvedProject | undefined;
  /** The count of approved links not in the model moved: the panel's item redraws its line. */
  pendingChanged(): void;
}

/** What each public method of {@link LinkingTab} reaches through its host. */
export const LINKING_TAB_REACH: Readonly<Record<keyof LinkingTab, ViewMethodReach>> = {
  open: { spawns: true, needsProject: true, showsIndicator: true },
  flushLinkingWrites: { spawns: false, needsProject: false, showsIndicator: false },
  pendingNote: { spawns: false, needsProject: false, showsIndicator: false },
  countPending: { spawns: true, needsProject: false, showsIndicator: false },
};

/** Whether the store folder *folder* holds an approvals file; an unreadable folder holds none. */
function approvalsPresent(folder: string): boolean {
  try {
    return fs.readdirSync(folder).some((name) => name.endsWith(APPROVALS_SUFFIX));
  } catch {
    return false;
  }
}

/** The tab of one window: its panel, the project it shows and the store it writes. */
interface Shown {
  panel: TabPanel;
  project: ResolvedProject;
  store: LinkingStore;
  watcher: Disposal;
}

/**
 * The Link Requirements tab: **one** webview panel per window, opened and revealed by the command,
 * closed by the user. The page holds no state but scroll and focus: every message is applied to
 * the core's state here and answered with the next render.
 */
export class LinkingTab {
  private shown: Shown | undefined;
  private busy = false;
  private watchTimer: ReturnType<typeof setTimeout> | undefined;
  /** The reload a write started, awaited before its flow ends. */
  private reloading: Promise<void> | undefined;
  /**
   * The line *Propose links* left in the status line, with its document and the parts handed in
   * then: it goes once a read shows a part more ({@link promptAnswered}).
   */
  private asked: { stem: string; parts: number; line: string } | undefined;
  /** The approved links not in the model at the last read; `undefined` before any. */
  private pending: number | undefined;
  /** The state the tab showed when it closed, with its manifest: the next open starts there. */
  private left: { manifestPath: string; state: LinkingState } | undefined;

  constructor(private readonly host: LinkingTabHost) {}

  /**
   * *SWCraft: Link Requirements*: read the link view and the store and show the tab, or reveal the
   * tab and read them again. A run under way refuses with one line.
   */
  readonly open = async (): Promise<void> => {
    const project = this.host.resolveManifestOrNotify();
    if (project === undefined) {
      return;
    }
    if (this.busy) {
      this.refuse(BUSY_REFUSAL);
      return;
    }
    const open = this.shown;
    if (open !== undefined && open.project.manifestPath !== project.manifestPath) {
      // Another project in this window: the old tab's queue is written, the tab read afresh.
      open.panel.dispose();
      this.closed(open);
    } else if (open !== undefined) {
      open.panel.reveal(undefined, false);
      await this.reload(true);
      return;
    }
    const projectDir = path.dirname(project.manifestPath);
    const store = new LinkingStore(projectDir, { onRefused: (line) => this.flushed(line) });
    const view = await this.readView(project, store, true);
    if (view === "unread") {
      this.host.warn(LINK_VIEW_UNREAD_LINE);
    }
    if (typeof view === "string") {
      return;
    }
    const state = store.load(view);
    this.setAgents(state, projectDir);
    const left = this.left;
    if (left !== undefined && left.manifestPath === project.manifestPath) {
      // Where it was left: the document, its view and *Find a document*'s text; no old line.
      keepPlace(state, left.state);
      state.message = "";
    }
    this.left = undefined;
    this.notePending(state);
    const panel = this.host.createPanel(
      LINKING_TAB_VIEW_TYPE,
      LINKING_TAB_TITLE,
      { viewColumn: this.host.activeColumn, preserveFocus: false },
      {
        enableScripts: true,
        localResourceRoots: [],
        enableCommandUris: false,
        enableFindWidget: false,
        retainContextWhenHidden: true,
      },
    );
    const watcher = this.host.watchStore(projectDir, () => this.storeTouched());
    const shown: Shown = { panel, project, store, watcher };
    this.shown = shown;
    panel.webview.onDidReceiveMessage((message) => this.receive(message));
    panel.onDidDispose(() => this.closed(shown));
    panel.webview.html = linkingPage(state, newNonce());
  };

  /** The panel item's line: the approved links not yet in the model, or `undefined` when none wait. */
  readonly pendingNote = (): string | undefined =>
    this.pending === undefined ? undefined : pendingLinksLine(this.pending);

  /**
   * When the window opens: with no tab and no count yet, count the approved links not in the model
   * once, by one link view run, when the store holds an approvals file. Says nothing unless the
   * run's outcome cannot be read, which goes to the channel.
   */
  readonly countPending = async (): Promise<void> => {
    const project = this.host.projectQuietly();
    if (project === undefined || this.shown !== undefined || this.pending !== undefined) {
      return;
    }
    const projectDir = path.dirname(project.manifestPath);
    if (!approvalsPresent(path.join(projectDir, LINKS_STORE_DIRECTORY))) {
      return;
    }
    const run = await this.host.spawn(
      this.host.executable(),
      buildLinksViewArgv(project.manifestRelPath),
      project.workspaceRoot,
      { echoStdout: false },
    );
    if (mapExitCodeToOutcome(run.exitCode).kind !== "success" || this.shown !== undefined) {
      return;
    }
    try {
      const store = new LinkingStore(projectDir, {
        onRefused: (line) => this.host.sharedChannelLine(line),
      });
      this.notePending(store.load(parseLinkView(run.stdout)));
    } catch (error) {
      this.host.sharedChannelLine(`SWCraft: ${errorText(error)}`);
    }
  };

  /** Write the queued approvals now: on deactivation, which VS Code awaits; a refusal in the channel. */
  readonly flushLinkingWrites = (): void => {
    for (const line of this.shown?.store.finalFlush() ?? []) {
      this.host.sharedChannelLine(line);
    }
  };

  /**
   * The panel closed: write what is queued, a held lock not waited for (a refusal in the channel and
   * a warning), close its store, stop watching, forget the tab.
   */
  private closed(shown: Shown): void {
    for (const line of shown.store.close()) {
      this.host.sharedChannelLine(line);
      this.host.warn(line);
    }
    shown.watcher.dispose();
    if (this.shown === shown) {
      const state = shown.store.state;
      if (state !== undefined) {
        // A write refused at close read its document again: the panel's line counts what it read.
        this.notePending(state);
      }
      this.left =
        state === undefined ? undefined : { manifestPath: shown.project.manifestPath, state };
      this.shown = undefined;
      this.asked = undefined;
      clearTimeout(this.watchTimer);
    }
  }

  /** One message of the page: refused while a run is under way, else applied and answered. */
  private receive(message: unknown): void {
    const accepted = acceptLinkingMessage(message);
    const shown = this.shown;
    const state = shown?.store.state;
    if (accepted === undefined || shown === undefined || state === undefined) {
      return;
    }
    // *Find a document*'s text changes nothing a run reads, so a run under way does not refuse it.
    if (this.busy && accepted.type !== "filter") {
      this.say(BUSY_REFUSAL);
      return;
    }
    const effect = applyLinkingMessage(state, accepted);
    if (effect === "approvals") {
      shown.store.changed();
    }
    if (effect !== "shown") {
      this.render();
    }
    this.notePending(state);
    if (effect === "propose") {
      void this.propose(shown).catch((error: unknown) => {
        this.host.sharedChannelLine(
          `SWCraft: the AI agent's chat was not opened (${errorText(error)}).`,
        );
      });
    }
    if (effect === "write") {
      void this.write().catch((error: unknown) => {
        // The error may name a location: the channel holds it, the tab a fixed line.
        this.host.sharedChannelLine(`SWCraft: the links were not written (${errorText(error)}).`);
        this.say(LINKS_NOT_WRITTEN_LINE);
      });
    }
  }

  /** Put the state's next render in the page. */
  private render(): void {
    const shown = this.shown;
    const state = shown?.store.state;
    if (shown !== undefined && state !== undefined) {
      void shown.panel.webview.postMessage(linkingRender(state));
    }
  }

  /** *line* in the tab's status line, scroll kept; in the channel when no tab shows it. */
  private say(line: string): void {
    const state = this.shown?.store.state;
    if (state === undefined) {
      this.host.sharedChannelLine(line);
      return;
    }
    state.message = line;
    state.stay = true;
    this.render();
  }

  /**
   * A line of a flush the store refused or could not finish: said, and the panel's count taken
   * again, since a refused or failed write read its document again; the watcher sees those bytes
   * as already read and reloads nothing.
   */
  private flushed(line: string): void {
    this.say(line);
    const state = this.shown?.store.state;
    if (state !== undefined) {
      this.notePending(state);
    }
  }

  /** A refusal: in the tab when it is open, else a notification. */
  private refuse(line: string): void {
    if (this.shown === undefined) {
      this.host.warn(line);
    } else {
      this.shown.panel.reveal(undefined, false);
      this.say(line);
    }
  }

  /** *task*, a CLI run: the queue flushed first, every action refused while it runs. */
  private async running<T>(store: LinkingStore, task: () => Promise<T>): Promise<T> {
    for (const line of store.flush()) {
      this.flushed(line);
    }
    this.busy = true;
    try {
      return await this.host.withRunIndicator(
        LINK_REQUIREMENTS_COMMAND,
        describeRunning(LINK_REQUIREMENTS_COMMAND),
        task,
      );
    } finally {
      this.busy = false;
    }
  }

  /**
   * `swcraft links view` once, its outcome recorded (a success only when *recordSuccess*): the
   * view; *refused*, a run that failed, which the outcome's notification says; or *unread*, a
   * document the tab cannot read, its reason in the channel.
   */
  private async readView(
    project: ResolvedProject,
    store: LinkingStore,
    recordSuccess: boolean,
  ): Promise<LinkView | "refused" | "unread"> {
    const run = await this.running(store, () =>
      this.host.spawn(
        this.host.executable(),
        buildLinksViewArgv(project.manifestRelPath),
        project.workspaceRoot,
        { echoStdout: false },
      ),
    );
    const succeeded = mapExitCodeToOutcome(run.exitCode).kind === "success";
    if (
      (recordSuccess || !succeeded) &&
      !this.host.recordCliOutcome(LINK_REQUIREMENTS_COMMAND, LINKING_TAB_TITLE, run)
    ) {
      return "refused";
    }
    try {
      return parseLinkView(run.stdout);
    } catch (error) {
      const reason = error instanceof LinkingReadError ? error.message : String(error);
      this.host.sharedChannelLine(`SWCraft: ${reason}`);
      return "unread";
    }
  }

  /**
   * Run the link view again and read the store anew, the place kept (`keepPlace()`); a successful
   * run recorded only when *recordSuccess*.
   */
  private async reload(recordSuccess: boolean): Promise<void> {
    const shown = this.shown;
    if (shown === undefined) {
      return;
    }
    const view = await this.readView(shown.project, shown.store, recordSuccess);
    if (this.shown !== shown) {
      return;
    }
    if (typeof view === "string") {
      this.say(LINK_VIEW_UNREAD_LINE);
      return;
    }
    // Read after the run: a flush before it may have read a document again or said a line.
    const before = shown.store.state;
    const state = shown.store.load(view);
    // A line the read said (approvals not saved, their file changed by another program) wins over
    // the status line kept: it says what the person just lost.
    const said = state.message;
    this.setAgents(state, path.dirname(shown.project.manifestPath));
    if (before !== undefined) {
      keepPlace(state, before);
      if (said !== "") {
        state.message = said;
      }
    }
    this.promptAnswered(state);
    this.notePending(state);
    this.render();
  }

  /** Keep *state*'s count of approved links not in the model; tell the panel when it moved. */
  private notePending(state: LinkingState): void {
    const count = pendingLinks(state);
    if (count !== this.pending) {
      this.pending = count;
      this.host.pendingChanged();
    }
  }

  /** The bundled client table, or `undefined` (its error in the channel) when it cannot be read. */
  private table(): ClientTable | undefined {
    try {
      return this.host.clientTable();
    } catch (error) {
      this.host.sharedChannelLine(`SWCraft: ${errorText(error)}`);
      return undefined;
    }
  }

  /** The clients the project in *projectDir* is set up for, by table row; none when the table cannot be read. */
  private clientsOf(projectDir: string, table = this.table()): AgentClient[] {
    if (table === undefined) {
      return [];
    }
    const names = clientsSetUp(table, (relative) => this.host.entryPresent(projectDir, relative));
    return table.clients.filter((client) => names.includes(client.name));
  }

  /**
   * Set *state*'s agents, the chat names of the clients the project is set up for, and its client
   * labels, every row's chat name by each of its handshake names.
   */
  private setAgents(state: LinkingState, projectDir: string): void {
    const table = this.table();
    state.agents = this.clientsOf(projectDir, table).map(chatName);
    state.clientLabels = Object.fromEntries(
      (table?.clients ?? []).flatMap((client) =>
        client.handshakeNames.map((name) => [name, chatName(client)] as const),
      ),
    );
  }

  /**
   * The client to propose with: the one the project is set up for; of several, the person's pick,
   * asked every time, the one remembered for the workspace first (so Enter keeps it), then
   * remembered; `undefined` when none is set up, the pick was cancelled (which the status line
   * says) or *Set up another agent…* was chosen, which runs *Onboard Project* and remembers nothing.
   */
  private async chosenClient(projectDir: string): Promise<AgentClient | undefined> {
    const clients = this.clientsOf(projectDir);
    if (clients.length <= 1) {
      return clients[0];
    }
    const remembered = this.host.rememberedClient();
    const kept = clients.find((client) => client.name === remembered);
    const ordered =
      kept === undefined ? clients : [kept, ...clients.filter((client) => client !== kept)];
    const items = ordered.map((client) =>
      client === kept
        ? { label: client.label, name: client.name, description: LAST_CHOSEN }
        : { label: client.label, name: client.name },
    );
    const name = await this.host.pickClient(
      [...items, { ...SET_UP_ANOTHER_AGENT }],
      AGENT_PICK_TITLE,
    );
    if (name === SET_UP_ANOTHER_AGENT.name) {
      await this.host.executeCommand(ONBOARD_PROJECT_COMMAND);
      return undefined;
    }
    const picked = clients.find((client) => client.name === name);
    if (picked === undefined) {
      this.say(NO_AGENT_CHOSEN_LINE);
      return undefined;
    }
    if (picked.name !== remembered) {
      await this.host.rememberClient(picked.name);
    }
    return picked;
  }

  /**
   * *Propose links* with an agent set up: open its chat with the fixed prompt for the open
   * document, prefilled and never sent; a chat no command fills, or one whose command fails, gets
   * the prompt on the clipboard and the line *Paste this into <client>'s chat*.
   */
  private async propose(shown: Shown): Promise<void> {
    const doc = shown.store.state === undefined ? null : openDocument(shown.store.state);
    if (doc === null) {
      return;
    }
    const client = await this.chosenClient(path.dirname(shown.project.manifestPath));
    if (client === undefined || this.shown !== shown) {
      return;
    }
    const prompt = proposePrompt(doc);
    const name = chatName(client);
    const opener = CHAT_OPENERS[client.name];
    let prefilled = false;
    if (opener !== undefined) {
      try {
        await this.host.executeCommand(opener.command, ...opener.args(prompt));
        prefilled = opener.prefills;
      } catch (error) {
        this.host.sharedChannelLine(
          `SWCraft: ${opener.command} did not open the chat (${errorText(error)}).`,
        );
      }
    }
    let line = promptPrefilledLine(name);
    if (!prefilled) {
      try {
        await this.host.writeClipboard(prompt);
        line = pasteLine(name);
      } catch {
        this.host.sharedChannelLine(prompt);
        line = promptInChannelLine(name);
      }
    }
    this.asked = { stem: doc.stem, parts: doc.agent?.parts ?? 0, line };
    this.say(line);
  }

  /**
   * Clear the line *Propose links* left once *state* shows its document with a part more handed
   * in: the agent has started, so *press Enter there* no longer holds. Any other line stays.
   */
  private promptAnswered(state: LinkingState): void {
    const asked = this.asked;
    const doc = asked === undefined ? undefined : state.docs.find((d) => d.stem === asked.stem);
    if (asked === undefined || doc === undefined || (doc.agent?.parts ?? 0) <= asked.parts) {
      return;
    }
    if (state.message === asked.line) {
      state.message = "";
    }
    this.asked = undefined;
  }

  /** The store folder changed: once it is quiet, reload if another program wrote a file the tab read. */
  private storeTouched(): void {
    clearTimeout(this.watchTimer);
    this.watchTimer = setTimeout(() => {
      this.watchTimer = undefined;
      const shown = this.shown;
      if (shown === undefined) {
        return;
      }
      if (this.busy) {
        this.storeTouched();
        return;
      }
      if (!shown.store.changedOnDisk()) {
        return;
      }
      const state = shown.store.state;
      if (state !== undefined && shown.store.rereadProposals()) {
        this.promptAnswered(state);
        this.notePending(state);
        state.stay = true;
        this.render();
      } else {
        void this.reload(false);
      }
    }, LINKING_WATCH_DELAY_MS);
  }

  /**
   * *Write N approved to the model…*: the imports' dry-run sequence over `swcraft links apply` in
   * the *Write links to the model* tab, the page of what was written in the same tab
   * (`writeResultPage`, timed by this window's clock), then the tab read again with Apply's marks.
   * The Output panel stays closed on success and opens after a run that failed.
   */
  private async write(): Promise<void> {
    const shown = this.shown;
    if (shown === undefined) {
      return;
    }
    const { project, store } = shown;
    const executable = this.host.executable();
    const log = (line: string) => this.host.sharedChannelLine(line);
    this.reloading = undefined;
    await applyFlow(
      {
        tabs: this.host.importTabs(),
        executable,
        render: (report) => this.host.renderImportReport(report),
        record: (run) => {
          this.host.recordCliOutcome(LINK_REQUIREMENTS_COMMAND, LINKING_TAB_TITLE, run);
        },
        reload: () => {
          this.reloading = this.reload(false);
        },
        log,
        refuse: (message) => this.say(message),
        writeRefusal: () => (this.busy ? BUSY_REFUSAL : undefined),
        previewPage: (document) => writePreviewPage(document, linkingWriteNames(store.state)),
        resultPage: (document) =>
          writeResultPage(document, linkingWriteNames(store.state), new Date()),
      },
      (options) =>
        this.running(store, async () => {
          // The run's lines reach the channel either way; only a failure opens it, as the
          // requirements import's applied run and the trace tab's run do.
          try {
            const run = await withImportReportFile(
              project.workspaceRoot,
              (report) =>
                this.host.spawn(
                  executable,
                  buildLinksApplyArgv(project.manifestRelPath, { ...options, report }),
                  project.workspaceRoot,
                  { echoStdout: false },
                ),
              fs,
              { log },
            );
            if (run.spawnFailed || run.exitCode !== 0) {
              this.host.showChannel();
            }
            return run;
          } catch (error) {
            this.host.showChannel();
            throw error;
          }
        }),
      LINKS_APPLY_FLOW_WORDS,
    );
    await this.reloading;
  }
}
