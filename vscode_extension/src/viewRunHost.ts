// What a report view's flow needs from VS Code and from the run services, as an interface, so
// the flow runs under plain `node --test` against a fake. commands.ts builds the one
// implementation; each member there is one existing expression with no branch of its own, but
// `activeEditor()`, which checks for a missing editor.

import type { LayerListing, RunOutput } from "./commandCore";
import type { Reader, References } from "./navigationCore";
import type { Environment, Platform } from "./toolchain";

/** A CLI run's whole result: commandCore's `RunOutput` plus the child's stdout. */
export interface SpawnCliResult extends RunOutput {
  /** The child's whole stdout, also streamed to the channel unless the caller asked for no echo. */
  stdout: string;
}

/** How a `swcraft` run is spawned: whether its stdout is echoed, and what its stdin is given. */
export interface SpawnCliOptions {
  /** `false`: the stdout is a document the caller reads, kept out of the channel. Default `true`. */
  echoStdout?: boolean;
  /** Written to the child's stdin as UTF-8, which is then closed; absent, the stdin is untouched. */
  input?: string;
}

/** A row's click as VS Code's `Command` takes it. */
export interface NodeCommand {
  command: string;
  title: string;
  arguments: unknown[];
}

/** The project a command resolved: the first folder, its manifest and the manifest's relative path. */
export interface ResolvedProject {
  workspaceRoot: string;
  manifestPath: string;
  manifestRelPath: string;
}

/** What a view's run reads of the resolved project: the folder it runs in and the manifest's path. */
export type RunProject = Pick<ResolvedProject, "workspaceRoot" | "manifestRelPath">;

export interface ViewRunHost {
  /** The first folder's project, or `undefined` after the user was told why there is none. */
  resolveProject(): ResolvedProject | undefined;
  /** The first workspace folder's path, `undefined` with no folder open. */
  workspaceRoot(): string | undefined;
  /** Whether the window holds a project (a manifest in the first folder). */
  projectDetected(): boolean;
  /** Whether a toolchain install or update is running in this window. */
  toolchainRunning(): boolean;
  /** One `swcraft` run under *commandId*'s run indicator, its stdout captured and not echoed. */
  runCaptured(commandId: string, argv: string[], cwd: string): Promise<SpawnCliResult>;
  /** One line in the SWCraft output channel. */
  channelLine(line: string): void;
  /** *run*'s outcome on *commandId*'s panel item, as every spawning command records it. */
  recordOutcome(commandId: string, run: RunOutput): void;
  /** A failure on *commandId*'s panel item, worded by the caller. */
  recordFailure(commandId: string, message: string): void;
  /** A warning notification. */
  warn(message: string): void;
  /** An information notification. */
  inform(message: string): void;
  /** One `setContext` key, resolved once VS Code has taken it. */
  setContext(key: string, value: boolean): Promise<void>;
  /** The view's focus command (`<viewId>.focus`). */
  focusView(viewId: string): Promise<void>;
  /** *file* at *line* in the one preview tab, the focus kept where it is. */
  openPreviewTab(file: string, line: number): Promise<void>;
  /** The report a `--report` run's stderr names, opened in a tab, or why not in the channel. */
  previewReport(stderr: string, workspaceRoot: string): Promise<void>;
  /** The shipped `references.json`, read now. */
  references(): References;
  /** The open project's model root, `undefined` without one. */
  modelRoot(): string | undefined;
  /** The model root *manifestPath* declares, `undefined` when it declares none readable. */
  resolveModelRoot(manifestPath: string): string | undefined;
  /** A fresh caching reader of the disk: one per operation, never kept between two. */
  createReader(): Reader;
  /** The clock, in milliseconds. */
  now(): number;
  /** Redraw the panel's artifact items and badge. */
  artifactsChanged(): void;
}

/** The active text editor as VS Code holds it, captured with no decision taken. */
export interface EditorFacts {
  /** The document's URI scheme (`file`, `untitled`, `git`, …). */
  scheme: string;
  /** The document's URI `fsPath`. */
  file: string;
  /** The live text, unsaved edits included; read when called, so no other document is copied. */
  text: () => string;
  /** The primary cursor's 0-based line. */
  line: number;
  isDirty: boolean;
}

/** The Impact view's host: the report views' contract and the active editor. */
export interface ImpactViewHost extends ViewRunHost {
  /** The active text editor's facts, `undefined` with none. */
  activeEditor(): EditorFacts | undefined;
}

/**
 * What one of a view controller's public methods can reach through its host: a spawn, the
 * project, and the run indicator. Each controller exports one per method, held by its own
 * tests, so a guard over the commands asks the table rather than the code. `showsIndicator`
 * is apart from `spawns` because a spawn need not show one (Open Guide's server, Build's
 * `check-model` step inside Build's own indicator).
 */
export interface ViewMethodReach {
  spawns: boolean;
  needsProject: boolean;
  showsIndicator: boolean;
}

/** A listener's registration, as VS Code's `Disposable` answers it. */
export interface Disposal {
  dispose(): unknown;
}

/** The webview options a tab is created with, as `vscode.window.createWebviewPanel` takes them. */
export interface TabPanelOptions {
  enableScripts?: boolean;
  localResourceRoots?: readonly never[];
  enableCommandUris?: boolean;
  enableFindWidget?: boolean;
  retainContextWhenHidden?: boolean;
}

/**
 * A webview tab as a flow drives it; `vscode.WebviewPanel` satisfies it, so no flow names
 * `vscode`. Columns are VS Code's `ViewColumn` numbers, handed in by the adapter.
 */
export interface TabPanel {
  readonly webview: {
    html: string;
    postMessage(message: unknown): unknown;
    onDidReceiveMessage(listener: (message: unknown) => unknown): Disposal;
  };
  title: string;
  readonly viewColumn: number | undefined;
  readonly visible: boolean;
  reveal(viewColumn?: number, preserveFocus?: boolean): void;
  dispose(): unknown;
  onDidChangeViewState(listener: () => unknown): Disposal;
  onDidDispose(listener: () => unknown): Disposal;
}

/** An open dialog's options, as `vscode.window.showOpenDialog` takes them, its folder a path. */
export interface OpenDialogOptions {
  canSelectFiles: boolean;
  canSelectFolders: boolean;
  canSelectMany: boolean;
  /** The folder the dialog opens on (`defaultUri`); VS Code's choice when absent. */
  defaultPath?: string;
  filters?: Record<string, string[]>;
  openLabel: string;
  title: string;
}

/** A quick pick's options, as `vscode.window.showQuickPick` takes them. */
export interface PickOptions {
  title?: string;
  placeHolder?: string;
  matchOnDescription?: boolean;
  ignoreFocusOut?: boolean;
}

/** A quick pick's item, as `vscode.window.showQuickPick` takes it. */
export interface PickItem {
  label: string;
  description?: string;
}

/** An input box's options, as `vscode.window.showInputBox` takes them. */
export interface InputBoxOptions {
  title?: string;
  prompt?: string;
  placeHolder?: string;
  value?: string;
  validateInput?: (value: string) => string | undefined;
  ignoreFocusOut?: boolean;
}

/**
 * What running `swcraft list [layer] --format json` produced:
 *
 * - `listed`: a parsed document; an empty list is still an answer.
 * - `unanswered`: the CLI **ran** and could not answer (a non-zero exit, such as an
 *   unparseable element file, or a document `parseListJson()` refuses). The user can still
 *   type the name.
 * - `unavailable`: the CLI **could not be started**. Nothing typed can succeed, so this
 *   never takes the fallback branch (`decideCliUnavailablePrompt()`).
 *
 * Every failing answer writes its detail to the channel without showing it; for
 * `unavailable` the caller raises a notification too.
 */
export type ListResult =
  | { kind: "listed"; listings: LayerListing[] }
  | { kind: "unanswered" }
  | { kind: "unavailable" };

/** The extension host's environment, as the toolchain readings take it. */
export interface HostEnvironment {
  env: Environment;
  homedir: string;
  platform: Platform;
  tmpdir: string;
}

/** Creates a webview tab: `vscode.window.createWebviewPanel`'s four arguments. */
export type CreateTabPanel = (
  viewType: string,
  title: string,
  showOptions: { viewColumn: number; preserveFocus: boolean },
  options: TabPanelOptions,
) => TabPanel;
