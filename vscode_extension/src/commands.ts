// VS Code adapter: wires the SWCraft commands to commandCore.ts's pure logic, plus the
// Activity Bar views that surface them beyond the Command Palette.
//
// Allowed to `import "vscode"`, as are extension.ts and every `*Adapter.ts`; every other module
// is vscode-free. All decisions (argv construction, exit-code interpretation, manifest
// resolution, MCP server definitions, tree item descriptors) are delegated to the plain modules.

import * as fs from "node:fs";
import * as os from "node:os";
import * as path from "node:path";
import * as vscode from "vscode";
import {
  ActivityTree,
  type ActivityTreeHost,
  type SwcraftTreeNode,
  TREE_VIEW_ID,
} from "./activityTree";
import { BuildFlow, type BuildHost } from "./buildFlow";
import { CheckModelFlow, type CheckModelHost, createFindingsItem } from "./checkModelFlow";
import {
  LIST_PROBE_TIMEOUT_MS,
  probeToolchainVersion,
  spawnCli,
  spawnCliCapture,
  spawnStreaming,
} from "./cliRun";
import {
  buildCliArgv,
  currentPlatform,
  describeRunning,
  resolveManifest,
  SerialRunner,
  SPAWNING_COMMAND_LABELS,
} from "./commandCore";
import { type CommandControllers, commandTable } from "./commandTable";
import { DIAGNOSTIC_SOURCE, PROBLEMS_FOCUS_COMMAND } from "./diagnosticsCore";
import { newestSourceChange } from "./diagrams";
import { DIAGRAMS_TAB_COLUMNS, offerGenerateDiagrams, openModelFileAt } from "./diagramsAdapter";
import { DiagramsPress, type DiagramsPressHost } from "./diagramsPress";
import { type DiagramsTabHost, DiagramsTabPanel } from "./diagramsTabPanel";
import {
  declaredVersion,
  EditorHealth,
  type EditorHealthHost,
  installedExtensionOf,
  logClientSwcraftFailure,
  resolutionOf,
} from "./editorHealth";
import { rememberWorkspaceSetting } from "./exchangeAdapter";
import { ExchangeFlows, type ExchangeFlowsHost, importTabPanels } from "./exchangeFlows";
import {
  ExtensionLinks,
  type ExtensionLinksHost,
  ruleLinkMapper,
  spawnGuideChild,
} from "./extensionLinks";
import { GUIDE_OUTPUT_CHANNEL_NAME, GuideSession } from "./guideServer";
import { RuleLinkResolver } from "./helpLinks";
import { IMPACT_VIEW_ID, ImpactView } from "./impactView";
import { ImportTabs } from "./importTabCore";
import { LayerFileContext } from "./layerFile";
import { registerMcpPublication } from "./mcpAdapter";
import type { SwcraftMcpServerProvider } from "./mcpProvider";
import { ModelChanges, type ModelChangesHost } from "./modelChanges";
import { registerNavigationProviders } from "./navigationAdapter";
import { loadReferences, type References } from "./navigationCore";
import { fsRequestReader, type NavigationHost } from "./navigationFlow";
import { AGENT_PROFILE_NOTICE_DISMISSED_KEY } from "./onboarding";
import { OnboardProject, type OnboardProjectHost } from "./onboardProject";
import { findingKey, findingTargets, problemsTarget } from "./problemsAdapter";
import { findManifest, readManifestPaths, resolveModelRoot } from "./project";
import { ReportRuns, type ReportRunsHost } from "./reportRuns";
import { impactTreeItem, registerReportView, resourceTreeItem } from "./reportViewsAdapter";
import { RESOURCES_VIEW_ID, ResourceView } from "./resourceView";
import { ReviewTreeDataProvider } from "./reviewAdapter";
import {
  PENDING_SUFFIX,
  REVIEW_REREAD_MS,
  REVIEW_VIEW_ID,
  type ReviewNode,
  reviewsDir,
} from "./reviewCore";
import { ReviewTabs, type ReviewTabsHost } from "./reviewTabs";
import { RunServices, type RunServicesHost } from "./runServices";
import { createTabPanel } from "./tabPanelAdapter";
import { TestTablesPress, type TestTablesPressHost } from "./testTablesPress";
import { type AnnotationsSettings, annotationsHostOver } from "./testTablesTab";
import { EXECUTABLE_SETTING, toolchainHome } from "./toolchain";
import { ToolchainRun, type ToolchainRunHost } from "./toolchainRun";
import {
  checkedItems,
  sameFile,
  showPreviewTab,
  TraceTreeDataProvider,
  watchTraceFile,
} from "./traceAdapter";
import { TRACE_VIEW_ID, type TraceElement, TraceLinks, type TraceLinksHost } from "./traceLinks";
import { SwcraftTreeDataProvider } from "./treeAdapter";
import { isOutOfDate, SetupSectionRecord } from "./treeView";
import { fileSystemSpelling, UuidHelp, type UuidHelpHost } from "./uuidHelp";
import type {
  EditorFacts,
  HostEnvironment,
  ImpactViewHost,
  OpenDialogOptions,
} from "./viewRunHost";

// The shared channel: every command whose child runs to completion writes its answer here.
// The guide server has its own channel because it logs one line per HTTP request for as
// long as the window is open.
const OUTPUT_CHANNEL_NAME = "SWCraft";

/**
 * Every `swcraft` run in this window that writes `views_root`, one at a time: a whole
 * `Build` and a `Diagrams` press's `generate diagrams`. Does not reach two windows on one
 * folder or a terminal run (see `SerialRunner`).
 */
const viewsRootWrites = new SerialRunner();

function getWorkspaceRoot(): string | undefined {
  return vscode.workspace.workspaceFolders?.[0]?.uri.fsPath;
}

let treeDataProvider: SwcraftTreeDataProvider | undefined;

/** The run services' VS Code side: each member one existing expression. */
function createRunServicesHost(): RunServicesHost<
  { session: GuideSession; channel: vscode.OutputChannel },
  vscode.ProgressLocation
> {
  return {
    workspaceRoot: () => getWorkspaceRoot(),
    resolveManifest: (folder) => resolveManifest(folder),
    showError: (message, ...items) => vscode.window.showErrorMessage(message, ...items),
    showWarning: (message, ...items) => vscode.window.showWarningMessage(message, ...items),
    helpGuide: () => helpGuide,
    openHelp: (guide, page, anchor) =>
      void extensionLinks.openGuidePage(guide.session, guide.channel, page, anchor),
    refreshTree: () => treeDataProvider?.refresh(),
    withProgress: (options, task) => vscode.window.withProgress(options, task),
  };
}

const runServices = new RunServices(
  createRunServicesHost(),
  TREE_VIEW_ID,
  vscode.ProgressLocation.Window,
);
const {
  commandStatuses,
  runningCommands,
  recordCommandStatus,
  clearStatusTimers,
  withRunIndicator,
  recordCliOutcome,
  notifyWithHelp,
  resolveManifestOrNotify,
} = runServices;

// --- The artifacts' state: absent, current, out of date -------------------------
//
// A save regenerates nothing; the artifacts are marked out of date on the items that
// generate them. The half that reads the clock and the disk is modelChanges.ts's (the
// decisions are treeView.ts's).

/** The model watch's VS Code side: each member one existing expression. */
function createModelChangesHost(): ModelChangesHost {
  return {
    resourceView: () => resourceView,
    impactView: () => impactView,
    stat: (file) => fs.promises.stat(file),
    now: () => Date.now(),
    resolveManifest: (folder) => resolveManifest(folder),
    resolveModelRoot: (manifest) => resolveModelRoot(manifest),
    newestSourceChange: (modelRoot, manifest) => newestSourceChange(modelRoot, manifest),
    readManifestPaths: (manifest) => readManifestPaths(manifest),
    exists: (file) => fs.existsSync(file),
    workspaceRoot: () => getWorkspaceRoot(),
    createFsWatcher: (base, glob) =>
      vscode.workspace.createFileSystemWatcher(
        new vscode.RelativePattern(vscode.Uri.file(base), glob),
      ),
    refreshTree: () => treeDataProvider?.refresh(),
    // The one member that is not a single expression: the view may not be registered yet.
    showBadge: (badge) => {
      if (treeView !== undefined) {
        treeView.badge = badge;
      }
    },
    syncDiagramsTab: () => diagramsTab.syncOutOfDate(),
  };
}

const modelChanges = new ModelChanges(createModelChangesHost());
const { artifactsOnDisk, artifactStates, armModelWatch } = modelChanges;

/** The window's guide server and channel: what *Learn more* and a rule link open the guide with. */
let helpGuide: { session: GuideSession; channel: vscode.OutputChannel } | undefined;

/** The Problems panel's rule links, mapped through `asExternalUri` (`RuleLinkResolver`). */
let ruleLinkResolver: RuleLinkResolver<vscode.Uri> | undefined;

/** The `SWCraft` view, set by `registerTreeView()`; its badge counts the out-of-date artifacts. */
let treeView: vscode.TreeView<SwcraftTreeNode> | undefined;

/**
 * The `swcraft.executable` setting's value, or `undefined` when it is unset.
 *
 * Read with no resource scope: the setting names a machine's installation, so a
 * folder-less window must read the same value.
 */
function executableSetting(): string | undefined {
  return vscode.workspace.getConfiguration().get<string>(EXECUTABLE_SETTING);
}

/**
 * The `swcraft` executable this window spawns: the workstation installation, or the
 * `swcraft.executable` override. It takes no workspace root, because which executable runs
 * is a property of the machine, not of the open folder.
 */
function swcraftResolution() {
  return resolutionOf(executableSetting(), hostEnvironment());
}

function resolveSwcraftExecutable(): string {
  return swcraftResolution().executable;
}

/**
 * Check Model's VS Code side: each member one existing expression, so `CheckModelFlow`
 * decides everything. *artifactPath* is the reference table, read per run.
 */
function createCheckModelHost(
  outputChannel: vscode.OutputChannel,
  collection: vscode.DiagnosticCollection,
  findingsItem: vscode.StatusBarItem,
  artifactPath: string,
): CheckModelHost<vscode.Uri> {
  return {
    resolveManifestOrNotify: () => resolveManifestOrNotify(),
    executable: () => resolveSwcraftExecutable(),
    withRunIndicator: (commandId, text, task) => withRunIndicator(commandId, text, task),
    spawnCaptured: (executable, argv, cwd) =>
      spawnCli(executable, argv, cwd, outputChannel, { echoStdout: false }),
    channelLine: (line) => outputChannel.appendLine(line),
    references: () => loadReferences(fs.readFileSync(artifactPath, { encoding: "utf8" })),
    resolveModelRoot: (manifestFile) => resolveModelRoot(manifestFile),
    realpath: (file) => fs.realpathSync(file),
    createReader: () => fsRequestReader(),
    resolveRuleLinks: (rules) => extensionLinks.resolveRuleLinks(rules),
    problemsTarget: () => problemsTarget(collection, findingsItem),
    recordCliOutcome: (commandId, label, run, detailsAt) =>
      recordCliOutcome(commandId, label, run, detailsAt),
    focusProblems: () => void vscode.commands.executeCommand(PROBLEMS_FOCUS_COMMAND),
  };
}

/**
 * Check Model and Build's `check-model` step, built by `registerCommands()` after the output
 * channel, the diagnostic collection and the findings' item, before any registration.
 */
let checkModelFlow: CheckModelFlow<vscode.Uri>;

/** An open dialog over *options*, its folder and its answer as paths: the hosts' `openDialog`. */
async function showOpenDialogPaths({
  defaultPath,
  ...options
}: OpenDialogOptions): Promise<string[] | undefined> {
  const picked = await vscode.window.showOpenDialog({
    ...options,
    defaultUri: defaultPath === undefined ? undefined : vscode.Uri.file(defaultPath),
  });
  return picked?.map((uri) => uri.fsPath);
}

/**
 * The report runs' VS Code side: each member one expression, so `ReportRuns` decides
 * everything.
 */
function createReportRunsHost(outputChannel: vscode.OutputChannel): ReportRunsHost {
  return {
    resolveManifestOrNotify: () => resolveManifestOrNotify(),
    executable: () => resolveSwcraftExecutable(),
    folderSetting: (root, setting) =>
      vscode.workspace.getConfiguration(undefined, vscode.Uri.file(root)).get<unknown>(setting),
    showChannel: () => outputChannel.show(true),
    sharedChannelLine: (line) => outputChannel.appendLine(line),
    warn: (message) => void vscode.window.showWarningMessage(message),
    withRunIndicator: (id, text, task) => withRunIndicator(id, text, task),
    spawn: (executable, argv, cwd) => spawnCli(executable, argv, cwd, outputChannel),
    recordCliOutcome: (commandId, label, run) => recordCliOutcome(commandId, label, run),
    traceSearch: () => traceSearchCommand(),
    showMarkdownPreview: async (file) => {
      await vscode.commands.executeCommand("markdown.showPreview", vscode.Uri.file(file));
    },
    refreshMarkdownPreview: async () => {
      await vscode.commands.executeCommand("markdown.preview.refresh");
    },
  };
}

/** The experiments, Change Report and Architecture Metrics, built by `registerCommands()`. */
let reportRuns: ReportRuns;

// --- The model exchange: Export Component and the two imports ------------------

/** The imports' tabs, one panel per title; the trace host's Apply report shares them. */
const importTabs = new ImportTabs(importTabPanels(createTabPanel, vscode.ViewColumn.Active));

/**
 * The model exchange's VS Code side: each member one expression, so `ExchangeFlows`
 * decides everything.
 */
function createExchangeFlowsHost(
  outputChannel: vscode.OutputChannel,
): ExchangeFlowsHost<vscode.TextDocument> {
  return {
    resolveManifestOrNotify: () => resolveManifestOrNotify(),
    executable: () => resolveSwcraftExecutable(),
    showChannel: () => outputChannel.show(true),
    sharedChannelLine: (line) => outputChannel.appendLine(line),
    channelAppend: (text) => outputChannel.append(text),
    listProbe: (executable, argv, cwd) =>
      spawnCliCapture(executable, argv, cwd, LIST_PROBE_TIMEOUT_MS),
    spawn: (executable, argv, cwd, options) =>
      spawnCli(executable, argv, cwd, outputChannel, options),
    withRunIndicator: (id, text, task) => withRunIndicator(id, text, task),
    recordCliOutcome: (commandId, label, run) => recordCliOutcome(commandId, label, run),
    inform: (message) => void vscode.window.showInformationMessage(message),
    warn: (message) => void vscode.window.showWarningMessage(message),
    showError: (message) => void vscode.window.showErrorMessage(message),
    pick: async (items, options) => vscode.window.showQuickPick(items, options),
    inputBox: async (options) => vscode.window.showInputBox(options),
    openDialog: (options) => showOpenDialogPaths(options),
    openTextDocument: async (file) => vscode.workspace.openTextDocument(vscode.Uri.file(file)),
    showTextDocument: async (document) => {
      await vscode.window.showTextDocument(document, { preview: false });
    },
    workspaceFolderValue: (root, setting) =>
      vscode.workspace.getConfiguration(undefined, vscode.Uri.file(root)).inspect<unknown>(setting)
        ?.workspaceFolderValue,
    rememberSetting: (root, setting, value) =>
      rememberWorkspaceSetting(root, setting, value, outputChannel),
    renderMarkdown: async (markdown) =>
      vscode.commands.executeCommand<unknown>("markdown.api.render", markdown),
    checkModel: async () => {
      await vscode.commands.executeCommand("swcraft.checkModel");
    },
    tabs: importTabs,
  };
}

/** Export Component and the two imports, built by `registerCommands()`. */
let exchangeFlows: ExchangeFlows<vscode.TextDocument>;

// --- Onboard Project ----------------------------------------------------------

/**
 * Onboard Project's VS Code side: each member one expression, so `OnboardProject`
 * decides everything.
 */
function createOnboardProjectHost(
  context: vscode.ExtensionContext,
  outputChannel: vscode.OutputChannel,
  mcpProvider: SwcraftMcpServerProvider,
): OnboardProjectHost {
  return {
    workspaceRoot: () => getWorkspaceRoot(),
    workspaceFolders: () =>
      (vscode.workspace.workspaceFolders ?? []).map((folder) => folder.uri.fsPath),
    openDialog: (options) => showOpenDialogPaths(options),
    pickMany: async (items, options) => vscode.window.showQuickPick(items, options),
    get uriScheme() {
      return vscode.env.uriScheme;
    },
    get extensionPath() {
      return context.extensionPath;
    },
    executable: () => resolveSwcraftExecutable(),
    showChannel: () => outputChannel.show(true),
    sharedChannelLine: (line) => outputChannel.appendLine(line),
    spawn: (executable, argv, cwd) => spawnCli(executable, argv, cwd, outputChannel),
    withRunIndicator: (id, text, task) => withRunIndicator(id, text, task),
    recordCommandStatus: (commandId, outcome) => recordCommandStatus(commandId, outcome),
    showError: (message) => void vscode.window.showErrorMessage(message),
    inform: (message) => void vscode.window.showInformationMessage(message),
    refreshMcp: () => mcpProvider.refresh(),
    armModelWatch: () => armModelWatch(),
    updateResourcesAvailable: () => void resourceView.updateAvailable(),
    checkClientSwcraft: (dir) =>
      void editorHealth.checkClientSwcraftOnPath(dir).catch(logClientSwcraftFailure),
  };
}

/** Onboard Project, built by `registerCommands()`. */
let onboardProject: OnboardProject;

/**
 * Build's VS Code side: each member one existing expression, so `BuildFlow` decides everything.
 */
function createBuildHost(outputChannel: vscode.OutputChannel): BuildHost {
  return {
    resolveManifestOrNotify: () => resolveManifestOrNotify(),
    toolchainRunning: () => toolchainRun.running(),
    recordCommandStatus: (id, outcome) => recordCommandStatus(id, outcome),
    showError: (message) => void vscode.window.showErrorMessage(message),
    showChannel: () => outputChannel.show(true),
    executable: () => resolveSwcraftExecutable(),
    now: () => Date.now(),
    withRunIndicator: (id, text, task) => withRunIndicator(id, text, task),
    queueViewsRootWrite: (task) => viewsRootWrites.run(task),
    spawn: (executable, argv, cwd) => spawnCli(executable, argv, cwd, outputChannel),
    checkModelRun: (executable, workspaceRoot, baseArgv, manifestRelPath) =>
      checkModelFlow.checkModelRun(executable, workspaceRoot, baseArgv, manifestRelPath),
    recordBuild: (root, startedAt, generations) =>
      modelChanges.tracker?.recordBuild(root, startedAt, generations),
    reloadViews: () => diagramsTab.reloadViews(),
    notifyWithHelp: (severity, message, topic) => notifyWithHelp(severity, message, topic),
    focusProblems: () => void vscode.commands.executeCommand(PROBLEMS_FOCUS_COMMAND),
    previewReport: (stdout, root) => reportRuns.previewGeneratedReport(stdout, root),
    refreshResources: (resolved) => resourceView.refreshAfterBuild(resolved),
  };
}

/** Build, built by `registerCommands()` after the output channel and Check Model's flow. */
let buildFlow: BuildFlow;

/** The Diagrams press's VS Code side: each member one existing expression. */
function createDiagramsPressHost(outputChannel: vscode.OutputChannel): DiagramsPressHost {
  return {
    resolveManifestOrNotify: () => resolveManifestOrNotify(),
    toolchainRunning: () => toolchainRun.running(),
    viewsRootBusy: () => viewsRootWrites.busy,
    artifactsOnDisk: (root) => artifactsOnDisk(root),
    tracker: () => modelChanges.tracker,
    showChannel: () => outputChannel.show(true),
    now: () => Date.now(),
    withRunIndicator: (id, text, task) => withRunIndicator(id, text, task),
    queueViewsRootWrite: (task) => viewsRootWrites.run(task),
    spawn: (executable, argv, cwd) => spawnCli(executable, argv, cwd, outputChannel),
    executable: () => resolveSwcraftExecutable(),
    recordCommandStatus: (id, outcome) => recordCommandStatus(id, outcome),
    notifyWithHelp: (severity, message, topic) => notifyWithHelp(severity, message, topic),
    inform: (message) => void vscode.window.showInformationMessage(message),
    warn: (message) => void vscode.window.showWarningMessage(message),
    refreshLenses: () => refreshDiagramLenses(),
    tab: () => diagramsTab,
    modelRoot: () => currentModelRoot(),
    references: () => navigationReferences,
    activeEditor: () => activeEditorFacts(),
    pickView: async (items, options) => vscode.window.showQuickPick(items, options),
    offerGenerate: (line) => offerGenerateDiagrams(line),
  };
}

/** The diagrams' tab's VS Code side: each member one existing expression. */
function createDiagramsTabHost(
  context: vscode.ExtensionContext,
  outputChannel: vscode.OutputChannel,
): DiagramsTabHost {
  return {
    createPanel: createTabPanel,
    columns: DIAGRAMS_TAB_COLUMNS,
    sharedChannelLine: (line) => outputChannel.appendLine(line),
    extensionPath: context.extensionPath,
    extensionVersion: extensionVersion(context),
    viewsOutOfDate: () => isOutOfDate(artifactStates(getWorkspaceRoot()).views),
    press: () => diagramsPress,
    refreshLenses: () => refreshDiagramLenses(),
    openFile: async (file, column) => {
      await vscode.commands.executeCommand("vscode.open", vscode.Uri.file(file), {
        viewColumn: column,
      });
    },
    openModelFile: (target, column) =>
      openModelFileAt(target, column, outputChannel, navigationReferences),
    modelRoot: () => currentModelRoot(),
  };
}

/** The Diagrams press and Show in Diagram, built by `registerCommands()`. */
let diagramsPress: DiagramsPress;

/** The window's diagrams' tab, built by `registerCommands()`. */
let diagramsTab: DiagramsTabPanel;

// --- The diagram lenses' refresh and the reference table -----------------------

/** Fired after every press and every tab reload: the *diagram* lenses read the index again. */
let diagramLensChanges: vscode.EventEmitter<void> | undefined;

/**
 * The reference table `registerNavigation()` loaded, for the diagrams' tab and Show in
 * Diagram; `undefined` until it registers or when it could not be read (the identity line,
 * or line 0, then).
 */
let navigationReferences: References | undefined;

/** Ask VS Code to redraw the lenses: the index may have moved. */
function refreshDiagramLenses(): void {
  diagramLensChanges?.fire();
}

// --- Test Tables: the generated tables in a read-only tab ----------------------
//
// The thin host of `testTablesTab.ts`. The tab reads the bundle the CLI wrote and writes
// nothing; a press writes the bundle (by the CLI) and, at the pick, the one setting.

/** The Test Tables press's VS Code side: each member one existing expression. */
function createTestTablesPressHost(
  outputChannel: vscode.OutputChannel,
  settings: AnnotationsSettings,
): TestTablesPressHost {
  return {
    resolveManifestOrNotify: () => resolveManifestOrNotify(),
    annotationsHost: (root, projectDir) => annotationsHostOver(settings, root, projectDir),
    executable: () => resolveSwcraftExecutable(),
    showChannel: () => outputChannel.show(true),
    withRunIndicator: (id, text, task) => withRunIndicator(id, text, task),
    spawn: (executable, argv, cwd) => spawnCli(executable, argv, cwd, outputChannel),
    recordCliOutcome: (commandId, label, run) => recordCliOutcome(commandId, label, run),
    sharedChannelLine: (line) => outputChannel.appendLine(line),
    createPanel: createTabPanel,
    activeColumn: vscode.ViewColumn.Active,
  };
}

/** The Test Tables press and its tab, built by `registerCommands()`. */
let testTablesPress: TestTablesPress;

// --- UUID help: the Assign UUIDs command, lens and the duplicate-UUID quick fix -----------

/**
 * The UUID commands' VS Code side: each member one existing expression. After a write the model
 * check runs again (`checkModelRun()`, the Problems entries); the lenses follow the written files,
 * which VS Code reloads into their open editors.
 */
function createUuidHelpHost(outputChannel: vscode.OutputChannel): UuidHelpHost {
  return {
    resolveManifestOrNotify: () => resolveManifestOrNotify(),
    resolveModelRoot: (manifestPath) => resolveModelRoot(manifestPath),
    dirtyFiles: () =>
      vscode.workspace.textDocuments
        .filter((document) => document.uri.scheme === "file" && document.isDirty)
        .map((document) => document.uri.fsPath),
    spelling: fileSystemSpelling(),
    executable: () => resolveSwcraftExecutable(),
    showChannel: () => outputChannel.show(true),
    withRunIndicator: (id, text, task) => withRunIndicator(id, text, task),
    spawn: (executable, argv, cwd) => spawnCli(executable, argv, cwd, outputChannel),
    recordCliOutcome: (commandId, label, run) => recordCliOutcome(commandId, label, run),
    inform: (message) => void vscode.window.showInformationMessage(message),
    warn: (message) => void vscode.window.showWarningMessage(message),
    confirm: async (message, button) =>
      (await vscode.window.showInformationMessage(message, { modal: true }, button)) === button,
    recheck: async (executable, workspaceRoot, manifestRelPath) => {
      await checkModelFlow.checkModelRun(
        executable,
        workspaceRoot,
        buildCliArgv("check-model", manifestRelPath),
        manifestRelPath,
      );
    },
  };
}

/** The UUID commands, built by `registerCommands()`. */
let uuidHelp: UuidHelp;

/** The extension's links' VS Code side: each member one existing expression. */
function createExtensionLinksHost(
  outputChannel: vscode.OutputChannel,
  extensionId: string,
): ExtensionLinksHost<vscode.Uri> {
  return {
    extensionId,
    workspaceRoot: () => getWorkspaceRoot(),
    executable: () => resolveSwcraftExecutable(),
    homedir: () => os.homedir(),
    helpGuide: () => helpGuide,
    modelRoot: () => currentModelRoot(),
    asExternalUri: async (address) =>
      (await vscode.env.asExternalUri(vscode.Uri.parse(address))).toString(true),
    commands: async () => vscode.commands.getCommands(true),
    executeCommand: async (command, args) => vscode.commands.executeCommand(command, ...args),
    openExternal: async (address) => vscode.env.openExternal(vscode.Uri.parse(address)),
    showError: (message) => void vscode.window.showErrorMessage(message),
    inform: (message) => void vscode.window.showInformationMessage(message),
    warn: (message) => void vscode.window.showWarningMessage(message),
    sharedChannelLine: (line) => outputChannel.appendLine(line),
    openModelFile: (target, column) =>
      openModelFileAt(target, column, outputChannel, navigationReferences),
    activeColumn: vscode.ViewColumn.Active,
    ruleLinkResolver: () => ruleLinkResolver,
  };
}

/** Open Guide, the guide's links, the model links and the rule links, built by `registerCommands()`. */
let extensionLinks: ExtensionLinks<vscode.Uri>;

// --- The health check and the agent profile notice --------------------------

/** The extension host's environment, read now. */
function hostEnvironment(): HostEnvironment {
  return {
    env: process.env,
    homedir: os.homedir(),
    platform: currentPlatform(),
    tmpdir: os.tmpdir(),
  };
}

/**
 * The health check's and the notice's VS Code side: each member one expression, so
 * `EditorHealth` decides everything.
 */
function createEditorHealthHost(
  context: vscode.ExtensionContext,
  outputChannel: vscode.OutputChannel,
): EditorHealthHost {
  return {
    environment: () => hostEnvironment(),
    executableSetting: () => executableSetting(),
    projectDir: () => swcraftProjectDir(),
    probe: (executable) => probeToolchainVersion(executable),
    get extensionPath() {
      return context.extensionPath;
    },
    get packageJSON() {
      return context.extension.packageJSON;
    },
    get vscodeVersion() {
      return vscode.version;
    },
    installedExtensions: () =>
      vscode.extensions.all.map((extension) =>
        installedExtensionOf(extension.id, extension.packageJSON),
      ),
    withRunIndicator: (id, text, task) => withRunIndicator(id, text, task),
    showChannel: () => outputChannel.show(true),
    sharedChannelLine: (line) => outputChannel.appendLine(line),
    inform: (message) => void vscode.window.showInformationMessage(message),
    warn: (message) => void vscode.window.showWarningMessage(message),
    showError: (message) => void vscode.window.showErrorMessage(message),
    ask: async (message, ...choices) => vscode.window.showInformationMessage(message, ...choices),
    noticeDismissed: () =>
      context.workspaceState.get<boolean>(AGENT_PROFILE_NOTICE_DISMISSED_KEY, false),
    rememberNoticeDismissed: async () =>
      context.workspaceState.update(AGENT_PROFILE_NOTICE_DISMISSED_KEY, true),
  };
}

/** The health check and the notice, built by `registerCommands()`. */
let editorHealth: EditorHealth;

/**
 * The folder of the SWCraft project in this window (the first workspace folder's root
 * manifest, as every project command resolves it), or `undefined` when there is none.
 */
function swcraftProjectDir(): string | undefined {
  const root = vscode.workspace.workspaceFolders?.[0]?.uri.fsPath;
  const manifest = root === undefined ? undefined : findManifest(root);
  return manifest === undefined ? undefined : path.dirname(manifest);
}

/** The check of the `swcraft` the chat clients of this window's project start; called by `activate()`. */
export function checkClientSwcraftOnPath(_context: vscode.ExtensionContext): Promise<void> {
  return editorHealth.checkClientSwcraftOnPath();
}

/** The activation-time agent profile notice; called by `activate()`. */
export function offerAgentProfile(_context: vscode.ExtensionContext): Promise<void> {
  return editorHealth.offerAgentProfile();
}

// --- The two toolchain commands ----------------------------------------------

/**
 * The toolchain commands' VS Code side: each member one expression, so `ToolchainRun`
 * decides everything.
 */
function createToolchainRunHost(
  context: vscode.ExtensionContext,
  outputChannel: vscode.OutputChannel,
  mcpProvider: SwcraftMcpServerProvider,
): ToolchainRunHost {
  return {
    environment: () => hostEnvironment(),
    executableSetting: () => executableSetting(),
    get extensionVersion() {
      return extensionVersion(context);
    },
    viewsRootBusy: () => viewsRootWrites.busy || resourceView.refreshing(),
    withRunIndicator: (id, text, task) => withRunIndicator(id, text, task),
    recordCommandStatus: (commandId, outcome) => recordCommandStatus(commandId, outcome),
    showError: (message) => void vscode.window.showErrorMessage(message),
    inform: (message) => void vscode.window.showInformationMessage(message),
    warn: (message) => void vscode.window.showWarningMessage(message),
    ask: async (message, button) => vscode.window.showInformationMessage(message, button),
    reloadWindow: () => void vscode.commands.executeCommand("workbench.action.reloadWindow"),
    pickSource: async (items, options) => vscode.window.showQuickPick(items, options),
    openDialog: (options) => showOpenDialogPaths(options),
    showChannel: () => outputChannel.show(true),
    sharedChannelLine: (line) => outputChannel.appendLine(line),
    spawnStreaming: (argv, cwd) => spawnStreaming(argv, cwd, outputChannel),
    makeTempDir: (prefix) => fs.mkdtempSync(path.join(os.tmpdir(), prefix)),
    // `force: true` suppresses ENOENT only: the retries wait out a Windows handle about to close.
    removeTree: (dir) =>
      fs.rmSync(dir, { recursive: true, force: true, maxRetries: 3, retryDelay: 100 }),
    refreshMcp: () => mcpProvider.refresh(),
    readToolchainHealth: (setting) => editorHealth.readToolchainHealth(setting),
    installedVersion: (setting) => editorHealth.installedToolchainVersion(setting),
  };
}

/** The toolchain commands, built by `registerCommands()`. */
let toolchainRun: ToolchainRun;

/**
 * Build the controllers and the two OutputChannels, and register every command of
 * `commandTable.ts`, the Pending Change Sets view's two included. Called once from
 * `activate()`.
 *
 * *mcpProvider* is `registerMcpServerProvider()`'s: the toolchain commands fire its change
 * event after a successful install.
 *
 * **Two channels, split by lifetime**: every other command finishes writing and stops, so
 * `SWCraft` reads as a transcript, while Open Guide's server logs one line per HTTP request
 * until the window closes. Do not hand the server the shared channel.
 */
export function registerCommands(
  context: vscode.ExtensionContext,
  mcpProvider: SwcraftMcpServerProvider,
): void {
  const outputChannel = vscode.window.createOutputChannel(OUTPUT_CHANNEL_NAME);
  context.subscriptions.push(outputChannel);
  reportRuns = new ReportRuns(createReportRunsHost(outputChannel));
  const exchangeHost = createExchangeFlowsHost(outputChannel);
  exchangeFlows = new ExchangeFlows(exchangeHost);
  onboardProject = new OnboardProject(
    createOnboardProjectHost(context, outputChannel, mcpProvider),
  );
  editorHealth = new EditorHealth(createEditorHealthHost(context, outputChannel));
  toolchainRun = new ToolchainRun(createToolchainRunHost(context, outputChannel, mcpProvider));
  const viewRunHost = createViewRunHost(context, outputChannel);
  resourceView = new ResourceView(viewRunHost);
  impactView = new ImpactView(viewRunHost);
  const guideChannel = vscode.window.createOutputChannel(GUIDE_OUTPUT_CHANNEL_NAME);
  context.subscriptions.push(guideChannel);
  // The SWCraft entries of the Problems panel, filled by Check Model and Build's
  // `check-model` step alone; a save runs nothing.
  const diagnostics = vscode.languages.createDiagnosticCollection(DIAGNOSTIC_SOURCE);
  context.subscriptions.push(diagnostics);
  // The findings' counts in the status bar: hidden until the first publish.
  const findingsItem = createFindingsItem(
    (id: string) => vscode.window.createStatusBarItem(id, vscode.StatusBarAlignment.Left),
    context.subscriptions,
  );
  const artifactPath = referencesArtifactPath(context);
  checkModelFlow = new CheckModelFlow(
    createCheckModelHost(outputChannel, diagnostics, findingsItem, artifactPath),
  );
  buildFlow = new BuildFlow(createBuildHost(outputChannel));

  // One guide server per window, pushed onto `context.subscriptions` because a spawned
  // child outlives the extension host: `dispose()` on deactivate is what stops it.
  const guideSession = new GuideSession(spawnGuideChild);
  context.subscriptions.push(guideSession);
  helpGuide = { session: guideSession, channel: guideChannel };

  // VS Code hands a URI of its own scheme naming this extension (a rule link, a guide
  // section link from the assistant, a model link) to this handler; `onUri` wakes the
  // extension for one.
  const extensionId = context.extension.id;
  ruleLinkResolver = new RuleLinkResolver<vscode.Uri>(
    vscode.env.uriScheme,
    ruleLinkMapper(vscode.env.uriScheme, extensionId, (link) =>
      vscode.env.asExternalUri(vscode.Uri.from(link)),
    ),
  );
  extensionLinks = new ExtensionLinks(createExtensionLinksHost(outputChannel, extensionId));
  context.subscriptions.push(
    vscode.window.registerUriHandler({ handleUri: (uri) => extensionLinks.handleUri(uri) }),
  );
  // The model exchange's host is the Test Tables' annotations settings on purpose: one settings
  // reader and one writer (testTablesTab.ts, `AnnotationsSettings`).
  testTablesPress = new TestTablesPress(createTestTablesPressHost(outputChannel, exchangeHost));
  uuidHelp = new UuidHelp(createUuidHelpHost(outputChannel));

  // The Diagrams press and the diagrams' tab, which reads its page script's hash from this
  // installed extension.
  diagramsPress = new DiagramsPress(createDiagramsPressHost(outputChannel));
  diagramsTab = new DiagramsTabPanel(createDiagramsTabHost(context, outputChannel));
  traceLinks = new TraceLinks(createTraceLinksHost(context, outputChannel));
  reviewTabs = new ReviewTabs(createReviewTabsHost());

  // The artifacts' state and the model watch whose events mark them out of date. The watch
  // is armed at activation, so a window where Diagrams was never pressed still marks the
  // ARXML; re-armed on a workspace-folder change.
  context.subscriptions.push(
    ...modelChanges.startWindow(context.workspaceState, (listener) =>
      vscode.workspace.onDidChangeWorkspaceFolders(listener),
    ),
  );

  // Every command, read off its controller when it runs (`commandTable.ts`).
  const commandControllers: CommandControllers<vscode.OutputChannel> = {
    get buildFlow() {
      return buildFlow;
    },
    get checkModelFlow() {
      return checkModelFlow;
    },
    get diagramsPress() {
      return diagramsPress;
    },
    get testTablesPress() {
      return testTablesPress;
    },
    get reportRuns() {
      return reportRuns;
    },
    get exchangeFlows() {
      return exchangeFlows;
    },
    get onboardProject() {
      return onboardProject;
    },
    get editorHealth() {
      return editorHealth;
    },
    get toolchainRun() {
      return toolchainRun;
    },
    get extensionLinks() {
      return extensionLinks;
    },
    get resourceView() {
      return resourceView;
    },
    get impactView() {
      return impactView;
    },
    get reviewTabs() {
      return reviewTabs;
    },
    get uuidHelp() {
      return uuidHelp;
    },
    get traceLinks() {
      return traceLinks;
    },
    guide: { session: guideSession, channel: guideChannel },
  };
  for (const { id, run } of commandTable(commandControllers)) {
    context.subscriptions.push(vscode.commands.registerCommand(id, run));
  }
}

/**
 * The running extension's own version, or `""` when the manifest carries none.
 *
 * Read from the *installed* manifest, never from a constant, which would be one more
 * version site to keep in step. The health check compares it with `swcraft --version`, and
 * every MCP server definition carries it (VS Code refreshes a server's tools when it
 * changes).
 */
function extensionVersion(context: vscode.ExtensionContext): string {
  return declaredVersion(context.extension.packageJSON);
}

/**
 * Publish the SWCraft MCP server to VS Code. Called once from `activate()`, and returned
 * so a later caller can fire its change event.
 *
 * Registered **during activation**: VS Code consults the providers when a chat message is
 * submitted. Every decision is `mcpProvider.ts`'s and `mcpPublication.ts`'s; this supplies the
 * open folders, the executable and the version.
 */
export function registerMcpServerProvider(
  context: vscode.ExtensionContext,
): SwcraftMcpServerProvider {
  return registerMcpPublication(context, () => {
    const resolution = swcraftResolution();
    return {
      folders: (vscode.workspace.workspaceFolders ?? []).map((folder) => folder.uri.fsPath),
      executable: resolution.executable,
      version: extensionVersion(context),
      // Read, not assumed, so `refresh()` after an install has something to change.
      toolchainPresent: resolution.exists,
    };
  });
}

// --- Activity Bar TreeView ---------------------------------------------------

/** The Activity Bar tree's VS Code side: each member one expression. */
function createActivityTreeHost(): ActivityTreeHost {
  return {
    workspaceRoot: () => getWorkspaceRoot(),
    hasManifestAt: (root) => resolveManifest(root).ok,
    statuses: () => Object.fromEntries(commandStatuses),
    running: () => runningCommands,
    artifacts: (root) => artifactStates(root),
    toolchainExecutable: () => swcraftResolution().executable,
    traceProposals: () => traceLinks?.proposals(),
    traceRootChildren: () => traceLinks?.traceRootChildren() ?? [],
    clearStatusTimers: () => clearStatusTimers(),
    now: () => new Date(),
  };
}

/**
 * Register the SWCraft Activity Bar TreeView (`swcraftView`). Called once from
 * `activate()`, after `registerCommands()`, whose commands its items invoke.
 */
export function registerTreeView(context: vscode.ExtensionContext): void {
  const provider = new SwcraftTreeDataProvider(
    new ActivityTree(createActivityTreeHost(), new SetupSectionRecord(context.workspaceState)),
  );
  treeDataProvider = provider;
  // `createTreeView`, because only a `TreeView` carries the `badge` counting the
  // out-of-date artifacts on the activity-bar icon.
  treeView = vscode.window.createTreeView(TREE_VIEW_ID, { treeDataProvider: provider });
  context.subscriptions.push(
    treeView,
    // The provider itself too: disposing the view disposes nothing the provider owns.
    provider,
  );
  modelChanges.artifactsChanged();
}

/**
 * The workspace project's `model_root`, read from its manifest now, or
 * `undefined` when there is no workspace, no manifest or no model root.
 */
function currentModelRoot(): string | undefined {
  const root = getWorkspaceRoot();
  const manifest = root === undefined ? undefined : findManifest(root);
  return manifest === undefined ? undefined : resolveModelRoot(manifest);
}

/**
 * Keep `swcraft.activeEditorIsLayerFile` in step with the active editor: `LayerFileContext`
 * decides the key, this subscribes it to editor changes and seeds it. Called once from
 * `activate()`.
 */
export function registerLayerFileContext(context: vscode.ExtensionContext): void {
  const yamlValidation = (context.extension?.packageJSON?.contributes?.yamlValidation ??
    []) as Array<{ fileMatch?: string[] }>;
  const layerFileContext = new LayerFileContext(
    {
      setContext: (key, value) => void setContextKey(key, value),
      modelRoot: () => currentModelRoot(),
    },
    yamlValidation.flatMap((entry) => entry.fileMatch ?? []),
  );
  const update = (editor: vscode.TextEditor | undefined): void =>
    layerFileContext.update(
      editor === undefined
        ? undefined
        : { scheme: editor.document.uri.scheme, file: editor.document.uri.fsPath },
    );

  context.subscriptions.push(vscode.window.onDidChangeActiveTextEditor(update));
  // `onDidChangeActiveTextEditor` does not fire for the editor already active at
  // activation, so seed the key from it.
  update(vscode.window.activeTextEditor);
}

// --- Navigation ----------------------------------------------------------------

/** The generated reference table, shipped beside the schemas (`editor_schema.py`). */
const REFERENCES_ARTIFACT = "references.json";

/**
 * Where the installed extension's reference table is: navigation loads it once when it
 * registers, and `checkModelRun()` per run.
 */
function referencesArtifactPath(context: vscode.ExtensionContext): string {
  return path.join(context.extensionPath, "schemas", REFERENCES_ARTIFACT);
}

/** Navigation's host: each member one existing expression of this module. */
function createNavigationHost(): NavigationHost<vscode.Uri> {
  return {
    workspaceRoot: () => getWorkspaceRoot(),
    modelRoot: () => currentModelRoot(),
    executable: () => resolveSwcraftExecutable(),
    spawnCaptured: (executable, argv, cwd, timeoutMs, signal) =>
      spawnCliCapture(executable, argv, cwd, timeoutMs, signal),
    inform: (message) => void vscode.window.showInformationMessage(message),
    warn: (message) => void vscode.window.showWarningMessage(message),
    findingTarget: (uri, rule, message) => findingTargets.get(findingKey(uri, rule, message)),
  };
}

/**
 * Register the navigation providers (`registerNavigationProviders()`) over the installed
 * reference table. Called **last** from `activate()`, inside a guard: it throws when
 * `schemas/references.json` is missing or malformed, and the caller turns that into one
 * warning.
 */
export function registerNavigation(context: vscode.ExtensionContext): void {
  const artifact = referencesArtifactPath(context);
  const refs = loadReferences(fs.readFileSync(artifact, { encoding: "utf8" }));
  navigationReferences = refs;
  const lensChanges = new vscode.EventEmitter<void>();
  diagramLensChanges = lensChanges;
  registerNavigationProviders(context, refs, lensChanges, createNavigationHost());
}

// --- The Trace Links tree (the trace link search's panel) -----------------------
//
// The trace tree lives in the SWCraft view under *Experiments → Trace Links* (the two mode
// nodes *Labelling* and *Review*) and in the Trace Links view: document → requirement →
// items with checkboxes, read from the proposals file the last search wrote. The state and
// flows are traceLinks.ts's, the tree and the watcher traceAdapter.ts's; this half builds the
// host they run through and registers the view; its commands are `commandTable.ts`'s.

/** The Trace Links view (`swcraftTrace`), set by `registerTraceView()`. */
let traceView: vscode.TreeView<TraceElement> | undefined;
const traceTreeChanged = new vscode.EventEmitter<TraceElement | undefined>();

/** Set the context key *key*, which `when` clauses read: the one forwarding of a key. */
function setContextKey(key: string, value: unknown): Thenable<unknown> {
  return vscode.commands.executeCommand("setContext", key, value);
}

/** The Trace Links view's VS Code side: each member one existing expression. */
function createTraceLinksHost(
  context: vscode.ExtensionContext,
  outputChannel: vscode.OutputChannel,
): TraceLinksHost {
  return {
    projectDir: () => swcraftProjectDir(),
    modelRoot: () => currentModelRoot(),
    references: () =>
      loadReferences(fs.readFileSync(referencesArtifactPath(context), { encoding: "utf8" })),
    resolveManifestOrNotify: () => resolveManifestOrNotify(),
    executable: () => resolveSwcraftExecutable(),
    workspaceState: context.workspaceState,
    setContext: (key, value) => void setContextKey(key, value),
    focusView: async (viewId) => {
      await vscode.commands.executeCommand(`${viewId}.focus`);
    },
    refreshTree: () => treeDataProvider?.refresh(),
    treeChanged: () => traceTreeChanged.fire(undefined),
    setDescription: (text) => {
      if (traceView !== undefined) {
        traceView.description = text;
      }
    },
    dirtyDocument: (file) =>
      vscode.workspace.textDocuments.some(
        (document) =>
          document.uri.scheme === "file" && sameFile(document.uri.fsPath, file) && document.isDirty,
      ),
    sameFile: (left, right) => sameFile(left, right),
    watchFile: (file, onChange) => watchTraceFile(file, onChange),
    inform: (message) => void vscode.window.showInformationMessage(message),
    warn: (message) => void vscode.window.showWarningMessage(message),
    showError: (message) => void vscode.window.showErrorMessage(message),
    ask: async (message, buttons) =>
      vscode.window.showWarningMessage(message, { modal: true }, ...buttons),
    pick: async (items, options) => vscode.window.showQuickPick(items, options),
    pickMany: async (items, options) =>
      vscode.window.showQuickPick(items, { ...options, canPickMany: true }),
    configuration: (workspaceRoot, setting) =>
      vscode.workspace.getConfiguration(undefined, vscode.Uri.file(workspaceRoot)).get(setting),
    showChannel: () => outputChannel.show(true),
    sharedChannelLine: (line) => outputChannel.appendLine(line),
    withRunIndicator: (id, text, task) => withRunIndicator(id, text, task),
    spawn: (executable, argv, cwd, options) =>
      spawnCli(executable, argv, cwd, outputChannel, options),
    listModel: (executable, workspaceRoot, manifestRelPath) =>
      exchangeFlows.listModel(executable, workspaceRoot, manifestRelPath, undefined),
    recordCliOutcome: (commandId, label, run) => recordCliOutcome(commandId, label, run),
    importTabs: () => importTabs,
    renderImportReport: (report) => exchangeFlows.renderReport(report),
    openPreviewTab: (file, line) => showPreviewTab(file, line),
    openDocument: async (file) => {
      await vscode.window.showTextDocument(vscode.Uri.file(file), { preview: false });
    },
    markdownPreview: async (file) => {
      await vscode.commands.executeCommand("markdown.showPreview", vscode.Uri.file(file));
    },
  };
}

/** The Trace Links view, built by `registerCommands()`; `deactivate()` may run before. */
let traceLinks: TraceLinks | undefined;

/**
 * Set up the Trace Links tree's state. Called from `activate()` after `registerTreeView()`.
 * The remembered proposals file and document sets are shown again, and
 * `swcraft.trace.available` follows the project's detection.
 */
export function registerTraceView(context: vscode.ExtensionContext): void {
  const links = traceLinks;
  if (links === undefined) {
    throw new Error("registerTraceView() runs after registerCommands()");
  }
  links.restoreModes();
  traceView = vscode.window.createTreeView(TRACE_VIEW_ID, {
    treeDataProvider: new TraceTreeDataProvider(links, traceTreeChanged.event),
    manageCheckboxStateManually: true,
    showCollapseAll: true,
  });
  context.subscriptions.push(
    traceView,
    traceTreeChanged,
    traceView.onDidChangeCheckboxState((event) =>
      links.traceCheckboxChanged(checkedItems(event.items)),
    ),
    vscode.workspace.onDidChangeWorkspaceFolders(links.available),
    { dispose: () => links.dispose() },
  );
  links.setTraceBusy(false);
  links.available();
  links.refreshTraceView();
}

/**
 * Write the queued edit now and cancel the timer. Every flow that hands the
 * file to the CLI or to an editor flushes first, and so does `deactivate()`.
 */
export function flushTraceWrites(): Promise<void> {
  return traceLinks?.flushTraceWrites() ?? Promise.resolve();
}

/** The trace kind of `ReportRuns.experiment`, through the report runs' host. */
async function traceSearchCommand(): Promise<void> {
  await traceLinks?.traceSearchCommand();
}

// --- The panel review: the review tab and the Pending Change Sets view --------
//
// The panel review's state and flows are reviewTabs.ts's, its tree reviewAdapter.ts's; this
// half builds the host they run through and registers the view; its two commands are
// `commandTable.ts`'s.

let reviewView: vscode.TreeView<ReviewNode> | undefined;
const reviewTreeChanged = new vscode.EventEmitter<ReviewNode | undefined>();

/** `<SWCraft home>/reviews` on this machine. */
function currentReviewsDir(): string {
  const platform = currentPlatform();
  return reviewsDir(toolchainHome(process.env, os.homedir(), platform), platform);
}

/**
 * The real paths of this window's manifests, one per workspace folder whose root holds a
 * `swcraft.yaml` (the folders `mcpProvider.ts` registers a server for). Empty when no
 * project is detected.
 */
function reviewManifestRealPaths(): string[] {
  const manifests: string[] = [];
  for (const folder of vscode.workspace.workspaceFolders ?? []) {
    const manifest = findManifest(folder.uri.fsPath);
    if (manifest === undefined) {
      continue;
    }
    try {
      manifests.push(fs.realpathSync.native(manifest));
    } catch {
      // Gone between the probe and the resolution: the next re-read decides.
    }
  }
  return manifests;
}

/** The panel review's VS Code side: each member one existing expression. */
function createReviewTabsHost(): ReviewTabsHost {
  return {
    reviewsDir: () => currentReviewsDir(),
    manifestRealPaths: () => reviewManifestRealPaths(),
    resolveManifestOrNotify: () => resolveManifestOrNotify(),
    setContext: (key, value) => void setContextKey(key, value),
    createPanel: createTabPanel,
    activeColumn: vscode.ViewColumn.Active,
    treeChanged: () => reviewTreeChanged.fire(undefined),
    setBadge: (badge) => {
      if (reviewView !== undefined) {
        reviewView.badge = badge;
      }
    },
    now: () => Date.now(),
    logError: (line) => console.error(line),
  };
}

/** The panel review's tabs and records, built by `registerCommands()`. */
let reviewTabs: ReviewTabs;

/**
 * Set up the panel review: the Pending Change Sets view and its badge, the first re-read (which
 * writes `panel.json` and so creates the reviews directory before it is watched), the watcher over
 * that directory, the re-reads (when the view becomes visible, when the window regains focus, and
 * every three seconds while a project is detected). Its two commands are registered with the
 * others, by `registerCommands()`.
 * `workspaceContains:swcraft.yaml` activates the extension, so a waiting question's tab
 * opens without the SWCraft view being shown.
 */
export function registerReviewView(context: vscode.ExtensionContext): void {
  reviewView = vscode.window.createTreeView(REVIEW_VIEW_ID, {
    treeDataProvider: new ReviewTreeDataProvider(reviewTabs, reviewTreeChanged.event),
  });
  reviewTabs.rereadReviews();
  const watcher = vscode.workspace.createFileSystemWatcher(
    new vscode.RelativePattern(vscode.Uri.file(currentReviewsDir()), `*${PENDING_SUFFIX}`),
  );
  // Each handler is wrapped: an event's argument must never reach `manifests`.
  watcher.onDidCreate(() => reviewTabs.rereadReviews());
  watcher.onDidChange(() => reviewTabs.rereadReviews());
  watcher.onDidDelete(() => reviewTabs.rereadReviews());
  // A watcher that misses an event delays a tab by seconds, never loses a question: the
  // listing is a handful of files.
  const timer = setInterval(() => {
    const manifests = reviewManifestRealPaths();
    if (manifests.length > 0) {
      reviewTabs.rereadReviews(manifests);
    }
  }, REVIEW_REREAD_MS);
  context.subscriptions.push(
    reviewView,
    reviewTreeChanged,
    watcher,
    { dispose: () => clearInterval(timer) },
    reviewView.onDidChangeVisibility((event) => {
      if (event.visible) {
        reviewTabs.rereadReviews();
      }
    }),
    vscode.window.onDidChangeWindowState((state) => {
      if (state.focused) {
        reviewTabs.rereadReviews();
      }
    }),
    vscode.workspace.onDidChangeWorkspaceFolders(() => reviewTabs.rereadReviews()),
  );
}

// --- The Resources view ------------------------------------------------------------
//
// The view's state and flows are resourceView.ts's, its tree reportViewsAdapter.ts's; this
// half builds the host they run through; its commands are `commandTable.ts`'s.

/** The active text editor's facts, captured with no decision taken; `undefined` with none. */
function activeEditorFacts(): EditorFacts | undefined {
  const editor = vscode.window.activeTextEditor;
  return editor === undefined
    ? undefined
    : {
        scheme: editor.document.uri.scheme,
        file: editor.document.uri.fsPath,
        text: () => editor.document.getText(),
        line: editor.selection.active.line,
        isDirty: editor.document.isDirty,
      };
}

/**
 * The report views' host: each member is one expression of this module, so the controllers
 * decide everything and the VS Code calls stay here.
 */
function createViewRunHost(
  context: vscode.ExtensionContext,
  outputChannel: vscode.OutputChannel,
): ImpactViewHost {
  return {
    resolveProject: () => resolveManifestOrNotify(),
    workspaceRoot: () => getWorkspaceRoot(),
    projectDetected: () => swcraftProjectDir() !== undefined,
    toolchainRunning: () => toolchainRun.running(),
    runCaptured: (commandId, argv, cwd) =>
      withRunIndicator(commandId, describeRunning(commandId), () =>
        spawnCli(resolveSwcraftExecutable(), argv, cwd, outputChannel, { echoStdout: false }),
      ),
    channelLine: (line) => outputChannel.appendLine(line),
    recordOutcome: (commandId, run) => {
      recordCliOutcome(commandId, SPAWNING_COMMAND_LABELS[commandId], run);
    },
    recordFailure: (commandId, message) =>
      recordCommandStatus(commandId, { kind: "failure", message }),
    warn: (message) => void vscode.window.showWarningMessage(message),
    inform: (message) => void vscode.window.showInformationMessage(message),
    setContext: async (key, value) => {
      await setContextKey(key, value);
    },
    focusView: async (viewId) => {
      await vscode.commands.executeCommand(`${viewId}.focus`);
    },
    openPreviewTab: (file, line) => showPreviewTab(file, line),
    previewReport: (stderr, workspaceRoot) =>
      reportRuns.previewGeneratedReport(stderr, workspaceRoot),
    references: () =>
      loadReferences(fs.readFileSync(referencesArtifactPath(context), { encoding: "utf8" })),
    modelRoot: () => currentModelRoot(),
    resolveModelRoot: (manifestPath) => resolveModelRoot(manifestPath),
    createReader: () => fsRequestReader(),
    now: () => Date.now(),
    artifactsChanged: () => modelChanges.artifactsChanged(),
    activeEditor: () => activeEditorFacts(),
  };
}

/**
 * The Resources view's controller, built by `registerCommands()` before any view registers,
 * so the model watch, Build, the toolchain refusal, Onboard and the badge always find it.
 */
let resourceView: ResourceView;

/**
 * Set up the Resources view. `swcraft.resources.available` follows the project's detection.
 * Nothing is run here: the view shows its welcome until Resource Report or a green Build
 * fills it.
 */
export function registerResourceView(context: vscode.ExtensionContext): void {
  registerReportView(context, resourceView, RESOURCES_VIEW_ID, resourceTreeItem);
}

// --- The Impact view -----------------------------------------------------------------
//
// The view's state and flows are impactView.ts's, its tree reportViewsAdapter.ts's; this
// half registers the view; its commands are `commandTable.ts`'s.

/** The Impact view's controller, built by `registerCommands()` beside the Resources view's. */
let impactView: ImpactView;

/**
 * Set up the Impact view. `swcraft.impact.available` follows the project's detection.
 * Nothing is run here: the view shows its welcome until a question is asked.
 */
export function registerImpactView(context: vscode.ExtensionContext): void {
  registerReportView(context, impactView, IMPACT_VIEW_ID, impactTreeItem);
}
