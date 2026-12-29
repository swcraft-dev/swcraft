// The window's model watch and the artifacts' record driven through a recording fake host: the
// window's start (the record on its state, the watch armed and re-armed on a folder change), the
// arming and its rescan, the pattern watcher, a watcher event's stamps, the generation check that
// drops a stale answer, the two probes behind the manifest's verdict, the merged states and the
// redraw after a change.
//
// What these do not reach: the host's VS Code implementation in commands.ts (one expression per
// member: the `RelativePattern` the watcher is built over, `fs.promises.stat`, `fs.existsSync`,
// `showBadge`'s two lines over the tree view), the hand-over of `startWindow()`'s answer to
// `context.subscriptions` with `context.workspaceState` (adapterBoundary.test.ts's sweep; the
// activation smoke runs it), and the composite dispose under a real `FileSystemWatcher`.

import assert from "node:assert/strict";
import * as path from "node:path";
import { test } from "node:test";

import { diagramsIndexPath } from "./diagrams";
import { createPatternWatcher, ModelChanges, type ModelChangesHost } from "./modelChanges";
import { FakeFsWatcher, FakeModelChangesHost, settle } from "./testSupport";
import { type ArtifactMemento, ArtifactRecord, describeBadge, lastGenerationKey } from "./treeView";

const MANIFEST = path.join("/w", "swcraft.yaml");
// The manifest watcher's base, spelled by the path function the watch uses (`\w` on Windows).
const MANIFEST_DIR = path.dirname(MANIFEST);
const MODEL_ROOT = path.join("/w", "model");
const LAYER_FILE = path.join(MODEL_ROOT, "swc", "g", "A.yaml");

// What arming the watch over /w builds, and what disposing it disposes (model root, then manifest).
const WATCHES = [`watch ${MODEL_ROOT} **`, `watch ${MANIFEST_DIR} swcraft.yaml`];
const WATCHES_DISPOSED = [MODEL_ROOT, MANIFEST_DIR].flatMap((base) => [
  `dispose listener create ${base}`,
  `dispose listener change ${base}`,
  `dispose listener delete ${base}`,
  `dispose watcher ${base} ${base === MODEL_ROOT ? "**" : "swcraft.yaml"}`,
]);

// The redraw with no record or no folder: the report's state alone reaches the badge.
const BARE_REDRAW = ["refresh tree", "badge none", "sync diagrams"];

// The redraw of a window started over /w with the real record and no artifact on disk.
const RECORD_REDRAW = [
  "refresh tree",
  `exists ${path.join("/w", "dist", "model.arxml")}`,
  `exists ${diagramsIndexPath(path.join("/w", "dist", "views"))}`,
  "badge none",
  "sync diagrams",
];

function changesOf() {
  const host = new FakeModelChangesHost();
  return { host, changes: new ModelChanges(host) };
}

/** A memento over a map, as `context.workspaceState` would be. */
function mementoOf(): { values: Map<string, unknown>; state: ArtifactMemento } {
  const values = new Map<string, unknown>();
  return {
    values,
    state: {
      get: <T>(key: string) => values.get(key) as T | undefined,
      update: (key, value) => values.set(key, value),
    },
  };
}

/** A workspace-folder change event: `folders subscribed` and `folders unsubscribed` into *events*. */
function foldersEventOf(events: string[]) {
  const listeners: Array<() => void> = [];
  return {
    on: (listener: () => void) => {
      listeners.push(listener);
      events.push("folders subscribed");
      return { dispose: () => events.push("folders unsubscribed") };
    },
    fire: () => {
      for (const listener of listeners) {
        listener();
      }
    },
  };
}

/**
 * A ModelChanges whose window is started and settled, the record's `changeStamp`, `rescan` and
 * `states` swapped for the host's recorders (the record's own transitions are treeView.test.ts's),
 * and the events and queries cleared.
 */
async function startedOf() {
  const { host, changes } = changesOf();
  const folders = foldersEventOf(host.events);
  const started = changes.startWindow(mementoOf().state, folders.on);
  await settle();
  const record = changes.tracker;
  assert.ok(record !== undefined, "startWindow builds the record");
  Object.assign(record, host.trackerRecorder);
  host.events.length = 0;
  host.queries.clear();
  return { host, changes, folders, started };
}

/** The redraw of a started window over /w: the probes and the record's states reach the badge. */
function startedRedraw(host: FakeModelChangesHost): string[] {
  return [
    "refresh tree",
    `exists ${host.resolved["outputs.arxml"]}`,
    `exists ${diagramsIndexPath(host.resolved.views_root)}`,
    "states /w arxml=false views=false",
    "badge none",
    "sync diagrams",
  ];
}

test("startWindow arms the watch for the open folder, and nothing is armed before it", async () => {
  const { host, changes } = changesOf();
  changes.armModelWatch();
  assert.deepEqual(host.events, BARE_REDRAW, "no window started: no watch, no record");

  // Armed for the open folder at once; the rescan's forgetting and the arming each redraw, and the
  // folder change is subscribed last.
  host.events.length = 0;
  const started = changes.startWindow(mementoOf().state, foldersEventOf(host.events).on);
  assert.deepEqual(host.events, [
    ...WATCHES,
    ...RECORD_REDRAW,
    `scan ${MODEL_ROOT} ${MANIFEST}`,
    ...RECORD_REDRAW,
    "folders subscribed",
  ]);
  assert.equal(started.length, 2);
  await settle();
});

test("a folder change disposes the old folder's watch and arms the open one, even with none open", async () => {
  const { host, folders } = await startedOf();
  folders.fire();
  assert.deepEqual(host.events, [
    ...WATCHES_DISPOSED,
    ...WATCHES,
    "rescan /w",
    ...startedRedraw(host),
  ]);

  // The folder closed: the old watch goes all the same, and nothing is armed.
  host.events.length = 0;
  host.root = undefined;
  folders.fire();
  assert.deepEqual(host.events, [...WATCHES_DISPOSED, ...BARE_REDRAW]);
});

test("disposing what startWindow answered disposes the watch and the folder subscription", async () => {
  const { host, started } = await startedOf();
  for (const disposable of started) {
    disposable.dispose();
  }
  assert.deepEqual(host.events, [...WATCHES_DISPOSED, "folders unsubscribed"]);
});

test("the record is built on the given state, rescans with the scan for both, and a change redraws", async () => {
  const { host, changes } = changesOf();
  const memento = mementoOf();
  changes.startWindow(memento.state, foldersEventOf(host.events).on);
  host.events.length = 0;
  await settle();
  // The arming's rescan runs scanNewestChangeForBoth: the Resources view takes its answer, and the
  // newest change it moves into the record redraws the tree, the badge and the tab.
  assert.deepEqual(host.events, ["resources marked 500", ...RECORD_REDRAW]);

  // A generation recorded through the record lands in the state the window handed over.
  const record = changes.tracker;
  assert.ok(record !== undefined);
  host.events.length = 0;
  record.recordGeneration("views", "/w", 900);
  assert.equal(memento.values.get(lastGenerationKey("views", "/w")), 900);
  assert.deepEqual(host.events, RECORD_REDRAW, "a change of the record redraws");
});

test("artifactsChanged refreshes the tree, then sets describeBadge's badge, then syncs the diagrams' tab", async () => {
  const { host, changes } = await startedOf();
  host.files.add(host.resolved["outputs.arxml"]);
  host.trackerStates = { arxml: "outOfDate", views: "absent" };
  changes.artifactsChanged();
  const badge = describeBadge({ arxml: "outOfDate", views: "absent" });
  assert.ok(badge !== undefined);
  assert.deepEqual(host.events, [
    "refresh tree",
    `exists ${host.resolved["outputs.arxml"]}`,
    `exists ${diagramsIndexPath(host.resolved.views_root)}`,
    "states /w arxml=true views=false",
    `badge ${badge.value} ${badge.tooltip}`,
    "sync diagrams",
  ]);
});

test("arming the model watch rescans the change record beside it, and the watch factory does not", async () => {
  const { host, changes } = await startedOf();
  changes.armModelWatch();
  assert.deepEqual(host.events, [
    ...WATCHES_DISPOSED,
    ...WATCHES,
    "rescan /w",
    ...startedRedraw(host),
  ]);

  // The factory ModelWatchSession calls only builds the watch.
  host.events.length = 0;
  const watch = changes.watchModelFolder("/w");
  await settle();
  assert.deepEqual(host.events, [`watch ${MODEL_ROOT} **`, `watch ${MANIFEST_DIR} swcraft.yaml`]);
  watch.dispose();

  // No folder, or no window started: nothing armed or rescanned, the tree redrawn all the same.
  const folderless = await startedOf();
  folderless.host.root = undefined;
  folderless.changes.armModelWatch();
  assert.deepEqual(folderless.host.events, BARE_REDRAW);
  const unstarted = changesOf();
  unstarted.changes.armModelWatch();
  assert.deepEqual(unstarted.host.events, BARE_REDRAW);
});

test("the watch's pattern watcher reports the path of every create, change and delete", () => {
  const events: string[] = [];
  const made: FakeFsWatcher[] = [];
  const reported: string[] = [];
  const watch = createPatternWatcher(
    (base, glob) => {
      const watcher = new FakeFsWatcher(base, glob, events);
      made.push(watcher);
      return watcher;
    },
    { base: MODEL_ROOT, glob: "**" },
    (changedPath) => reported.push(changedPath),
  );
  assert.equal(made.length, 1);
  const [watcher] = made;
  assert.deepEqual([watcher.base, watcher.glob], [MODEL_ROOT, "**"]);
  watcher.fire("create", "c.yaml");
  watcher.fire("change", "m.yaml");
  watcher.fire("delete", "d.yaml");
  assert.deepEqual(reported, ["c.yaml", "m.yaml", "d.yaml"]);

  // Disposing the pattern disposes the watcher itself, not only its listeners.
  watch.dispose();
  assert.deepEqual(events, [
    `dispose listener create ${MODEL_ROOT}`,
    `dispose listener change ${MODEL_ROOT}`,
    `dispose listener delete ${MODEL_ROOT}`,
    `dispose watcher ${MODEL_ROOT} **`,
  ]);
  watcher.fire("change", "late.yaml");
  assert.deepEqual(reported, ["c.yaml", "m.yaml", "d.yaml"]);
});

test("a watcher event takes its arrival stamp, then the file's mtime, the views before the tracker", async () => {
  const { host, changes } = await startedOf();
  host.mtimes.set(LAYER_FILE, 700);
  changes.noteModelChange(LAYER_FILE);
  assert.deepEqual(host.events, ["change-stamp 1000", `stat ${LAYER_FILE}`]);
  await settle();
  assert.deepEqual(host.events.slice(2), [
    "resources marked 700",
    "impact marked 700",
    "stamp 700",
  ]);

  // With no tracker (no window started) the Resources and Impact views take the stamp all the same.
  const bare = changesOf();
  bare.host.mtimes.set(LAYER_FILE, 700);
  bare.changes.noteModelChange(LAYER_FILE);
  await settle();
  assert.deepEqual(bare.host.events, [
    `stat ${LAYER_FILE}`,
    "resources marked 700",
    "impact marked 700",
  ]);
});

test("a watcher event marks the traceability tab with the views, once it is built", async () => {
  const { host, changes } = await startedOf();
  host.traceTabBuilt = true;
  host.mtimes.set(LAYER_FILE, 700);
  changes.noteModelChange(LAYER_FILE);
  await settle();
  assert.deepEqual(host.events.slice(2), [
    "resources marked 700",
    "impact marked 700",
    "trace marked 700",
    "stamp 700",
  ]);
});

test("a deleted file's event is stamped with the time its stat failed", async () => {
  const { host, changes } = await startedOf();
  const release = host.hold("stat");
  changes.noteModelChange(LAYER_FILE);
  host.clock = 1300;
  release();
  await settle();
  assert.deepEqual(host.events, [
    "change-stamp 1000",
    `stat ${LAYER_FILE}`,
    "resources marked 1300",
    "impact marked 1300",
    "stamp 1300",
  ]);
});

test("a stat answered after a newer arming marks nothing", async () => {
  const { host, changes } = await startedOf();
  host.mtimes.set(LAYER_FILE, 700);
  const release = host.hold("stat");
  changes.noteModelChange(LAYER_FILE);
  changes.armModelWatch();
  release();
  await settle();
  assert.deepEqual(host.events, [
    "change-stamp 1000",
    `stat ${LAYER_FILE}`,
    ...WATCHES_DISPOSED,
    ...WATCHES,
    "rescan /w",
    ...startedRedraw(host),
  ]);
});

test("the rescan's answer marks Resources too, unless a newer arming outran it", async () => {
  const { host, changes } = changesOf();
  assert.equal(await changes.scanNewestChangeForBoth("/w"), 500);
  assert.deepEqual(host.events, [`scan ${MODEL_ROOT} ${MANIFEST}`, "resources marked 500"]);

  // Outrun by an arming: the answer is still the record's, and marks nothing.
  host.events.length = 0;
  const release = host.hold("newestSourceChange");
  const pending = changes.scanNewestChangeForBoth("/w");
  changes.armModelWatch();
  release();
  assert.equal(await pending, 500);
  assert.equal(host.events.includes("resources marked 500"), false);

  // No change on disk, or no manifest: nothing marked.
  host.events.length = 0;
  host.newest = undefined;
  assert.equal(await changes.scanNewestChangeForBoth("/w"), undefined);
  assert.deepEqual(host.events, [`scan ${MODEL_ROOT} ${MANIFEST}`]);
  host.events.length = 0;
  host.resolution = { ok: false, message: "no manifest" };
  assert.equal(await changes.scanNewestChangeForBoth("/w"), undefined);
  assert.deepEqual(host.events, []);
});

test("artifactsOnDisk probes the two files only behind an accepted manifest", () => {
  const { host, changes } = changesOf();
  const views = diagramsIndexPath(host.resolved.views_root);
  host.files.add(host.resolved["outputs.arxml"]);
  assert.deepEqual(changes.artifactsOnDisk("/w"), { arxml: true, views: false });
  assert.deepEqual(host.events, [`exists ${host.resolved["outputs.arxml"]}`, `exists ${views}`]);
  assert.equal(host.queries.get(`readManifestPaths ${MANIFEST}`), 1);

  // A manifest whose paths the CLI refuses: both absent, nothing probed.
  host.events.length = 0;
  host.refusal = { field: "views_root", rule: "outside" };
  assert.deepEqual(changes.artifactsOnDisk("/w"), { arxml: false, views: false });
  assert.deepEqual(host.events, []);

  host.resolution = { ok: false, message: "no manifest" };
  assert.equal(changes.artifactsOnDisk("/w"), undefined);
  assert.deepEqual(host.events, []);
});

test("artifactStates merges the Resources report's state over the tracker's", async () => {
  const { host, changes } = await startedOf();
  host.files.add(host.resolved["outputs.arxml"]);
  host.resources = "outOfDate";
  assert.deepEqual(changes.artifactStates("/w"), { ...host.trackerStates, resources: "outOfDate" });
  assert.ok(
    host.events.includes("states /w arxml=true views=false"),
    "the probes reach the tracker",
  );

  // The report alone: no folder, no tracker (no window started), no manifest.
  assert.deepEqual(changes.artifactStates(undefined), { resources: "outOfDate" });
  const unstarted = changesOf();
  unstarted.host.resources = "outOfDate";
  assert.deepEqual(unstarted.changes.artifactStates("/w"), { resources: "outOfDate" });
  host.resolution = { ok: false, message: "no manifest" };
  assert.deepEqual(changes.artifactStates("/w"), { resources: "outOfDate" });

  // No report: no resources key.
  host.resources = undefined;
  assert.deepEqual(changes.artifactStates(undefined), {});
});

test("a change under model_root or of the manifest marks and starts no process", async () => {
  // What each host member does, reviewed: none spawns, runs a command or queues. The compiler
  // demands every member here, so a new member is classified in review.
  const _roles: Record<keyof ModelChangesHost, "reads" | "marks" | "watches" | "redraws"> = {
    resourceView: "marks",
    impactView: "marks",
    traceTab: "marks",
    stat: "reads",
    now: "reads",
    resolveManifest: "reads",
    resolveModelRoot: "reads",
    newestSourceChange: "reads",
    readManifestPaths: "reads",
    exists: "reads",
    workspaceRoot: "reads",
    createFsWatcher: "watches",
    refreshTree: "redraws",
    showBadge: "redraws",
    syncDiagramsTab: "redraws",
  };

  // No manifest watches nothing.
  const { host, changes } = changesOf();
  host.resolution = { ok: false, message: "no manifest" };
  changes.watchModelFolder("/w").dispose();
  assert.deepEqual(host.events, []);

  // A watch on host.resolveModelRoot: an event under the root and a manifest save that moves
  // it only note the change.
  const watched = await startedOf();
  watched.host.mtimes.set(LAYER_FILE, 700);
  watched.host.mtimes.set(MANIFEST, 800);
  const watch = watched.changes.watchModelFolder("/w");
  const [modelRootWatcher, manifestWatcher] = watched.host.watchers.slice(-2);
  modelRootWatcher.fire("change", LAYER_FILE);
  await settle();
  const moved = path.join("/w", "moved");
  watched.host.modelRoot = moved;
  manifestWatcher.fire("change", MANIFEST);
  await settle();
  watch.dispose();
  assert.deepEqual(watched.host.events, [
    `watch ${MODEL_ROOT} **`,
    `watch ${MANIFEST_DIR} swcraft.yaml`,
    "change-stamp 1000",
    `stat ${LAYER_FILE}`,
    "resources marked 700",
    "impact marked 700",
    "stamp 700",
    `dispose listener create ${MODEL_ROOT}`,
    `dispose listener change ${MODEL_ROOT}`,
    `dispose listener delete ${MODEL_ROOT}`,
    `dispose watcher ${MODEL_ROOT} **`,
    `watch ${moved} **`,
    "change-stamp 1000",
    `stat ${MANIFEST}`,
    "resources marked 800",
    "impact marked 800",
    "stamp 800",
    `dispose listener create ${moved}`,
    `dispose listener change ${moved}`,
    `dispose listener delete ${moved}`,
    `dispose watcher ${moved} **`,
    `dispose listener create ${MANIFEST_DIR}`,
    `dispose listener change ${MANIFEST_DIR}`,
    `dispose listener delete ${MANIFEST_DIR}`,
    `dispose watcher ${MANIFEST_DIR} swcraft.yaml`,
  ]);
  assert.equal(watched.host.queries.get(`resolveModelRoot ${MANIFEST}`), 2);
});

test("scanNewestChangeForBoth passed detached, as ArtifactRecord receives it", async () => {
  const { host, changes } = changesOf();
  const memento = new Map<string, unknown>();
  const record = new ArtifactRecord(
    {
      get: <T>(key: string) => memento.get(key) as T | undefined,
      update: (key, value) => memento.set(key, value),
    },
    changes.scanNewestChangeForBoth,
    () => {},
  );
  await record.rescan("/w");
  assert.deepEqual(host.events, [`scan ${MODEL_ROOT} ${MANIFEST}`, "resources marked 500"]);

  // Every other method keeps the instance too.
  const { armModelWatch, artifactStates } = changes;
  armModelWatch();
  host.resources = "current";
  assert.deepEqual(artifactStates(undefined), { resources: "current" });
});

test("an arming moves the generation before its rescan reads it, so the rescan's answer marks", async () => {
  // The record's rescan calls the scan in the arming's own turn, as ArtifactRecord does: the
  // window's start arms with the real record.
  const { host, changes } = changesOf();
  changes.startWindow(mementoOf().state, foldersEventOf(host.events).on);
  await settle();
  // The whole sequence, so a second scan or an extra redraw between them fails too.
  assert.deepEqual(host.events, [
    ...WATCHES,
    ...RECORD_REDRAW,
    `scan ${MODEL_ROOT} ${MANIFEST}`,
    ...RECORD_REDRAW,
    "folders subscribed",
    "resources marked 500",
    ...RECORD_REDRAW,
  ]);
});
