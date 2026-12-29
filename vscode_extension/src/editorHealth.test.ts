// The health check and the agent profile notice driven through a recording fake host over
// temporary installs, projects, homes and `PATH`s: Check Editor Tooling's report and its
// notification, the toolchain and model-guard readings sharing one `PATH` reading, the client
// `swcraft` check, and the activation notice.
//
// What these do not reach: the host's VS Code implementation in commands.ts (one expression per
// member: which notification, which channel, `vscode.extensions.all`, the workspace state, the
// probe's spawn), the registration of `swcraft.checkEditorTooling`, and the notifications as VS
// Code draws them. That activation makes the two calls unawaited is activation.test.ts's.

import assert from "node:assert/strict";
import * as fs from "node:fs";
import * as os from "node:os";
import * as path from "node:path";
import { test } from "node:test";

import { type ClientTable, clientNamed, loadClientTable } from "./agentClients";
import {
  checkClientSwcraft,
  clientSwcraftWarning,
  presentClientServerFiles,
} from "./clientSwcraft";
import { currentPlatform, describeRunning } from "./commandCore";
import {
  AGENT_PROFILE_NOTHING_WRITTEN_MESSAGE,
  agentProfileAddedMessage,
  agentProfileFailedMessage,
  declaredPack,
  declaredSchemaSource,
  declaredVersion,
  EDITOR_HEALTH_REACH,
  EditorHealth,
  type ExtensionManifest,
  installedExtensionOf,
  logClientSwcraftFailure,
  readTextOrUndefined,
  resolutionOf,
  TOOLING_HEALTHY_MESSAGE,
  toolingProblemsMessage,
} from "./editorHealth";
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
  type ResourceHealth,
  type VersionProbe,
} from "./healthCheck";
import { FakeEditorHealthHost, temporaryDirectories } from "./hostFakes";
import {
  ADD_AGENT_PROFILE_CHOICE,
  AGENT_ASSET_NAME,
  AGENT_PROFILE_NOTICE,
  AGENT_PROFILE_NOTICE_CLIENT,
  agentProfilePath,
  DISMISS_AGENT_PROFILE_CHOICE,
  HOOK_ASSET_NAME,
  hookPath,
  INSTRUCTIONS_ASSET_NAME,
  MARKDOWN_MARKER_LINE,
  planAgentProfileNotice,
} from "./onboarding";
import { onboardingAssetsDir } from "./onboardProject";
import { MANIFEST_FILENAME } from "./project";
import { settle } from "./testSupport";
import { installedSwcraft, SWCRAFT_COMMAND_NAME, toolchainHome } from "./toolchain";
import type { HostEnvironment } from "./viewRunHost";

const COMMAND_ID = "swcraft.checkEditorTooling";
const VERSION = "1.2.3";
const PLATFORM = currentPlatform();
// The machine's own `%PATHEXT%`: the client check's lookup appends its extensions as spelled,
// and without one it reads Windows' upper-case default list, so the expected name follows it.
const PATHEXT = ".exe";
// The file name a bare `swcraft` resolves to on this platform's `PATH`: the fixture is named
// for the platform the code reads, so every case runs everywhere.
const PATH_NAME =
  PLATFORM === "windows" ? `${SWCRAFT_COMMAND_NAME}${PATHEXT}` : SWCRAFT_COMMAND_NAME;
// fixtures/agents/ is the bundled source the extension ships under dist/onboarding-assets/.
const FIXTURES_AGENTS_DIR = path.join(__dirname, "..", "fixtures", "agents");
const TABLE: ClientTable = loadClientTable(FIXTURES_AGENTS_DIR);
const COPILOT_LABEL = clientNamed(TABLE, AGENT_PROFILE_NOTICE_CLIENT).label;
const SCHEMAS = ["interface.schema.json", "swc.schema.json"];
const MANIFEST: ExtensionManifest = {
  version: VERSION,
  extensionPack: ["pub.one"],
  contributes: { yamlValidation: SCHEMAS.map((name) => ({ url: `./schemas/${name}` })) },
};
/** A server file naming a bare `swcraft` (Claude Code's). */
const MCP_JSON = '{ "mcpServers": { "swcraft": { "command": "swcraft" } } }\n';

/** A fresh temporary directory, removed after the file's tests. */
const tempDir = temporaryDirectories("swcraft-editor-health-");

/** *file* written as an executable with *content*, its folder created. */
function executable(file: string, content = "#!/bin/sh\n"): string {
  fs.mkdirSync(path.dirname(file), { recursive: true });
  fs.writeFileSync(file, content, { encoding: "utf8", mode: 0o755 });
  return file;
}

/**
 * An install with the bundled assets (unless *assets* is false) and a `schemas/` directory
 * holding *schemas* (none when `undefined`).
 */
function install(options: { assets?: boolean; schemas?: string[] } = {}): string {
  const extensionPath = tempDir();
  if (options.assets !== false) {
    fs.cpSync(FIXTURES_AGENTS_DIR, onboardingAssetsDir(extensionPath), { recursive: true });
  }
  if (options.schemas !== undefined) {
    fs.mkdirSync(path.join(extensionPath, "schemas"));
    for (const name of options.schemas) {
      fs.writeFileSync(path.join(extensionPath, "schemas", name), "{}\n", { encoding: "utf8" });
    }
  }
  return extensionPath;
}

interface Machine {
  environment: HostEnvironment;
  /** The installation's executable (written unless `installed: false`). */
  installed: string;
  /** The first `PATH` directory. */
  pathDir: string;
  /** A bare `swcraft` in `pathDir`, another file than the installation's (written when asked). */
  onPath: string;
}

/**
 * A temporary home with the toolchain installed (unless *installed* is false), and a `PATH` of
 * one directory, holding a `swcraft` of its own when *onPath* is true, or the installation's
 * own directory when *pathIsInstallation* is true.
 */
function machine(
  options: { installed?: boolean; onPath?: boolean; pathIsInstallation?: boolean } = {},
): Machine {
  const home = tempDir();
  const env = { LOCALAPPDATA: home, PATH: "", PATHEXT };
  const installed = installedSwcraft(toolchainHome(env, home, PLATFORM), PLATFORM);
  if (options.installed !== false) {
    executable(installed);
  }
  const pathDir = options.pathIsInstallation === true ? path.dirname(installed) : tempDir();
  env.PATH = pathDir;
  const onPath = path.join(pathDir, PATH_NAME);
  if (options.onPath === true) {
    executable(onPath);
  }
  return {
    environment: { env, homedir: home, platform: PLATFORM, tmpdir: os.tmpdir() },
    installed,
    pathDir,
    onPath,
  };
}

/** A SWCraft project holding *files* (POSIX relative paths to their text). */
function project(files: Record<string, string> = {}): string {
  const dir = tempDir();
  fs.writeFileSync(path.join(dir, MANIFEST_FILENAME), "name: demo\n", { encoding: "utf8" });
  for (const [relative, text] of Object.entries(files)) {
    const file = path.join(dir, ...relative.split("/"));
    fs.mkdirSync(path.dirname(file), { recursive: true });
    fs.writeFileSync(file, text, { encoding: "utf8" });
  }
  return dir;
}

/** The bundled asset *name*'s bytes. */
function asset(name: string): Buffer {
  return fs.readFileSync(path.join(FIXTURES_AGENTS_DIR, name));
}

/** A version probe that printed *version*. */
function printed(version: string): VersionProbe {
  return { ok: true, output: `swcraft ${version}\n` };
}

/** A fake host on *box* and *extensionPath*, every probe answering *VERSION*. */
function host(
  box: Machine,
  extensionPath: string,
  manifest: ExtensionManifest | undefined = MANIFEST,
): FakeEditorHealthHost {
  const fake = new FakeEditorHealthHost(box.environment, extensionPath, manifest);
  fake.defaultVersion = printed(VERSION);
  fake.extensions = [{ id: "pub.one", version: "1.0.0", engineRange: "^1.100.0" }];
  return fake;
}

/** The toolchain row for the installation of *box* with nothing else on `PATH` but *pathResolution*. */
function toolchainRow(
  executablePath: string,
  source: "setting" | "installation",
  options: { exists?: boolean; pathResolution?: string; version?: VersionProbe } = {},
): ResourceHealth {
  const exists = options.exists ?? true;
  return checkToolchain({
    resolution: { executable: executablePath, source, exists },
    extensionVersion: VERSION,
    version: exists ? (options.version ?? printed(VERSION)) : undefined,
    pathResolution: options.pathResolution,
    platform: PLATFORM,
  });
}

/** Check Editor Tooling's whole event log for *input*, after *probes*. */
function toolingEvents(input: HealthInput, probes: string[]): string[] {
  const problems = countProblems(input);
  return [
    `indicator ${COMMAND_ID} ${describeRunning(COMMAND_ID)}`,
    ...probes.map((probe) => `probe ${probe}`),
    `indicator end ${COMMAND_ID}`,
    "channel shown",
    "channel ",
    ...buildHealthReport(input).map((line) => `channel ${line}`),
    problems > 0 ? `warn ${toolingProblemsMessage(problems)}` : `inform ${TOOLING_HEALTHY_MESSAGE}`,
  ];
}

/** The report's input with *rows* over this file's healthy defaults for *extensionPath*. */
function healthInput(
  fake: FakeEditorHealthHost,
  extensionPath: string,
  rows: Partial<HealthInput>,
): HealthInput {
  const schemasDir = path.join(extensionPath, "schemas");
  return {
    vscodeVersion: fake.vscodeVersion,
    declaredPack: ["pub.one"],
    installed: fake.extensions,
    toolchain: rows.toolchain ?? toolchainRow("", "installation"),
    schemas: checkBundledSchemas(SCHEMAS, schemasDir, SCHEMAS),
    ...rows,
  };
}

// --- Check Editor Tooling -------------------------------------------------------

test("Check Editor Tooling records no tree status, and answers through its run indicator and a notification", async () => {
  // The healthy machine: the installation on PATH, every declared schema shipped, no project.
  // No status is held by `tsc`: the host has no `recordCommandStatus` member.
  const box = machine({ pathIsInstallation: true });
  const extensionPath = install({ schemas: SCHEMAS });
  const healthy = host(box, extensionPath);
  const { checkEditorTooling } = new EditorHealth(healthy);
  await checkEditorTooling();
  const input = healthInput(healthy, extensionPath, {
    toolchain: toolchainRow(box.installed, "installation", { pathResolution: box.installed }),
  });
  assert.equal(countProblems(input), 0, "the healthy machine has no problem");
  assert.deepEqual(healthy.events, toolingEvents(input, [box.installed]));

  // The toolchain absent: a problem, so a warning; nothing to probe.
  const broken = machine({ installed: false });
  const warned = host(broken, extensionPath);
  await new EditorHealth(warned).checkEditorTooling();
  const problemInput = healthInput(warned, extensionPath, {
    toolchain: toolchainRow(broken.installed, "installation", { exists: false }),
  });
  assert.ok(countProblems(problemInput) > 0);
  assert.deepEqual(warned.events, toolingEvents(problemInput, []));
});

test("the health check passes the hook reading and the PATH probe into HealthInput", async () => {
  // A Copilot project whose hook is this release's; the setting names the swcraft on PATH, so
  // the toolchain row and the model guard's read one executable, probed once.
  const box = machine({ onPath: true });
  const extensionPath = install({ schemas: SCHEMAS });
  const dir = project({ ".github/copilot-instructions.md": "mine\n" });
  fs.mkdirSync(path.dirname(hookPath(dir)), { recursive: true });
  fs.writeFileSync(hookPath(dir), asset(HOOK_ASSET_NAME));
  const fake = host(box, extensionPath);
  fake.project = dir;
  fake.setting = box.onPath;
  await new EditorHealth(fake).checkEditorTooling();
  const bundled = (name: string) =>
    fs.readFileSync(path.join(onboardingAssetsDir(extensionPath), name));
  const input = healthInput(fake, extensionPath, {
    toolchain: toolchainRow(box.onPath, "setting", { pathResolution: box.onPath }),
    agentProfile: checkAgentProfile(undefined, bundled(AGENT_ASSET_NAME)),
    modelGuard: checkModelGuard({
      hook: fs.readFileSync(hookPath(dir)),
      bundled: bundled(HOOK_ASSET_NAME),
      pathResolution: box.onPath,
      pathVersion: printed(VERSION),
      extensionVersion: VERSION,
    }),
  });
  assert.deepEqual(fake.events, toolingEvents(input, [box.onPath]));
  assert.equal(fake.queries.get("executableSetting"), 1, "the toolchain row reads the setting");

  // No setting: the installation and the swcraft on PATH, each probed once though two rows read
  // PATH's; a hook that differs from this release's is the model guard's finding.
  const other = machine({ onPath: true });
  const unset = host(other, extensionPath);
  unset.project = dir;
  unset.versions.set(other.onPath, printed("0.9.0"));
  fs.writeFileSync(hookPath(dir), "{}\n", { encoding: "utf8" });
  await new EditorHealth(unset).checkEditorTooling();
  const differing = healthInput(unset, extensionPath, {
    toolchain: toolchainRow(other.installed, "installation", { pathResolution: other.onPath }),
    agentProfile: checkAgentProfile(undefined, bundled(AGENT_ASSET_NAME)),
    modelGuard: checkModelGuard({
      hook: fs.readFileSync(hookPath(dir)),
      bundled: bundled(HOOK_ASSET_NAME),
      pathResolution: other.onPath,
      pathVersion: printed("0.9.0"),
      extensionVersion: VERSION,
    }),
  });
  assert.deepEqual(unset.events, toolingEvents(differing, [other.installed, other.onPath]));
});

/**
 * Check Editor Tooling over a project set up beside Codex whose `AGENTS.md` holds *agentsMd* and
 * whose profile is the bundled *held* asset; the events and the input they are expected from,
 * the profile row compared with the bundled *expected* asset.
 */
async function besideCodex(
  agentsMd: string,
  held: (profile: { asset: string }) => string,
  expected: (profile: { asset: string }) => string,
): Promise<{ events: string[]; expectedEvents: string[]; agentProfile: ResourceHealth }> {
  const box = machine({ onPath: true });
  const extensionPath = install({ schemas: SCHEMAS });
  const bundled = (name: string) =>
    fs.readFileSync(path.join(onboardingAssetsDir(extensionPath), name));
  const { profile } = loadClientTable(onboardingAssetsDir(extensionPath)).copilotCompanionSettings;
  const dir = project({
    ".github/copilot-instructions.md": "mine\n",
    ".codex/config.toml": "",
    "AGENTS.md": agentsMd,
  });
  fs.mkdirSync(path.dirname(hookPath(dir)), { recursive: true });
  fs.writeFileSync(hookPath(dir), asset(HOOK_ASSET_NAME));
  fs.mkdirSync(path.dirname(agentProfilePath(dir)), { recursive: true });
  fs.writeFileSync(agentProfilePath(dir), bundled(held(profile)));
  const fake = host(box, extensionPath);
  fake.project = dir;
  fake.setting = box.onPath;
  await new EditorHealth(fake).checkEditorTooling();
  const agentProfile = checkAgentProfile(bundled(held(profile)), bundled(expected(profile)));
  const input = healthInput(fake, extensionPath, {
    toolchain: toolchainRow(box.onPath, "setting", { pathResolution: box.onPath }),
    agentProfile,
    modelGuard: checkModelGuard({
      hook: fs.readFileSync(hookPath(dir)),
      bundled: bundled(HOOK_ASSET_NAME),
      pathResolution: box.onPath,
      pathVersion: printed(VERSION),
      extensionVersion: VERSION,
    }),
  });
  return { events: fake.events, expectedEvents: toolingEvents(input, [box.onPath]), agentProfile };
}

test("the agent profile row compares a project set up beside Codex over SWCraft's AGENTS.md with the companion profile", async () => {
  const { events, expectedEvents, agentProfile } = await besideCodex(
    `${MARKDOWN_MARKER_LINE}\n# SWCraft\n`,
    (profile) => profile.asset,
    (profile) => profile.asset,
  );
  assert.equal(agentProfile.status, "ok");
  assert.deepEqual(events, expectedEvents);
});

test("the agent profile row compares a project beside Codex over its own AGENTS.md with the whole profile", async () => {
  // The companion profile there leaves Copilot without SWCraft's instructions: the row says so.
  const { events, expectedEvents, agentProfile } = await besideCodex(
    "# Our own agents\n",
    (profile) => profile.asset,
    () => AGENT_ASSET_NAME,
  );
  assert.equal(agentProfile.status, "warning");
  assert.deepEqual(events, expectedEvents);
});

test("an unreadable client table is a channel line, and the agent profile row is a problem, never a silent pass", async () => {
  const box = machine({ onPath: true });
  const extensionPath = install({ schemas: SCHEMAS });
  const assets = onboardingAssetsDir(extensionPath);
  fs.writeFileSync(path.join(assets, "clients.json"), "not json", "utf8");
  const dir = project({ ".github/copilot-instructions.md": "mine\n" });
  fs.mkdirSync(path.dirname(agentProfilePath(dir)), { recursive: true });
  fs.writeFileSync(agentProfilePath(dir), asset(AGENT_ASSET_NAME));
  const fake = host(box, extensionPath);
  fake.project = dir;
  fake.setting = box.onPath;
  await new EditorHealth(fake).checkEditorTooling();
  const unreadable = fake.events.filter((event) =>
    event.startsWith("channel SWCraft: the bundled client table could not be read ("),
  );
  assert.equal(unreadable.length, 1, fake.events.join("\n"));
  assert.ok(
    unreadable[0].endsWith("so the Copilot rows were judged without it. Reinstall the extension."),
  );
  assert.ok(
    fake.events.indexOf(unreadable[0]) < fake.events.indexOf("channel shown"),
    "before the report",
  );
  // The bundled profile to compare with is not known, so the row is the bundled profile's problem.
  const row = checkAgentProfile(asset(AGENT_ASSET_NAME), undefined);
  assert.equal(row.status, "missing");
  assert.ok(
    fake.events.some((event) => event.startsWith("channel ") && event.includes(row.message)),
    fake.events.join("\n"),
  );
});

test("the health check reads PATH once: an edit of PATH during a probe reaches neither row", async () => {
  const box = machine({ onPath: true });
  const extensionPath = install({ schemas: SCHEMAS });
  const dir = project({ ".github/copilot-instructions.md": "mine\n" });
  fs.mkdirSync(path.dirname(hookPath(dir)), { recursive: true });
  fs.writeFileSync(hookPath(dir), asset(HOOK_ASSET_NAME));
  const fake = host(box, extensionPath);
  fake.project = dir;
  const release = fake.hold("probe");
  const check = new EditorHealth(fake).checkEditorTooling();
  await settle();
  assert.equal(fake.events.at(-1), `probe ${box.installed}`, "held at the toolchain row's probe");
  // An empty directory: a second PATH reading would find no swcraft on it.
  fake.env = { ...box.environment, env: { ...box.environment.env, PATH: tempDir() } };
  release();
  await check;
  const bundled = (name: string) =>
    fs.readFileSync(path.join(onboardingAssetsDir(extensionPath), name));
  const input = healthInput(fake, extensionPath, {
    toolchain: toolchainRow(box.installed, "installation", { pathResolution: box.onPath }),
    agentProfile: checkAgentProfile(undefined, bundled(AGENT_ASSET_NAME)),
    modelGuard: checkModelGuard({
      hook: fs.readFileSync(hookPath(dir)),
      bundled: bundled(HOOK_ASSET_NAME),
      pathResolution: box.onPath,
      pathVersion: printed(VERSION),
      extensionVersion: VERSION,
    }),
  });
  assert.deepEqual(fake.events, toolingEvents(input, [box.installed, box.onPath]));
});

test("the health check reads the declared pack from the extension's own packageJSON", async () => {
  assert.deepEqual(declaredPack({ extensionPack: ["a.b", "c.d"] }), ["a.b", "c.d"]);
  assert.deepEqual(declaredPack({}), []);
  assert.deepEqual(declaredPack({ extensionPack: "a.b" }), []);
  assert.deepEqual(declaredPack(undefined), []);
  // Through the command: the report's pack rows follow the `packageJSON` member.
  const box = machine({ pathIsInstallation: true });
  const extensionPath = install({ schemas: SCHEMAS });
  for (const pack of [["pub.one", "pub.two"], undefined]) {
    const fake = host(box, extensionPath, { ...MANIFEST, extensionPack: pack });
    await new EditorHealth(fake).checkEditorTooling();
    const input = healthInput(fake, extensionPath, {
      declaredPack: pack ?? [],
      toolchain: toolchainRow(box.installed, "installation", { pathResolution: box.installed }),
    });
    assert.deepEqual(fake.events, toolingEvents(input, [box.installed]));
  }
  assert.deepEqual(
    installedExtensionOf("x.y", { version: "2.0.0", engines: { vscode: "^1.90.0" } }),
    { id: "x.y", version: "2.0.0", engineRange: "^1.90.0" },
  );
  assert.deepEqual(installedExtensionOf("x.y", { version: 2, engines: { vscode: 1 } }), {
    id: "x.y",
    version: undefined,
    engineRange: undefined,
  });
  assert.deepEqual(installedExtensionOf("x.y", undefined), {
    id: "x.y",
    version: undefined,
    engineRange: undefined,
  });
  assert.equal(declaredVersion({ version: "3.4.5" }), "3.4.5");
  assert.equal(declaredVersion({ version: 3 }), "");
  assert.equal(declaredVersion(undefined), "");
});

test("the health check reads the required schema inventory from the extension's own packageJSON", async () => {
  assert.equal(declaredSchemaSource(MANIFEST), MANIFEST.contributes?.yamlValidation);
  assert.equal(declaredSchemaSource({}), undefined);
  assert.equal(declaredSchemaSource(undefined), undefined);
  const declared = declaredSchemaFiles(declaredSchemaSource(MANIFEST));
  assert.deepEqual(declared, SCHEMAS);
  const box = machine({ pathIsInstallation: true });
  // A declared schema missing on disk (a file that is no schema does not count), and a
  // `schemas/` directory that cannot be read: each its own finding.
  // A directory holding no schema file at all is the empty finding, not a missing schema.
  const cases: Array<[string[] | undefined, string[] | undefined]> = [
    [["swc.schema.json", "notes.txt"], ["swc.schema.json"]],
    [["notes.txt"], []],
    [undefined, undefined],
  ];
  for (const [schemas, inventory] of cases) {
    const extensionPath = install({ schemas });
    const fake = host(box, extensionPath);
    await new EditorHealth(fake).checkEditorTooling();
    const schemasDir = path.join(extensionPath, "schemas");
    const row = checkBundledSchemas(inventory, schemasDir, declared);
    assert.notEqual(row.status, "ok");
    const input = healthInput(fake, extensionPath, {
      schemas: row,
      toolchain: toolchainRow(box.installed, "installation", { pathResolution: box.installed }),
    });
    assert.deepEqual(fake.events, toolingEvents(input, [box.installed]));
  }
});

test("a project set up for another client alone gets copilotNotUsed's two rows, and nothing is compared", async () => {
  // Claude Code's server file alone: both Copilot rows say why nothing was checked, and the
  // swcraft on PATH, which only the model guard reads, is never probed.
  const box = machine({ onPath: true });
  const extensionPath = install({ schemas: SCHEMAS });
  const fake = host(box, extensionPath);
  fake.project = project({ ".mcp.json": MCP_JSON });
  await new EditorHealth(fake).checkEditorTooling();
  const input = healthInput(fake, extensionPath, {
    toolchain: toolchainRow(box.installed, "installation", { pathResolution: box.onPath }),
    agentProfile: copilotNotUsed("Copilot agent profile", COPILOT_LABEL),
    modelGuard: copilotNotUsed("Copilot model guard", COPILOT_LABEL),
  });
  assert.deepEqual(fake.events, toolingEvents(input, [box.installed]));
});

// --- The toolchain readings ---------------------------------------------------------

test("the toolchain readings take the setting they are given, never the host's", async () => {
  const box = machine({ onPath: true });
  const fake = host(box, install());
  fake.setting = box.onPath;
  fake.versions.set(box.installed, printed("2.0.0"));
  const health = new EditorHealth(fake);
  assert.equal(await health.installedToolchainVersion(undefined), "2.0.0");
  assert.deepEqual(
    await health.readToolchainHealth(undefined),
    toolchainRow(box.installed, "installation", {
      pathResolution: box.onPath,
      version: printed("2.0.0"),
    }),
  );
  assert.equal(fake.queries.get("executableSetting"), undefined);
  assert.equal(await health.installedToolchainVersion(box.onPath), VERSION);
  // A probe that fails or prints no version reads as no version; an absent one is not probed.
  fake.versions.set(box.installed, { ok: false, output: "" });
  assert.equal(await health.installedToolchainVersion(undefined), undefined);
  fake.versions.set(box.installed, { ok: true, output: "garbage!\n" });
  assert.equal(await health.installedToolchainVersion(undefined), undefined);
  const absent = machine({ installed: false });
  const none = host(absent, install());
  assert.equal(await new EditorHealth(none).installedToolchainVersion(undefined), undefined);
  assert.deepEqual(none.events, []);
});

test("resolutionOf: the setting when it names a path, otherwise the installation", () => {
  const box = machine();
  assert.deepEqual(resolutionOf(undefined, box.environment), {
    executable: box.installed,
    source: "installation",
    exists: true,
  });
  assert.deepEqual(resolutionOf("  ", box.environment), {
    executable: box.installed,
    source: "installation",
    exists: true,
  });
  const missing = path.join(box.pathDir, "nowhere");
  assert.deepEqual(resolutionOf(missing, box.environment), {
    executable: missing,
    source: "setting",
    exists: false,
  });
});

// --- The client swcraft check -------------------------------------------------------

/** The warning the check gives for *dir* with *own* and *onPath*, each probe answered by *versions*. */
async function expectedWarning(
  dir: string,
  own: string,
  onPath: string,
  versions: Map<string, VersionProbe>,
): Promise<string | undefined> {
  const clientFiles = presentClientServerFiles(dir, TABLE, readTextOrUndefined);
  return clientSwcraftWarning(
    await checkClientSwcraft({
      clientFiles,
      own: { executable: own, source: "setting", exists: true },
      onPath,
      platform: PLATFORM,
      realpath: (candidate) => fs.realpathSync(candidate),
      probe: async (executable) => versions.get(executable) ?? printed(VERSION),
    }),
    clientFiles,
  );
}

test("the client swcraft check: no client file is not checked, another swcraft on PATH is one warning, then none", async () => {
  const box = machine({ onPath: true });
  const own = executable(path.join(tempDir(), PATH_NAME));
  const fake = host(box, install());
  fake.setting = own;
  fake.versions.set(box.onPath, printed("0.9.0"));
  const health = new EditorHealth(fake);
  await health.checkClientSwcraftOnPath(project());
  assert.deepEqual(fake.events, [], "a project without a client server file is not checked");

  const dir = project({ ".mcp.json": MCP_JSON });
  await health.checkClientSwcraftOnPath(dir);
  const warning = await expectedWarning(dir, own, box.onPath, fake.versions);
  assert.ok(warning !== undefined);
  assert.deepEqual(fake.events, [`probe ${own}`, `probe ${box.onPath}`, `warn ${warning}`]);
  // However often it is called: one warning.
  await health.checkClientSwcraftOnPath(dir);
  await health.checkClientSwcraftOnPath();
  assert.equal(fake.events.length, 3);
});

test("the client swcraft check reads the window's project when it is given none", async () => {
  const box = machine({ onPath: true });
  const own = executable(path.join(tempDir(), PATH_NAME));
  const fake = host(box, install());
  fake.setting = own;
  fake.project = project({ ".mcp.json": MCP_JSON });
  await new EditorHealth(fake).checkClientSwcraftOnPath();
  const warning = await expectedWarning(fake.project, own, box.onPath, fake.versions);
  assert.equal(fake.queries.get("projectDir"), 1);
  assert.deepEqual(fake.events.at(-1), `warn ${warning}`);
  // No project in the window: nothing is read.
  const empty = host(box, install());
  await new EditorHealth(empty).checkClientSwcraftOnPath();
  assert.deepEqual(empty.events, []);
  // The client table is the install's: an install without it is a rejection, logged by the caller.
  const bare = host(box, install({ assets: false }));
  bare.setting = own;
  await assert.rejects(new EditorHealth(bare).checkClientSwcraftOnPath(fake.project));
});

test("the client swcraft check looks a bare swcraft up among PATH's executable files", async (t) => {
  // A capability probe, never a platform check: where a file without an execute bit still
  // passes X_OK (Windows reads X_OK as existence), the lookup cannot skip it.
  const probe = path.join(tempDir(), "probe");
  fs.writeFileSync(probe, "", { encoding: "utf8", mode: 0o644 });
  fs.chmodSync(probe, 0o644);
  let passesXOk = true;
  try {
    fs.accessSync(probe, fs.constants.X_OK);
  } catch {
    passesXOk = false;
  }
  if (passesXOk) {
    t.skip("a file without an execute bit passes X_OK here");
    return;
  }
  const box = machine({ onPath: true });
  const first = tempDir();
  const skipped = path.join(first, PATH_NAME);
  fs.writeFileSync(skipped, "#!/bin/sh\n", { encoding: "utf8", mode: 0o644 });
  fs.chmodSync(skipped, 0o644);
  box.environment.env = { ...box.environment.env, PATH: [first, box.pathDir].join(path.delimiter) };
  const own = executable(path.join(tempDir(), PATH_NAME));
  const fake = host(box, install());
  fake.setting = own;
  const dir = project({ ".mcp.json": MCP_JSON });
  await new EditorHealth(fake).checkClientSwcraftOnPath(dir);
  const warning = await expectedWarning(dir, own, box.onPath, fake.versions);
  assert.deepEqual(fake.events, [`probe ${own}`, `probe ${box.onPath}`, `warn ${warning}`]);
  assert.equal(
    fake.events.some((event) => event.includes(skipped)),
    false,
  );
});

test("logClientSwcraftFailure logs a failed reading and raises nothing", (t) => {
  const logged: unknown[][] = [];
  t.mock.method(console, "error", (...args: unknown[]) => {
    logged.push(args);
  });
  logClientSwcraftFailure(new Error("no table"));
  logClientSwcraftFailure("a string");
  assert.equal(logged.length, 2);
  assert.match(String(logged[0][0]), /\(no table\)/);
  assert.match(String(logged[1][0]), /\(a string\)/);
});

// --- The agent profile notice -------------------------------------------------------

/** The notice's question event. */
const ASK = `ask ${AGENT_PROFILE_NOTICE} ${JSON.stringify([ADD_AGENT_PROFILE_CHOICE, DISMISS_AGENT_PROFILE_CHOICE])}`;

test("the notice's Add writes the Copilot plan through the exclusive copy, keeps an existing file and never runs swcraft", async () => {
  const box = machine({ onPath: true });
  const dir = project({ ".github/copilot-instructions.md": "mine\n" });
  const fake = host(box, install());
  fake.project = dir;
  fake.answer = ADD_AGENT_PROFILE_CHOICE;
  await new EditorHealth(fake).offerAgentProfile();
  // The table's Copilot plan, less the file that was there.
  const plan = planAgentProfileNotice(dir, TABLE);
  const kept = path.join(dir, ".github", "copilot-instructions.md");
  const written = plan.fileCopies.filter((copy) => copy.destPath !== kept);
  assert.ok(written.length > 0 && written.length < plan.fileCopies.length);
  for (const copy of written) {
    assert.deepEqual(fs.readFileSync(copy.destPath), asset(copy.assetName), copy.destPath);
  }
  assert.equal(fs.readFileSync(kept, "utf8"), "mine\n");
  assert.ok(plan.fileCopies.some((copy) => copy.assetName === INSTRUCTIONS_ASSET_NAME));
  const names = written.map((copy) => path.relative(dir, copy.destPath).split(path.sep).join("/"));
  assert.deepEqual(fake.events, [ASK, `inform ${agentProfileAddedMessage(names)}`]);
});

test("the notice's Add after every planned file appeared while it was open writes nothing and says so", async () => {
  const box = machine();
  const dir = project();
  const fake = host(box, install());
  fake.project = dir;
  fake.answer = ADD_AGENT_PROFILE_CHOICE;
  const release = fake.hold("ask");
  const offered = new EditorHealth(fake).offerAgentProfile();
  await settle();
  const plan = planAgentProfileNotice(dir, TABLE);
  for (const copy of plan.fileCopies) {
    fs.mkdirSync(path.dirname(copy.destPath), { recursive: true });
    fs.writeFileSync(copy.destPath, "mine\n", { encoding: "utf8" });
  }
  release();
  await offered;
  assert.deepEqual(fake.events, [ASK, `inform ${AGENT_PROFILE_NOTHING_WRITTEN_MESSAGE}`]);
  for (const copy of plan.fileCopies) {
    assert.equal(fs.readFileSync(copy.destPath, "utf8"), "mine\n", copy.destPath);
  }
});

test("the notice's Not for this workspace is remembered once, and a dismissal writes nothing", async () => {
  const box = machine();
  for (const [answer, remembered] of [
    [DISMISS_AGENT_PROFILE_CHOICE, ["remember dismissed"]],
    [undefined, []],
  ] as const) {
    const dir = project();
    const fake = host(box, install());
    fake.project = dir;
    fake.answer = answer;
    await new EditorHealth(fake).offerAgentProfile();
    assert.deepEqual(fake.events, [ASK, ...remembered]);
    assert.deepEqual(fs.readdirSync(dir), [MANIFEST_FILENAME], "nothing written");
  }
});

test("the notice is offered only in a project without the profile, not dismissed, that uses Copilot", async () => {
  const box = machine();
  const cases: Array<[string, (fake: FakeEditorHealthHost) => void]> = [
    [
      "no project",
      (fake) => {
        fake.project = undefined;
      },
    ],
    [
      "dismissed",
      (fake) => {
        fake.dismissed = true;
      },
    ],
    [
      "the profile exists",
      (fake) => {
        const profile = agentProfilePath(fake.project ?? "");
        fs.mkdirSync(path.dirname(profile), { recursive: true });
        fs.writeFileSync(profile, "mine\n", { encoding: "utf8" });
      },
    ],
    [
      "another client's project",
      (fake) => {
        fs.writeFileSync(path.join(fake.project ?? "", ".mcp.json"), MCP_JSON, {
          encoding: "utf8",
        });
      },
    ],
  ];
  for (const [label, arrange] of cases) {
    const fake = host(box, install());
    fake.project = project();
    fake.answer = ADD_AGENT_PROFILE_CHOICE;
    arrange(fake);
    await new EditorHealth(fake).offerAgentProfile();
    assert.deepEqual(fake.events, [], label);
  }
});

test("the notice's Add on an install without its table is one error naming why", async () => {
  const box = machine();
  const extensionPath = install({ assets: false });
  const fake = host(box, extensionPath);
  fake.project = project();
  fake.answer = ADD_AGENT_PROFILE_CHOICE;
  await new EditorHealth(fake).offerAgentProfile();
  let detail = "";
  try {
    loadClientTable(onboardingAssetsDir(extensionPath));
  } catch (error) {
    detail = error instanceof Error ? error.message : String(error);
  }
  assert.notEqual(detail, "");
  assert.deepEqual(fake.events, [ASK, `error ${agentProfileFailedMessage(detail)}`]);
});

// --- The reach table ----------------------------------------------------------------

test("every public method of EditorHealth reaches what EDITOR_HEALTH_REACH says", async () => {
  const box = machine({ onPath: true });
  const own = executable(path.join(tempDir(), PATH_NAME));
  const calls: Record<keyof EditorHealth, (health: EditorHealth) => Promise<unknown>> = {
    checkEditorTooling: (health) => health.checkEditorTooling(),
    readToolchainHealth: (health) => health.readToolchainHealth(undefined),
    readToolchainOnce: async (health) => health.readToolchainOnce(),
    installedToolchainVersion: (health) => health.installedToolchainVersion(undefined),
    checkClientSwcraftOnPath: (health) => health.checkClientSwcraftOnPath(),
    offerAgentProfile: (health) => health.offerAgentProfile(),
  };
  for (const [method, reach] of Object.entries(EDITOR_HEALTH_REACH)) {
    const fake = host(box, install({ schemas: SCHEMAS }));
    fake.setting = own;
    fake.project = project({ ".mcp.json": MCP_JSON, ".github/copilot-instructions.md": "x\n" });
    fake.versions.set(box.onPath, printed("0.9.0"));
    await calls[method as keyof EditorHealth](new EditorHealth(fake));
    assert.equal(
      fake.events.some((event) => event.startsWith("probe ")),
      reach.spawns,
      `${method} spawns`,
    );
    assert.equal(
      fake.events.some((event) => event.startsWith("indicator ")),
      reach.showsIndicator,
      `${method} shows the indicator`,
    );
  }
  // `needsProject` is not driven: EditorHealthHost has no project refusal to call (tsc), so no
  // method can need a project.
});
