// Recording fake hosts of activation, the report runs, the model exchange, Onboard Project, the
// health check, the toolchain run, the Link Requirements tab and the activity tree, one per host:
// each answers from fields the test sets, logs one entry per acting call to `events` and counts its
// queries in `queries`; a fake whose tests hold a member can hold that member's next call open
// (`HostRecorder`). A test module: testSupport.ts' `sweptModules()` leaves it out by name.

import * as fs from "node:fs";
import * as os from "node:os";
import * as path from "node:path";
import { after } from "node:test";
import type { ActivationHost } from "./activation";
import type { ActivityTreeHost } from "./activityTree";
import { type ClientPickItem, type ClientTable, loadClientTable } from "./agentClients";
import type { StreamedRun } from "./cliRun";
import {
  type ChildCapture,
  type ImportReport,
  mapExitCodeToOutcome,
  type RunOutput,
} from "./commandCore";
import type { EditorHealthHost, ExtensionManifest } from "./editorHealth";
import { type ExchangeFlowsHost, importTabPanels } from "./exchangeFlows";
import type { InstalledExtension, ResourceHealth, VersionProbe } from "./healthCheck";
import { type ImportReportRendering, ImportTabs, renderImportReport } from "./importTabCore";
import type { LinkingTabHost } from "./linkingTab";
import type { OnboardProjectHost } from "./onboardProject";
import type { ReportRunsHost } from "./reportRuns";
import { FAKE_COLUMNS, FakeTabPanel, HostRecorder, ran } from "./testSupport";
import type { ArchiveSourceItem } from "./toolchainInstall";
import type { ToolchainRunHost } from "./toolchainRun";
import {
  type ArtifactStates,
  type CommandOutcome,
  type CommandStatus,
  RunningCommands,
} from "./treeView";
import type {
  HostEnvironment,
  InputBoxOptions,
  OpenDialogOptions,
  PickItem,
  PickOptions,
  ResolvedProject,
  SpawnCliOptions,
  SpawnCliResult,
  TabPanel,
  TabPanelOptions,
} from "./viewRunHost";

/**
 * A maker of fresh temporary directories under the OS's, named *prefix* and a random tail, each
 * removed after the calling test file's tests. Called at a test file's top level, where `after`
 * registers the removal.
 */
export function temporaryDirectories(prefix: string): () => string {
  const made: string[] = [];
  after(() => {
    for (const dir of made) {
      fs.rmSync(dir, { recursive: true, force: true });
    }
  });
  return () => {
    const dir = fs.mkdtempSync(path.join(os.tmpdir(), prefix));
    made.push(dir);
    return dir;
  };
}

/**
 * The members the flow hosts share, recorded alike. Events: `indicator <id> <text>` and `indicator
 * end <id>` around the task, `channel shown`, `channel <line>`, `inform`, `warn` and `error
 * <message>`, `status <id> success` or `status <id> failure <message>`, and `outcome <id> <label>
 * <exit code>`. Queries: `executable`. A fake implements those of its host's members it has.
 */
class FlowHostRecorder<M extends string> extends HostRecorder<M> {
  executablePath = "/opt/swcraft/bin/swcraft";

  executable(): string {
    this.count("executable");
    return this.executablePath;
  }

  async withRunIndicator<T>(commandId: string, text: string, task: () => Promise<T>): Promise<T> {
    this.events.push(`indicator ${commandId} ${text}`);
    try {
      return await task();
    } finally {
      this.events.push(`indicator end ${commandId}`);
    }
  }

  showChannel(): void {
    this.events.push("channel shown");
  }

  sharedChannelLine(line: string): void {
    this.events.push(`channel ${line}`);
  }

  inform(message: string): void {
    this.events.push(`inform ${message}`);
  }

  warn(message: string): void {
    this.events.push(`warn ${message}`);
  }

  showError(message: string): void {
    this.events.push(`error ${message}`);
  }

  recordCommandStatus(commandId: string, outcome: CommandOutcome): void {
    this.events.push(
      outcome.kind === "success"
        ? `status ${commandId} success`
        : `status ${commandId} failure ${outcome.message}`,
    );
  }

  recordCliOutcome(commandId: string, label: string, run: RunOutput): boolean {
    this.events.push(`outcome ${commandId} ${label} ${run.exitCode}`);
    return mapExitCodeToOutcome(run.exitCode).kind === "success";
  }
}

/** The {@link FakeReportRunsHost} members a test holds open. */
type ReportRunsHeldMember = "showMarkdownPreview";

/**
 * A recording `ReportRunsHost`. Events: `channel shown`, `channel <line>`,
 * `warn <message>`, `indicator <id> <text>` and `indicator end <id>` around the task,
 * `spawn <executable> <argv> @ <cwd>`, `outcome <id> <label> <exit code>`, `preview <file>` and
 * `refresh`. Queries: `resolveManifestOrNotify`, `executable` and `setting <root> <setting>`.
 * A spawn runs `onSpawn` (the CLI's writes), then answers `run`.
 */
export class FakeReportRunsHost
  extends FlowHostRecorder<ReportRunsHeldMember>
  implements ReportRunsHost
{
  project: ResolvedProject | undefined;
  /** Each setting's effective value, by setting name. */
  readonly settings = new Map<string, unknown>();
  run: SpawnCliResult = ran("");
  onSpawn: (() => void) | undefined;
  /** What the preview rejects with, if set. */
  previewError: unknown;
  /** What the refresh rejects with, if set. */
  refreshError: unknown;

  constructor(project?: ResolvedProject) {
    super();
    this.project = project;
  }

  resolveManifestOrNotify(): ResolvedProject | undefined {
    this.count("resolveManifestOrNotify");
    return this.project;
  }

  folderSetting(root: string, setting: string): unknown {
    this.count(`setting ${root} ${setting}`);
    return this.settings.get(setting);
  }

  async spawn(executable: string, argv: string[], cwd: string): Promise<SpawnCliResult> {
    this.events.push(`spawn ${executable} ${argv.join(" ")} @ ${cwd}`);
    this.onSpawn?.();
    return this.run;
  }

  async showMarkdownPreview(file: string): Promise<void> {
    this.events.push(`preview ${file}`);
    await this.held("showMarkdownPreview");
    if (this.previewError !== undefined) {
      throw this.previewError;
    }
  }

  async refreshMarkdownPreview(): Promise<void> {
    this.events.push("refresh");
    if (this.refreshError !== undefined) {
      throw this.refreshError;
    }
  }
}

/** The {@link FakeExchangeFlowsHost} members a test holds open. */
type ExchangeFlowsHeldMember = "pick" | "openDialog" | "spawn";

/** The page token {@link FakeExchangeFlowsHost}'s tabs give every page with buttons. */
export const FAKE_IMPORT_TOKEN = "0123456789abcdef0123456789abcdef"; // gitleaks:allow -- a made-up hex test vector, not a secret

/**
 * A recording `ExchangeFlowsHost`, its text documents the opened paths. Events: `channel shown`,
 * `channel <line>`, `append <text>`, `list <executable> <argv> @ <cwd>`, `spawn <executable>
 * <argv> @ <cwd>` (`… quiet` when stdout is kept out of the channel, `… stdin` when the run is
 * given one, kept in `inputs`), `indicator <id> <text>` and
 * `indicator end <id>` around the task, `outcome <id> <label> <exit code>`, `inform`, `warn` and
 * `error <message>`, `pick <title> <labels>`, `input <title> = <prefilled value>`, `dialog
 * <title> <defaultPath> <filters json>`,
 * `open <file>`, `show <file>`, `remember <root> <setting> <value>`, `render`, `checkModel`,
 * `linkRequirements`, and the import tabs' `create …`, `reveal …`, `post …`, `dispose` (a
 * {@link FakeTabPanel} per tab).
 * Queries: `resolveManifestOrNotify`, `executable` and `setting <root> <setting>`.
 */
export class FakeExchangeFlowsHost
  extends FlowHostRecorder<ExchangeFlowsHeldMember>
  implements ExchangeFlowsHost<string>
{
  project: ResolvedProject | undefined;
  /** What `swcraft list` answers. */
  listing: ChildCapture = { exitCode: 0, spawnFailed: false, stdout: "", stderr: "" };
  /** The runs' answers, in order; a run past the last answers `ran("")`. */
  readonly runs: SpawnCliResult[] = [];
  /** The stdin each run was given, in order, for the runs given one. */
  readonly inputs: string[] = [];
  /** The CLI's writes for a run of *argv*, before it answers. */
  onSpawn: ((argv: string[]) => void) | undefined;
  /** The pick's answer over the items it is given. */
  pickAnswer: (items: readonly PickItem[]) => PickItem | undefined = () => undefined;
  /** The input boxes' answers, in order; past the last, Esc. */
  readonly inputAnswers: string[] = [];
  /** The open dialogs' answers, in order; past the last, a cancel. */
  readonly dialogAnswers: Array<string[] | undefined> = [];
  /** What the open or the show rejects with, if set. */
  openRejection: unknown;
  showRejection: unknown;
  /** Each setting's workspace-folder value, by setting name. */
  readonly settings = new Map<string, unknown>();
  /** What the Markdown render answers. */
  rendered: unknown = "<p>report</p>";
  readonly panels: FakeTabPanel[] = [];
  readonly tabs: ImportTabs;
  private pageWaiters: { ready: () => boolean; resolve: () => void }[] = [];

  constructor(project?: ResolvedProject) {
    super();
    this.project = project;
    this.tabs = new ImportTabs({
      ...importTabPanels(
        (viewType, title, showOptions, options) =>
          this.createPanel(viewType, title, showOptions, options),
        FAKE_COLUMNS.active,
      ),
      token: () => FAKE_IMPORT_TOKEN,
    });
  }

  private createPanel(
    viewType: string,
    title: string,
    showOptions: { viewColumn: number; preserveFocus: boolean },
    options: TabPanelOptions,
  ): TabPanel {
    this.events.push(
      `create ${viewType} ${title} ${showOptions.viewColumn} ${showOptions.preserveFocus} ${JSON.stringify(options)}`,
    );
    const panel = new FakeTabPanel(this.events, viewType, title, showOptions, options);
    let html = "";
    Object.defineProperty(panel.webview, "html", {
      get: () => html,
      set: (page: string) => {
        html = page;
        this.pageShown();
      },
    });
    this.panels.push(panel);
    return panel;
  }

  /** Whether *panel*'s page offers *action* live, under the page token. */
  private static offers(panel: FakeTabPanel, action: string): boolean {
    const page = panel.webview.html;
    return page.includes(`data-action="${action}"`) && page.includes(FAKE_IMPORT_TOKEN);
  }

  private pageShown(): void {
    const met = this.pageWaiters.filter((waiter) => waiter.ready());
    this.pageWaiters = this.pageWaiters.filter((waiter) => !met.includes(waiter));
    for (const waiter of met) {
      waiter.resolve();
    }
  }

  /**
   * Resolve with the tab titled *title* once its page offers *action*: now, or when a page is
   * next set. A test awaits the page itself, since a flow reaches its tab through real file I/O
   * whose duration no number of turns bounds.
   */
  pageOffering(title: string, action: string): Promise<FakeTabPanel> {
    return this.pageWhere(title, (panel) => FakeExchangeFlowsHost.offers(panel, action));
  }

  /**
   * Resolve with the tab titled *title* once a form page is set in it, live under the page token,
   * holding the control `id="<id>"`: now, or when a page is next set.
   */
  formOffering(title: string, id: string): Promise<FakeTabPanel> {
    return this.pageWhere(title, (panel) => {
      const page = panel.webview.html;
      return page.includes(`id="${id}"`) && page.includes(FAKE_IMPORT_TOKEN);
    });
  }

  private pageWhere(
    title: string,
    offers: (panel: FakeTabPanel) => boolean,
  ): Promise<FakeTabPanel> {
    const find = () =>
      this.panels.find((panel) => panel.title === title && !panel.disposed && offers(panel));
    const now = find();
    if (now !== undefined) {
      return Promise.resolve(now);
    }
    return new Promise((resolve) => {
      this.pageWaiters.push({
        ready: () => find() !== undefined,
        resolve: () => resolve(find() as FakeTabPanel),
      });
    });
  }

  resolveManifestOrNotify(): ResolvedProject | undefined {
    this.count("resolveManifestOrNotify");
    return this.project;
  }

  channelAppend(text: string): void {
    this.events.push(`append ${text}`);
  }

  async listProbe(executable: string, argv: string[], cwd: string): Promise<ChildCapture> {
    this.events.push(`list ${executable} ${argv.join(" ")} @ ${cwd}`);
    return this.listing;
  }

  async spawn(
    executable: string,
    argv: string[],
    cwd: string,
    options?: SpawnCliOptions,
  ): Promise<SpawnCliResult> {
    const quiet = options?.echoStdout === false ? " quiet" : "";
    const stdin = options?.input === undefined ? "" : " stdin";
    this.events.push(`spawn ${executable} ${argv.join(" ")} @ ${cwd}${quiet}${stdin}`);
    if (options?.input !== undefined) {
      this.inputs.push(options.input);
    }
    await this.held("spawn");
    this.onSpawn?.(argv);
    return this.runs.shift() ?? ran("");
  }

  async pick<T extends PickItem>(
    items: readonly T[],
    options: PickOptions,
  ): Promise<T | undefined> {
    this.events.push(`pick ${options.title} ${items.map((item) => item.label).join(",")}`);
    await this.held("pick");
    return this.pickAnswer(items) as T | undefined;
  }

  async inputBox(options: InputBoxOptions): Promise<string | undefined> {
    this.events.push(`input ${options.title} = ${options.value ?? ""}`);
    return this.inputAnswers.shift();
  }

  async openDialog(options: OpenDialogOptions): Promise<string[] | undefined> {
    this.events.push(
      `dialog ${options.title} ${options.defaultPath} ${JSON.stringify(options.filters)}`,
    );
    await this.held("openDialog");
    return this.dialogAnswers.shift();
  }

  async openTextDocument(file: string): Promise<string> {
    this.events.push(`open ${file}`);
    if (this.openRejection !== undefined) {
      throw this.openRejection;
    }
    return file;
  }

  async showTextDocument(document: string): Promise<void> {
    this.events.push(`show ${document}`);
    if (this.showRejection !== undefined) {
      throw this.showRejection;
    }
  }

  workspaceFolderValue(root: string, setting: string): unknown {
    this.count(`setting ${root} ${setting}`);
    return this.settings.get(setting);
  }

  async rememberSetting(root: string, setting: string, value: string | undefined): Promise<void> {
    this.events.push(`remember ${root} ${setting} ${value}`);
    this.settings.set(setting, value);
  }

  async renderMarkdown(_markdown: string): Promise<unknown> {
    this.events.push("render");
    return this.rendered;
  }

  async checkModel(): Promise<void> {
    this.events.push("checkModel");
  }

  async linkRequirements(): Promise<void> {
    this.events.push("linkRequirements");
  }
}

/** The {@link FakeOnboardProjectHost} members a test holds open. */
type OnboardProjectHeldMember = "openDialog";

/**
 * A recording `OnboardProjectHost`. Events: `dialog <title> <defaultPath> <options json>`,
 * `pickMany <title> <canPickMany> <label[*]>…` (`*` on a pre-picked item), `channel shown`,
 * `channel <line>`, `spawn <executable> <argv> @ <cwd>`, `indicator <id> <text>` and `indicator
 * end <id>` around the task, `status <id> success` or `status <id> failure <message>`, `error
 * <message>`, `inform <message>`, `refreshMcp`, `armModelWatch`, `updateResourcesAvailable` and
 * `checkClientSwcraft <dir>`. Queries: `workspaceRoot`, `workspaceFolders` and `executable`. A
 * spawn runs `onSpawn` (the CLI's writes), then answers the next of `runs`.
 */
export class FakeOnboardProjectHost
  extends FlowHostRecorder<OnboardProjectHeldMember>
  implements OnboardProjectHost
{
  root: string | undefined;
  folders: string[] = [];
  /** The open dialogs' answers, in order; past the last, a cancel. */
  readonly dialogAnswers: Array<string[] | undefined> = [];
  /** The pick's answer over the items it is given; by default the pre-picked ones. */
  pickAnswer: (items: ClientPickItem[]) => ClientPickItem[] | undefined = (items) =>
    items.filter((item) => item.picked);
  uriScheme = "vscode";
  extensionPath: string;
  /** The runs' answers, in order; a run past the last answers `ran("")`. */
  readonly runs: SpawnCliResult[] = [];
  /** The CLI's writes for a run of *argv* in *cwd*, before it answers. */
  onSpawn: ((argv: string[], cwd: string) => void) | undefined;

  constructor(extensionPath: string, root?: string) {
    super();
    this.extensionPath = extensionPath;
    this.root = root;
    this.folders = root === undefined ? [] : [root];
  }

  workspaceRoot(): string | undefined {
    this.count("workspaceRoot");
    return this.root;
  }

  workspaceFolders(): string[] {
    this.count("workspaceFolders");
    return this.folders;
  }

  async openDialog(options: OpenDialogOptions): Promise<string[] | undefined> {
    const { title, defaultPath, ...rest } = options;
    this.events.push(`dialog ${title} ${defaultPath} ${JSON.stringify(rest)}`);
    await this.held("openDialog");
    return this.dialogAnswers.shift();
  }

  async pickMany(
    items: ClientPickItem[],
    options: { canPickMany: true; title: string },
  ): Promise<ClientPickItem[] | undefined> {
    const labels = items.map((item) => `${item.label}${item.picked ? "*" : ""}`);
    this.events.push(`pickMany ${options.title} ${options.canPickMany} ${labels.join(",")}`);
    return this.pickAnswer(items);
  }

  async spawn(executable: string, argv: string[], cwd: string): Promise<SpawnCliResult> {
    this.events.push(`spawn ${executable} ${argv.join(" ")} @ ${cwd}`);
    this.onSpawn?.(argv, cwd);
    return this.runs.shift() ?? ran("");
  }

  refreshMcp(): void {
    this.events.push("refreshMcp");
  }

  armModelWatch(): void {
    this.events.push("armModelWatch");
  }

  updateResourcesAvailable(): void {
    this.events.push("updateResourcesAvailable");
  }

  checkClientSwcraft(dir: string): void {
    this.events.push(`checkClientSwcraft ${dir}`);
  }
}

/** The {@link FakeEditorHealthHost} members a test holds open. */
type EditorHealthHeldMember = "probe" | "ask";

/**
 * A recording `EditorHealthHost`. Events: `probe <executable>`, `indicator <id> <text>` and
 * `indicator end <id>` around the task, `channel shown`, `channel <line>`, `inform <message>`,
 * `warn <message>`, `error <message>`, `ask <message> [<choices>]` and `remember dismissed`.
 * Queries: `environment`, `executableSetting`, `projectDir`, `installedExtensions` and
 * `noticeDismissed`. A probe answers from `versions` by executable, `defaultVersion` otherwise.
 */
export class FakeEditorHealthHost
  extends FlowHostRecorder<EditorHealthHeldMember>
  implements EditorHealthHost
{
  env: HostEnvironment;
  setting: string | undefined;
  project: string | undefined;
  extensionPath: string;
  packageJSON: ExtensionManifest | undefined;
  vscodeVersion = "1.148.0";
  extensions: InstalledExtension[] = [];
  /** Each executable's `--version` answer. */
  readonly versions = new Map<string, VersionProbe>();
  defaultVersion: VersionProbe = { ok: false, output: "" };
  /** The notice's answer. */
  answer: string | undefined;
  dismissed = false;

  constructor(env: HostEnvironment, extensionPath: string, packageJSON?: ExtensionManifest) {
    super();
    this.env = env;
    this.extensionPath = extensionPath;
    this.packageJSON = packageJSON;
  }

  environment(): HostEnvironment {
    this.count("environment");
    return this.env;
  }

  executableSetting(): string | undefined {
    this.count("executableSetting");
    return this.setting;
  }

  projectDir(): string | undefined {
    this.count("projectDir");
    return this.project;
  }

  async probe(executable: string): Promise<VersionProbe> {
    this.events.push(`probe ${executable}`);
    await this.held("probe");
    return this.versions.get(executable) ?? this.defaultVersion;
  }

  installedExtensions(): InstalledExtension[] {
    this.count("installedExtensions");
    return this.extensions;
  }

  async ask(message: string, ...choices: string[]): Promise<string | undefined> {
    this.events.push(`ask ${message} ${JSON.stringify(choices)}`);
    await this.held("ask");
    return this.answer;
  }

  noticeDismissed(): boolean {
    this.count("noticeDismissed");
    return this.dismissed;
  }

  async rememberNoticeDismissed(): Promise<void> {
    this.events.push("remember dismissed");
  }
}

/** The {@link FakeToolchainRunHost} members a test holds open. */
type ToolchainRunHeldMember = "pickSource" | "openDialog" | "ask";

/** A streamed run that exited *exitCode* having written *output* (and *errors* to stderr). */
export function streamed(
  exitCode: number | null,
  output = "",
  { errors = "", signal = null, spawnFailed = false }: Partial<StreamedRun> = {},
): StreamedRun {
  return { exitCode, signal, spawnFailed, output, errors };
}

/**
 * A recording `ToolchainRunHost`. Events: `pick <title> <placeholder> <sources>`, `dialog <title>
 * <options>`, `channel shown`, `channel <line>`, `indicator <id> <text>` and `indicator end <id>`
 * around the task, `status <id> success` or `status <id> failure <message>`, `error <message>`,
 * `inform <message>`, `warn <message>`, `ask <message> <button>`, `reloadWindow`, `spawn <argv>
 * @ <cwd>`, `mkdtemp <prefix>`, `removeTree <dir>`, `refreshMcp`, `readToolchainHealth <setting>`
 * and `installedVersion <setting>`. Queries: `environment`, `executableSetting`,
 * `extensionVersion` and `viewsRootBusy`. A spawn runs `onSpawn` (the child's writes), then
 * answers the next of `runs`; `makeTempDir` makes a real directory under `tempParent` unless
 * `tempError` is set, and `removeTree` removes it unless `removeError` is set.
 */
export class FakeToolchainRunHost
  extends FlowHostRecorder<ToolchainRunHeldMember>
  implements ToolchainRunHost
{
  env: HostEnvironment;
  setting: string | undefined;
  version = "0.7.0";
  busy = false;
  /** The source pick's answer, by its `source`; `undefined` is Esc. */
  pickAnswer: ArchiveSourceItem["source"] | undefined;
  /** The dialog's answer; `undefined` is a cancel. */
  dialogAnswer: string[] | undefined;
  /** The runs' answers, in order; a run past the last answers exit 0 with no output. */
  readonly runs: StreamedRun[] = [];
  /** The child's writes for a run of *argv* in *cwd*, before it answers. */
  onSpawn: ((argv: string[], cwd: string) => void) | undefined;
  tempParent: string;
  tempError: Error | undefined;
  removeError: Error | undefined;
  health: ResourceHealth = { label: "SWCraft toolchain", status: "ok", message: "health line" };
  installed: string | undefined;
  /** The reload offer's answer. */
  answer: string | undefined;
  /** What the source pick rejects with, if set. */
  pickError: unknown;

  constructor(env: HostEnvironment, tempParent: string) {
    super();
    this.env = env;
    this.tempParent = tempParent;
  }

  environment(): HostEnvironment {
    this.count("environment");
    return this.env;
  }

  executableSetting(): string | undefined {
    this.count("executableSetting");
    return this.setting;
  }

  get extensionVersion(): string {
    this.count("extensionVersion");
    return this.version;
  }

  viewsRootBusy(): boolean {
    this.count("viewsRootBusy");
    return this.busy;
  }

  async ask(message: string, button: string): Promise<string | undefined> {
    this.events.push(`ask ${message} ${button}`);
    await this.held("ask");
    return this.answer;
  }

  reloadWindow(): void {
    this.events.push("reloadWindow");
  }

  async pickSource(
    items: ArchiveSourceItem[],
    options: PickOptions,
  ): Promise<ArchiveSourceItem | undefined> {
    this.events.push(
      `pick ${options.title} ${options.placeHolder} ${options.ignoreFocusOut} ${items.map((item) => item.source).join(",")}`,
    );
    await this.held("pickSource");
    if (this.pickError !== undefined) {
      throw this.pickError;
    }
    return items.find((item) => item.source === this.pickAnswer);
  }

  async openDialog(options: OpenDialogOptions): Promise<string[] | undefined> {
    const { title, ...rest } = options;
    this.events.push(`dialog ${title} ${JSON.stringify(rest)}`);
    await this.held("openDialog");
    return this.dialogAnswer;
  }

  async spawnStreaming(argv: string[], cwd: string): Promise<StreamedRun> {
    this.events.push(`spawn ${argv.join(" ")} @ ${cwd}`);
    this.onSpawn?.(argv, cwd);
    return this.runs.shift() ?? streamed(0);
  }

  makeTempDir(prefix: string): string {
    this.events.push(`mkdtemp ${prefix}`);
    if (this.tempError !== undefined) {
      throw this.tempError;
    }
    return fs.mkdtempSync(path.join(this.tempParent, prefix));
  }

  removeTree(dir: string): void {
    this.events.push(`removeTree ${dir}`);
    if (this.removeError !== undefined) {
      throw this.removeError;
    }
    fs.rmSync(dir, { recursive: true, force: true });
  }

  refreshMcp(): void {
    this.events.push("refreshMcp");
  }

  async readToolchainHealth(setting: string | undefined): Promise<ResourceHealth> {
    this.events.push(`readToolchainHealth ${setting}`);
    return this.health;
  }

  async installedVersion(setting: string | undefined): Promise<string | undefined> {
    this.events.push(`installedVersion ${setting}`);
    return this.installed;
  }
}

/** The {@link FakeLinkingTabHost} members a test holds open. */
type LinkingTabHeldMember = "spawn" | "pick";

/**
 * A recording `LinkingTabHost`. Events: `create <viewType> <title> <column> <preserveFocus>
 * <options json>` for every tab it opens (the Link Requirements tab and the imports' tabs, each a
 * {@link FakeTabPanel} logging into the same `events`), `spawn <argv> @ <cwd>` (`… quiet` when
 * stdout is kept out of the channel), `indicator <id> <text>` and `indicator end <id>` around the
 * task, `outcome <id> <label> <exit code>`, `channel shown`, `channel <line>`, `warn <message>`,
 * `render`, `watch <projectDir>` and `unwatch <projectDir>`, `command <id> <args json>` (a VS
 * Code command; one named in `failingCommands` rejects), `clipboard <text>` (rejects when
 * `clipboardFails`), `pick <names> <title>` (answers `pickAnswer`; a test may hold it open) and
 * `remember <name>`. Queries: `resolveManifestOrNotify`, `executable` and `rememberedClient`. The
 * client table is the bundled copy under `fixtures/agents/` (throws `clientTableError` when set), and `entryPresent` reads the real file system. A spawn answers
 * `answer(argv)` after the CLI's writes `onSpawn(argv)`. A report is rendered by the product's
 * `renderImportReport()` over `markdown`, VS Code's renderer's stand-in (none: the plain-text
 * form), and each Markdown it was given is kept in `rendered`.
 */
export class FakeLinkingTabHost
  extends FlowHostRecorder<LinkingTabHeldMember>
  implements LinkingTabHost
{
  project: ResolvedProject | undefined;
  readonly activeColumn = FAKE_COLUMNS.active;
  /** What a run of *argv* answers. */
  answer: (argv: string[]) => SpawnCliResult = () => ran("");
  /** The CLI's writes for a run of *argv*, before it answers. */
  onSpawn: ((argv: string[]) => void) | undefined;
  readonly panels: FakeTabPanel[] = [];
  readonly tabs: ImportTabs;
  /** The store watchers' callbacks, by project directory, while not disposed. */
  readonly watchers = new Map<string, () => void>();
  /** VS Code's Markdown renderer's stand-in; `undefined`: the plain-text form. */
  markdown: ((markdown: string) => string) | undefined;
  /** Each Markdown text the renderer was given, in order. */
  readonly rendered: string[] = [];
  /** The VS Code commands that reject, by id. */
  readonly failingCommands = new Set<string>();
  /** Whether a write of the clipboard rejects. */
  clipboardFails = false;
  /** What the clipboard holds. */
  clipboard: string | undefined;
  /** The client the quick pick answers with; `undefined`: cancelled. */
  pickAnswer: string | undefined;
  /** The client remembered for the workspace. */
  remembered: string | undefined;
  /** The error reading the bundled client table throws; `undefined`: it reads. */
  clientTableError: Error | undefined;

  constructor(project?: ResolvedProject) {
    super();
    this.project = project;
    this.tabs = new ImportTabs({
      ...importTabPanels(
        (viewType, title, showOptions, options) =>
          this.createPanel(viewType, title, showOptions, options),
        FAKE_COLUMNS.active,
      ),
      token: () => FAKE_IMPORT_TOKEN,
    });
  }

  readonly createPanel = (
    viewType: string,
    title: string,
    showOptions: { viewColumn: number; preserveFocus: boolean },
    options: TabPanelOptions,
  ): TabPanel => {
    this.events.push(
      `create ${viewType} ${title} ${showOptions.viewColumn} ${showOptions.preserveFocus} ${JSON.stringify(options)}`,
    );
    const panel = new FakeTabPanel(this.events, viewType, title, showOptions, options);
    this.panels.push(panel);
    return panel;
  };

  /** The open panel titled *title*, if any. */
  panel(title: string): FakeTabPanel | undefined {
    return this.panels.find((panel) => panel.title === title && !panel.disposed);
  }

  resolveManifestOrNotify(): ResolvedProject | undefined {
    this.count("resolveManifestOrNotify");
    return this.project;
  }

  async spawn(
    _executable: string,
    argv: string[],
    cwd: string,
    options?: { echoStdout?: boolean },
  ): Promise<SpawnCliResult> {
    const quiet = options?.echoStdout === false ? " quiet" : "";
    this.events.push(`spawn ${argv.join(" ")} @ ${cwd}${quiet}`);
    await this.held("spawn");
    this.onSpawn?.(argv);
    return this.answer(argv);
  }

  importTabs(): ImportTabs {
    return this.tabs;
  }

  async renderImportReport(report: ImportReport): Promise<ImportReportRendering> {
    this.events.push("render");
    const markdown = this.markdown;
    return renderImportReport(
      report,
      markdown === undefined
        ? undefined
        : (text) => {
            this.rendered.push(text);
            return markdown(text);
          },
    );
  }

  clientTable(): ClientTable {
    if (this.clientTableError !== undefined) {
      throw this.clientTableError;
    }
    return loadClientTable(path.join(__dirname, "..", "fixtures", "agents"));
  }

  entryPresent(projectDir: string, relative: string): boolean {
    return fs.existsSync(path.join(projectDir, ...relative.split("/")));
  }

  async executeCommand(command: string, ...args: unknown[]): Promise<unknown> {
    this.events.push(`command ${command} ${JSON.stringify(args)}`);
    if (this.failingCommands.has(command)) {
      throw new Error(`command '${command}' not found`);
    }
    return undefined;
  }

  async writeClipboard(text: string): Promise<void> {
    this.events.push(`clipboard ${text}`);
    if (this.clipboardFails) {
      throw new Error("no clipboard");
    }
    this.clipboard = text;
  }

  async pickClient(
    items: { label: string; name: string; description?: string }[],
    title: string,
  ): Promise<string | undefined> {
    // An entry that names no client is shown by its label; a description follows in parentheses.
    const names = items.map(
      (item) =>
        (item.name === "" ? `<${item.label}>` : item.name) +
        (item.description === undefined ? "" : ` (${item.description})`),
    );
    this.events.push(`pick ${names.join(",")} ${title}`);
    await this.held("pick");
    return this.pickAnswer;
  }

  rememberedClient(): string | undefined {
    this.count("rememberedClient");
    return this.remembered;
  }

  async rememberClient(name: string): Promise<void> {
    this.events.push(`remember ${name}`);
    this.remembered = name;
  }

  projectQuietly(): ResolvedProject | undefined {
    this.count("projectQuietly");
    return this.project;
  }

  pendingChanged(): void {
    this.events.push("pending changed");
  }

  watchStore(projectDir: string, onChange: () => void): { dispose(): void } {
    this.events.push(`watch ${projectDir}`);
    this.watchers.set(projectDir, onChange);
    return {
      dispose: () => {
        this.events.push(`unwatch ${projectDir}`);
        this.watchers.delete(projectDir);
      },
    };
  }
}

/**
 * A recording `ActivityTreeHost`. Events: `clearStatusTimers`. Queries: `workspaceRoot`,
 * `hasManifestAt <root>`, `statuses`, `running`, `artifacts <root>`, `toolchainExecutable`
 * and `now`. A manifest is present for the roots in `manifests`.
 */
export class FakeActivityTreeHost extends HostRecorder<never> implements ActivityTreeHost {
  root: string | undefined;
  readonly manifests = new Set<string>();
  readonly commandStatuses = new Map<string, CommandStatus>();
  readonly runningCommands = new RunningCommands();
  artifactStates: ArtifactStates = {};
  executable = "/opt/swcraft/bin/swcraft";
  /** *Link Requirements*' pending line, `linkingPending()`'s answer. */
  linkingNote: string | undefined;
  clock = new Date(2026, 11, 1, 9, 30);

  constructor(root?: string) {
    super();
    this.root = root;
  }

  workspaceRoot(): string | undefined {
    this.count("workspaceRoot");
    return this.root;
  }

  hasManifestAt(root: string): boolean {
    this.count(`hasManifestAt ${root}`);
    return this.manifests.has(root);
  }

  statuses(): Readonly<Partial<Record<string, CommandStatus>>> {
    this.count("statuses");
    return Object.fromEntries(this.commandStatuses);
  }

  running(): RunningCommands {
    this.count("running");
    return this.runningCommands;
  }

  artifacts(root: string | undefined): ArtifactStates {
    this.count(`artifacts ${root}`);
    return this.artifactStates;
  }

  toolchainExecutable(): string {
    this.count("toolchainExecutable");
    return this.executable;
  }

  clearStatusTimers(): void {
    this.events.push("clearStatusTimers");
  }

  linkingPending(): string | undefined {
    return this.linkingNote;
  }

  now(): Date {
    this.count("now");
    return this.clock;
  }
}

/** The provider {@link FakeActivationHost} hands out: the registered one or the inert one. */
export interface FakeMcpProvider {
  readonly label: "registered" | "inert";
}

/** The {@link FakeActivationHost} members a test holds open. */
type ActivationHeldMember = "offerAgentProfile" | "checkClientSwcraftOnPath";

/**
 * A recording `ActivationHost`. Events: `log <line>`, `error <line>`, `warn <message>`,
 * `registerMcpServerProvider`, `inertMcpProvider`, `registerCommands <provider label>`, one
 * `register…` event per view or context registration, `offerAgentProfile`,
 * `checkClientSwcraftOnPath` and `registerNavigation`. Queries: `workspaceRoot`. The MCP and the
 * navigation registrations throw `mcpError` and `navigationError` when set; the notice and the
 * client check reject with `profileError` and `clientError` when set, after any hold. Every
 * provider handed to `registerCommands` is kept in `handed`, and every provider the two MCP
 * members return, a fresh object each, in `returned`.
 */
export class FakeActivationHost
  extends HostRecorder<ActivationHeldMember>
  implements ActivationHost<FakeMcpProvider>
{
  root: string | undefined;
  mcpError: unknown;
  navigationError: unknown;
  profileError: unknown;
  clientError: unknown;
  readonly handed: FakeMcpProvider[] = [];
  readonly returned: FakeMcpProvider[] = [];

  constructor(root?: string) {
    super();
    this.root = root;
  }

  workspaceRoot(): string | undefined {
    this.count("workspaceRoot");
    return this.root;
  }

  log(line: string): void {
    this.events.push(`log ${line}`);
  }

  logError(line: string): void {
    this.events.push(`error ${line}`);
  }

  warn(message: string): void {
    this.events.push(`warn ${message}`);
  }

  registerMcpServerProvider(): FakeMcpProvider {
    this.events.push("registerMcpServerProvider");
    if (this.mcpError !== undefined) {
      throw this.mcpError;
    }
    return this.recordReturned({ label: "registered" });
  }

  inertMcpProvider(): FakeMcpProvider {
    this.events.push("inertMcpProvider");
    return this.recordReturned({ label: "inert" });
  }

  private recordReturned(provider: FakeMcpProvider): FakeMcpProvider {
    this.returned.push(provider);
    return provider;
  }

  registerCommands(provider: FakeMcpProvider): void {
    this.events.push(`registerCommands ${provider.label}`);
    this.handed.push(provider);
  }

  registerTreeView(): void {
    this.events.push("registerTreeView");
  }

  registerResourceView(): void {
    this.events.push("registerResourceView");
  }

  registerImpactView(): void {
    this.events.push("registerImpactView");
  }

  registerReviewView(): void {
    this.events.push("registerReviewView");
  }

  registerLayerFileContext(): void {
    this.events.push("registerLayerFileContext");
  }

  async offerAgentProfile(): Promise<void> {
    this.events.push("offerAgentProfile");
    await this.held("offerAgentProfile");
    if (this.profileError !== undefined) {
      throw this.profileError;
    }
  }

  async checkClientSwcraftOnPath(): Promise<void> {
    this.events.push("checkClientSwcraftOnPath");
    await this.held("checkClientSwcraftOnPath");
    if (this.clientError !== undefined) {
      throw this.clientError;
    }
  }

  registerNavigation(): void {
    this.events.push("registerNavigation");
    if (this.navigationError !== undefined) {
      throw this.navigationError;
    }
  }
}
