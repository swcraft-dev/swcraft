// Onboard Project driven through a recording fake host over temporary trees: the folder dialog
// and its refusal before anything runs, the chat clients' pick, the preflight, `swcraft init`,
// the client files and the companion settings, the closing lines, and what a success re-arms
// (the MCP definitions, the model watch, the Resources view, the client `swcraft` check).
//
// What these do not reach: the host's VS Code implementation in commands.ts (one expression per
// member: which dialog, which quick pick, which channel, which spawn, the `Uri` conversion of the
// dialog's folder), the registration of `swcraft.onboardProject` and the dialogs as VS Code
// draws them.

import assert from "node:assert/strict";
import * as fs from "node:fs";
import * as path from "node:path";
import { test } from "node:test";

import {
  CLIENT_PICK_TITLE,
  type ClientTable,
  clientFilesFor,
  clientLabelsFor,
  clientPickItems,
  conflictWarnings,
  loadClientTable,
  NO_CLIENT_CHOSEN_MESSAGE,
} from "./agentClients";
import {
  buildInitArgv,
  buildPreflightArgv,
  clientTableUnreadableMessage,
  describeRunning,
  mapExitCodeToOutcome,
  onboardingApplyFailedMessage,
  outcomeMessage,
  preflightNotFoundMessage,
} from "./commandCore";
import { FakeOnboardProjectHost, temporaryDirectories } from "./hostFakes";
import {
  AGENT_ASSET_NAME,
  AGENTS_MD_RELATIVE_PATH,
  codexHookOutsideGitMessage,
  fullProfileMessage,
  INSTRUCTIONS_ASSET_NAME,
  keptCompanionMessage,
  onboardedMessages,
  onboardingRefusal,
  planOnboarding,
  writtenFiles,
} from "./onboarding";
import {
  ONBOARD_DIALOG_OPEN_LABEL,
  ONBOARD_DIALOG_TITLE,
  ONBOARD_PROJECT_REACH,
  OnboardProject,
  onboardingAssetsDir,
  onboardingLine,
} from "./onboardProject";
import { MANIFEST_FILENAME } from "./project";
import { exited, ran, settle } from "./testSupport";

const COMMAND_ID = "swcraft.onboardProject";
const EXECUTABLE = "/opt/swcraft/bin/swcraft";
const DIALOG_OPTIONS = JSON.stringify({
  canSelectFiles: false,
  canSelectFolders: true,
  canSelectMany: false,
  openLabel: ONBOARD_DIALOG_OPEN_LABEL,
});
// fixtures/agents/ is the bundled source the extension ships under dist/onboarding-assets/.
const FIXTURES_AGENTS_DIR = path.join(__dirname, "..", "fixtures", "agents");
const TABLE: ClientTable = loadClientTable(FIXTURES_AGENTS_DIR);
const COMPANION = TABLE.copilotCompanionSettings;
/** The table's Codex hook, the file the no-repository line is about. */
const CODEX_HOOK = TABLE.clients.find((client) => client.name === "codex")?.hook ?? undefined;

/** A fresh temporary directory, removed after the file's tests. */
const tempDir = temporaryDirectories("swcraft-onboard-project-");

/** An install whose `dist/onboarding-assets/` holds the bundled assets, or none. */
function install(withAssets = true): string {
  const extensionPath = tempDir();
  if (withAssets) {
    fs.cpSync(FIXTURES_AGENTS_DIR, onboardingAssetsDir(extensionPath), { recursive: true });
  }
  return extensionPath;
}

/**
 * A fake host on a temporary workspace folder whose dialog picks *target*: the folder itself, or
 * its *subfolder* (created) when one is named. Its quick pick answers the clients named *chosen*. The fake `swcraft init`
 * writes the manifest and, when *initWritesSettings*, a `.vscode/settings.json` of its own.
 */
function setup(
  options: { chosen?: string[]; subfolder?: string; initWritesSettings?: boolean } = {},
): { root: string; target: string; host: FakeOnboardProjectHost; onboard: OnboardProject } {
  const root = tempDir();
  const target = options.subfolder === undefined ? root : path.join(root, options.subfolder);
  fs.mkdirSync(target, { recursive: true });
  const host = new FakeOnboardProjectHost(install(), root);
  host.executablePath = EXECUTABLE;
  host.dialogAnswers.push([target]);
  const chosen = options.chosen ?? ["copilot"];
  host.pickAnswer = (items) => items.filter((item) => chosen.includes(item.name));
  host.onSpawn = (argv, cwd) => {
    if (argv[0] !== "init") {
      return;
    }
    fs.writeFileSync(path.join(cwd, MANIFEST_FILENAME), "name: demo\n", { encoding: "utf8" });
    if (options.initWritesSettings === true) {
      const settings = path.join(cwd, ...COMPANION.file.split("/"));
      fs.mkdirSync(path.dirname(settings), { recursive: true });
      fs.writeFileSync(settings, '{ "editor.tabSize": 2 }\n', { encoding: "utf8" });
    }
  };
  return { root, target, host, onboard: new OnboardProject(host) };
}

/** The dialog's event on *defaultPath*. */
function dialogEvent(defaultPath: string | undefined): string {
  return `dialog ${ONBOARD_DIALOG_TITLE} ${defaultPath} ${DIALOG_OPTIONS}`;
}

/** The quick pick's event over the table's items for *scheme*. */
function pickEvent(scheme = "vscode"): string {
  const labels = clientPickItems(TABLE, scheme).map(
    (item) => `${item.label}${item.picked ? "*" : ""}`,
  );
  return `pickMany ${CLIENT_PICK_TITLE} true ${labels.join(",")}`;
}

/** The events from the indicator through the preflight. */
function runStart(target: string): string[] {
  return [
    `indicator ${COMMAND_ID} ${describeRunning(COMMAND_ID)}`,
    "channel shown",
    `channel ${onboardingLine(target)}`,
    `spawn ${EXECUTABLE} ${buildPreflightArgv().join(" ")} @ ${target}`,
  ];
}

/** The events of a success whose closing lines are *closing*. */
function successEnd(target: string, closing: string[]): string[] {
  return [
    `status ${COMMAND_ID} success`,
    "refreshMcp",
    "armModelWatch",
    "updateResourcesAvailable",
    ...closing.map((line) => `channel ${line}`),
    `inform ${closing.join(" ")}`,
    `checkClientSwcraft ${target}`,
    `indicator end ${COMMAND_ID}`,
  ];
}

/** The events of a failure recorded and shown with *message*, *logged* to the channel too. */
function failure(message: string, logged = true): string[] {
  return [
    ...(logged ? [`channel ${message}`] : []),
    `status ${COMMAND_ID} failure ${message}`,
    `error ${message}`,
  ];
}

/**
 * The closing lines of an onboarding of *target* for *chosen* that kept *kept*, the companion
 * file written when *companion*.
 */
function closingFor(
  target: string,
  chosen: string[],
  { kept = [], companion = false }: { kept?: string[]; companion?: boolean } = {},
): string[] {
  const files = clientFilesFor(TABLE, chosen);
  return onboardedMessages(
    target,
    {
      clientLabels: clientLabelsFor(TABLE, chosen),
      written: [
        ...writtenFiles(planOnboarding(target, files), kept),
        ...(companion ? [COMPANION.file] : []),
      ],
      kept,
      warnings: conflictWarnings(TABLE, chosen),
      outsideGit:
        CODEX_HOOK !== undefined && files.includes(CODEX_HOOK)
          ? codexHookOutsideGitMessage(target)
          : undefined,
    },
    TABLE,
  );
}

/** The companion settings file of *target*, parsed, or `undefined` when absent. */
function companionSettings(target: string): Record<string, unknown> | undefined {
  const file = path.join(target, ...COMPANION.file.split("/"));
  return fs.existsSync(file)
    ? (JSON.parse(fs.readFileSync(file, { encoding: "utf8" })) as Record<string, unknown>)
    : undefined;
}

// --- The dialog and the refusal ---------------------------------------------

test("onboardProject: the picker opens on the workspace folder, a nested or enclosing folder is refused before anything runs", async () => {
  // A success opens the dialog on the workspace folder.
  const opened = setup();
  await opened.onboard.run();
  assert.equal(opened.host.events[0], dialogEvent(opened.root));

  // No folder open: the dialog has no default.
  const noFolder = setup();
  noFolder.host.root = undefined;
  await noFolder.onboard.run();
  assert.equal(noFolder.host.events[0], dialogEvent(undefined));

  // A dismissed dialog, or one answered with nothing, ends silently.
  for (const answer of [undefined, []]) {
    const dismissed = setup();
    dismissed.host.dialogAnswers.splice(0, 1, answer);
    await dismissed.onboard.run();
    assert.deepEqual(dismissed.host.events, [dialogEvent(dismissed.root)]);
    assert.equal(dismissed.host.queries.has("workspaceFolders"), false);
  }

  // A folder below a project, and a folder holding a project below it: one channel line, one
  // failure status and one error with the refusal, before any pick, indicator or spawn.
  const nested = setup();
  fs.writeFileSync(path.join(nested.root, MANIFEST_FILENAME), "name: outer\n", {
    encoding: "utf8",
  });
  const inside = path.join(nested.root, "inner");
  fs.mkdirSync(inside);
  nested.host.dialogAnswers.splice(0, 1, [inside]);
  const enclosing = setup();
  fs.mkdirSync(path.join(enclosing.root, "below"));
  fs.writeFileSync(path.join(enclosing.root, "below", MANIFEST_FILENAME), "name: below\n", {
    encoding: "utf8",
  });
  for (const [{ root, host, onboard }, target] of [
    [nested, inside],
    [enclosing, enclosing.root],
  ] as const) {
    await onboard.run();
    const refusal = onboardingRefusal(target, [root]);
    assert.ok(refusal !== undefined, target);
    assert.deepEqual(host.events, [dialogEvent(root), ...failure(refusal)]);
    assert.equal(host.queries.has("executable"), false);
  }
});

// --- The clients' pick ----------------------------------------------------------

test("Onboard Project asks with a multi-select quick pick of the table's clients and stops on a cancel", async () => {
  // The bundled table, its pre-pick following the host's URI scheme, before the indicator.
  for (const scheme of ["vscode", "kiro"]) {
    const { target, host, onboard } = setup();
    host.uriScheme = scheme;
    await onboard.run();
    assert.deepEqual(host.events.slice(1, 3), [pickEvent(scheme), runStart(target)[0]]);
  }

  // A cancel ends silently; an empty pick says nothing was chosen. Neither runs.
  const cancelled = setup();
  cancelled.host.pickAnswer = () => undefined;
  await cancelled.onboard.run();
  assert.deepEqual(cancelled.host.events, [dialogEvent(cancelled.root), pickEvent()]);
  const empty = setup();
  empty.host.pickAnswer = () => [];
  await empty.onboard.run();
  assert.deepEqual(empty.host.events, [
    dialogEvent(empty.root),
    pickEvent(),
    `inform ${NO_CLIENT_CHOSEN_MESSAGE}`,
  ]);

  // A table that cannot be read stops before the pick, nothing written.
  const unreadable = setup();
  unreadable.host.extensionPath = install(false);
  let error: unknown;
  try {
    loadClientTable(onboardingAssetsDir(unreadable.host.extensionPath));
  } catch (err) {
    error = err;
  }
  await unreadable.onboard.run();
  assert.deepEqual(unreadable.host.events, [
    dialogEvent(unreadable.root),
    ...failure(clientTableUnreadableMessage(error)),
  ]);
});

// --- A success: the files, the closing lines, what it re-arms -------------------

test("a successful Onboard Project runs init, writes the clients' files, then re-arms the model watch, the MCP definitions and the client check", async () => {
  const { root, target, host, onboard } = setup({ chosen: ["copilot"] });
  await onboard.run();
  assert.deepEqual(host.events, [
    dialogEvent(root),
    pickEvent(),
    ...runStart(target),
    `spawn ${EXECUTABLE} ${buildInitArgv(target).join(" ")} @ ${target}`,
    ...successEnd(target, closingFor(target, ["copilot"])),
  ]);
  // The machine's installation, read once.
  assert.equal(host.queries.get("executable"), 1);
  for (const file of clientFilesFor(TABLE, ["copilot"])) {
    assert.ok(fs.existsSync(path.join(target, ...file.split("/"))), file);
  }
});

test("Onboard Project skips swcraft init in a folder that has a manifest", async () => {
  const { root, target, host, onboard } = setup({ chosen: ["copilot"] });
  fs.writeFileSync(path.join(target, MANIFEST_FILENAME), "name: mine\n", { encoding: "utf8" });
  await onboard.run();
  assert.deepEqual(host.events, [
    dialogEvent(root),
    pickEvent(),
    ...runStart(target),
    ...successEnd(target, closingFor(target, ["copilot"])),
  ]);
});

test("Onboard Project names every kept file and a folder outside git in the output channel and the notification", async (t) => {
  // A foreign AGENTS.md at a client path is kept; the Codex hook lands in a folder outside git.
  // The folder is one below the workspace folder: everything follows the picked one.
  const { root, target, host, onboard } = setup({ chosen: ["codex"], subfolder: "project" });
  const foreign = path.join(target, "AGENTS.md");
  fs.writeFileSync(foreign, "# my own agents file\n", { encoding: "utf8" });
  await onboard.run();
  assert.ok(CODEX_HOOK !== undefined && clientFilesFor(TABLE, ["codex"]).includes(CODEX_HOOK));
  const outsideGit = codexHookOutsideGitMessage(target);
  const closing = closingFor(target, ["codex"], { kept: [foreign] });
  assert.ok(closing.length >= 3, "the onboarded line, the written files and the kept file");
  assert.deepEqual(host.events, [
    dialogEvent(root),
    pickEvent(),
    ...runStart(target),
    `spawn ${EXECUTABLE} ${buildInitArgv(target).join(" ")} @ ${target}`,
    ...successEnd(target, closing),
  ]);
  assert.equal(fs.readFileSync(foreign, { encoding: "utf8" }), "# my own agents file\n");
  // A capability probe, not a platform check: a temporary directory inside a git repository (a
  // runner's workspace) cannot show the no-repository line; the case with one is below.
  if (outsideGit === undefined) {
    t.skip("the temporary tree is inside a git repository: the no-repository line is not shown");
    return;
  }
  assert.ok(closing.includes(outsideGit), "the no-repository line is among them");
});

test("Onboard Project in a git repository names no folder outside git", async () => {
  const { root, target, host, onboard } = setup({ chosen: ["codex"] });
  fs.mkdirSync(path.join(target, ".git"));
  await onboard.run();
  const closing = closingFor(target, ["codex"]);
  assert.equal(codexHookOutsideGitMessage(target), undefined);
  assert.deepEqual(host.events, [
    dialogEvent(root),
    pickEvent(),
    ...runStart(target),
    `spawn ${EXECUTABLE} ${buildInitArgv(target).join(" ")} @ ${target}`,
    ...successEnd(target, closing),
  ]);
});

// --- The companion settings -----------------------------------------------------

test("Onboard Project writes the companion settings only for the table's rule, after the client files", async () => {
  // The rule's clients: init's own settings file, read as absent before init, is completed.
  const ruled = setup({ chosen: ["copilot", "codex"], initWritesSettings: true });
  await ruled.onboard.run();
  assert.deepEqual(companionSettings(ruled.target), {
    "editor.tabSize": 2,
    ...COMPANION.settings,
  });
  const ruledEnd = successEnd(
    ruled.target,
    closingFor(ruled.target, ["copilot", "codex"], { companion: true }),
  );
  assert.deepEqual(ruled.host.events.slice(-ruledEnd.length), ruledEnd);

  // A choice outside the rule leaves init's file as init wrote it.
  const unruled = setup({ chosen: ["codex"], initWritesSettings: true });
  await unruled.onboard.run();
  assert.deepEqual(companionSettings(unruled.target), { "editor.tabSize": 2 });

  // The companion comes after the client files: a client file that cannot be copied stops the
  // run before it, one failure through the apply message.
  const broken = setup({ chosen: ["copilot", "codex"], initWritesSettings: true });
  const missing = path.join(
    onboardingAssetsDir(broken.host.extensionPath),
    INSTRUCTIONS_ASSET_NAME,
  );
  fs.rmSync(missing);
  let error: unknown;
  try {
    fs.readFileSync(missing);
  } catch (err) {
    error = err;
  }
  await broken.onboard.run();
  assert.deepEqual(companionSettings(broken.target), { "editor.tabSize": 2 });
  assert.deepEqual(broken.host.events.slice(-4), [
    ...failure(onboardingApplyFailedMessage(error)),
    `indicator end ${COMMAND_ID}`,
  ]);
});

test("Onboard Project writes the companion profile beside Codex or Claude Code and the whole profile otherwise", async () => {
  const profilePath = (target: string) => path.join(target, ...COMPANION.profile.file.split("/"));
  const asset = (name: string) => fs.readFileSync(path.join(FIXTURES_AGENTS_DIR, name));
  const ruled = setup({ chosen: ["copilot", "claude"] });
  await ruled.onboard.run();
  assert.ok(fs.readFileSync(profilePath(ruled.target)).equals(asset(COMPANION.profile.asset)));
  const alone = setup({ chosen: ["copilot", "kiro"] });
  await alone.onboard.run();
  assert.ok(fs.readFileSync(profilePath(alone.target)).equals(asset(AGENT_ASSET_NAME)));
});

test("Onboard Project keeps the whole profile beside the project's own AGENTS.md, and says why", async () => {
  const profilePath = (target: string) => path.join(target, ...COMPANION.profile.file.split("/"));
  const { target, host, onboard } = setup({ chosen: ["copilot", "claude"] });
  fs.writeFileSync(path.join(target, AGENTS_MD_RELATIVE_PATH), "# Our own agents\n", "utf8");
  await onboard.run();
  assert.ok(
    fs
      .readFileSync(profilePath(target))
      .equals(fs.readFileSync(path.join(FIXTURES_AGENTS_DIR, AGENT_ASSET_NAME))),
  );
  assert.equal(
    fs.readFileSync(path.join(target, AGENTS_MD_RELATIVE_PATH), "utf8"),
    "# Our own agents\n",
  );
  assert.ok(
    host.events.includes(`channel ${fullProfileMessage(TABLE, "agents-md-not-swcraft")}`),
    host.events.join("\n"),
  );
});

test("Onboard Project keeps the whole profile where the settings turn AGENTS.md off, and names the key", async () => {
  const profilePath = (target: string) => path.join(target, ...COMPANION.profile.file.split("/"));
  const { target, host, onboard } = setup({ chosen: ["copilot", "codex"] });
  const settings = path.join(target, ...COMPANION.file.split("/"));
  fs.mkdirSync(path.dirname(settings), { recursive: true });
  fs.writeFileSync(settings, '{ "chat.useAgentsMdFile": false }\n', "utf8");
  await onboard.run();
  assert.ok(
    fs
      .readFileSync(profilePath(target))
      .equals(fs.readFileSync(path.join(FIXTURES_AGENTS_DIR, AGENT_ASSET_NAME))),
  );
  for (const line of [
    keptCompanionMessage(target, COMPANION, settings, "agents-md-off"),
    fullProfileMessage(TABLE, "agents-md-off"),
  ]) {
    assert.ok(host.events.includes(`channel ${line}`), line);
  }
  assert.equal(fs.readFileSync(settings, "utf8"), '{ "chat.useAgentsMdFile": false }\n');
});

// --- The failures: nothing re-armed ---------------------------------------------

test("a refused preflight writes nothing and re-arms nothing", async () => {
  for (const run of [exited(1), exited(null, { spawnFailed: true })]) {
    const { root, target, host, onboard } = setup();
    host.runs.push(run);
    await onboard.run();
    assert.deepEqual(host.events, [
      dialogEvent(root),
      pickEvent(),
      ...runStart(target),
      ...failure(preflightNotFoundMessage(EXECUTABLE)),
      `indicator end ${COMMAND_ID}`,
    ]);
    assert.deepEqual(fs.readdirSync(target), []);
  }
});

test("a failed swcraft init writes no client file and re-arms nothing", async () => {
  const { root, target, host, onboard } = setup();
  host.runs.push(ran(""), exited(2));
  host.onSpawn = undefined;
  await onboard.run();
  const message = outcomeMessage("Onboard Project (swcraft init)", mapExitCodeToOutcome(2));
  assert.ok(message !== undefined);
  assert.deepEqual(host.events, [
    dialogEvent(root),
    pickEvent(),
    ...runStart(target),
    `spawn ${EXECUTABLE} ${buildInitArgv(target).join(" ")} @ ${target}`,
    ...failure(message, false),
    `indicator end ${COMMAND_ID}`,
  ]);
  assert.deepEqual(fs.readdirSync(target), []);
});

// --- A prompt is not a run ----------------------------------------------------

test("a prompt is not a run: Onboard Project's indicator starts on the answer, never over the folder dialog", async () => {
  const { root, target, host, onboard } = setup();
  const release = host.hold("openDialog");
  const running = onboard.run();
  await settle();
  assert.deepEqual(host.events, [dialogEvent(root)]);
  release();
  await running;
  assert.deepEqual(host.events.slice(0, 3), [dialogEvent(root), pickEvent(), runStart(target)[0]]);
});

// --- The reach table, and a method off its instance -----------------------------------

test("every public method reaches what ONBOARD_PROJECT_REACH says", async () => {
  for (const [method, reach] of Object.entries(ONBOARD_PROJECT_REACH)) {
    const { host, onboard } = setup();
    await onboard[method as keyof OnboardProject]();
    assert.equal(
      host.events.some((event) => event.startsWith("spawn ")),
      reach.spawns,
      `${method} spawns`,
    );
    assert.equal(
      host.events.some((event) => event.startsWith("indicator ")),
      reach.showsIndicator,
      `${method} shows the indicator`,
    );
  }
  // `needsProject` is not driven: OnboardProjectHost has no project refusal to call (tsc), so no
  // method can need a project.
});

test("Onboard Project taken off its instance keeps it", async () => {
  const { root, target, host, onboard } = setup();
  const { run } = onboard;
  await run();
  assert.deepEqual(host.events.slice(0, 3), [dialogEvent(root), pickEvent(), runStart(target)[0]]);
  assert.equal(host.events.at(-1), `indicator end ${COMMAND_ID}`);
});
