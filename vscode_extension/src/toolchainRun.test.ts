// The two toolchain commands driven through a recording fake host over a temporary home, archive
// and `PATH`: the source pick and the dialog, the in-flight and views-root refusals, the unpack,
// the archive's version, the Update decision, the installer and what a run reports after it.
//
// What these do not reach: the host's VS Code implementation in commands.ts (one expression per
// member: the quick pick, the dialog, the notifications, the reload command, `spawnStreaming`
// over the shared channel, `fs.mkdtempSync` and `fs.rmSync` with its retries), the registration
// of the two commands, and a real installer: every spawn is the fake's answer.

import assert from "node:assert/strict";
import * as fs from "node:fs";
import * as path from "node:path";
import { test } from "node:test";

import { currentPlatform, describeRunning, viewsRootWriteRunningRefusal } from "./commandCore";
import { resolutionOf } from "./editorHealth";
import { FakeToolchainRunHost, streamed, temporaryDirectories } from "./hostFakes";
import { settle } from "./testSupport";
import { installedSwcraft, type Platform, toolchainHome } from "./toolchain";
import {
  ARCHIVE_SOURCE_ITEMS,
  archiveVersion,
  buildInstallerArgv,
  buildUnpackArgv,
  decideUpdate,
  extensionWasNotInstalled,
  findZipUnpacker,
  installerFailureMessage,
  pathAdviceAfterRun,
  pathLookup,
  pendingReloadNote,
  settingShadowsInstallationNote,
  sideloadNote,
  versionChangedNotice,
} from "./toolchainInstall";
import {
  archiveMemberNames,
  RELOAD_WINDOW_CHOICE,
  TOOLCHAIN_COMMANDS,
  TOOLCHAIN_RUN_IN_FLIGHT_MESSAGE,
  TOOLCHAIN_RUN_REACH,
  ToolchainRun,
  tempDirRefusal,
  toolchainUnchangedMessage,
  unpackRefusal,
  workDirNotRemovedLine,
} from "./toolchainRun";
import type { HostEnvironment } from "./viewRunHost";

const PLATFORM = currentPlatform();
const EXTENSION_VERSION = "0.7.0";
const NEWER = "0.8.0";
const INSTALL = TOOLCHAIN_COMMANDS.install;
const UPDATE = TOOLCHAIN_COMMANDS.update;
// A transcript in which the installer placed the archive's extension, and one in which it
// skipped it; the precondition case below holds that the reader reads them so.
const INSTALLED_TRANSCRIPT = `Installed swcraft-vscode-${NEWER}.vsix through code.\n`;
const SKIPPED_TRANSCRIPT =
  "`code` was not found on PATH, so the extension was not installed. Install " +
  `swcraft-vscode-${NEWER}.vsix from the archive yourself.\n`;

const tempDir = temporaryDirectories("swcraft-toolchain-run-");

interface Fixture {
  host: FakeToolchainRunHost;
  flow: ToolchainRun;
  environment: HostEnvironment;
  /** An unpacked archive of *version*. */
  archive: string;
  /** A file standing for the archive zip. */
  zip: string;
  bin: string;
  home: string;
}

/** A temporary home, an empty `PATH` directory, an archive of *version* and a zip on *platform*. */
function fixture(version = NEWER, platform: Platform = PLATFORM, archiveName = "archive"): Fixture {
  const root = fs.realpathSync(tempDir());
  const bin = path.join(root, "bin");
  const homedir = path.join(root, "home");
  const tmpdir = path.join(root, "tmp");
  const archive = path.join(root, archiveName);
  for (const directory of [bin, homedir, tmpdir, archive]) {
    fs.mkdirSync(directory, { recursive: true });
  }
  fs.writeFileSync(path.join(archive, `swcraft-vscode-${version}.vsix`), "", "utf8");
  const zip = path.join(root, "swcraft.zip");
  fs.writeFileSync(zip, "", "utf8");
  const environment: HostEnvironment = {
    env: {
      PATH: bin,
      SystemRoot: "C:\\Windows",
      LOCALAPPDATA: path.join(homedir, "AppData", "Local"),
    },
    homedir,
    platform,
    tmpdir,
  };
  const host = new FakeToolchainRunHost(environment, tmpdir);
  host.version = EXTENSION_VERSION;
  host.pickAnswer = "directory";
  host.dialogAnswer = [archive];
  host.runs.push(streamed(0, INSTALLED_TRANSCRIPT));
  return {
    host,
    flow: new ToolchainRun(host),
    environment,
    archive,
    zip,
    bin,
    home: toolchainHome(environment.env, homedir, platform),
  };
}

/** Point *f* at its zip, with an `unzip` on its `PATH`; the unpack writes an archive of *version*. */
function zipRoute(f: Fixture, version = NEWER): void {
  fs.writeFileSync(path.join(f.bin, "unzip"), "", "utf8");
  f.host.pickAnswer = "zip";
  f.host.dialogAnswer = [f.zip];
  f.host.runs.unshift(streamed(0));
  f.host.onSpawn = (argv) => {
    // The unpack's destination is its last argument, for unzip (-d) and tar (-C) alike.
    const destination = argv.at(-1) as string;
    if (argv[0] !== "/bin/sh" && !argv.includes("call") && fs.existsSync(destination)) {
      fs.writeFileSync(path.join(destination, `swcraft-vscode-${version}.vsix`), "", "utf8");
    }
  };
}

/** The unpack's lookup on *f*'s environment, as the run makes it. */
function lookupOf(f: Fixture) {
  return findZipUnpacker(
    f.environment.env,
    f.environment.platform,
    pathLookup(f.environment.env, f.environment.platform, fs.existsSync),
  );
}

/** The installer's argv for *root* on *f*'s environment. */
function installerArgv(f: Fixture, root: string): string[] {
  const installer = buildInstallerArgv(root, f.home, f.environment.platform, f.environment.env);
  assert.ok("argv" in installer);
  return installer.argv;
}

/** The pick and the dialog events reduced to their kind; every other event as logged. */
function shape(events: readonly string[]): string[] {
  return events.map((event) =>
    event.startsWith("pick ") ? "pick" : event.startsWith("dialog ") ? "dialog" : event,
  );
}

const indicator = (id: string): string => `indicator ${id} ${describeRunning(id)}`;
const failure = (id: string, message: string): string[] => [
  `status ${id} failure ${message}`,
  `error ${message}`,
];

test("the transcripts read as the installer's: one placed the extension, one skipped it", () => {
  assert.equal(extensionWasNotInstalled(INSTALLED_TRANSCRIPT), false);
  assert.equal(extensionWasNotInstalled(SKIPPED_TRANSCRIPT), true);
});

test("the run's post-run steps happen after the failure return, in their order", async () => {
  const f = fixture();
  f.host.answer = undefined;
  await f.flow.run("install");
  const offer = versionChangedNotice(NEWER, f.home, INSTALLED_TRANSCRIPT);
  assert.equal(offer.offersReloadButton, true);
  assert.deepEqual(shape(f.host.events), [
    "pick",
    "dialog",
    indicator(INSTALL.id),
    "channel shown",
    `spawn ${installerArgv(f, f.archive).join(" ")} @ ${f.environment.homedir}`,
    "refreshMcp",
    "readToolchainHealth undefined",
    "channel ",
    `channel ${f.host.health.message}`,
    `channel ${pendingReloadNote(NEWER, EXTENSION_VERSION, INSTALLED_TRANSCRIPT)}`,
    `status ${INSTALL.id} success`,
    `indicator end ${INSTALL.id}`,
    `ask ${offer.message} ${RELOAD_WINDOW_CHOICE}`,
  ]);

  // A failed installer records the failure and nothing after it.
  const failed = fixture();
  failed.host.runs.splice(0, 1, streamed(1, "1/10 checking\n", { errors: "refused\n" }));
  await failed.flow.run("install");
  assert.deepEqual(shape(failed.host.events), [
    "pick",
    "dialog",
    indicator(INSTALL.id),
    "channel shown",
    `spawn ${installerArgv(failed, failed.archive).join(" ")} @ ${failed.environment.homedir}`,
    ...failure(INSTALL.id, installerFailureMessage("1/10 checking\n", 1, "refused\n", null)),
    `indicator end ${INSTALL.id}`,
  ]);
});

test("the run fires the MCP provider's change event after a successful run, and only then", async () => {
  const ok = fixture();
  await ok.flow.run("install");
  assert.equal(ok.host.events.filter((event) => event === "refreshMcp").length, 1);
  for (const run of [
    streamed(2, "x\n"),
    streamed(null, "y\n", { signal: "SIGTERM" }),
    streamed(null, "spawn ENOENT\n", { spawnFailed: true }),
  ]) {
    const f = fixture();
    f.host.runs.splice(0, 1, run);
    await f.flow.run("install");
    assert.equal(f.host.events.includes("refreshMcp"), false, JSON.stringify(run));
    assert.ok(
      f.host.events.includes(
        `error ${installerFailureMessage(run.output, run.exitCode, run.errors, run.signal)}`,
      ),
    );
  }
});

test("the run emits the sideload note BEFORE the failure return", async () => {
  const f = fixture();
  zipRoute(f);
  f.host.runs.splice(1, 1, streamed(1, SKIPPED_TRANSCRIPT, { errors: "refused\n" }));
  await f.flow.run("install");
  const note = sideloadNote(SKIPPED_TRANSCRIPT, { source: "zip", picked: f.zip }, NEWER);
  assert.ok(note !== undefined);
  const noted = f.host.events.indexOf(`channel ${note}`);
  const failed = f.host.events.indexOf(
    `status ${INSTALL.id} failure ${installerFailureMessage(SKIPPED_TRANSCRIPT, 1, "refused\n", null)}`,
  );
  assert.notEqual(noted, -1, "the note is written");
  assert.ok(noted < failed, "before the failure");
  assert.ok(
    failed < f.host.events.findIndex((event) => event.startsWith("removeTree ")),
    "and the work directory goes after both",
  );
});

test("the run refuses a second toolchain run while one is in flight", async () => {
  const f = fixture();
  const release = f.host.hold("pickSource");
  const first = f.flow.run("install");
  await settle();
  assert.equal(f.flow.running(), true);
  await f.flow.run("update");
  assert.deepEqual(f.host.events.slice(-2), failure(UPDATE.id, TOOLCHAIN_RUN_IN_FLIGHT_MESSAGE));
  assert.equal(shape(f.host.events).filter((event) => event === "pick").length, 1, "no pick");
  release();
  await first;
  assert.equal(f.flow.running(), false, "released after a success");

  const failed = fixture();
  failed.host.runs.splice(0, 1, streamed(1, "no\n"));
  await failed.flow.run("install");
  assert.equal(failed.flow.running(), false, "after a failure");

  const cancelled = fixture();
  cancelled.host.pickAnswer = undefined;
  await cancelled.flow.run("install");
  assert.equal(cancelled.flow.running(), false, "after a cancel");

  const thrown = fixture();
  thrown.host.pickError = new Error("the pick broke");
  await assert.rejects(thrown.flow.run("install"), /the pick broke/);
  assert.equal(thrown.flow.running(), false, "after a throw");
});

test("the run refuses while a Build or a diagram generation is running", async () => {
  const f = fixture();
  f.host.busy = true;
  await f.flow.run("install");
  assert.deepEqual(f.host.events, failure(INSTALL.id, viewsRootWriteRunningRefusal()));
  assert.equal(f.flow.running(), false, "a refused run leaves the flag alone");

  // Two presses in one turn: the flag is taken before the first await.
  const twice = fixture();
  const release = twice.host.hold("pickSource");
  const first = twice.flow.run("install");
  const second = twice.flow.run("install");
  await second;
  assert.deepEqual(twice.host.events, [
    twice.host.events[0],
    ...failure(INSTALL.id, TOOLCHAIN_RUN_IN_FLIGHT_MESSAGE),
  ]);
  assert.ok(twice.host.events[0]?.startsWith("pick "));
  release();
  await first;
});

test("the run never lets the temp-directory cleanup throw out of the command", async () => {
  const f = fixture();
  zipRoute(f);
  f.host.removeError = new Error("EBUSY: resource busy");
  await f.flow.run("install");
  const removed = f.host.events.find((event) => event.startsWith("removeTree "));
  assert.ok(removed !== undefined);
  const workDir = removed.slice("removeTree ".length);
  assert.ok(f.host.events.includes(`status ${INSTALL.id} success`));
  assert.ok(
    f.host.events.includes(`channel ${workDirNotRemovedLine(workDir, "EBUSY: resource busy")}`),
  );
  fs.rmSync(workDir, { recursive: true, force: true });
});

test("a temporary directory that cannot be made is a refusal, and nothing is spawned", async () => {
  const f = fixture();
  zipRoute(f);
  f.host.tempError = new Error("ENOSPC: no space left on device");
  await f.flow.run("install");
  assert.deepEqual(f.host.events.slice(-3), [
    ...failure(INSTALL.id, tempDirRefusal(f.environment.tmpdir, "ENOSPC: no space left on device")),
    `indicator end ${INSTALL.id}`,
  ]);
  assert.equal(
    f.host.events.some((event) => event.startsWith("spawn ")),
    false,
  );
  assert.equal(
    f.host.events.some((event) => event.startsWith("removeTree ")),
    false,
  );
});

test("the in-flight flag is released before the reload offer is awaited", async () => {
  const f = fixture();
  const release = f.host.hold("ask");
  const first = f.flow.run("install");
  await settle();
  assert.ok(f.host.events.at(-1)?.startsWith("ask "), "the offer is open");
  assert.equal(f.flow.running(), false);
  const before = f.host.events.length;
  f.host.pickAnswer = undefined;
  await f.flow.run("install");
  assert.deepEqual(shape(f.host.events.slice(before)), ["pick"], "not refused as in flight");
  release();
  await first;
});

test("the toolchain commands read the installation and never the executable override", async () => {
  const f = fixture();
  f.host.setting = "/w/.venv/bin/swcraft";
  f.host.installed = EXTENSION_VERSION;
  await f.flow.run("update");
  assert.ok(f.host.events.includes("installedVersion undefined"), "the Update decision");
  assert.ok(f.host.events.includes("readToolchainHealth undefined"), "the post-run report");
  const shadow = settingShadowsInstallationNote("/w/.venv/bin/swcraft", f.home);
  assert.ok(shadow !== undefined);
  const health = f.host.events.indexOf(`channel ${f.host.health.message}`);
  assert.equal(f.host.events[health + 1], `channel ${shadow}`, "named beside the health line");
  assert.equal(f.host.queries.get("executableSetting"), 1, "read once, for the note");
});

test("a pending reload is explained beside the health line it contradicts", async () => {
  const f = fixture();
  f.host.installed = EXTENSION_VERSION;
  await f.flow.run("update");
  const note = pendingReloadNote(NEWER, EXTENSION_VERSION, INSTALLED_TRANSCRIPT);
  assert.ok(note !== undefined);
  const health = f.host.events.indexOf(`channel ${f.host.health.message}`);
  assert.equal(f.host.events[health + 1], `channel ${note}`);
});

test("the pending-reload note stops promising what the skipped .vsix cannot deliver", async () => {
  const f = fixture();
  f.host.runs.splice(0, 1, streamed(0, SKIPPED_TRANSCRIPT));
  await f.flow.run("install");
  const note = pendingReloadNote(NEWER, EXTENSION_VERSION, SKIPPED_TRANSCRIPT);
  const notice = versionChangedNotice(NEWER, f.home, SKIPPED_TRANSCRIPT);
  assert.equal(notice.offersReloadButton, false);
  assert.ok(f.host.events.includes(`channel ${note}`));
  assert.ok(f.host.events.includes(`warn ${notice.message}`));
  assert.equal(
    f.host.events.some((event) => event.startsWith("ask ")),
    false,
    "no offer",
  );
});

test("the run offers a window reload rather than reloading by itself", async () => {
  const answered = fixture();
  answered.host.answer = RELOAD_WINDOW_CHOICE;
  await answered.flow.run("install");
  assert.equal(answered.host.events.at(-1), "reloadWindow");
  assert.ok(answered.host.events.at(-2)?.startsWith("ask "));

  const dismissed = fixture();
  await dismissed.flow.run("install");
  assert.equal(dismissed.host.events.includes("reloadWindow"), false);

  // The same version: no offer, the PATH advice instead.
  const same = fixture(EXTENSION_VERSION);
  same.host.runs.splice(0, 1, streamed(0, "installed\n"));
  await same.flow.run("install");
  assert.equal(
    same.host.events.some((event) => event.startsWith("ask ")),
    false,
  );
  assert.equal(
    same.host.events.at(-2),
    `inform ${toolchainUnchangedMessage(same.home, EXTENSION_VERSION, pathAdviceAfterRun(PLATFORM, "installed\n"))}`,
  );
});

test("the run asks for a zip unpacker only for a zip, after the pick and before the unpack", async () => {
  // A cancel at either step looks for nothing: no environment is read.
  const atPick = fixture();
  atPick.host.pickAnswer = undefined;
  await atPick.flow.run("install");
  assert.deepEqual(shape(atPick.host.events), ["pick"]);
  const atDialog = fixture();
  atDialog.host.dialogAnswer = undefined;
  await atDialog.flow.run("install");
  assert.deepEqual(shape(atDialog.host.events), ["pick", "dialog"]);
  for (const f of [atPick, atDialog]) {
    assert.equal(f.host.queries.get("environment"), undefined);
  }

  // A zip with an unpacker: the unpack into the work directory, then the installer from it.
  const zipped = fixture();
  zipRoute(zipped);
  await zipped.flow.run("install");
  const lookup = lookupOf(zipped);
  assert.ok("unpacker" in lookup);
  const made = zipped.host.events.indexOf("mkdtemp swcraft-archive-");
  const removed = zipped.host.events.find((event) => event.startsWith("removeTree "));
  assert.ok(made !== -1 && removed !== undefined);
  const workDir = removed.slice("removeTree ".length);
  assert.equal(path.dirname(workDir), zipped.environment.tmpdir);
  const spawns = zipped.host.events.filter((event) => event.startsWith("spawn "));
  assert.deepEqual(spawns, [
    `spawn ${buildUnpackArgv(lookup.unpacker, zipped.zip, workDir).join(" ")} @ ${zipped.environment.homedir}`,
    `spawn ${installerArgv(zipped, workDir).join(" ")} @ ${zipped.environment.homedir}`,
  ]);
  assert.ok(made < zipped.host.events.indexOf(spawns[0] as string));
  assert.equal(fs.existsSync(workDir), false, "the work directory is removed");

  // No unpacker: a folder still installs; a zip is the lookup's refusal before any spawn. Both on
  // POSIX, whose unpacker is looked up on PATH (Windows names tar.exe and looks nothing up): the
  // platform the run reads is the environment's.
  const folder = fixture(NEWER, "posix");
  assert.ok(
    folder.host.events.length === 0 && !fs.existsSync(path.join(folder.bin, "unzip")),
    "no unzip on PATH",
  );
  await folder.flow.run("install");
  assert.ok(folder.host.events.includes(`status ${INSTALL.id} success`));
  assert.equal(folder.host.events.includes("mkdtemp swcraft-archive-"), false);

  const bare = fixture(NEWER, "posix");
  const refused = lookupOf(bare);
  assert.ok("refusal" in refused, "no unzip on a POSIX PATH is a refusal");
  bare.host.pickAnswer = "zip";
  bare.host.dialogAnswer = [bare.zip];
  await bare.flow.run("install");
  assert.deepEqual(shape(bare.host.events), [
    "pick",
    "dialog",
    indicator(INSTALL.id),
    "channel shown",
    ...failure(INSTALL.id, refused.refusal),
    `indicator end ${INSTALL.id}`,
  ]);
});

test("the dialog asks for a zip file or a folder, after the kind is picked", async () => {
  const zipped = fixture();
  zipped.host.pickAnswer = "zip";
  zipped.host.dialogAnswer = undefined;
  await zipped.flow.run("update");
  const [pick, dialog] = zipped.host.events;
  assert.ok(pick?.startsWith(`pick ${UPDATE.title} `));
  assert.ok(pick?.endsWith(` true ${ARCHIVE_SOURCE_ITEMS.map((item) => item.source).join(",")}`));
  assert.ok(dialog?.startsWith(`dialog ${UPDATE.title} `));
  const zipOptions = JSON.parse(dialog.slice(`dialog ${UPDATE.title} `.length));
  assert.equal(zipOptions.canSelectFiles, true);
  assert.equal(zipOptions.canSelectFolders, false);
  assert.equal(zipOptions.canSelectMany, false);
  assert.deepEqual(Object.values(zipOptions.filters), [["zip"]]);

  const folder = fixture();
  folder.host.dialogAnswer = undefined;
  await folder.flow.run("install");
  const folderOptions = JSON.parse(
    (folder.host.events[1] as string).slice(`dialog ${INSTALL.title} `.length),
  );
  assert.equal(folderOptions.canSelectFiles, false);
  assert.equal(folderOptions.canSelectFolders, true);
  assert.equal(folderOptions.filters, undefined);
});

test("an archive that names no version, a zip that will not unpack, and an older archive are refused", async () => {
  const empty = fixture();
  fs.rmSync(path.join(empty.archive, `swcraft-vscode-${NEWER}.vsix`));
  await empty.flow.run("install");
  const answer = archiveVersion(archiveMemberNames(empty.archive), empty.archive);
  assert.ok("refusal" in answer);
  assert.ok(empty.host.events.includes(`error ${answer.refusal}`));
  assert.equal(
    empty.host.events.some((event) => event.startsWith("spawn ")),
    false,
  );

  const unpackable = fixture();
  zipRoute(unpackable);
  unpackable.host.runs.splice(0, 1, streamed(9, "bad zip\n"));
  await unpackable.flow.run("install");
  const spawns = unpackable.host.events.filter((event) => event.startsWith("spawn "));
  assert.equal(spawns.length, 1, "the installer is not started");
  assert.ok(unpackable.host.events.includes(`error ${unpackRefusal(unpackable.zip)}`));
  assert.ok(unpackable.host.events.some((event) => event.startsWith("removeTree ")));

  const older = fixture();
  older.host.installed = "0.9.0";
  await older.flow.run("update");
  const decision = decideUpdate(NEWER, "0.9.0");
  assert.ok("refusal" in decision);
  assert.ok(older.host.events.includes(`error ${decision.refusal}`));
  assert.equal(
    older.host.events.some((event) => event.startsWith("spawn ")),
    false,
  );

  // Install asks no installed version.
  const install = fixture();
  install.host.installed = "0.9.0";
  await install.flow.run("install");
  assert.equal(install.host.events.includes("installedVersion undefined"), false);
  assert.ok(install.host.events.includes(`status ${INSTALL.id} success`));
});

test("archiveMemberNames: the root's entries and wheels/', none for an unreadable directory", () => {
  const f = fixture();
  fs.mkdirSync(path.join(f.archive, "wheels"));
  fs.writeFileSync(
    path.join(f.archive, "wheels", "swcraft_tools-0.8.0-py3-none-any.whl"),
    "",
    "utf8",
  );
  assert.deepEqual(archiveMemberNames(f.archive).sort(), [
    `swcraft-vscode-${NEWER}.vsix`,
    "wheels",
    "wheels/swcraft_tools-0.8.0-py3-none-any.whl",
  ]);
  assert.deepEqual(archiveMemberNames(path.join(f.archive, "absent")), []);
});

test("the run refuses before spawning when the installer argv is a refusal", async () => {
  // A wrapper path cmd.exe would re-read: the platform the code reads is the environment's.
  const f = fixture(NEWER, "windows", "arch&ive");
  await f.flow.run("install");
  const installer = buildInstallerArgv(f.archive, f.home, "windows", f.environment.env);
  assert.ok("refusal" in installer);
  assert.ok(f.host.events.includes(`error ${installer.refusal}`));
  assert.equal(
    f.host.events.some((event) => event.startsWith("spawn ")),
    false,
  );
});

test("a toolchain run stops no diagram viewer: there is none, and the watch is left armed", async () => {
  // Held by the types, not by this run: ToolchainRunHost has no diagram or watch member and
  // `run(mode)` is handed nothing else (tsc). The run drives a zip's update to its reload, so the
  // flow has no step that could reach one.
  const f = fixture();
  zipRoute(f);
  f.host.answer = RELOAD_WINDOW_CHOICE;
  await f.flow.run("update");
  assert.equal(f.host.events.at(-1), "reloadWindow");
});

test("every spawn resolves the installation unless a setting names another swcraft; the run reads the installation", async () => {
  const f = fixture();
  const resolved = resolutionOf(undefined, f.environment);
  assert.equal(resolved.executable, installedSwcraft(f.home, PLATFORM));
  const named = path.join(f.bin, "swcraft");
  assert.equal(resolutionOf(named, f.environment).executable, named);
  f.host.setting = named;
  f.host.installed = EXTENSION_VERSION;
  await f.flow.run("update");
  const readings = f.host.events.filter(
    (event) => event.startsWith("installedVersion ") || event.startsWith("readToolchainHealth "),
  );
  assert.deepEqual(readings, ["installedVersion undefined", "readToolchainHealth undefined"]);
});

test("a prompt is not a run: the indicator starts on the toolchain's answer, never over its pick", async () => {
  const f = fixture();
  const release = f.host.hold("pickSource");
  const releaseDialog = f.host.hold("openDialog");
  const running = f.flow.run("install");
  await settle();
  assert.deepEqual(shape(f.host.events), ["pick"]);
  release();
  await settle();
  assert.deepEqual(shape(f.host.events), ["pick", "dialog"]);
  releaseDialog();
  await running;
  assert.equal(f.host.events[2], indicator(INSTALL.id));
});

test("every public method against TOOLCHAIN_RUN_REACH, called detached", async () => {
  const f = fixture();
  const { run, running } = f.flow;
  assert.equal(running(), false);
  assert.equal(f.host.events.length, 0, "running() reaches nothing");
  await run("install");
  const spawned = f.host.events.findIndex((event) => event.startsWith("spawn "));
  const opened = f.host.events.indexOf(indicator(INSTALL.id));
  const closed = f.host.events.indexOf(`indicator end ${INSTALL.id}`);
  assert.deepEqual(TOOLCHAIN_RUN_REACH.run, {
    spawns: spawned !== -1,
    needsProject: false,
    showsIndicator: opened !== -1 && opened < spawned && spawned < closed,
  });
  assert.deepEqual(TOOLCHAIN_RUN_REACH.running, {
    spawns: false,
    needsProject: false,
    showsIndicator: false,
  });
});
