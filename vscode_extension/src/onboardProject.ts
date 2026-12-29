// Onboard Project: the folder dialog and its refusal, the chat clients' pick, the preflight,
// `swcraft init`, the client files and the companion settings, then the closing lines.
// vscode-free behind `OnboardProjectHost`, so it runs under plain `node --test`; commands.ts
// builds the one host, each member one expression.

import * as fs from "node:fs";
import * as path from "node:path";
import {
  CLIENT_PICK_TITLE,
  type ClientPickItem,
  type ClientTable,
  chosenClients,
  clientFilesFor,
  clientLabelsFor,
  clientPickItems,
  companionApplies,
  conflictWarnings,
  loadClientTable,
  NO_CLIENT_CHOSEN_MESSAGE,
} from "./agentClients";
import {
  clientTableUnreadableMessage,
  describeRunning,
  mapExitCodeToOutcome,
  mapPreflightResult,
  ONBOARD_PROJECT_COMMAND,
  onboardingApplyFailedMessage,
  outcomeMessage,
  planOnboardingSteps,
  preflightNotFoundMessage,
} from "./commandCore";
import {
  applyCompanionSettings,
  applyOnboardingPlan,
  type CompanionChoice,
  type CompanionOutcome,
  codexHookOutsideGitMessage,
  companionProfileFor,
  entryExists,
  keptCompanionMessage,
  type OnboardingPlan,
  onboardedMessages,
  onboardingRefusal,
  planOnboarding,
  writtenFiles,
} from "./onboarding";
import { MANIFEST_FILENAME } from "./project";
import type { CommandOutcome } from "./treeView";
import type { OpenDialogOptions, SpawnCliResult, ViewMethodReach } from "./viewRunHost";

/**
 * Absolute path to `dist/onboarding-assets/` of the install at *extensionPath* (copied there by
 * `esbuild.mjs`); a `.vsix` install's path is only known at runtime.
 */
export function onboardingAssetsDir(extensionPath: string): string {
  return path.join(extensionPath, "dist", "onboarding-assets");
}

/** The client whose hook a session started in a subfolder needs a git repository for (`codexHookOutsideGitMessage()`). */
const CODEX_CLIENT = "codex";

/** The channel line that starts the onboarding of *targetDir*. */
export function onboardingLine(targetDir: string): string {
  return `SWCraft: onboarding ${targetDir}`;
}

/** The error of a failed `swcraft init` that `outcomeMessage()` gives no sentence for. */
const INIT_FAILED_MESSAGE = "SWCraft: onboarding failed during swcraft init.";

/** The folder dialog's title. */
export const ONBOARD_DIALOG_TITLE = "SWCraft: select a project folder to onboard";

/** The folder dialog's open button. */
export const ONBOARD_DIALOG_OPEN_LABEL = "Onboard this folder";

/** What Onboard Project needs from VS Code and the window. */
export interface OnboardProjectHost {
  /** The first workspace folder's path, if a folder is open. */
  workspaceRoot(): string | undefined;
  /** Every workspace folder's path. */
  workspaceFolders(): string[];
  /** An open dialog: the picked paths, or `undefined` when it is cancelled. */
  openDialog(options: OpenDialogOptions): Promise<string[] | undefined>;
  /** A multi-select quick pick of *items*: the items picked, or `undefined` for Esc. */
  pickMany(
    items: ClientPickItem[],
    options: { canPickMany: true; title: string },
  ): Promise<ClientPickItem[] | undefined>;
  /** The running host's URI scheme (`vscode.env.uriScheme`). */
  readonly uriScheme: string;
  /** The running install's directory. */
  readonly extensionPath: string;
  /** The `swcraft` executable to spawn. */
  executable(): string;
  /** Reveal the SWCraft output channel, keeping the editor's focus. */
  showChannel(): void;
  /** One line in the SWCraft output channel. */
  sharedChannelLine(line: string): void;
  /** Spawn *executable* with *argv* in *cwd*, its command line and output echoed. */
  spawn(executable: string, argv: string[], cwd: string): Promise<SpawnCliResult>;
  /** Run *task* under the run indicator of *commandId*, showing *text*. */
  withRunIndicator<T>(commandId: string, text: string, task: () => Promise<T>): Promise<T>;
  /** *commandId*'s status on its panel item. */
  recordCommandStatus(commandId: string, outcome: CommandOutcome): void;
  /** An error notification; not awaited. */
  showError(message: string): void;
  /** An information notification; not awaited. */
  inform(message: string): void;
  /** Fire the MCP provider's change event, so VS Code asks for the definitions again. */
  refreshMcp(): void;
  /** Re-arm the model watch of the open folder. */
  armModelWatch(): void;
  /** Re-read whether the Resources view applies; not awaited. */
  updateResourcesAvailable(): void;
  /** Check the `swcraft` the chat clients of *dir* start; not awaited, a failure logged. */
  checkClientSwcraft(dir: string): void;
}

/** What each public method of {@link OnboardProject} reaches through its host. */
export const ONBOARD_PROJECT_REACH: Readonly<Record<keyof OnboardProject, ViewMethodReach>> = {
  run: { spawns: true, needsProject: false, showsIndicator: true },
};

/**
 * Onboard Project of one window. Its public method is an arrow-function field, so it keeps its
 * instance when taken off it.
 */
export class OnboardProject {
  constructor(private readonly host: OnboardProjectHost) {}

  /** `swcraft.onboardProject`, *SWCraft: Onboard Project*. */
  readonly run = async (): Promise<void> => {
    // The picker opens on the first workspace folder, the one `resolveManifest` reads.
    const workspaceRoot = this.host.workspaceRoot();
    const picked = await this.host.openDialog({
      canSelectFiles: false,
      canSelectFolders: true,
      canSelectMany: false,
      defaultPath: workspaceRoot,
      openLabel: ONBOARD_DIALOG_OPEN_LABEL,
      title: ONBOARD_DIALOG_TITLE,
    });
    if (picked === undefined || picked.length === 0) {
      return;
    }
    const targetDir = picked[0];
    // A folder a parent's manifest covers, or one that holds a project below it, is refused:
    // onboarding never makes a nested project.
    const workspaceFolders = this.host.workspaceFolders();
    const refusal = onboardingRefusal(targetDir, workspaceFolders);
    if (refusal !== undefined) {
      this.fail(refusal);
      return;
    }
    // Which chat clients to set up: the row whose `preselectInHosts` names this host's
    // `uriScheme` is pre-picked, else the table's default. A cancelled or empty pick writes
    // nothing.
    let table: ClientTable;
    try {
      table = loadClientTable(onboardingAssetsDir(this.host.extensionPath));
    } catch (error) {
      this.fail(clientTableUnreadableMessage(error));
      return;
    }
    const pickedClients = await this.host.pickMany(clientPickItems(table, this.host.uriScheme), {
      canPickMany: true,
      title: CLIENT_PICK_TITLE,
    });
    const chosen = chosenClients(pickedClients);
    if (chosen === undefined) {
      if (pickedClients !== undefined) {
        this.host.inform(NO_CLIENT_CHOSEN_MESSAGE);
      }
      return;
    }
    await this.host.withRunIndicator(
      ONBOARD_PROJECT_COMMAND,
      describeRunning(ONBOARD_PROJECT_COMMAND),
      () => this.runOnboarding(targetDir, table, chosen),
    );
  };

  /**
   * A failed onboarding: *message* in the channel (not for a failed `swcraft init`, whose output
   * is already there), as the failure status, and as one error.
   */
  private fail(message: string, { channelLine = true }: { channelLine?: boolean } = {}): void {
    if (channelLine) {
      this.host.sharedChannelLine(message);
    }
    this.host.recordCommandStatus(ONBOARD_PROJECT_COMMAND, { kind: "failure", message });
    this.host.showError(message);
  }

  /** `run`'s body once a folder and the clients have been chosen: the part that spawns. */
  private async runOnboarding(
    targetDir: string,
    table: ClientTable,
    chosen: readonly string[],
  ): Promise<void> {
    // The machine's installation: the folder being onboarded does not choose the executable.
    const executable = this.host.executable();
    this.host.showChannel();
    this.host.sharedChannelLine(onboardingLine(targetDir));

    const hasExistingManifest = fs.existsSync(path.join(targetDir, MANIFEST_FILENAME));
    const steps = planOnboardingSteps(targetDir, hasExistingManifest);

    // Preflight: confirm the executable is there and runs before writing anything; a
    // `.vsix`-only install does not guarantee it.
    const preflightResult = await this.host.spawn(executable, steps.preflightArgv, targetDir);
    const preflightOutcome = mapPreflightResult(
      preflightResult.exitCode,
      preflightResult.spawnFailed,
    );
    if (preflightOutcome.kind === "cli-not-found") {
      this.fail(preflightNotFoundMessage(executable));
      return;
    }

    // Read before `swcraft init`, which writes `.vscode/settings.json` itself: that file is
    // then completed with the companion keys rather than kept.
    const companionAbsentBeforeInit =
      steps.initArgv !== undefined &&
      !entryExists(path.join(targetDir, ...table.copilotCompanionSettings.file.split("/")));

    // `swcraft init` only for a target with no `swcraft.yaml` yet.
    if (steps.initArgv !== undefined) {
      const initResult = await this.host.spawn(executable, steps.initArgv, targetDir);
      const initOutcome = mapExitCodeToOutcome(initResult.exitCode);
      if (initOutcome.kind !== "success") {
        this.fail(
          outcomeMessage("Onboard Project (swcraft init)", initOutcome) ?? INIT_FAILED_MESSAGE,
          { channelLine: false },
        );
        return;
      }
    }

    const files = clientFilesFor(table, chosen);
    let plan: OnboardingPlan;
    let kept: string[];
    let companion: CompanionOutcome | undefined;
    let profile: CompanionChoice | undefined;
    try {
      // Asset copies only: the chosen clients' files (a file that is not SWCraft's, or behind
      // a symbolic link, is kept and named), then the companion settings file when absent.
      // Read after `swcraft init`, which may write `AGENTS.md` and the settings file.
      profile = companionProfileFor(targetDir, table, chosen, files);
      plan = planOnboarding(
        targetDir,
        files,
        profile?.kind === "companion" ? profile.profile : undefined,
      );
      kept = applyOnboardingPlan(plan, onboardingAssetsDir(this.host.extensionPath));
      companion = companionApplies(table, chosen)
        ? applyCompanionSettings(
            targetDir,
            table.copilotCompanionSettings,
            companionAbsentBeforeInit,
          )
        : undefined;
    } catch (error) {
      this.fail(onboardingApplyFailedMessage(error));
      return;
    }

    this.host.recordCommandStatus(ONBOARD_PROJECT_COMMAND, { kind: "success" });
    // The folder just gained a `swcraft.yaml`, which may turn "no server" into "one server";
    // nothing else would make VS Code ask again.
    this.host.refreshMcp();
    // A folder with no manifest watched nothing, and gaining one is no folder change.
    this.host.armModelWatch();
    this.host.updateResourcesAvailable();
    // The closing lines: the clients, what was written, each kept file with what to add by
    // hand, the table's clash warnings, and a line when the Codex hook lands outside a git
    // repository (its host then runs it for no session started in a subfolder).
    const codexHook = table.clients.find((client) => client.name === CODEX_CLIENT)?.hook ?? null;
    const closing = onboardedMessages(
      targetDir,
      {
        clientLabels: clientLabelsFor(table, chosen),
        written: [
          ...writtenFiles(plan, kept),
          ...(companion?.kind === "written" ? [table.copilotCompanionSettings.file] : []),
        ],
        kept,
        companionKept:
          companion?.kind === "kept"
            ? keptCompanionMessage(
                targetDir,
                table.copilotCompanionSettings,
                companion.destPath,
                profile?.kind === "full" ? profile.reason : undefined,
              )
            : undefined,
        fullProfile: profile?.kind === "full" ? profile.reason : undefined,
        warnings: conflictWarnings(table, chosen),
        outsideGit:
          codexHook !== null && files.includes(codexHook)
            ? codexHookOutsideGitMessage(targetDir)
            : undefined,
      },
      table,
    );
    for (const line of closing) {
      this.host.sharedChannelLine(line);
    }
    this.host.inform(closing.join(" "));
    // The client files may have just been written: check the `swcraft` their chats start.
    this.host.checkClientSwcraft(targetDir);
  }
}
