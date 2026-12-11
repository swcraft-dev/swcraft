// The Test Tables press driven through a recording fake host over a temporary copy of
// `examples/basic`, its bundle written by the fake run from the committed fixture: the tab's
// panel and its options, one press at a time from every entry point, the pick before the run,
// the refusal page, the empty and unreadable pages with the unreadable line, the tables, the
// ready message on every way out that rendered nothing, and the tab's two messages.
//
// What these do not reach: the host's VS Code implementation in commands.ts (one expression per
// member: which channel, which spawn, which run indicator, which webview), the annotations
// pick's VS Code side (the quick pick, the dialog, the setting) and the webview as VS Code
// draws it. The reader, the pages and the pick's decision are testTablesTab.test.ts's.

import assert from "node:assert/strict";
import * as fs from "node:fs";
import * as path from "node:path";
import { after, test } from "node:test";

import { describeRunning, SPAWNING_COMMAND_LABELS } from "./commandCore";
import {
  type DiagramsProject,
  diagramsProject,
  exited,
  FAKE_COLUMNS,
  FakeTestTablesPressHost,
  settle,
} from "./testSupport";
import {
  TEST_TABLES_PRESS_REACH,
  TestTablesPress,
  testTablesUnreadableLine,
} from "./testTablesPress";
import {
  readTestTables,
  TEST_TABLES_DIRECTORY,
  TEST_TABLES_MANIFEST,
  TEST_TABLES_READY_MESSAGE,
  TEST_TABLES_TAB_TITLE,
  TEST_TABLES_VIEW_TYPE,
  testTablesArgv,
  testTablesEmptyPage,
  testTablesPage,
  testTablesRefusalPage,
  testTablesUnreadablePage,
} from "./testTablesTab";

const TEST_TABLES = "swcraft.testTables";
// tsc emits src/**/*.ts -> out/, so the committed fixture is one level up, in src/.
const FIXTURE = path.join(__dirname, "..", "src", "fixtures", "test-tables");

const projects: DiagramsProject[] = [];
after(() => {
  for (const project of projects) {
    fs.rmSync(project.root, { recursive: true, force: true });
  }
});

/** A temporary project and a fake host on it; its `dist_root` is `<root>/dist`. */
function setup(): { project: DiagramsProject; host: FakeTestTablesPressHost; dist: string } {
  const project = diagramsProject();
  projects.push(project);
  return {
    project,
    host: new FakeTestTablesPressHost(project.resolved),
    dist: path.join(project.root, "dist"),
  };
}

/** The committed bundle, copied into *dist* as the CLI writes it. */
function writeBundle(dist: string): void {
  const directory = path.join(dist, TEST_TABLES_DIRECTORY);
  fs.mkdirSync(directory, { recursive: true });
  for (const name of fs.readdirSync(FIXTURE)) {
    fs.copyFileSync(path.join(FIXTURE, name), path.join(directory, name));
  }
}

/** The CSP nonce a page was rendered with. */
function nonceOf(html: string): string {
  const match = /'nonce-([A-Za-z0-9+/=]+)'/.exec(html);
  assert.ok(match !== null, "the page carries a nonce");
  return match[1];
}

/** The events of a run with no annotations folder, from the channel to the outcome. */
function runEvents(host: FakeTestTablesPressHost, project: DiagramsProject, exit = 0): string[] {
  return [
    "channel shown",
    `indicator ${TEST_TABLES} ${describeRunning(TEST_TABLES)}`,
    `spawn ${host.executablePath} ${testTablesArgv("swcraft.yaml", undefined).join(" ")} @ ${project.root}`,
    `indicator end ${TEST_TABLES}`,
    `outcome ${TEST_TABLES} ${SPAWNING_COMMAND_LABELS[TEST_TABLES]} ${exit}`,
  ];
}

const CREATE = `create ${TEST_TABLES_VIEW_TYPE} ${TEST_TABLES_TAB_TITLE} ${FAKE_COLUMNS.active} false ${JSON.stringify({ enableScripts: true, localResourceRoots: [] })}`;

test("the tab is one panel per window in the active column, scripts on, no retained context, made again after a close", async () => {
  const { project, host, dist } = setup();
  host.onSpawn = () => writeBundle(dist);
  const press = new TestTablesPress(host);
  await press.press();
  assert.deepEqual(host.events, [...runEvents(host, project), CREATE]);
  assert.equal(host.panel.options.retainContextWhenHidden, undefined);
  host.events.length = 0;
  await press.press();
  assert.deepEqual(host.events, [...runEvents(host, project), "reveal undefined false"]);
  assert.equal(host.panels.length, 1, "a second press reveals the one panel");
  host.panel.close();
  host.events.length = 0;
  await press.press();
  assert.deepEqual(host.events, [...runEvents(host, project), CREATE]);
  assert.equal(host.panels.length, 2, "a closed panel is made again");
});

test("one press at a time: a press, the tab's Generate and its Change… run nothing while one runs", async () => {
  const { project, host, dist } = setup();
  host.onSpawn = () => writeBundle(dist);
  const press = new TestTablesPress(host);
  await press.press();
  const panel = host.panel;
  host.events.length = 0;
  host.queries.clear();
  const release = host.hold("spawn");
  const first = press.press();
  await settle();
  const before = [...host.events];
  await press.press();
  await press.press({ change: true });
  panel.receive({ type: "generate" });
  panel.receive({ type: "changeAnnotations" });
  await settle();
  assert.deepEqual(host.events, before, "nothing ran beside the held press");
  assert.equal(host.queries.get("resolveManifestOrNotify"), 1);
  release();
  await first;
  assert.deepEqual(host.events, [...runEvents(host, project), "reveal undefined false"]);
  // The flag is down again once the press rendered.
  host.events.length = 0;
  await press.press();
  assert.equal(host.events.filter((event) => event.startsWith("spawn ")).length, 1);
});

test("the annotations folder is asked before the run is shown, and Esc ends the press before any run", async () => {
  const { project, host, dist } = setup();
  host.onSpawn = () => writeBundle(dist);
  host.remembered = undefined;
  host.picked = "choose";
  host.folder = path.join(project.root, "annotations");
  const release = host.hold("pickAnnotations");
  const press = new TestTablesPress(host);
  const pressed = press.press();
  await settle();
  assert.deepEqual(host.events, ["pick choose,none"], "no channel, no indicator over the pick");
  release();
  await pressed;
  assert.deepEqual(host.events.slice(0, 5), [
    "pick choose,none",
    "folder dialog",
    "remember annotations",
    "channel shown",
    `indicator ${TEST_TABLES} ${describeRunning(TEST_TABLES)}`,
  ]);
  assert.ok(
    host.events.includes(
      `spawn ${host.executablePath} ${testTablesArgv("swcraft.yaml", host.folder).join(" ")} @ ${project.root}`,
    ),
  );
  assert.equal(host.queries.get(`annotationsHost ${project.root} ${project.root}`), 1);

  const { host: dismissed } = setup();
  dismissed.remembered = undefined;
  dismissed.picked = undefined;
  await new TestTablesPress(dismissed).press();
  assert.deepEqual(dismissed.events, ["pick choose,none"], "Esc runs nothing");
});

test("a failed run renders the refusal page alone, never the bundle on disk", async () => {
  const { project, host, dist } = setup();
  writeBundle(dist);
  host.run = exited(2, { stderr: "Error: no\n" });
  await new TestTablesPress(host).press();
  assert.deepEqual(host.events, [...runEvents(host, project, 2), CREATE]);
  const html = host.panel.webview.html;
  assert.equal(html, testTablesRefusalPage(nonceOf(html)));
});

test("a run renders the tables, the empty page, or the unreadable page with its line in the channel", async () => {
  const { project, host, dist } = setup();
  host.remembered = "";
  host.onSpawn = () => writeBundle(dist);
  const press = new TestTablesPress(host);
  await press.press();
  const read = readTestTables(dist);
  assert.equal(read.kind, "tables");
  let html = host.panel.webview.html;
  if (read.kind === "tables") {
    assert.equal(html, testTablesPage(read, { nonce: nonceOf(html), annotations: "" }));
  }

  fs.rmSync(path.join(dist, TEST_TABLES_DIRECTORY), { recursive: true, force: true });
  host.onSpawn = undefined;
  host.events.length = 0;
  await press.press();
  html = host.panel.webview.html;
  assert.equal(html, testTablesEmptyPage(nonceOf(html)));
  assert.deepEqual(host.events, [...runEvents(host, project), "reveal undefined false"]);

  host.onSpawn = () => {
    writeBundle(dist);
    fs.writeFileSync(path.join(dist, TEST_TABLES_DIRECTORY, TEST_TABLES_MANIFEST), "{", {
      encoding: "utf8",
    });
  };
  host.events.length = 0;
  await press.press();
  const unreadable = readTestTables(dist);
  assert.equal(unreadable.kind, "unreadable");
  html = host.panel.webview.html;
  assert.equal(html, testTablesUnreadablePage(nonceOf(html)));
  if (unreadable.kind === "unreadable") {
    assert.deepEqual(host.events, [
      ...runEvents(host, project),
      `channel ${testTablesUnreadableLine(unreadable.reason)}`,
      "reveal undefined false",
    ]);
  }
});

test("a press that renders nothing posts the ready message to an open tab, on every way out", async () => {
  const { host, dist } = setup();
  host.onSpawn = () => writeBundle(dist);
  const press = new TestTablesPress(host);
  // No tab yet: nothing to post to.
  host.remembered = undefined;
  host.picked = undefined;
  await press.press();
  assert.equal(host.panels.length, 0);

  host.remembered = "";
  await press.press();
  const panel = host.panel;
  assert.deepEqual(panel.posts, [], "a rendered press posts nothing");

  // Esc on the pick.
  await press.press({ change: true });
  assert.deepEqual(panel.posts, [TEST_TABLES_READY_MESSAGE]);

  // No project.
  const project = host.project;
  host.project = undefined;
  await press.press();
  assert.deepEqual(panel.posts, [TEST_TABLES_READY_MESSAGE, TEST_TABLES_READY_MESSAGE]);
  host.project = project;

  // A run that threw: the flag is dropped, so the next press runs.
  host.spawnError = new Error("the spawn threw");
  await assert.rejects(press.press(), /the spawn threw/);
  assert.deepEqual(panel.posts, [
    TEST_TABLES_READY_MESSAGE,
    TEST_TABLES_READY_MESSAGE,
    TEST_TABLES_READY_MESSAGE,
  ]);
  host.spawnError = undefined;
  host.events.length = 0;
  await press.press();
  assert.equal(host.events.filter((event) => event.startsWith("spawn ")).length, 1);

  // A closed tab is posted nothing: Esc on Change… after the close.
  const before = panel.posts.length;
  panel.close();
  host.picked = undefined;
  await press.press({ change: true });
  assert.equal(panel.posts.length, before, "nothing is posted to a closed tab");
});

test("the tab's two messages run the press, Change… asking again; anything else runs nothing", async () => {
  const { host, dist } = setup();
  host.remembered = "";
  host.onSpawn = () => writeBundle(dist);
  const press = new TestTablesPress(host);
  await press.press();
  const panel = host.panel;

  host.events.length = 0;
  panel.receive({ type: "generate" });
  await settle();
  assert.equal(host.events.includes("pick choose,none"), false, "Generate asks nothing");
  assert.equal(host.events.filter((event) => event.startsWith("spawn ")).length, 1);

  host.events.length = 0;
  host.picked = "none";
  panel.receive({ type: "changeAnnotations" });
  await settle();
  assert.equal(host.events[0], "pick choose,none", "Change… asks again");
  assert.equal(host.events.filter((event) => event.startsWith("spawn ")).length, 1);

  host.events.length = 0;
  for (const message of [{ type: "other" }, "generate", { type: "generate", extra: 1 }, null]) {
    panel.receive(message);
  }
  await settle();
  assert.deepEqual(host.events, []);
});

test("the press works taken off its instance, and its reach is TEST_TABLES_PRESS_REACH", async () => {
  const { host } = setup();
  const { press } = new TestTablesPress(host);
  await press();
  assert.equal(host.queries.get("resolveManifestOrNotify"), 1, "it needs a project");
  assert.ok(host.events.some((event) => event.startsWith("spawn ")));
  assert.ok(host.events.some((event) => event.startsWith("indicator ")));
  assert.deepEqual(TEST_TABLES_PRESS_REACH, {
    press: { spawns: true, needsProject: true, showsIndicator: true },
  });
});
