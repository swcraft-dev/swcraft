// The health check and the agent profile notice: Check Editor Tooling's report, the toolchain and
// model-guard readings, the check of the `swcraft` the chat clients start, and the activation
// notice. vscode-free behind `EditorHealthHost`, so it runs under plain `node --test`;
// commands.ts builds the one host, each member one expression.

import * as fs from "node:fs";
import * as path from "node:path";
import {
  type ClientTable,
  clientInUse,
  clientNamed,
  clientsSetUp,
  loadClientTable,
} from "./agentClients";
import {
  checkClientSwcraft,
  clientSwcraftTrigger,
  clientSwcraftWarning,
  presentClientServerFiles,
} from "./clientSwcraft";
import { describeRunning } from "./commandCore";
import {
  buildHealthReport,
  checkAgentProfile,
  checkBundledSchemas,
  checkModelGuard,
  checkToolchain,
  copilotNotUsed,
  countProblems,
  declaredSchemaFiles,
  type HealthInput,
  type InstalledExtension,
  NOT_VALIDATION_EVIDENCE,
  probeOncePerPath,
  type ResourceHealth,
  summaryLine,
  type VersionProbe,
} from "./healthCheck";
import {
  ADD_AGENT_PROFILE_CHOICE,
  AGENT_ASSET_NAME,
  AGENT_PROFILE_NOTICE,
  AGENT_PROFILE_NOTICE_CLIENT,
  agentProfileNoticeAction,
  agentProfilePath,
  applyAgentProfilePlan,
  companionProfileFor,
  DISMISS_AGENT_PROFILE_CHOICE,
  entryExists,
  HOOK_ASSET_NAME,
  hookPath,
  planAgentProfileNotice,
  shouldOfferAgentProfile,
} from "./onboarding";
import { onboardingAssetsDir } from "./onboardProject";
import { readBytesOrUndefined } from "./project";
import {
  type Platform,
  parseSwcraftVersion,
  resolveBareCommand,
  resolveOnPath,
  resolveSwcraft,
  SWCRAFT_COMMAND_NAME,
  type SwcraftResolution,
} from "./toolchain";
import type { HostEnvironment, ViewMethodReach } from "./viewRunHost";

/**
 * The `swcraft` executable for *setting* (the `swcraft.executable` value, or `undefined` for the
 * installation) in *environment*: the one call of `resolveSwcraft()` outside `toolchain.ts`.
 */
export function resolutionOf(
  setting: string | undefined,
  environment: HostEnvironment,
): SwcraftResolution {
  return resolveSwcraft(
    setting,
    environment.env,
    environment.homedir,
    environment.platform,
    fs.existsSync,
  );
}

/** The fields of an extension's `package.json` the health check reads; VS Code hands it over untyped. */
export interface ExtensionManifest {
  version?: unknown;
  engines?: { vscode?: unknown };
  extensionPack?: unknown;
  contributes?: { yamlValidation?: unknown };
}

/** The pack *manifest* declares (`extensionPack`), or none when it declares no array. */
export function declaredPack(manifest: ExtensionManifest | undefined): string[] {
  return Array.isArray(manifest?.extensionPack) ? (manifest.extensionPack as string[]) : [];
}

/** *manifest*'s `contributes.yamlValidation`, unread, for `declaredSchemaFiles()`. */
export function declaredSchemaSource(manifest: ExtensionManifest | undefined): unknown {
  return manifest?.contributes?.yamlValidation;
}

/** The version *manifest* declares, or `""` when it declares none. */
export function declaredVersion(manifest: ExtensionManifest | undefined): string {
  const declared = manifest?.version;
  return typeof declared === "string" ? declared : "";
}

/** The installed extension *id* with the version and engine range its *packageJSON* declares. */
export function installedExtensionOf(
  id: string,
  packageJSON: ExtensionManifest | undefined,
): InstalledExtension {
  const manifest: ExtensionManifest = packageJSON ?? {};
  return {
    id,
    version: typeof manifest.version === "string" ? manifest.version : undefined,
    engineRange: typeof manifest.engines?.vscode === "string" ? manifest.engines.vscode : undefined,
  };
}

/** Check Editor Tooling's warning when the report holds *problems* problems. */
export function toolingProblemsMessage(problems: number): string {
  return `SWCraft: ${summaryLine(problems)} See the SWCraft output channel for the report.`;
}

/** Check Editor Tooling's information when the report holds no problem. */
export const TOOLING_HEALTHY_MESSAGE = `SWCraft: no problems found. ${NOT_VALIDATION_EVIDENCE}`;

/** The notice's error when *Add* failed with *detail*. */
export function agentProfileFailedMessage(detail: string): string {
  return `SWCraft: the SWCraft Architect agent could not be added (${detail}).`;
}

/** The channel line when the bundled client table cannot be read for a health reading or the notice. */
export function clientTableUnreadableLine(detail: string): string {
  return `SWCraft: the bundled client table could not be read (${detail}), so the Copilot rows were judged without it. Reinstall the extension.`;
}

/** The notice's information when *Add* found every file present. */
export const AGENT_PROFILE_NOTHING_WRITTEN_MESSAGE =
  "SWCraft: nothing was written — the files already exist.";

/** The notice's information naming the files *Add* wrote (POSIX, from the project folder). */
export function agentProfileAddedMessage(names: string[]): string {
  return `SWCraft: added ${names.join(", ")}.`;
}

/**
 * One run's reading of the bare `swcraft` on `PATH` and its version probe, shared by the
 * toolchain's and the model guard's rows so `PATH` is resolved once and each executable is
 * spawned once: two readings could disagree within one report.
 */
export interface ToolchainReading {
  platform: Platform;
  /** Where a bare `swcraft` resolves on this window's `PATH`, or `undefined`. */
  pathResolution: string | undefined;
  probe: (executable: string) => Promise<VersionProbe>;
}

/** What the health check and the notice need from VS Code and the window. */
export interface EditorHealthHost {
  /** The extension host's environment, read now. */
  environment(): HostEnvironment;
  /** The `swcraft.executable` setting's value, or `undefined` when it is unset. */
  executableSetting(): string | undefined;
  /** The folder of the SWCraft project in this window, or `undefined`. */
  projectDir(): string | undefined;
  /** *executable*'s `--version`, by the bounded probe. */
  probe(executable: string): Promise<VersionProbe>;
  /** The running install's directory. */
  readonly extensionPath: string;
  /** The running install's `package.json`. */
  readonly packageJSON: ExtensionManifest | undefined;
  /** The running VS Code's version. */
  readonly vscodeVersion: string;
  /** Every enabled extension, with what its manifest declares. */
  installedExtensions(): InstalledExtension[];
  /** Run *task* under the run indicator of *commandId*, showing *text*. */
  withRunIndicator<T>(commandId: string, text: string, task: () => Promise<T>): Promise<T>;
  /** Reveal the SWCraft output channel, keeping the editor's focus. */
  showChannel(): void;
  /** One line in the SWCraft output channel. */
  sharedChannelLine(line: string): void;
  /** An information notification; not awaited. */
  inform(message: string): void;
  /** A warning notification; not awaited. */
  warn(message: string): void;
  /** An error notification; not awaited. */
  showError(message: string): void;
  /** An information notification offering *choices*: the one chosen, or `undefined`. */
  ask(message: string, ...choices: string[]): Promise<string | undefined>;
  /** Whether *Not for this workspace* was chosen in this workspace. */
  noticeDismissed(): boolean;
  /** Remember *Not for this workspace* for this workspace. */
  rememberNoticeDismissed(): Promise<void>;
}

/** What each public method of {@link EditorHealth} reaches through its host. */
export const EDITOR_HEALTH_REACH: Readonly<Record<keyof EditorHealth, ViewMethodReach>> = {
  checkEditorTooling: { spawns: true, needsProject: false, showsIndicator: true },
  readToolchainHealth: { spawns: true, needsProject: false, showsIndicator: false },
  readToolchainOnce: { spawns: false, needsProject: false, showsIndicator: false },
  installedToolchainVersion: { spawns: true, needsProject: false, showsIndicator: false },
  checkClientSwcraftOnPath: { spawns: true, needsProject: false, showsIndicator: false },
  offerAgentProfile: { spawns: false, needsProject: false, showsIndicator: false },
};

/** Whether the entry *relative* (POSIX, from *projectDir*) is present; an unreadable one counts as present. */
export function projectEntryPresent(projectDir: string, relative: string): boolean {
  try {
    return entryExists(path.join(projectDir, ...relative.split("/")));
  } catch {
    return true;
  }
}

/**
 * Whether *candidate* is a file this process may execute, the rule a bare-name lookup
 * applies. `X_OK` reads as existence on Windows, so no platform check is needed.
 */
function isExecutableFile(candidate: string): boolean {
  try {
    if (!fs.statSync(candidate).isFile()) {
      return false;
    }
    fs.accessSync(candidate, fs.constants.X_OK);
    return true;
  } catch {
    return false;
  }
}

/** *candidate*'s text as UTF-8, or `undefined` when it is absent or cannot be read. */
export function readTextOrUndefined(candidate: string): string | undefined {
  try {
    return fs.readFileSync(candidate, "utf8");
  } catch {
    return undefined;
  }
}

/** A failed reading is logged, never raised: the check is advice, not a gate. */
export function logClientSwcraftFailure(error: unknown): void {
  console.error(
    `SWCraft: the check of the swcraft on PATH failed (${
      error instanceof Error ? error.message : String(error)
    }).`,
  );
}

/**
 * The `*.schema.json` basenames in the installed extension's `schemas/` directory, or
 * `undefined` when it could not be read: an empty and an absent directory are different
 * findings, fixed by different things.
 */
function readSchemaInventory(directory: string): string[] | undefined {
  try {
    return fs.readdirSync(directory).filter((name) => name.endsWith(".schema.json"));
  } catch {
    return undefined;
  }
}

/**
 * The health check and the notice of one window. Its public methods are arrow-function fields,
 * so they keep their instance when taken off it.
 */
export class EditorHealth {
  /** The window's one trigger: at most one warning, however often it is called. */
  private readonly clientSwcraftOnPath = clientSwcraftTrigger(
    (projectDir) => this.readClientSwcraftWarning(projectDir),
    (message) => {
      this.host.warn(message);
    },
  );

  constructor(private readonly host: EditorHealthHost) {}

  /** This install's onboarding assets, the bundled client table among them. */
  private get assetsDir(): string {
    return onboardingAssetsDir(this.host.extensionPath);
  }

  /**
   * The workstation toolchain's health, read fresh: the one health reading that runs a
   * process (the version probe, skipped when the executable is absent). Shared by *Check
   * Editor Tooling* and the toolchain commands' after-run report, so the two cannot disagree
   * about the same machine.
   */
  readonly readToolchainHealth = async (
    setting: string | undefined,
    reading: ToolchainReading = this.readToolchainOnce(),
  ): Promise<ResourceHealth> => {
    const { platform } = reading;
    const resolution = resolutionOf(setting, { ...this.host.environment(), platform });
    return checkToolchain({
      resolution,
      extensionVersion: declaredVersion(this.host.packageJSON),
      version: resolution.exists ? await reading.probe(resolution.executable) : undefined,
      pathResolution: reading.pathResolution,
      platform,
    });
  };

  /** A fresh {@link ToolchainReading}: `PATH` resolved now, nothing probed yet. */
  readonly readToolchainOnce = (): ToolchainReading => {
    const { env, platform } = this.host.environment();
    return {
      platform,
      pathResolution: resolveOnPath(env, platform, fs.existsSync),
      probe: probeOncePerPath((executable) => this.host.probe(executable), platform),
    };
  };

  /**
   * The version of the installed toolchain, or `undefined` when it is absent, did not start,
   * or printed no version. *Update Toolchain*'s `decideUpdate()` treats all three alike: an
   * installation that will not start is what that command repairs.
   */
  readonly installedToolchainVersion = async (
    setting: string | undefined,
  ): Promise<string | undefined> => {
    const resolution = resolutionOf(setting, this.host.environment());
    if (!resolution.exists) {
      return undefined;
    }
    const probe = await this.host.probe(resolution.executable);
    return probe.ok ? parseSwcraftVersion(probe.output) : undefined;
  };

  /**
   * `SWCraft: Check Editor Tooling`: report which declared pack members this host has, the
   * health of the workstation toolchain, and whether the bundled JSON Schemas shipped, and
   * say in the report what it could not see.
   *
   * The pack is **this extension's own `packageJSON.extensionPack`**, never a retyped list.
   * VS Code lists enabled extensions only, so "missing" and "disabled" are one verdict, and
   * the report says so.
   */
  readonly checkEditorTooling = async (): Promise<void> => {
    const pack: string[] = declaredPack(this.host.packageJSON);
    const installed: InstalledExtension[] = this.host.installedExtensions();

    const schemasDir = path.join(this.host.extensionPath, "schemas");
    // The required inventory is the installed manifest's own `contributes.yamlValidation`,
    // never a retyped list that would go stale silently.
    const declaredSchemas = declaredSchemaFiles(declaredSchemaSource(this.host.packageJSON));
    // The two rows that spawn, under the indicator: the toolchain's (the same
    // `readToolchainHealth()` the toolchain commands report with) and the model guard's (the
    // `swcraft` on PATH the project's hook runs), sharing one `readToolchainOnce()`.
    const commandId = "swcraft.checkEditorTooling";
    // The bundled client table, read once for the report's two Copilot rows.
    const table = this.readTableSaying();
    const [toolchain, modelGuard] = await this.host.withRunIndicator(
      commandId,
      describeRunning(commandId),
      async () => {
        const reading = this.readToolchainOnce();
        return [
          await this.readToolchainHealth(this.host.executableSetting(), reading),
          await this.readModelGuardHealth(reading, table),
        ] as const;
      },
    );
    const input: HealthInput = {
      vscodeVersion: this.host.vscodeVersion,
      declaredPack: pack,
      installed,
      toolchain,
      schemas: checkBundledSchemas(readSchemaInventory(schemasDir), schemasDir, declaredSchemas),
      agentProfile: this.readAgentProfileHealth(table),
      modelGuard,
    };

    this.host.showChannel();
    this.host.sharedChannelLine("");
    for (const line of buildHealthReport(input)) {
      this.host.sharedChannelLine(line);
    }

    // The check succeeded whatever it found: a finding travels in the notification, since a
    // report nobody opens would be silent. No status: this command has no tree item.
    const problems = countProblems(input);
    if (problems > 0) {
      this.host.warn(toolingProblemsMessage(problems));
      return;
    }
    this.host.inform(TOOLING_HEALTHY_MESSAGE);
  };

  /**
   * Check that the `swcraft` Codex's and Claude Code's chats will start in *projectDir* is the
   * one SWCraft uses: on activation and after *Onboard Project* wrote the client files, never
   * on a save. A folder without `.codex/config.toml` or `.mcp.json` naming a bare `swcraft` is
   * not checked; what it does not reach is in `clientSwcraft.ts`'s header.
   */
  readonly checkClientSwcraftOnPath = (
    projectDir: string | undefined = this.host.projectDir(),
  ): Promise<void> => {
    return projectDir === undefined ? Promise.resolve() : this.clientSwcraftOnPath(projectDir);
  };

  /**
   * The activation-time notice: in a SWCraft project with no SWCraft Architect agent, offer
   * to add it. Every decision is `onboarding.ts`'s; this reads the facts and acts on the
   * answer. *Add* writes the profile and, only where absent, Copilot's instructions and
   * model-guard hook (no other client's file, no companion settings), never overwrites a file
   * and never runs `swcraft init`. *Not for this workspace* is remembered for the workspace;
   * a notice dismissed without a choice is offered again next time.
   */
  readonly offerAgentProfile = async (): Promise<void> => {
    const projectDir = this.host.projectDir();
    const profileExists = projectDir !== undefined && fs.existsSync(agentProfilePath(projectDir));
    const dismissed = this.host.noticeDismissed();
    // A table that cannot be read leaves the notice as without one; *Add* then reports the
    // failure.
    const copilotInUse =
      projectDir !== undefined && this.copilotUnused(projectDir, this.readTable()) === undefined;
    if (
      projectDir === undefined ||
      !shouldOfferAgentProfile({ projectDir, profileExists, dismissed, copilotInUse })
    ) {
      return;
    }
    const choice = await this.host.ask(
      AGENT_PROFILE_NOTICE,
      ADD_AGENT_PROFILE_CHOICE,
      DISMISS_AGENT_PROFILE_CHOICE,
    );
    const action = agentProfileNoticeAction(choice);
    if (action === "remember") {
      await this.host.rememberNoticeDismissed();
      return;
    }
    if (action !== "apply") {
      return;
    }
    let written: string[];
    try {
      const assetsDir = this.assetsDir;
      const table = loadClientTable(assetsDir);
      const setUp = clientsSetUp(table, (relative) => projectEntryPresent(projectDir, relative));
      written = applyAgentProfilePlan(planAgentProfileNotice(projectDir, table, setUp), assetsDir);
    } catch (error) {
      const detail = error instanceof Error ? error.message : String(error);
      this.host.showError(agentProfileFailedMessage(detail));
      return;
    }
    const names = written.map((file) => path.relative(projectDir, file).split(path.sep).join("/"));
    this.host.inform(
      names.length === 0 ? AGENT_PROFILE_NOTHING_WRITTEN_MESSAGE : agentProfileAddedMessage(names),
    );
  };

  /**
   * The "Copilot agent profile" row: the project's profile against this install's bundled
   * one for the clients set up, the one *Onboard Project* would write
   * (`companionProfileFor()`), or `undefined` (no row) when the window holds no SWCraft
   * project. With no readable client table (*table* `undefined`) the bundled profile it should
   * hold is not known, so the row says the bundled profile cannot be read and counts it.
   */
  private readAgentProfileHealth(table: ClientTable | undefined): ResourceHealth | undefined {
    const projectDir = this.host.projectDir();
    if (projectDir === undefined) {
      return undefined;
    }
    const copilot = this.copilotUnused(projectDir, table);
    if (copilot !== undefined) {
      return copilotNotUsed("Copilot agent profile", copilot);
    }
    const asset = table === undefined ? undefined : this.profileAssetName(projectDir, table);
    return checkAgentProfile(
      readBytesOrUndefined(agentProfilePath(projectDir)),
      asset === undefined ? undefined : readBytesOrUndefined(path.join(this.assetsDir, asset)),
    );
  }

  /**
   * The "Copilot model guard" row: the project's `.github/hooks/swcraft.json` against the
   * bundled hook, and the `swcraft` the hook runs (a bare name on this window's `PATH`)
   * probed for its version through *reading*. `undefined` (no row) when the window holds no
   * SWCraft project. Every decision is `checkModelGuard()`'s.
   */
  private async readModelGuardHealth(
    reading: ToolchainReading,
    table: ClientTable | undefined,
  ): Promise<ResourceHealth | undefined> {
    const projectDir = this.host.projectDir();
    if (projectDir === undefined) {
      return undefined;
    }
    const copilot = this.copilotUnused(projectDir, table);
    if (copilot !== undefined) {
      return copilotNotUsed("Copilot model guard", copilot);
    }
    const { pathResolution } = reading;
    return checkModelGuard({
      hook: readBytesOrUndefined(hookPath(projectDir)),
      bundled: readBytesOrUndefined(path.join(this.assetsDir, HOOK_ASSET_NAME)),
      pathResolution,
      pathVersion: pathResolution === undefined ? undefined : await reading.probe(pathResolution),
      extensionVersion: declaredVersion(this.host.packageJSON),
    });
  }

  /**
   * The bundled client table, or `undefined` when it cannot be read, without a word: the notice
   * reads it so, as its *Add* reports the failure itself.
   */
  private readTable(): ClientTable | undefined {
    try {
      return loadClientTable(this.assetsDir);
    } catch {
      return undefined;
    }
  }

  /**
   * The bundled client table, or `undefined` when it cannot be read, its error then a line in the
   * output channel, so a health row judged without it is never judged silently.
   */
  private readTableSaying(): ClientTable | undefined {
    try {
      return loadClientTable(this.assetsDir);
    } catch (error) {
      const detail = error instanceof Error ? error.message : String(error);
      this.host.sharedChannelLine(clientTableUnreadableLine(detail));
      return undefined;
    }
  }

  /**
   * The bundled profile the project in *projectDir* should hold: the one *Onboard Project*
   * writes for the clients set up beside Copilot (`companionProfileFor()`, which also reads the
   * project's `AGENTS.md` and settings; this check writes no `AGENTS.md`).
   */
  private profileAssetName(projectDir: string, table: ClientTable): string {
    const setUp = clientsSetUp(table, (relative) => projectEntryPresent(projectDir, relative));
    const choice = companionProfileFor(
      projectDir,
      table,
      [AGENT_PROFILE_NOTICE_CLIENT, ...setUp],
      [],
    );
    return choice?.kind === "companion" ? choice.profile.asset : AGENT_ASSET_NAME;
  }

  /**
   * Whether the project in *projectDir* uses Copilot: `undefined` when it does, or when the
   * bundled *table* could not be read (Copilot's rows are then judged without it, its error in
   * the channel by {@link readTableSaying}); otherwise the row's label, for `copilotNotUsed()`.
   */
  private copilotUnused(projectDir: string, table: ClientTable | undefined): string | undefined {
    if (table === undefined) {
      return undefined;
    }
    return clientInUse(table, AGENT_PROFILE_NOTICE_CLIENT, (relative) =>
      projectEntryPresent(projectDir, relative),
    )
      ? undefined
      : clientNamed(table, AGENT_PROFILE_NOTICE_CLIENT).label;
  }

  /**
   * The warning `clientSwcraft.ts` decides for *projectDir*, from this window's readings: the
   * client server files present, the executable SWCraft spawns, where a bare `swcraft`
   * resolves on the extension host's `PATH` (the one the Codex and Claude Code extensions
   * inherit), and each `--version` by the bounded probe.
   */
  private async readClientSwcraftWarning(projectDir: string): Promise<string | undefined> {
    const clientFiles = presentClientServerFiles(
      projectDir,
      loadClientTable(this.assetsDir),
      readTextOrUndefined,
    );
    if (clientFiles.length === 0) {
      return undefined;
    }
    const environment = this.host.environment();
    const { platform } = environment;
    const finding = await checkClientSwcraft({
      clientFiles,
      own: resolutionOf(this.host.executableSetting(), environment),
      onPath: resolveBareCommand(SWCRAFT_COMMAND_NAME, environment.env, platform, isExecutableFile),
      platform,
      realpath: (candidate) => fs.realpathSync(candidate),
      probe: (executable) => this.host.probe(executable),
    });
    return clientSwcraftWarning(finding, clientFiles);
  }
}
