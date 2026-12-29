// The model exchange: Export Component with its name prompt, Import Component and Import
// Requirements, and the imports' tab panels. vscode-free behind `ExchangeFlowsHost`, so it runs
// under plain `node --test`; commands.ts builds the one host, each member one
// expression. The imports' tab is not the review channel: nothing here touches the SWCraft
// home's `reviews/` or a decision record.

import * as fs from "node:fs";
import {
  buildExportComponentArgv,
  buildImportComponentArgv,
  buildListArgv,
  buildRequirementsApplyArgv,
  buildRequirementsQuestionsArgv,
  buildRequirementsSummaryArgv,
  type CapturedRun,
  type ChildCapture,
  decideCliUnavailablePrompt,
  decideExportComponentPrompt,
  describeRunning,
  EXPORT_COMPONENT_PROMPT_TEXT,
  exportedArxmlPath,
  formStepOf,
  type ImportReport,
  type LayerListing,
  type NamePromptDecision,
  type NamePromptText,
  parseListJson,
  type RunOutput,
  SPAWNING_COMMAND_LABELS,
  SWC_LAYER,
  validateSwcNameInput,
  withImportReportFile,
} from "./commandCore";
import {
  IMPORT_TAB_VIEW_TYPE,
  type ImportFlowHost,
  type ImportReportRendering,
  type ImportTabs,
  type ImportTabsHost,
  importComponentFlow,
  importRequirementsFlow,
  type RequirementsImportHost,
  type RequirementsQuestionsHost,
  renderImportReport,
} from "./importTabCore";
import { isFile } from "./project";
import { newNonce } from "./reviewCore";
import { SWCRAFT_COMMAND_NAME } from "./toolchain";
import type {
  CreateTabPanel,
  InputBoxOptions,
  ListResult,
  OpenDialogOptions,
  PickItem,
  PickOptions,
  ResolvedProject,
  SpawnCliOptions,
  SpawnCliResult,
  ViewMethodReach,
} from "./viewRunHost";

/** The channel line echoing a `swcraft` run of *argv*. */
export function commandEchoLine(argv: readonly string[]): string {
  return `$ ${SWCRAFT_COMMAND_NAME} ${argv.join(" ")}`;
}

/** The channel line of a listing whose CLI *executable* could not be started. */
export function cliNotStartedLine(executable: string): string {
  return (
    `SWCraft: the CLI could not be started (${executable}) — no SWCraft command can run until ` +
    "that is fixed. Run `SWCraft: Check Editor Tooling`."
  );
}

/** The channel line of a listing that exited non-zero. */
export const LIST_UNANSWERED_LINE =
  "SWCraft: could not list the project's elements; falling back to typing the name.";

/** The channel line after a listing whose output could not be read. */
export const LIST_FALLBACK_LINE = "SWCraft: falling back to typing the name.";

/** Import Requirements' file dialog's title. */
export const REQUIREMENTS_DIALOG_TITLE = "SWCraft: select a requirements file to import";

/** Import Component's file dialog's title. */
export const COMPONENT_DIALOG_TITLE = "SWCraft: select a component ARXML to import";

/** The channel line of an export that printed no `OUTPUT` line. */
export const NO_OUTPUT_PATH_LINE =
  "SWCraft: the export printed no output path, so there is no file to open";

/** The information of an export of *name* that printed no output path. */
export function exportedNoPathMessage(name: string): string {
  return `SWCraft: exported component '${name}'; the run printed no output path (see the SWCraft output channel).`;
}

/** The channel line of an *exported* file that could not be opened, for *reason*. */
export function exportNotOpenedLine(exported: string, reason: string): string {
  return `SWCraft: the exported file ${exported} could not be opened: ${reason}`;
}

/** The information naming the file *exported* holds component *name*, when it was not opened. */
export function exportedToMessage(name: string, exported: string): string {
  return `SWCraft: exported component '${name}' to ${exported}.`;
}

/** The reason of an exported file that is gone before it could be opened. */
export const EXPORT_GONE_REASON = "the file is not on disk any more";

/** What the model exchange needs from VS Code and the window; *D* is an opened text document. */
export interface ExchangeFlowsHost<D = unknown> {
  /** The open project, or `undefined` once the refusal is shown. */
  resolveManifestOrNotify(): ResolvedProject | undefined;
  /** The `swcraft` executable to spawn. */
  executable(): string;
  /** Reveal the SWCraft output channel, keeping the editor's focus. */
  showChannel(): void;
  /** One line in the SWCraft output channel. */
  sharedChannelLine(line: string): void;
  /** *text* appended to the SWCraft output channel as it is. */
  channelAppend(text: string): void;
  /** `swcraft list`'s capture: *executable* with *argv* in *cwd*, bounded, nothing echoed. */
  listProbe(executable: string, argv: string[], cwd: string): Promise<ChildCapture>;
  /**
   * Spawn *executable* with *argv* in *cwd*, its command line and output echoed per *options*,
   * its stdin given `options.input` when set.
   */
  spawn(
    executable: string,
    argv: string[],
    cwd: string,
    options?: SpawnCliOptions,
  ): Promise<SpawnCliResult>;
  /** Run *task* under the run indicator of *commandId*, showing *text*. */
  withRunIndicator<T>(commandId: string, text: string, task: () => Promise<T>): Promise<T>;
  /** *run*'s outcome on *commandId*'s panel item; whether it succeeded. */
  recordCliOutcome(commandId: string, label: string, run: RunOutput): boolean;
  /** An information notification; not awaited. */
  inform(message: string): void;
  /** A warning notification; not awaited. */
  warn(message: string): void;
  /** An error notification; not awaited. */
  showError(message: string): void;
  /** A quick pick of one of *items*: the item picked, or `undefined` for Esc. */
  pick<T extends PickItem>(items: readonly T[], options: PickOptions): Promise<T | undefined>;
  /** An input box: the value entered, or `undefined` for Esc. */
  inputBox(options: InputBoxOptions): Promise<string | undefined>;
  /** An open dialog: the picked paths, or `undefined` when it is cancelled. */
  openDialog(options: OpenDialogOptions): Promise<string[] | undefined>;
  /** *file* opened as a text document. */
  openTextDocument(file: string): Promise<D>;
  /** *document* shown in a non-preview tab. */
  showTextDocument(document: D): Promise<void>;
  /** *setting*'s value in the workspace folder *root* alone, never the effective value. */
  workspaceFolderValue(root: string, setting: string): unknown;
  /** Write *value* into *setting* of the workspace folder *root* (the one setting writer). */
  rememberSetting(root: string, setting: string, value: string | undefined): Promise<void>;
  /** *markdown* rendered by VS Code's built-in Markdown extension. */
  renderMarkdown(markdown: string): Promise<unknown>;
  /** Run `SWCraft: Check Model`. */
  checkModel(): Promise<void>;
  /** Run `SWCraft: Link Requirements`: the requirements import's done page offers it. */
  linkRequirements(): Promise<void>;
  /** The imports' tabs, which the links' write to the model shares. */
  readonly tabs: ImportTabs;
}

/** What each public method of {@link ExchangeFlows} reaches through its host. */
export const EXCHANGE_FLOWS_REACH: Readonly<Record<keyof ExchangeFlows, ViewMethodReach>> = {
  exportComponent: { spawns: true, needsProject: true, showsIndicator: true },
  importRequirements: { spawns: true, needsProject: true, showsIndicator: true },
  importComponent: { spawns: true, needsProject: true, showsIndicator: true },
  listModel: { spawns: true, needsProject: false, showsIndicator: false },
  renderReport: { spawns: false, needsProject: false, showsIndicator: false },
};

/**
 * The imports' tab panels over *createPanel*: the review tab's webview options, kept while the tab
 * is hidden (a form page's renders are posted to its script, which a reload would lose), one panel
 * per title opened in *activeColumn* with the focus, a fresh nonce per page.
 */
export function importTabPanels(createPanel: CreateTabPanel, activeColumn: number): ImportTabsHost {
  return {
    openPanel(title, events) {
      const panel = createPanel(
        IMPORT_TAB_VIEW_TYPE,
        title,
        { viewColumn: activeColumn, preserveFocus: false },
        { enableScripts: true, localResourceRoots: [], retainContextWhenHidden: true },
      );
      panel.webview.onDidReceiveMessage(events.message);
      panel.onDidDispose(events.disposed);
      return {
        setHtml: (html) => {
          panel.webview.html = html;
        },
        postMessage: (message) => {
          void panel.webview.postMessage(message);
        },
        reveal: () => panel.reveal(undefined, false),
        dispose: () => panel.dispose(),
      };
    },
    nonce: newNonce,
  };
}

/**
 * A run of the requirements import's form that writes nothing (`--questions`, `--dry-run
 * --summary`), with *input*, the draft, on its stdin when given. **Quiet:** it reveals no output
 * channel, runs under no indicator, adds no report file, keeps its stdout out of the channel and
 * records nothing on the panel's item, since the form runs one per change of an answer. The
 * command line and the stderr still reach the channel, unrevealed, so a refusal stays readable
 * there; the run's page is what shows that it is busy.
 */
export function quietRun(
  host: Pick<ExchangeFlowsHost, "spawn">,
  executable: string,
  cwd: string,
  argv: string[],
  input?: string,
): Promise<SpawnCliResult> {
  return host.spawn(executable, argv, cwd, { echoStdout: false, input });
}

/**
 * The requirements import's survey run over the project *manifestRelPath* in *workspaceRoot*:
 * `--questions` ({@link buildRequirementsQuestionsArgv}) as a {@link quietRun}, the draft on stdin
 * when given and the source answer in the argv.
 */
export function requirementsSurveyRun(
  host: Pick<ExchangeFlowsHost, "spawn">,
  executable: string,
  workspaceRoot: string,
  manifestRelPath: string,
): RequirementsQuestionsHost["survey"] {
  return (file, run) =>
    quietRun(
      host,
      executable,
      workspaceRoot,
      buildRequirementsQuestionsArgv(manifestRelPath, file, {
        draft: run.draft !== undefined,
        source: run.source,
      }),
      run.draft,
    );
}

/**
 * The requirements import's summary run over the project *manifestRelPath* in *workspaceRoot*:
 * `--dry-run --summary` ({@link buildRequirementsSummaryArgv}) as a {@link quietRun}, the draft on
 * stdin when given, the source answer and `--baseline` in the argv.
 */
export function requirementsSummaryRun(
  host: Pick<ExchangeFlowsHost, "spawn">,
  executable: string,
  workspaceRoot: string,
  manifestRelPath: string,
): RequirementsImportHost["summary"] {
  return (file, run) =>
    quietRun(
      host,
      executable,
      workspaceRoot,
      buildRequirementsSummaryArgv(manifestRelPath, file, {
        draft: run.draft !== undefined,
        source: run.source,
        baseline: run.baseline,
      }),
      run.draft,
    );
}

/**
 * Turn a `ListResult` into the prompt decision for it. `unavailable` never reaches
 * *decide*: "the CLI could not be started" is not a fact about the model.
 */
export function namePromptDecision(
  result: ListResult,
  decide: (listings: LayerListing[] | undefined) => NamePromptDecision,
  executable: string,
): NamePromptDecision {
  if (result.kind === "unavailable") {
    return decideCliUnavailablePrompt(executable);
  }
  return decide(result.kind === "listed" ? result.listings : undefined);
}

/**
 * The model exchange of one window. Every public method is an arrow-function field, so a
 * method taken off the instance keeps it.
 */
export class ExchangeFlows<D = unknown> {
  constructor(private readonly host: ExchangeFlowsHost<D>) {}

  /**
   * `SWCraft: Export Component`: choose a SWC, then spawn `swcraft generate arxml --component
   * <name>`. The CLI computes the output path (`<dist_root>/components/<name>.arxml`,
   * `<name>~N.arxml` for a case-only twin) and prints it on an `OUTPUT <path>` line.
   *
   * On success the exported ARXML opens in a non-preview tab; when no path was printed, the
   * file is not on disk or the editor cannot open it, an information notification names the
   * path instead, plus one channel line with the reason. The recorded outcome is the exit
   * code in every case.
   *
   * The picker's names come from `swcraft list swc --format json`, never from a walk of the
   * model: the extension reads no model file here. When the listing fails the prompt falls
   * back to free text, and an unknown name surfaces as the CLI's non-zero exit.
   */
  readonly exportComponent = async (): Promise<void> => {
    const resolved = this.host.resolveManifestOrNotify();
    if (resolved === undefined) {
      return;
    }
    const { workspaceRoot, manifestRelPath } = resolved;

    const executable = this.host.executable();

    const swcName = await this.promptForSwcName(executable, workspaceRoot, manifestRelPath);
    if (swcName === undefined) {
      // Cancelled, or a project with no SWCs (which said so): no status, nothing spawned.
      // showInputBox never accepts a value while validateInput returns an error.
      return;
    }

    const commandId = "swcraft.exportComponent";
    const argv = buildExportComponentArgv(manifestRelPath, swcName);
    this.host.showChannel();

    const run = await this.host.withRunIndicator(commandId, describeRunning(commandId), () =>
      this.host.spawn(executable, argv, workspaceRoot),
    );

    if (!this.host.recordCliOutcome(commandId, "Export Component", run)) {
      return;
    }
    // The export lands under dist/ at a path the user may not know, so show the file. Nothing
    // below changes the recorded outcome.
    const name = swcName.trim();
    const exported = exportedArxmlPath(run.stdout, workspaceRoot);
    if (exported === undefined) {
      this.host.sharedChannelLine(NO_OUTPUT_PATH_LINE);
      this.host.inform(exportedNoPathMessage(name));
      return;
    }
    const notOpened = (reason: string): void => {
      this.host.sharedChannelLine(exportNotOpenedLine(exported, reason));
      this.host.inform(exportedToMessage(name, exported));
    };
    if (!isFile(exported)) {
      notOpened(EXPORT_GONE_REASON);
      return;
    }
    try {
      const document = await this.host.openTextDocument(exported);
      await this.host.showTextDocument(document);
    } catch (error) {
      notOpened(error instanceof Error ? error.message : String(error));
    }
  };

  /**
   * `SWCraft: Import Requirements`: pick a requirements file, then the form in the *Import
   * Requirements* tab (importTabCore.ts' `importRequirementsFlow`): the survey and the summary
   * as quiet runs, and on **Import** the applied run with its indicator and report file, held to
   * the summary's digest by `--expect-plan`, the draft on its stdin. The applied run writes to
   * the channel as every import does but reveals it only when it fails: a success ends in the
   * done page, and exits `3` and `4` are steps of the form, back to the questions or the summary.
   *
   * Every judgement is the CLI's, the answers included; the extension reads no model file, no
   * needs file and writes no setting. The project and executable are resolved once. A second start
   * while the applied run is busy is refused. The applied run is a run over the model as it is
   * then, never a replay of the summary: a plan that moved meanwhile is refused (exit `4`).
   */
  readonly importRequirements = async (): Promise<void> => {
    const resolved = this.host.resolveManifestOrNotify();
    if (resolved === undefined) {
      return;
    }
    const { workspaceRoot, manifestRelPath } = resolved;
    const executable = this.host.executable();
    const commandId = "swcraft.importRequirements";
    await importRequirementsFlow({
      ...this.importFlowHost(commandId, executable, workspaceRoot, {
        filters: { JSON: ["json"] },
        title: REQUIREMENTS_DIALOG_TITLE,
      }),
      survey: requirementsSurveyRun(this.host, executable, workspaceRoot, manifestRelPath),
      summary: requirementsSummaryRun(this.host, executable, workspaceRoot, manifestRelPath),
      apply: (file, run) =>
        this.importRun(
          commandId,
          executable,
          workspaceRoot,
          (report) =>
            buildRequirementsApplyArgv(manifestRelPath, file, {
              draft: run.draft !== undefined,
              source: run.source,
              baseline: run.baseline,
              expectPlan: run.expectPlan,
              report,
            }),
          { input: run.draft, revealAfter: failedApply },
        ),
      linkRequirements: () => this.host.linkRequirements(),
    });
  };

  /**
   * `SWCraft: Import Component`: pick a component ARXML, run `swcraft import component
   * --dry-run` over it, show its report in the import tab with **Write** and **Cancel**, and
   * apply the import (the last dry run's argv without `--dry-run`) only on the apply button.
   * An exit 3 offers **Show Update**, which runs the `--dry-run --update` preview into the
   * same tab.
   *
   * What is written, kept and refused is the CLI's; the extension reads no model file. The
   * tab's buttons are disabled while a run it started is busy, and a second start is refused.
   * It does not save open editors, remember a file, wait for a Build or Check Model, pass
   * `--replace-access-lists`, or run `check-model` itself (only the tab's button does).
   */
  readonly importComponent = async (): Promise<void> => {
    const resolved = this.host.resolveManifestOrNotify();
    if (resolved === undefined) {
      return;
    }
    const { workspaceRoot, manifestRelPath } = resolved;
    const executable = this.host.executable();
    const commandId = "swcraft.importComponent";
    await importComponentFlow(
      this.importFlowHost(commandId, executable, workspaceRoot, {
        filters: { ARXML: ["arxml"] },
        title: COMPONENT_DIALOG_TITLE,
      }),
      (file, options) =>
        this.importRun(commandId, executable, workspaceRoot, (report) =>
          buildImportComponentArgv(manifestRelPath, file, { ...options, report }),
        ),
    );
  };

  /**
   * Run `swcraft list [layer] --format json` for the detected project and parse it. *layer*
   * omitted lists every layer.
   */
  readonly listModel = async (
    executable: string,
    workspaceRoot: string,
    manifestRelPath: string,
    layer: string | undefined,
  ): Promise<ListResult> => {
    const argv = buildListArgv(manifestRelPath, layer);
    // Bounded because it runs behind a picker; longer than the version probe because it reads
    // the whole model.
    const result = await this.host.listProbe(executable, argv, workspaceRoot);
    if (result.spawnFailed) {
      this.host.sharedChannelLine(commandEchoLine(argv));
      this.host.channelAppend(result.stderr);
      this.host.sharedChannelLine(cliNotStartedLine(executable));
      return { kind: "unavailable" };
    }
    if (result.exitCode !== 0) {
      this.host.sharedChannelLine(commandEchoLine(argv));
      this.host.channelAppend(result.stderr);
      this.host.sharedChannelLine(LIST_UNANSWERED_LINE);
      return { kind: "unanswered" };
    }
    try {
      return { kind: "listed", listings: parseListJson(result.stdout) };
    } catch (error) {
      const detail = error instanceof Error ? error.message : String(error);
      this.host.sharedChannelLine(commandEchoLine(argv));
      this.host.sharedChannelLine(`SWCraft: ${detail}`);
      this.host.sharedChannelLine(LIST_FALLBACK_LINE);
      return { kind: "unanswered" };
    }
  };

  /**
   * *report* rendered for its tab through the built-in Markdown extension's
   * `markdown.api.render`. With that extension disabled the call rejects and the tab shows
   * the plain-text fallback. Rendered once per report.
   */
  readonly renderReport = (report: ImportReport): Promise<ImportReportRendering> => {
    return renderImportReport(report, (markdown) => this.host.renderMarkdown(markdown));
  };

  /**
   * Raise the prompt a `NamePromptDecision` asks for, and return the chosen element name, or
   * `undefined` for every "do not run the command" outcome (Esc, or nothing to choose).
   * *Which* prompt to raise is `decideExportComponentPrompt()`'s.
   */
  private async runNamePrompt(
    decision: NamePromptDecision,
    text: NamePromptText,
    validateInput: (value: string) => string | undefined,
  ): Promise<string | undefined> {
    if (decision.kind !== "pick" && decision.note !== undefined) {
      // Logged, never shown: the fallback is visible in the log without hijacking the panel.
      this.host.sharedChannelLine(decision.note);
    }
    if (decision.kind === "inform") {
      // `severity` is the decision's: "no SWCs yet" and "the CLI could not be started" both
      // cancel, and only the second is something wrong.
      if (decision.severity === "warning") {
        this.host.warn(decision.message);
      } else {
        this.host.inform(decision.message);
      }
      return undefined;
    }
    if (decision.kind === "pick") {
      // Esc resolves to undefined, which cancels the command; it never runs with no name.
      const picked = await this.host.pick(decision.items, {
        title: text.title,
        placeHolder: text.pickPlaceHolder,
        matchOnDescription: true,
      });
      return picked?.label;
    }
    return await this.host.inputBox({
      title: text.title,
      prompt: text.inputPrompt,
      placeHolder: text.inputPlaceHolder,
      validateInput,
    });
  }

  /**
   * Ask for the SWC to export: a QuickPick of the project's components when
   * `swcraft list` could name them, an actionable message when it answered that
   * there are none, and the free-text prompt when it could not answer at all.
   */
  private async promptForSwcName(
    executable: string,
    workspaceRoot: string,
    manifestRelPath: string,
  ): Promise<string | undefined> {
    const result = await this.listModel(executable, workspaceRoot, manifestRelPath, SWC_LAYER);
    return await this.runNamePrompt(
      namePromptDecision(result, decideExportComponentPrompt, executable),
      EXPORT_COMPONENT_PROMPT_TEXT,
      validateSwcNameInput,
    );
  }

  /**
   * One import's flow host. A refusal is an error notification and records no outcome, since
   * the import that holds the item is still running.
   */
  private importFlowHost(
    commandId: string,
    executable: string,
    workspaceRoot: string,
    dialog: { filters: Record<string, string[]>; title: string },
  ): ImportFlowHost {
    const label = SPAWNING_COMMAND_LABELS[commandId];
    return {
      tabs: this.host.tabs,
      label,
      executable,
      pickFile: () =>
        this.pickOneFile({
          defaultPath: workspaceRoot,
          filters: dialog.filters,
          openLabel: "Import this file",
          title: dialog.title,
        }),
      render: this.renderReport,
      record: (run) => {
        this.host.recordCliOutcome(commandId, label, run);
      },
      checkModel: () => this.host.checkModel(),
      refuse: (message) => {
        this.host.showError(message);
      },
    };
  }

  /** An open dialog for one file over *options*: its path, or `undefined` when cancelled. */
  private async pickOneFile(
    options: Pick<OpenDialogOptions, "defaultPath" | "filters" | "openLabel" | "title">,
  ): Promise<string | undefined> {
    const picked = await this.host.openDialog({
      canSelectFiles: true,
      canSelectFolders: false,
      canSelectMany: false,
      ...options,
    });
    return picked === undefined || picked.length === 0 ? undefined : picked[0];
  }

  /**
   * One import run of *commandId* inside an indicator of its own, stdout kept out of the
   * channel, `options.input` on its stdin when given, its Markdown report written into a
   * temporary file `withImportReportFile()` reads and removes.
   *
   * The command line, the stderr and the report file's log lines reach the channel either way.
   * The channel is shown before the run, the component import's; with `options.revealAfter`, after
   * it and only when that says so of the run (the requirements import's applied run passes
   * {@link failedApply}).
   */
  private async importRun(
    commandId: string,
    executable: string,
    workspaceRoot: string,
    argv: (report: string | undefined) => string[],
    options: { input?: string; revealAfter?: (run: CapturedRun) => boolean } = {},
  ): Promise<CapturedRun> {
    const { input, revealAfter } = options;
    if (revealAfter === undefined) {
      this.host.showChannel();
    }
    const run = await this.host.withRunIndicator(commandId, describeRunning(commandId), () =>
      withImportReportFile(
        workspaceRoot,
        (report) =>
          this.host.spawn(executable, argv(report), workspaceRoot, { echoStdout: false, input }),
        fs,
        { log: (line) => this.host.sharedChannelLine(line) },
      ),
    );
    if (revealAfter?.(run)) {
      this.host.showChannel();
    }
    return run;
  }
}

/**
 * Whether the requirements import's applied *run* failed: it did not start, or it exited with
 * neither `0` nor one of the two exits the form carries on from (questions open, the plan moved).
 */
export function failedApply(run: ChildCapture): boolean {
  return run.spawnFailed || (run.exitCode !== 0 && formStepOf(run) === undefined);
}
