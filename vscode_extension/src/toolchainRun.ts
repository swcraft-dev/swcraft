// The two toolchain commands, `SWCraft: Install Toolchain` and `SWCraft: Update Toolchain`: the
// source pick, the temporary directory, the unpack, the archive's own installer and what the run
// reports. They run the **archive's own** installer: this extension embeds neither `install.py`
// nor a wheel. Every decision is `toolchainInstall.ts`'s. vscode-free behind `ToolchainRunHost`,
// so it runs under plain `node --test`; commands.ts builds the one host, each member one
// expression.

import * as fs from "node:fs";
import * as path from "node:path";
import type { StreamedRun } from "./cliRun";
import { describeRunning, viewsRootWriteRunningRefusal } from "./commandCore";
import type { ResourceHealth } from "./healthCheck";
import { toolchainHome } from "./toolchain";
import {
  ARCHIVE_SOURCE_ITEMS,
  type ArchiveSourceItem,
  archiveVersion,
  buildInstallerArgv,
  buildUnpackArgv,
  decideUpdate,
  findZipUnpacker,
  INSTALL_TOOLCHAIN_COMMAND_ID,
  installerFailureMessage,
  offersReload,
  pathAdviceAfterRun,
  pathLookup,
  pendingReloadNote,
  settingShadowsInstallationNote,
  sideloadNote,
  UPDATE_TOOLCHAIN_COMMAND_ID,
  versionChangedNotice,
} from "./toolchainInstall";
import type { CommandOutcome } from "./treeView";
import type {
  HostEnvironment,
  OpenDialogOptions,
  PickOptions,
  ViewMethodReach,
} from "./viewRunHost";

/** Which of the two commands is running: its status key and its dialog title. */
export type ToolchainCommandMode = "install" | "update";

/** Each mode's command id and dialog title. */
export const TOOLCHAIN_COMMANDS: Readonly<
  Record<ToolchainCommandMode, Readonly<{ id: string; title: string }>>
> = {
  install: { id: INSTALL_TOOLCHAIN_COMMAND_ID, title: "Install the SWCraft toolchain" },
  update: { id: UPDATE_TOOLCHAIN_COMMAND_ID, title: "Update the SWCraft toolchain" },
};

/** What the user pointed the command at, and how it must be read. */
interface ArchiveSource {
  source: ArchiveSourceItem["source"];
  /** The path the user picked — the one the refusal sentences name. */
  picked: string;
}

/** The refusal of a second run while one is in flight in this window. */
export const TOOLCHAIN_RUN_IN_FLIGHT_MESSAGE =
  "SWCraft: a toolchain install is already running in this window — wait for it to finish " +
  "(the SWCraft output channel is showing it).";

/** The refusal when no temporary directory could be made in *tmpdir* (*detail* the reason). */
export function tempDirRefusal(tmpdir: string, detail: string): string {
  return (
    `SWCraft: a temporary directory could not be created in ${tmpdir} ` +
    `(${detail}) — nothing was installed. ` +
    "Free some space, or unpack the archive yourself and point this command at the folder."
  );
}

/** The refusal when the zip *picked* could not be unpacked. */
export function unpackRefusal(picked: string): string {
  return (
    `SWCraft: ${picked} could not be unpacked — see the SWCraft output channel. ` +
    "Pick the archive zip you were handed, or the folder it was extracted into."
  );
}

/** The information after a run that left the version unchanged, with the PATH *advice*. */
export function toolchainUnchangedMessage(home: string, version: string, advice: string): string {
  return `SWCraft: the toolchain in ${home} is ${version}. ${advice}`;
}

/** The channel line when the work directory *workDir* could not be removed (*detail* the reason). */
export function workDirNotRemovedLine(workDir: string, detail: string): string {
  return (
    `SWCraft: ${workDir} could not be removed (${detail}) — ` +
    "the toolchain run itself is unaffected; remove the directory yourself."
  );
}

/** The reload offer's one button. */
export const RELOAD_WINDOW_CHOICE = "Reload Window";

/** What the toolchain commands need from VS Code and the window. */
export interface ToolchainRunHost {
  /** The extension host's environment, read now. */
  environment(): HostEnvironment;
  /** The `swcraft.executable` setting's value, or `undefined` when it is unset. */
  executableSetting(): string | undefined;
  /** The running extension's version. */
  readonly extensionVersion: string;
  /** Whether a Build, its closing refresh or a press's generation is running. */
  viewsRootBusy(): boolean;
  /** Run *task* under the run indicator of *commandId*, showing *text*. */
  withRunIndicator<T>(commandId: string, text: string, task: () => Promise<T>): Promise<T>;
  /** *commandId*'s status on its panel item. */
  recordCommandStatus(commandId: string, outcome: CommandOutcome): void;
  /** An error notification; not awaited. */
  showError(message: string): void;
  /** An information notification; not awaited. */
  inform(message: string): void;
  /** A warning notification; not awaited. */
  warn(message: string): void;
  /** An information notification offering *button*: the answer, or `undefined`. */
  ask(message: string, button: string): Promise<string | undefined>;
  /** Reload the window; not awaited. */
  reloadWindow(): void;
  /** A quick pick of *items*: the one picked, or `undefined` for Esc. */
  pickSource(
    items: ArchiveSourceItem[],
    options: PickOptions,
  ): Promise<ArchiveSourceItem | undefined>;
  /** An open dialog: the picked paths, or `undefined` when it is cancelled. */
  openDialog(options: OpenDialogOptions): Promise<string[] | undefined>;
  /** Reveal the SWCraft output channel, keeping the editor's focus. */
  showChannel(): void;
  /** One line in the SWCraft output channel. */
  sharedChannelLine(line: string): void;
  /** Spawn *argv* in *cwd*, streaming to the SWCraft output channel and keeping its output. */
  spawnStreaming(argv: string[], cwd: string): Promise<StreamedRun>;
  /** A new directory under the temporary directory, its name starting with *prefix*. */
  makeTempDir(prefix: string): string;
  /** Remove *dir* and everything in it, retrying a busy one. */
  removeTree(dir: string): void;
  /** Fire the MCP provider's change event, so VS Code asks for the definitions again. */
  refreshMcp(): void;
  /** The toolchain's health for *setting* (`undefined` for the installation). */
  readToolchainHealth(setting: string | undefined): Promise<ResourceHealth>;
  /** The installed toolchain's version for *setting* (`undefined` for the installation). */
  installedVersion(setting: string | undefined): Promise<string | undefined>;
}

/** What each public method of {@link ToolchainRun} reaches through its host. */
export const TOOLCHAIN_RUN_REACH: Readonly<Record<keyof ToolchainRun, ViewMethodReach>> = {
  run: { spawns: true, needsProject: false, showsIndicator: true },
  running: { spawns: false, needsProject: false, showsIndicator: false },
};

/**
 * The names an archive directory carries, as `archiveVersion()` reads them: the root's
 * entries plus `wheels/`'s. An unreadable directory yields an empty list, which
 * `archiveVersion()` refuses as not an archive.
 */
export function archiveMemberNames(root: string): string[] {
  const read = (directory: string): string[] => {
    try {
      return fs.readdirSync(directory);
    } catch {
      return [];
    }
  };
  return [
    ...read(root),
    ...read(path.join(root, "wheels")).map((name) => path.posix.join("wheels", name)),
  ];
}

/**
 * The toolchain commands of one window. Its public methods are arrow-function fields, so they
 * keep their instance when taken off it.
 */
export class ToolchainRun {
  /**
   * Whether a toolchain run is in flight in this window.
   *
   * A run takes minutes with no cancellation, and two runs against the same `--home` can have
   * one delete the version directory the other just pointed `current` at. One per window
   * because there is one installation home per user. `Build` and a `Diagrams` press refuse
   * while it is taken (through `running()`), because each runs from the installation the run
   * may replace; `run` refuses while the views-root queue is busy or the post-Build refresh
   * runs. The flag is taken in the same synchronous turn as those checks. Does not reach a
   * second window, a terminal running the installer, or the commands that write nothing under
   * `views_root`.
   */
  private toolchainRunInFlight = false;

  constructor(private readonly host: ToolchainRunHost) {}

  /** Whether a toolchain run is in flight in this window. */
  readonly running = (): boolean => this.toolchainRunInFlight;

  /**
   * `SWCraft: Install Toolchain` / `SWCraft: Update Toolchain`.
   *
   * The steps run in the order in which each can refuse without having changed anything:
   * nothing picked, no program to open a zip with, a zip that will not unpack, a directory
   * that names no version, for *Update* an archive older than the installed one, and on
   * Windows a path `cmd.exe` would re-read. Only then is the archive's own wrapper run (it
   * bootstraps the archive's interpreter, so no interpreter is looked for here), and only the
   * installer touches the installation.
   *
   * On success: the MCP provider's change event fires (the executable may not have existed
   * when the definitions were computed); the toolchain health is re-read into the channel, so
   * the run reports what it left behind; and *Reload Window* is offered **only** when the
   * archive's version differs from this extension's *and* the `.vsix` was not skipped
   * (without `code` there is no newer extension to reload into, and `versionChangedNotice`
   * says so).
   */
  readonly run = async (mode: ToolchainCommandMode): Promise<void> => {
    const command = TOOLCHAIN_COMMANDS[mode];
    const fail = (message: string): void => {
      this.host.recordCommandStatus(command.id, { kind: "failure", message });
      this.host.showError(message);
    };

    if (this.toolchainRunInFlight) {
      fail(TOOLCHAIN_RUN_IN_FLIGHT_MESSAGE);
      return;
    }
    // A Build, its closing refresh or a press's generation runs from the installation this
    // run may replace. Checked in the same synchronous turn the flag is taken in.
    if (this.host.viewsRootBusy()) {
      fail(viewsRootWriteRunningRefusal());
      return;
    }
    this.toolchainRunInFlight = true;
    let reloadPrompt: string | undefined;
    try {
      // The picker is the user's turn, so it is asked before the indicator goes up; the
      // in-flight guard is already taken, so a second press is refused meanwhile.
      const source = await this.pickArchiveSource(command.title);
      if (source !== undefined) {
        reloadPrompt = await this.host.withRunIndicator(
          command.id,
          describeRunning(command.id),
          () => this.runToolchainCommand(mode, command, fail, source),
        );
      }
      // Cancelled at either step: nothing spawned, no status recorded.
    } finally {
      this.toolchainRunInFlight = false;
    }

    // After the `finally`: a notification with a button resolves only when answered, and the
    // in-flight guard must not wait for the user.
    if (reloadPrompt !== undefined) {
      const choice = await this.host.ask(reloadPrompt, RELOAD_WINDOW_CHOICE);
      if (choice === RELOAD_WINDOW_CHOICE) {
        this.host.reloadWindow();
      }
    }
  };

  /**
   * Ask what the archive is (the zip **or** an unpacked directory) and then where it is.
   *
   * Two steps, because a dialog with both `canSelectFiles` and `canSelectFolders` degrades
   * to a directory selector on Windows and Linux, leaving the zip unpickable. `undefined`
   * means cancelled at either step: nothing spawned, no status recorded.
   */
  private async pickArchiveSource(title: string): Promise<ArchiveSource | undefined> {
    // `kind` rides along on the item and comes back on the picked one.
    const items: ArchiveSourceItem[] = ARCHIVE_SOURCE_ITEMS.map((entry) => ({ ...entry }));
    const item = await this.host.pickSource(items, {
      title,
      placeHolder: "What are you pointing SWCraft at?",
      ignoreFocusOut: true,
    });
    if (item === undefined) {
      return undefined;
    }
    const zip = item.source === "zip";
    const picked = await this.host.openDialog({
      title,
      canSelectFiles: zip,
      canSelectFolders: !zip,
      canSelectMany: false,
      filters: zip ? { "SWCraft workstation archive": ["zip"] } : undefined,
      openLabel: zip ? "Install from archive" : "Install from folder",
    });
    const chosen = picked?.[0];
    return chosen === undefined ? undefined : { source: item.source, picked: chosen };
  }

  /**
   * `run`'s body, with the in-flight guard taken and the archive *source* chosen. Returns the
   * *Reload Window* offer's message when the run earns one rather than making the offer
   * itself, so the caller can release the flag first.
   */
  private async runToolchainCommand(
    mode: ToolchainCommandMode,
    command: { id: string; title: string },
    fail: (message: string) => void,
    source: ArchiveSource,
  ): Promise<string | undefined> {
    const platform = this.host.environment().platform;

    this.host.showChannel();
    // Only a zip needs a temporary directory, removed in the `finally`: the installer copies
    // what it needs out of it before it exits. Created inside the try, so a full disk or an
    // unwritable TMPDIR is a `fail()` sentence like every other refusal.
    let workDir: string | undefined;
    try {
      let archiveRoot = source.picked;
      if (source.source === "zip") {
        // Only a zip can be refused for lack of a program to open it; the folder route needs
        // nothing.
        const lookup = findZipUnpacker(
          this.host.environment().env,
          platform,
          pathLookup(this.host.environment().env, platform, fs.existsSync),
        );
        if ("refusal" in lookup) {
          fail(lookup.refusal);
          return;
        }
        try {
          workDir = this.host.makeTempDir("swcraft-archive-");
        } catch (error) {
          fail(
            tempDirRefusal(
              this.host.environment().tmpdir,
              error instanceof Error ? error.message : String(error),
            ),
          );
          return;
        }
        const unpacked = await this.host.spawnStreaming(
          buildUnpackArgv(lookup.unpacker, source.picked, workDir),
          this.host.environment().homedir,
        );
        if (unpacked.spawnFailed || unpacked.exitCode !== 0) {
          fail(unpackRefusal(source.picked));
          return;
        }
        archiveRoot = workDir;
      }

      const version = archiveVersion(archiveMemberNames(archiveRoot), source.picked);
      if ("refusal" in version) {
        fail(version.refusal);
        return;
      }

      if (mode === "update") {
        // `undefined`, not the setting: this command installs into `toolchainHome(...)`
        // whatever the override says, so the archive is compared with what is in the home.
        const decision = decideUpdate(version.version, await this.host.installedVersion(undefined));
        if ("refusal" in decision) {
          fail(decision.refusal);
          return;
        }
      }

      const home = toolchainHome(
        this.host.environment().env,
        this.host.environment().homedir,
        platform,
      );
      const installer = buildInstallerArgv(
        archiveRoot,
        home,
        platform,
        this.host.environment().env,
      );
      if ("refusal" in installer) {
        fail(installer.refusal);
        return;
      }
      const run = await this.host.spawnStreaming(installer.argv, this.host.environment().homedir);
      // Emitted **before** the failure return: two of the three outcomes `sideloadNote`
      // answers are refusals naming a `.vsix` the `finally` removes.
      const sideload = sideloadNote(run.output, source, version.version);
      if (sideload !== undefined) {
        this.host.sharedChannelLine(sideload);
      }
      if (run.spawnFailed || run.exitCode !== 0) {
        fail(installerFailureMessage(run.output, run.exitCode, run.errors, run.signal));
        return;
      }

      this.host.refreshMcp();
      // The installation the run wrote into `home`, not the override.
      const health = await this.host.readToolchainHealth(undefined);
      this.host.sharedChannelLine("");
      this.host.sharedChannelLine(health.message);
      const shadowed = settingShadowsInstallationNote(this.host.executableSetting(), home);
      if (shadowed !== undefined) {
        this.host.sharedChannelLine(shadowed);
      }
      const note = pendingReloadNote(version.version, this.host.extensionVersion, run.output);
      if (note !== undefined) {
        this.host.sharedChannelLine(note);
      }
      this.host.recordCommandStatus(command.id, { kind: "success" });

      if (!offersReload(version.version, this.host.extensionVersion)) {
        // The version did not change, so the entry is likely already on this window's PATH.
        // The installer edits no shell file on macOS or Linux, so `pathAdviceAfterRun` reads
        // the transcript for what to advise.
        this.host.inform(
          toolchainUnchangedMessage(
            home,
            version.version,
            pathAdviceAfterRun(platform, run.output),
          ),
        );
        return;
      }
      // The archive's `.vsix` is a different version from this window's, but only if it went
      // in: the installer skips it when `code` is not on the host's PATH (the default for a
      // GUI-launched macOS VS Code) and still exits 0. One reading of the transcript decides.
      const notice = versionChangedNotice(version.version, home, run.output);
      if (!notice.offersReloadButton) {
        this.host.warn(notice.message);
        return undefined;
      }
      return notice.message;
    } finally {
      if (workDir !== undefined) {
        // The member retries a Windows handle about to close; the catch reports one that does
        // not.
        try {
          this.host.removeTree(workDir);
        } catch (error) {
          this.host.sharedChannelLine(
            workDirNotRemovedLine(workDir, error instanceof Error ? error.message : String(error)),
          );
        }
      }
    }
  }
}
