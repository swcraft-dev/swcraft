// The Link Requirements tab's reads and writes of the links store, on a real temporary project:
// the store's files read into the core's state, the queued and coalesced write of each changed
// approvals file (the folder's `.gitignore` first, the lock, the byte comparison, the exclusive
// sibling and the rename), a refused or failed write reloading its document with one line, a held
// lock keeping the change and trying again, a proposals file read again alone, and
// the lock's random token, its takeover of a dead lock and its permission error over a lock being
// deleted (Windows).
// The input is the committed fixture `src/fixtures/linking/`.
//
// What no test here reaches: the Python writer on the same folder (linkingStoreParity.test.ts),
// the tab that calls the store, and two processes of the tab at once.

import assert from "node:assert/strict";
import { spawnSync } from "node:child_process";
import type * as fsTypes from "node:fs";
import { createRequire } from "node:module";
import * as path from "node:path";
import { type TestContext, test } from "node:test";

import { temporaryDirectories } from "./hostFakes";
import {
  APPROVALS_SUFFIX,
  approvalsFileOf,
  approvalsText,
  approveShown,
  isWritten,
  LINKS_STORE_DIRECTORY,
  type LinkDocument,
  type LinkingState,
  type LinkView,
  linkingState,
  type ModelLink,
  openDocumentAt,
  PROPOSALS_SUFFIX,
  parseApprovals,
  parseProposals,
  pendingLinks,
  proposeLinks,
  put,
  type StoredDocument,
  UNCLEAR,
  unreadableApprovalsLine,
} from "./linkingCore";
import {
  DEAD_LOCK_SECONDS,
  ensureStore,
  GITIGNORE_FILE,
  GITIGNORE_TEXT,
  holdingLock,
  LINKING_LOCK_RETRIES,
  LINKING_LOCK_RETRY_MS,
  LINKING_WRITE_DELAY_MS,
  LinkingStore,
  lockAge,
  lockHeldLine,
  lockName,
  notSavedLine,
  notSavedYetLine,
  readStoredDocument,
  StoreLockHeld,
  StoreWriteRefusal,
  TAKEOVER_SUFFIX,
  writeApprovalsFile,
  writeFailedLine,
} from "./linkingStore";
import {
  copyLinkingFixtureStore,
  LINKING_FIXTURE,
  linkingApprovalsPath,
  linkingFixtureView,
  openPlant,
  PLANT,
  PLATFORM,
  SERVICE,
} from "./linkingTestSupport";

// The module object the store's `fs.*` calls reach, so a test can watch or fail one of them.
const fs: typeof fsTypes = createRequire(__filename)("node:fs");

const temporaryDirectory = temporaryDirectories("swcraft-linking-store-");

const VIEW = linkingFixtureView();
const REFUSED_VIEW = linkingFixtureView("refused");
const stemOf = (index: number): string => VIEW.documents[index].stem;
const nameOf = (index: number): string => VIEW.documents[index].document ?? "";

/** A project directory; with *store*, its `requirement-links/` holds the fixture's store files. */
function project(store: boolean): string {
  const dir = temporaryDirectory();
  if (store) {
    copyLinkingFixtureStore(ensureStore(dir));
  }
  return dir;
}

function storeDir(dir: string): string {
  return path.join(dir, LINKS_STORE_DIRECTORY);
}

function lockPath(dir: string, index: number): string {
  return path.join(storeDir(dir), lockName(stemOf(index)));
}

function entries(dir: string): string[] {
  return fs.readdirSync(storeDir(dir)).sort();
}

/** A file at *file* modified *seconds* ago. */
function aged(file: string, seconds: number, content = ""): void {
  fs.writeFileSync(file, content);
  const when = new Date(Date.now() - seconds * 1000);
  fs.utimesSync(file, when, when);
}

/** Choose an element by hand for the Service Spec's first requirement. */
function chooseInService(state: LinkingState): void {
  proposeLinks(state, SERVICE);
  put(state, "SV-1", "port:Pump.pService");
}

/** Count the store's renames, the one way a store file is replaced. */
function countRenames(t: TestContext): { count: number } {
  const renames = { count: 0 };
  const rename = fs.renameSync;
  t.mock.method(fs, "renameSync", (from: fsTypes.PathLike, to: fsTypes.PathLike) => {
    renames.count += 1;
    rename(from, to);
  });
  return renames;
}

// --- Reading ------------------------------------------------------------------------

test("loading reads each document's two files into the core's state and writes nothing", () => {
  const dir = project(true);
  const before = entries(dir);
  const store = new LinkingStore(dir);
  const state = store.load(VIEW);
  const stores = new Map<string, StoredDocument>(
    VIEW.documents.map((document) => [document.stem, readStoredDocument(dir, document).stored]),
  );
  assert.deepEqual(
    state.docs.map((doc) => doc.counts),
    linkingState(VIEW, stores).docs.map((doc) => doc.counts),
  );
  assert.deepEqual(
    state.docs.map((doc) => doc.counts.approved),
    [1, 1, 0],
  );
  assert.deepEqual(store.flush(), []);
  assert.deepEqual(entries(dir), before);
});

test("changedOnDisk: a store file another program changed, created, deleted or made unreadable; never one as read", () => {
  const cases: [string, (dir: string) => void][] = [
    [
      "a proposals file changed",
      (dir) => fs.appendFileSync(path.join(storeDir(dir), `${stemOf(PLANT)}.proposals.json`), "\n"),
    ],
    [
      "an approvals file created where none was",
      (dir) => fs.writeFileSync(linkingApprovalsPath(dir, SERVICE), "{}"),
    ],
    ["an approvals file deleted", (dir) => fs.rmSync(linkingApprovalsPath(dir, PLATFORM))],
    [
      "a file read before that cannot be read now",
      (dir) => {
        fs.rmSync(linkingApprovalsPath(dir, PLATFORM));
        fs.mkdirSync(linkingApprovalsPath(dir, PLATFORM));
      },
    ],
  ];
  for (const [what, change] of cases) {
    const dir = project(true);
    const store = new LinkingStore(dir);
    assert.equal(store.changedOnDisk(), false, "before the load nothing is known");
    store.load(VIEW);
    assert.equal(store.changedOnDisk(), false, `${what}: as read`);
    change(dir);
    assert.equal(store.changedOnDisk(), true, what);
  }
  // A file that could not be read at the load and still cannot is no change.
  const dir = project(true);
  fs.rmSync(linkingApprovalsPath(dir, PLATFORM));
  fs.mkdirSync(linkingApprovalsPath(dir, PLATFORM));
  const store = new LinkingStore(dir);
  store.load(VIEW);
  assert.equal(store.changedOnDisk(), false);
  // The tab's own write is no change either.
  const state = store.state;
  assert.ok(state !== undefined);
  chooseInService(state);
  assert.deepEqual(store.flush(), []);
  assert.equal(store.changedOnDisk(), false);
});

test("an applied mark whose link the model lacks shows the row as pending, and is kept", () => {
  const dir = project(true);
  const store = new LinkingStore(dir);
  const state = store.load(VIEW);
  const lacking = state.docs[PLATFORM].byId.get("PF-4");
  assert.equal(lacking?.stored?.applied, true);
  assert.equal(lacking === undefined ? true : isWritten(lacking), false);
  assert.equal(state.docs[PLATFORM].counts.pending, 1);
  assert.equal(pendingLinks(state), 2);
  openDocumentAt(state, PLATFORM);
  put(state, "PF-5", "core:Core0");
  assert.deepEqual(store.flush(), []);
  const written = parseApprovals(fs.readFileSync(linkingApprovalsPath(dir, PLATFORM), "utf8"), "f");
  const marks = written.approvals.find((approval) => approval.requirement === "PF-4");
  assert.equal(marks?.applied, true);
});

/** The refused link view's sentence (Python's) naming document *index*'s approvals file. */
function refusedLine(index: number): string {
  const file = `${LINKS_STORE_DIRECTORY}/${stemOf(index)}${APPROVALS_SUFFIX}: `;
  const line = REFUSED_VIEW.problems.find((problem) => problem.startsWith(file));
  assert.ok(line !== undefined, REFUSED_VIEW.problems.join("\n"));
  return line;
}

/**
 * Load *view* over *dir*, open the Plant document and try to approve: refused with one line, and
 * the flush writes nothing.
 */
function refusedAction(dir: string, view: LinkView) {
  const store = new LinkingStore(dir);
  const state = store.load(view);
  const plant = state.docs[PLANT];
  // Its approvals file unread: the document opens on its first group.
  openDocumentAt(state, PLANT);
  // Nothing is approved that could not be saved: the action is refused with one line.
  assert.equal(approveShown(state), false);
  assert.equal(plant.counts.approved, 0);
  assert.equal(state.message, unreadableApprovalsLine(nameOf(PLANT)));
  assert.deepEqual(state.undo, []);
  assert.deepEqual(store.flush(), []);
  return plant;
}

test("a file the tab cannot read is named once in its document's row, by the tab's own line, and never written", () => {
  const dir = project(true);
  fs.writeFileSync(linkingApprovalsPath(dir, PLANT), "{");
  const file = `${LINKS_STORE_DIRECTORY}/${stemOf(PLANT)}${APPROVALS_SUFFIX}`;
  // The link view's sentence on the same file, as Python words it: the tab's own replaces it.
  const view: LinkView = { ...VIEW, problems: [...VIEW.problems, refusedLine(PLANT)] };
  const plant = refusedAction(dir, view);
  assert.equal(plant.writable, false);
  assert.deepEqual(plant.lines, [`${file}: not JSON`]);
  assert.equal(fs.readFileSync(linkingApprovalsPath(dir, PLANT), "utf8"), "{");
});

/** A store file's content as `JSON.parse` reads it: its lists of objects by key. */
type StoreObject = Record<string, Record<string, unknown>[]>;

// Keys this format does not hold, from stores no release wrote: refused at their pointer, never converted.
for (const [key, suffix, pointer, edit] of [
  [
    "check",
    PROPOSALS_SUFFIX,
    "proposals/0/check",
    (file: StoreObject) => Object.assign(file.proposals[0], { check: "c".repeat(32) }),
  ],
  [
    "at",
    PROPOSALS_SUFFIX,
    "parts/0/at",
    (file: StoreObject) => Object.assign(file.parts[0], { at: "2026-12-20T09:00:00Z" }),
  ],
  [
    "shown",
    APPROVALS_SUFFIX,
    "shown",
    (file: StoreObject) => Object.assign(file, { shown: ["PL-3"] }),
  ],
  [
    "kept",
    APPROVALS_SUFFIX,
    "approvals/0/kept",
    (file: StoreObject) => Object.assign(file.approvals[0], { kept: true }),
  ],
] as const) {
  test(`a store file holding ${key}, a key its format does not hold, is named at its pointer and never written`, () => {
    const dir = project(true);
    const file = path.join(storeDir(dir), `${stemOf(PLANT)}${suffix}`);
    const content = JSON.parse(fs.readFileSync(file, "utf8"));
    edit(content);
    const text = `${JSON.stringify(content, null, 2)}\n`;
    fs.writeFileSync(file, text);
    let plant: LinkDocument;
    if (suffix === APPROVALS_SUFFIX) {
      plant = refusedAction(dir, VIEW);
      assert.equal(plant.writable, false);
    } else {
      const store = new LinkingStore(dir);
      plant = store.load(VIEW).docs[PLANT];
      assert.equal(plant.proposalsOf.size, 0, "no proposal of the refused file is read");
      assert.deepEqual(store.flush(), []);
    }
    const line = `${LINKS_STORE_DIRECTORY}/${stemOf(PLANT)}${suffix}: ${pointer} (not a key of the format)`;
    assert.ok(
      plant.lines.some((each) => each.startsWith(line)),
      plant.lines.join("\n"),
    );
    assert.equal(fs.readFileSync(file, "utf8"), text);
  });
}

test("a store file the link view refuses as a whole is read by neither side and never written", () => {
  // Python's link view over the refused store: Plant's approvals file holds a repeated key and its
  // proposals file `2.0` for an integer, which JSON.parse reads.
  const dir = project(true);
  copyLinkingFixtureStore(storeDir(dir), "refused");
  const repeated = fs.readFileSync(linkingApprovalsPath(dir, PLANT));
  assert.doesNotThrow(() => parseApprovals(repeated.toString("utf8"), "plant"));
  const proposalsPath = path.join(storeDir(dir), `${stemOf(PLANT)}${PROPOSALS_SUFFIX}`);
  const fractional = fs.readFileSync(proposalsPath);
  assert.doesNotThrow(() => parseProposals(fractional.toString("utf8"), "plant"));
  const store = new LinkingStore(dir);
  const state = store.load(REFUSED_VIEW);
  const plant = state.docs[PLANT];
  openPlant(state);
  // No proposal of the refused file is offered, and a decision is refused with one line.
  assert.equal(plant.counts.ready, 0);
  assert.equal(approveShown(state), false);
  put(state, "PL-2", "swc:Pump");
  assert.equal(plant.counts.approved, 0);
  assert.equal(state.message, unreadableApprovalsLine(nameOf(PLANT)));
  assert.deepEqual(state.undo, []);
  assert.deepEqual(store.flush(), []);
  assert.equal(plant.writable, false);
  const proposals = `${LINKS_STORE_DIRECTORY}/${stemOf(PLANT)}${PROPOSALS_SUFFIX}: `;
  const proposalsLine = REFUSED_VIEW.problems.find((problem) => problem.startsWith(proposals));
  assert.ok(proposalsLine !== undefined, REFUSED_VIEW.problems.join("\n"));
  assert.deepEqual(plant.lines, [refusedLine(PLANT), proposalsLine]);
  assert.deepEqual(fs.readFileSync(linkingApprovalsPath(dir, PLANT)), repeated);
  assert.deepEqual(fs.readFileSync(proposalsPath), fractional);
});

test("an approvals file of a byte-order mark, of bytes that are not UTF-8, or that cannot be read is named once and never written", () => {
  const file = `${LINKS_STORE_DIRECTORY}/${stemOf(PLANT)}${APPROVALS_SUFFIX}`;
  const text = fs.readFileSync(
    path.join(LINKING_FIXTURE, "store", `${stemOf(PLANT)}${APPROVALS_SUFFIX}`),
  );
  const notUtf8 = Buffer.from(text.toString("utf8").replace('"ai"', '"a\u0001"'), "utf8");
  notUtf8[notUtf8.indexOf(0x01)] = 0xff;
  for (const [what, bytes] of [
    ["a byte-order mark", Buffer.concat([Buffer.from([0xef, 0xbb, 0xbf]), text])],
    ["not UTF-8", notUtf8],
  ] as const) {
    const dir = project(true);
    fs.writeFileSync(linkingApprovalsPath(dir, PLANT), bytes);
    const plant = refusedAction(dir, VIEW);
    assert.equal(plant.writable, false, what);
    assert.equal(plant.lines.length, 1, what);
    assert.ok(plant.lines[0].startsWith(`${file}: `), plant.lines[0]);
    assert.deepEqual(fs.readFileSync(linkingApprovalsPath(dir, PLANT)), bytes, what);
  }
  // A folder at the file's name: the system's code, and the folder left as it is.
  const dir = project(true);
  fs.rmSync(linkingApprovalsPath(dir, PLANT));
  fs.mkdirSync(linkingApprovalsPath(dir, PLANT));
  const plant = refusedAction(dir, VIEW);
  assert.equal(plant.writable, false);
  assert.equal(plant.lines.length, 1);
  assert.match(plant.lines[0], /^requirement-links\/[^:]+: cannot be read \(E[A-Z]+\)$/);
  assert.ok(plant.lines[0].startsWith(`${file}: `));
  assert.ok(fs.statSync(linkingApprovalsPath(dir, PLANT)).isDirectory());
});

test("an entry the link view no longer holds leaves its approvals file writable", () => {
  const store = new LinkingStore(project(true));
  const state = store.load(VIEW);
  assert.equal(state.docs[PLATFORM].lines.length, 1);
  assert.equal(state.docs[PLATFORM].writable, true);
});

test("a version JSON.parse cannot hold exactly is refused, so it is never written back", () => {
  const dir = project(true);
  const text = fs.readFileSync(linkingApprovalsPath(dir, PLANT), "utf8");
  const big = text.replace('"version": 2', '"version": 9007199254740993');
  assert.notEqual(big, text);
  fs.writeFileSync(linkingApprovalsPath(dir, PLANT), big);
  const store = new LinkingStore(dir);
  const state = store.load(VIEW);
  assert.equal(state.docs[PLANT].writable, false);
  assert.equal(state.docs[PLANT].lines.length, 1);
  openPlant(state);
  approveShown(state);
  assert.deepEqual(store.flush(), []);
  assert.equal(fs.readFileSync(linkingApprovalsPath(dir, PLANT), "utf8"), big);
});

test("a store file of another document is refused, naming it", () => {
  const dir = project(true);
  const foreign = fs.readFileSync(linkingApprovalsPath(dir, PLANT));
  fs.writeFileSync(linkingApprovalsPath(dir, SERVICE), foreign);
  const read = readStoredDocument(dir, VIEW.documents[SERVICE]);
  assert.equal(read.stored.writable, false);
  assert.equal(read.stored.lines.length, 1);
  assert.ok(read.stored.lines[0].startsWith(`${LINKS_STORE_DIRECTORY}/${stemOf(SERVICE)}`));
});

test("a link held by an element the link view does not list offers no candidate, and the row leaves Needs your decision once the model's file is edited", () => {
  // The fixture's model declares the external component Outside, which the link view never lists.
  const withLinks = (links: ModelLink[]): LinkView => ({
    ...VIEW,
    requirements: VIEW.requirements.map((each) => (each.id === "PL-1" ? { ...each, links } : each)),
  });
  const stub = "swc:Outside";
  const pl1 = (store: LinkingStore, view: LinkView) => {
    const found = store.load(view).docs[PLANT].byId.get("PL-1");
    assert.ok(found !== undefined);
    return found;
  };
  // An approval of Pump beside the model's link to Outside: a second link, decided again.
  const dir = project(true);
  const store = new LinkingStore(dir);
  const second = pl1(store, withLinks([{ element: stub, version: 2 }]));
  assert.equal(second.model, "second");
  assert.equal(second.proposed, UNCLEAR);
  assert.deepEqual(second.candidates, [], "Outside is offered nothing: no approval names a stub");
  // The link removed from Outside's file: the approval of Pump holds again.
  const removed = pl1(store, withLinks([]));
  assert.equal(removed.model, null);
  assert.equal(removed.to, "swc:Pump");

  // With no approval on disk, a link to Outside at an older version is decided again…
  const read = parseApprovals(fs.readFileSync(linkingApprovalsPath(dir, PLANT), "utf8"), "f");
  const without = read.approvals.filter((approval) => approval.requirement !== "PL-1");
  fs.writeFileSync(
    linkingApprovalsPath(dir, PLANT),
    approvalsText({ ...read, approvals: without }),
  );
  const older = pl1(store, withLinks([{ element: stub, version: 1 }]));
  assert.equal(older.model, "older");
  assert.equal(older.proposed, UNCLEAR);
  assert.deepEqual(older.candidates, []);
  assert.ok(store.state !== undefined && store.state.docs[PLANT].counts.unclear > 0);
  // …and once Outside's file raises the link's version it is linked, under Approved.
  const raised = pl1(store, withLinks([{ element: stub, version: 2 }]));
  assert.equal(raised.model, "linked");
  assert.equal(raised.to, stub);
  // Removed instead, the row is the AI's proposal again.
  const gone = pl1(store, withLinks([]));
  assert.equal(gone.model, null);
  assert.equal(gone.proposed, "swc:Pump");
  assert.equal(gone.to, null);
});

// --- Writing ------------------------------------------------------------------------

test("a burst of actions is one write, once they pause, of the core's canonical bytes", (t) => {
  t.mock.timers.enable({ apis: ["setTimeout"] });
  const renames = countRenames(t);
  const dir = project(false);
  const store = new LinkingStore(dir);
  const state = store.load(VIEW);
  chooseInService(state);
  store.changed();
  put(state, "SV-2", "none");
  store.changed();
  t.mock.timers.tick(LINKING_WRITE_DELAY_MS - 1);
  assert.equal(fs.existsSync(linkingApprovalsPath(dir, SERVICE)), false);
  t.mock.timers.tick(1);
  assert.equal(renames.count, 1);
  const text = fs.readFileSync(linkingApprovalsPath(dir, SERVICE), "utf8");
  assert.equal(text, approvalsText(approvalsFileOf(state, state.docs[SERVICE])));
  const written = parseApprovals(text, "f");
  assert.deepEqual(
    written.approvals.map((approval) => [approval.requirement, approval.proposedBy]),
    [
      ["SV-1", "person"],
      ["SV-2", "person"],
    ],
  );
  assert.deepEqual(entries(dir), [GITIGNORE_FILE, `${stemOf(SERVICE)}${APPROVALS_SUFFIX}`]);
  assert.deepEqual(store.flush(), [], "nothing more to write");
  assert.equal(renames.count, 1);
});

test("a flush writes only a document an action changed: a valid file in another form elsewhere is left as it is", () => {
  const dir = project(true);
  const text = fs.readFileSync(linkingApprovalsPath(dir, PLATFORM), "utf8");
  const other = `${JSON.stringify(JSON.parse(text))}\n`;
  assert.notEqual(other, text);
  fs.writeFileSync(linkingApprovalsPath(dir, PLATFORM), other);
  const store = new LinkingStore(dir);
  const state = store.load(VIEW);
  assert.equal(state.docs[PLATFORM].writable, true);
  chooseInService(state);
  store.changed();
  assert.deepEqual(store.flush(), []);
  assert.ok(fs.existsSync(linkingApprovalsPath(dir, SERVICE)), "the changed document is written");
  assert.equal(fs.readFileSync(linkingApprovalsPath(dir, PLATFORM), "utf8"), other);
});

test("a flush writes the queued change now and cancels the timer", (t) => {
  t.mock.timers.enable({ apis: ["setTimeout"] });
  const renames = countRenames(t);
  const dir = project(false);
  const store = new LinkingStore(dir);
  chooseInService(store.load(VIEW));
  store.changed();
  assert.deepEqual(store.flush(), []);
  assert.equal(renames.count, 1);
  t.mock.timers.tick(LINKING_WRITE_DELAY_MS);
  assert.equal(renames.count, 1);
});

test("creating the folder writes its .gitignore of * before anything else", (t) => {
  const dir = project(false);
  const seen: string[] = [];
  const open = fs.openSync;
  t.mock.method(fs, "openSync", (...args: Parameters<typeof fs.openSync>) => {
    if (String(args[0]).endsWith(".lock")) {
      const ignore = path.join(storeDir(dir), GITIGNORE_FILE);
      seen.push(fs.existsSync(ignore) ? fs.readFileSync(ignore, "utf8") : "absent");
    }
    return open(...args);
  });
  const store = new LinkingStore(dir);
  chooseInService(store.load(VIEW));
  assert.deepEqual(store.flush(), []);
  t.mock.restoreAll();
  assert.ok(seen.length > 0);
  assert.ok(
    seen.every((content) => content === GITIGNORE_TEXT),
    seen.join(", "),
  );
  fs.rmSync(path.join(storeDir(dir), GITIGNORE_FILE));
  ensureStore(dir);
  assert.equal(fs.readFileSync(path.join(storeDir(dir), GITIGNORE_FILE), "utf8"), GITIGNORE_TEXT);
});

test("git status in the project's repository lists nothing of the store", () => {
  const dir = project(false);
  const empty = path.join(temporaryDirectory(), "gitconfig");
  fs.writeFileSync(empty, "");
  const env = { ...process.env, GIT_CONFIG_GLOBAL: empty, GIT_CONFIG_NOSYSTEM: "1" };
  const git = (...args: string[]): string => {
    const run = spawnSync("git", args, { cwd: dir, env, encoding: "utf8" });
    assert.equal(run.status, 0, run.stderr);
    return run.stdout;
  };
  git("init", "-q");
  fs.writeFileSync(path.join(dir, "swcraft.yaml"), "");
  const store = new LinkingStore(dir);
  chooseInService(store.load(VIEW));
  assert.deepEqual(store.flush(), []);
  assert.ok(fs.existsSync(linkingApprovalsPath(dir, SERVICE)));
  assert.equal(git("status", "--porcelain", "--untracked-files=all"), "?? swcraft.yaml\n");
});

test("a write after an outside change is refused, reloads the document and says so", () => {
  const dir = project(true);
  const store = new LinkingStore(dir);
  const state = store.load(VIEW);
  const ready = state.docs[PLANT].counts.ready;
  openPlant(state);
  approveShown(state);
  assert.ok(state.docs[PLANT].counts.ready < ready);
  const read = parseApprovals(fs.readFileSync(linkingApprovalsPath(dir, PLANT), "utf8"), "f");
  const outside = approvalsText({ ...read, approvals: [] });
  fs.writeFileSync(linkingApprovalsPath(dir, PLANT), outside);
  assert.deepEqual(store.flush(), [notSavedLine(nameOf(PLANT))]);
  assert.equal(fs.readFileSync(linkingApprovalsPath(dir, PLANT), "utf8"), outside);
  const plant = store.state?.docs[PLANT];
  assert.equal(plant?.counts.approved, 0);
  assert.deepEqual(plant?.counts, new LinkingStore(dir).load(VIEW).docs[PLANT].counts);
  assert.deepEqual(store.state?.undo, []);
  assert.deepEqual(store.flush(), [], "the file read again is the new last bytes");
  assert.equal(fs.readFileSync(linkingApprovalsPath(dir, PLANT), "utf8"), outside);
});

test("a held lock keeps the change, its undo step and all; the write lands once the lock is free", (t) => {
  t.mock.timers.enable({ apis: ["setTimeout"] });
  const dir = project(false);
  ensureStore(dir);
  aged(lockPath(dir, SERVICE), 1, "held");
  const before = fs.statSync(lockPath(dir, SERVICE)).mtimeMs;
  const lines: string[] = [];
  const store = new LinkingStore(dir, { onRefused: (line) => lines.push(line) });
  const state = store.load(VIEW);
  chooseInService(state);
  const shown = state.docs[SERVICE];
  assert.deepEqual(store.flush(), [], "no line while the write is tried again");
  assert.equal(fs.existsSync(linkingApprovalsPath(dir, SERVICE)), false);
  assert.equal(fs.readFileSync(lockPath(dir, SERVICE), "utf8"), "held");
  assert.equal(fs.statSync(lockPath(dir, SERVICE)).mtimeMs, before);
  assert.deepEqual(entries(dir), [lockName(stemOf(SERVICE)), GITIGNORE_FILE].sort());
  // Nothing is read again: the document, its approval and its undo step stay, still to save.
  assert.equal(store.state?.docs[SERVICE], shown);
  assert.equal(shown.counts.approved, 1);
  assert.equal(shown.unsaved, true);
  assert.equal(store.state?.undo.length, 1);
  t.mock.timers.tick(LINKING_LOCK_RETRY_MS);
  assert.equal(fs.existsSync(linkingApprovalsPath(dir, SERVICE)), false, "still held");
  fs.unlinkSync(lockPath(dir, SERVICE));
  t.mock.timers.tick(LINKING_LOCK_RETRY_MS);
  assert.deepEqual(lines, []);
  assert.equal(shown.unsaved, false);
  assert.equal(store.state?.undo.length, 1, "the undo step outlives the write");
  const written = parseApprovals(fs.readFileSync(linkingApprovalsPath(dir, SERVICE), "utf8"), "f");
  assert.deepEqual(
    written.approvals.map((approval) => approval.requirement),
    ["SV-1"],
  );
  assert.deepEqual(entries(dir), [GITIGNORE_FILE, `${stemOf(SERVICE)}${APPROVALS_SUFFIX}`]);
});

test("a lock held through every try: the change is not saved yet, kept, and saved with the next action", (t) => {
  t.mock.timers.enable({ apis: ["setTimeout"] });
  const dir = project(false);
  ensureStore(dir);
  aged(lockPath(dir, SERVICE), 1);
  const lines: string[] = [];
  const store = new LinkingStore(dir, { onRefused: (line) => lines.push(line) });
  const state = store.load(VIEW);
  chooseInService(state);
  store.changed();
  t.mock.timers.tick(LINKING_WRITE_DELAY_MS);
  for (let retry = 0; retry < LINKING_LOCK_RETRIES; retry += 1) {
    assert.deepEqual(lines, [], `try ${retry + 1}`);
    t.mock.timers.tick(LINKING_LOCK_RETRY_MS);
  }
  assert.deepEqual(lines, [notSavedYetLine(nameOf(SERVICE))]);
  assert.equal(state.docs[SERVICE].unsaved, true);
  assert.equal(state.docs[SERVICE].counts.approved, 1);
  t.mock.timers.tick(10 * LINKING_LOCK_RETRY_MS);
  assert.equal(lines.length, 1, "no try after the last one");
  fs.unlinkSync(lockPath(dir, SERVICE));
  put(state, "SV-2", "port:Pump.pService");
  store.changed();
  t.mock.timers.tick(LINKING_WRITE_DELAY_MS);
  const written = parseApprovals(fs.readFileSync(linkingApprovalsPath(dir, SERVICE), "utf8"), "f");
  assert.deepEqual(
    written.approvals.map((approval) => approval.requirement),
    ["SV-1", "SV-2"],
  );
  assert.equal(state.docs[SERVICE].unsaved, false);
});

test("a read of the link view while a change waits on a held lock keeps the change, still to save", (t) => {
  t.mock.timers.enable({ apis: ["setTimeout"] });
  const dir = project(false);
  ensureStore(dir);
  aged(lockPath(dir, SERVICE), 1);
  const lines: string[] = [];
  const store = new LinkingStore(dir, { onRefused: (line) => lines.push(line) });
  chooseInService(store.load(VIEW));
  assert.deepEqual(store.flush(), []);
  const again = store.load(VIEW);
  assert.equal(again.docs[SERVICE].counts.approved, 1);
  assert.equal(again.docs[SERVICE].unsaved, true);
  assert.deepEqual(
    again.undo,
    [],
    "a read again drops the undo steps, as every read of the link view",
  );
  fs.unlinkSync(lockPath(dir, SERVICE));
  t.mock.timers.tick(LINKING_WRITE_DELAY_MS);
  assert.deepEqual(lines, []);
  assert.ok(fs.existsSync(linkingApprovalsPath(dir, SERVICE)));
  assert.equal(again.docs[SERVICE].unsaved, false);
});

test("a change waiting on a held lock whose file another program wrote meanwhile shows the file, and says so", (t) => {
  t.mock.timers.enable({ apis: ["setTimeout"] });
  const dir = project(true);
  const lines: string[] = [];
  const store = new LinkingStore(dir, { onRefused: (line) => lines.push(line) });
  const state = store.load(VIEW);
  openPlant(state);
  approveShown(state);
  aged(lockPath(dir, PLANT), 1);
  assert.deepEqual(store.flush(), []);
  const read = parseApprovals(fs.readFileSync(linkingApprovalsPath(dir, PLANT), "utf8"), "f");
  const outside = approvalsText({ ...read, approvals: [] });
  fs.writeFileSync(linkingApprovalsPath(dir, PLANT), outside);
  const again = store.load(VIEW);
  assert.deepEqual(lines, [notSavedLine(nameOf(PLANT))]);
  assert.equal(again.docs[PLANT].counts.approved, 0);
  assert.equal(again.docs[PLANT].unsaved, false);
  fs.unlinkSync(lockPath(dir, PLANT));
  t.mock.timers.tick(10 * LINKING_LOCK_RETRY_MS);
  assert.equal(fs.readFileSync(linkingApprovalsPath(dir, PLANT), "utf8"), outside);
});

test("the last write before the window closes meets a held lock: one line, nothing read again or tried", (t) => {
  t.mock.timers.enable({ apis: ["setTimeout"] });
  const dir = project(false);
  ensureStore(dir);
  aged(lockPath(dir, SERVICE), 1);
  const lines: string[] = [];
  const store = new LinkingStore(dir, { onRefused: (line) => lines.push(line) });
  const state = store.load(VIEW);
  chooseInService(state);
  assert.deepEqual(store.finalFlush(), [lockHeldLine(nameOf(SERVICE))]);
  assert.equal(state.docs[SERVICE].counts.approved, 1);
  fs.unlinkSync(lockPath(dir, SERVICE));
  t.mock.timers.tick(10 * LINKING_LOCK_RETRY_MS);
  assert.deepEqual(lines, []);
  assert.equal(fs.existsSync(linkingApprovalsPath(dir, SERVICE)), false, "nothing tried again");
});

test("the held-lock refusal is the store's own class, so a changed file is never taken for one", () => {
  const dir = project(false);
  const directory = ensureStore(dir);
  aged(lockPath(dir, SERVICE), 1);
  assert.throws(
    () => holdingLock(directory, stemOf(SERVICE), () => assert.fail("ran under a held lock")),
    StoreLockHeld,
  );
  fs.unlinkSync(lockPath(dir, SERVICE));
  assert.throws(
    () => writeApprovalsFile(dir, stemOf(SERVICE), Buffer.from("{}"), Buffer.from("other bytes")),
    (error) => error instanceof StoreWriteRefusal && !(error instanceof StoreLockHeld),
  );
  assert.deepEqual(entries(dir), [GITIGNORE_FILE], "the lock taken for the refused write is freed");
});

test("a failed write reloads the document with its error code and leaves no sibling", (t) => {
  const dir = project(true);
  const before = fs.readFileSync(linkingApprovalsPath(dir, PLANT), "utf8");
  t.mock.method(fs, "renameSync", () => {
    throw Object.assign(new Error("refused"), { code: "EACCES" });
  });
  const store = new LinkingStore(dir);
  const state = store.load(VIEW);
  openPlant(state);
  approveShown(state);
  const lines = store.flush();
  assert.deepEqual(lines, [writeFailedLine(nameOf(PLANT), { code: "EACCES" })]);
  assert.ok(lines[0].includes("EACCES") && !lines[0].includes(dir));
  assert.equal(fs.readFileSync(linkingApprovalsPath(dir, PLANT), "utf8"), before);
  assert.ok(entries(dir).every((name) => !name.endsWith(".tmp") && !name.endsWith(".lock")));
  // The document shows what is on disk again: the approval is gone, and so is its undo step.
  t.mock.restoreAll();
  const fresh = new LinkingStore(dir).load(VIEW).docs[PLANT];
  assert.deepEqual(store.state?.docs[PLANT].counts, fresh.counts);
  assert.equal(store.state?.docs[PLANT].unsaved, false);
});

/** Rewrite document *index*'s proposals file in *dir* with *change*, dated *at* (ms). */
function changeProposals(
  dir: string,
  index: number,
  change: (file: { parts: unknown[]; openPart: unknown }) => void,
  at: number,
): void {
  const file = path.join(storeDir(dir), `${stemOf(index)}${PROPOSALS_SUFFIX}`);
  const content = JSON.parse(fs.readFileSync(file, "utf8"));
  change(content);
  fs.writeFileSync(file, `${JSON.stringify(content, null, 2)}\n`);
  fs.utimesSync(file, new Date(at), new Date(at));
}

const PART = {
  token: "e".repeat(32),
  requirements: ["PL-8"],
  client: "Visual Studio Code",
  model: "Model Q",
};

test("a proposals file changed alone is read alone: the approvals not yet saved and the undo step stay", () => {
  const dir = project(true);
  const store = new LinkingStore(dir);
  const state = store.load(VIEW);
  openPlant(state);
  approveShown(state);
  const approved = state.docs[PLANT].counts.approved;
  const handed = new Date(2026, 11, 24, 14, 2).getTime();
  changeProposals(dir, PLANT, (file) => file.parts.push(PART), handed);
  assert.equal(store.rereadProposals(), true);
  const plant = state.docs[PLANT];
  assert.equal(plant.agent?.parts, 2, "the fixture's part and the one handed in");
  assert.equal(plant.agent?.savedAt, handed);
  assert.equal(plant.counts.approved, approved);
  assert.equal(plant.unsaved, true, "still to save");
  assert.equal(state.undo.length, 1);
  // A part handed out rewrites the file without a hand-in: the last part saved keeps its time.
  changeProposals(
    dir,
    PLANT,
    (file) => {
      file.openPart = {
        token: "f".repeat(32),
        requirements: [
          { requirement: "PL-8", version: 1, fingerprint: `sha256:${"0".repeat(64)}` },
        ],
      };
    },
    handed + 60_000,
  );
  assert.equal(store.rereadProposals(), true);
  assert.equal(state.docs[PLANT].agent?.savedAt, handed);
  assert.equal(state.docs[PLANT].agent?.open, true);
  assert.deepEqual(store.flush(), []);
  const written = parseApprovals(fs.readFileSync(linkingApprovalsPath(dir, PLANT), "utf8"), "f");
  assert.equal(written.approvals.length, approved);
});

test("a proposals file read alone that repeats a part's token is refused as Python's reader refuses it", () => {
  const dir = project(true);
  const store = new LinkingStore(dir);
  const state = store.load(VIEW);
  assert.ok(
    state.docs[PLANT].proposalsOf.size > 0,
    "the premise: the fixture's proposals are read",
  );
  changeProposals(
    dir,
    PLANT,
    (file) => file.parts.push({ ...(file.parts[0] as object) }),
    Date.now(),
  );
  assert.equal(store.rereadProposals(), true);
  const plant = state.docs[PLANT];
  const file = `${LINKS_STORE_DIRECTORY}/${stemOf(PLANT)}${PROPOSALS_SUFFIX}`;
  assert.ok(
    plant.lines.some(
      (line) =>
        line.startsWith(`${file}: parts/1/token (a second part of the token `) &&
        line.endsWith(") is not what this version of SWCraft reads"),
    ),
    plant.lines.join("\n"),
  );
  assert.deepEqual([plant.proposalsOf.size, plant.agent], [0, null]);
});

for (const [what, edit] of [
  [
    "a repeated key",
    (text: string) =>
      text.replace(/"token": ("c{32}")/, `"token": "${"d".repeat(32)}", "token": $1`),
  ],
  [
    "a version written 1.0",
    (text: string) => text.replace(/"version": ([0-9]+)/, '"version": $1.0'),
  ],
] as const) {
  test(`a proposals file read alone holding ${what}, which JSON.parse reads and Python refuses, is left to the link view`, () => {
    const dir = project(true);
    const store = new LinkingStore(dir);
    const state = store.load(VIEW);
    const proposals = state.docs[PLANT].proposalsOf;
    const file = path.join(storeDir(dir), `${stemOf(PLANT)}${PROPOSALS_SUFFIX}`);
    changeProposals(dir, PLANT, (content) => content.parts.push(PART), Date.now());
    const text = edit(fs.readFileSync(file, "utf8"));
    fs.writeFileSync(file, text);
    assert.doesNotThrow(() => parseProposals(text, "plant"), "the premise: JSON.parse reads it");
    assert.equal(store.rereadProposals(), false);
    assert.equal(state.docs[PLANT].agent?.parts, 1, "nothing was read: the fixture's part alone");
    assert.equal(state.docs[PLANT].proposalsOf, proposals);
  });
}

test("a proposals file changed beside an approvals file another program wrote is not read alone", () => {
  const dir = project(true);
  const store = new LinkingStore(dir);
  const state = store.load(VIEW);
  assert.equal(store.rereadProposals(), false, "nothing changed");
  changeProposals(dir, PLANT, (file) => file.parts.push(PART), Date.now());
  const platform = linkingApprovalsPath(dir, PLATFORM);
  fs.writeFileSync(
    platform,
    fs.readFileSync(platform, "utf8").replace('"version": 2', '"version": 3'),
  );
  assert.equal(store.rereadProposals(), false);
  assert.equal(state.docs[PLANT].agent?.parts, 1, "nothing was read: the fixture's part alone");
});

// --- The lock -----------------------------------------------------------------------

test("a dead lock is taken over and the write lands", () => {
  const dir = project(false);
  ensureStore(dir);
  aged(lockPath(dir, SERVICE), DEAD_LOCK_SECONDS + 60);
  const store = new LinkingStore(dir);
  chooseInService(store.load(VIEW));
  assert.deepEqual(store.flush(), []);
  assert.deepEqual(entries(dir), [GITIGNORE_FILE, `${stemOf(SERVICE)}${APPROVALS_SUFFIX}`]);
});

test("a dead lock under a young takeover marker refuses, and both stay", () => {
  const dir = project(false);
  ensureStore(dir);
  const lock = lockPath(dir, SERVICE);
  aged(lock, DEAD_LOCK_SECONDS + 60);
  aged(`${lock}${TAKEOVER_SUFFIX}`, 1);
  const store = new LinkingStore(dir);
  chooseInService(store.load(VIEW));
  assert.deepEqual(store.finalFlush(), [lockHeldLine(nameOf(SERVICE))]);
  assert.deepEqual(
    entries(dir),
    [
      GITIGNORE_FILE,
      lockName(stemOf(SERVICE)),
      `${lockName(stemOf(SERVICE))}${TAKEOVER_SUFFIX}`,
    ].sort(),
  );
});

test("a dead takeover marker left by a killed taker is taken over too", () => {
  const dir = project(false);
  ensureStore(dir);
  const lock = lockPath(dir, SERVICE);
  aged(lock, DEAD_LOCK_SECONDS + 60);
  aged(`${lock}${TAKEOVER_SUFFIX}`, DEAD_LOCK_SECONDS + 60);
  const store = new LinkingStore(dir);
  chooseInService(store.load(VIEW));
  assert.deepEqual(store.flush(), []);
  assert.deepEqual(entries(dir), [GITIGNORE_FILE, `${stemOf(SERVICE)}${APPROVALS_SUFFIX}`]);
});

test("a lock that turns young between the two looks is not removed: another taker won", () => {
  const dir = project(false);
  ensureStore(dir);
  const lock = lockPath(dir, SERVICE);
  aged(lock, DEAD_LOCK_SECONDS + 60);
  let looks = 0;
  const age = (file: string): number | null => {
    if (file === lock) {
      looks += 1;
      if (looks === 2) {
        // Under the marker, before the second look: another taker removed it and holds its own.
        assert.ok(fs.existsSync(`${lock}${TAKEOVER_SUFFIX}`));
        fs.unlinkSync(lock);
        fs.writeFileSync(lock, "the winner's token", { flag: "wx" });
      }
    }
    return lockAge(file);
  };
  const store = new LinkingStore(dir, { seams: { age } });
  chooseInService(store.load(VIEW));
  assert.deepEqual(store.finalFlush(), [lockHeldLine(nameOf(SERVICE))]);
  assert.equal(looks, 2);
  assert.equal(fs.readFileSync(lock, "utf8"), "the winner's token");
  assert.deepEqual(entries(dir), [GITIGNORE_FILE, lockName(stemOf(SERVICE))].sort());
});

/** A create seam that fails with *code* for *file*, as Windows does over a lock being deleted. */
function failingCreate(file: string, code: string): (name: string) => number {
  return (name) => {
    if (name === file) {
      throw Object.assign(new Error("refused"), { code });
    }
    return fs.openSync(name, "wx");
  };
}

/** An age seam that cannot read *file*, as Windows cannot stat a file being deleted. */
function busyAge(file: string): (name: string) => number | null {
  return (name) => (name === file ? null : lockAge(name));
}

test("a permission error on the lock's create while its name is listed is the held-lock refusal", () => {
  for (const code of ["EPERM", "EACCES"]) {
    const dir = project(false);
    ensureStore(dir);
    const lock = lockPath(dir, SERVICE);
    aged(lock, 1, "being deleted");
    const store = new LinkingStore(dir, {
      seams: { age: busyAge(lock), create: failingCreate(lock, code) },
    });
    chooseInService(store.load(VIEW));
    assert.deepEqual(store.finalFlush(), [lockHeldLine(nameOf(SERVICE))], code);
    assert.equal(fs.readFileSync(lock, "utf8"), "being deleted", "never taken over");
    assert.deepEqual(entries(dir), [GITIGNORE_FILE, lockName(stemOf(SERVICE))].sort());
  }
});

test("a permission error on the lock's create with no entry at its name stays the OS error", () => {
  const dir = project(false);
  ensureStore(dir);
  const lock = lockPath(dir, SERVICE);
  const store = new LinkingStore(dir, {
    seams: { age: lockAge, create: failingCreate(lock, "EPERM") },
  });
  chooseInService(store.load(VIEW));
  assert.deepEqual(store.flush(), [writeFailedLine(nameOf(SERVICE), { code: "EPERM" })]);
  assert.deepEqual(entries(dir), [GITIGNORE_FILE]);
});

test("a permission error on the takeover marker's create while it is listed refuses, the dead lock kept", () => {
  const dir = project(false);
  ensureStore(dir);
  const lock = lockPath(dir, SERVICE);
  const marker = `${lock}${TAKEOVER_SUFFIX}`;
  aged(lock, DEAD_LOCK_SECONDS + 60, "dead");
  aged(marker, DEAD_LOCK_SECONDS + 60);
  const store = new LinkingStore(dir, {
    seams: { age: busyAge(marker), create: failingCreate(marker, "EPERM") },
  });
  chooseInService(store.load(VIEW));
  assert.deepEqual(store.finalFlush(), [lockHeldLine(nameOf(SERVICE))]);
  assert.equal(fs.readFileSync(lock, "utf8"), "dead", "the dead lock is not removed");
  assert.deepEqual(
    entries(dir),
    [
      GITIGNORE_FILE,
      lockName(stemOf(SERVICE)),
      `${lockName(stemOf(SERVICE))}${TAKEOVER_SUFFIX}`,
    ].sort(),
  );
});

test("a held lock holds a random token of its own, 32 hex digits with no line end", () => {
  const dir = project(false);
  const directory = ensureStore(dir);
  const lock = lockPath(dir, SERVICE);
  const tokens = [0, 1].map(() =>
    holdingLock(directory, stemOf(SERVICE), () => fs.readFileSync(lock, "latin1")),
  );
  assert.deepEqual(
    tokens.map((token) => /^[0-9a-f]{32}$/.test(token)),
    [true, true],
  );
  assert.notEqual(tokens[0], tokens[1]);
  assert.equal(fs.existsSync(lock), false, "freed after the action");
});

test("a holder whose lock now holds another's content in the same file leaves it", () => {
  // The same file, now another holder's: what an inode a system hands on again looks like.
  for (const content of ["another holder's token", ""]) {
    const dir = project(false);
    const directory = ensureStore(dir);
    const lock = lockPath(dir, SERVICE);
    holdingLock(directory, stemOf(SERVICE), () => {
      const identity = fs.lstatSync(lock, { bigint: true });
      fs.writeFileSync(lock, content);
      const now = fs.lstatSync(lock, { bigint: true });
      assert.deepEqual([now.dev, now.ino], [identity.dev, identity.ino], "rewritten in place");
    });
    assert.equal(fs.readFileSync(lock, "utf8"), content);
  }
});

test("a holder whose lock was replaced by another's leaves it", () => {
  const dir = project(false);
  const directory = ensureStore(dir);
  const lock = lockPath(dir, SERVICE);
  holdingLock(directory, stemOf(SERVICE), () => {
    const token = fs.readFileSync(lock, "latin1");
    fs.unlinkSync(lock);
    fs.writeFileSync(lock, `${token.slice(0, -1)}${token.endsWith("0") ? "1" : "0"}`);
  });
  assert.equal(fs.existsSync(lock), true, "another token is another holder's lock");
});

test("a lock its holder cannot read on release is left to go dead", (t) => {
  const dir = project(false);
  const directory = ensureStore(dir);
  const lock = lockPath(dir, SERVICE);
  holdingLock(directory, stemOf(SERVICE), () => {
    t.mock.method(fs, "readSync", () => {
      throw Object.assign(new Error("unreadable"), { code: "EIO" });
    });
  });
  t.mock.restoreAll();
  assert.match(fs.readFileSync(lock, "latin1"), /^[0-9a-f]{32}$/, "the holder's own token, kept");
  const other = path.join(directory, lockName(stemOf(PLANT)));
  holdingLock(directory, stemOf(PLANT), () => {
    fs.unlinkSync(other);
    fs.mkdirSync(other);
  });
  assert.ok(fs.statSync(other).isDirectory(), "a directory at the name is not read, and stays");
});

test("a takeover marker now holding another taker's content is left by its taker", () => {
  const dir = project(false);
  ensureStore(dir);
  const lock = lockPath(dir, SERVICE);
  const marker = `${lock}${TAKEOVER_SUFFIX}`;
  aged(lock, DEAD_LOCK_SECONDS + 60);
  let looks = 0;
  const age = (file: string): number | null => {
    looks += 1;
    if (looks === 2) {
      // The taker holds the marker; another taker's content lands in the same file.
      fs.writeFileSync(marker, "another taker");
    }
    return lockAge(file);
  };
  const store = new LinkingStore(dir, { seams: { age } });
  chooseInService(store.load(VIEW));
  assert.deepEqual(store.flush(), []);
  assert.equal(looks, 2);
  assert.equal(fs.readFileSync(marker, "utf8"), "another taker");
  assert.deepEqual(
    entries(dir),
    [
      GITIGNORE_FILE,
      `${lockName(stemOf(SERVICE))}${TAKEOVER_SUFFIX}`,
      `${stemOf(SERVICE)}${APPROVALS_SUFFIX}`,
    ].sort(),
  );
});

test("a permission error on the token's write is this run's own error, its lock removed", () => {
  for (const code of ["EPERM", "EACCES"]) {
    const dir = project(false);
    ensureStore(dir);
    const store = new LinkingStore(dir, {
      seams: {
        age: lockAge,
        writeToken: () => {
          throw Object.assign(new Error("refused"), { code });
        },
      },
    });
    chooseInService(store.load(VIEW));
    assert.deepEqual(store.flush(), [writeFailedLine(nameOf(SERVICE), { code })], code);
    assert.deepEqual(entries(dir), [GITIGNORE_FILE], "no lock left, nothing written");
  }
});

/**
 * A descriptor's `fstat` that names another device than the path's `lstat` of the same file, as
 * libuv's two readings do on Windows (`exclusiveCreate.ts::removeIfCreated`).
 */
function disagreeingFstat(t: TestContext): void {
  const real = fs.fstatSync;
  t.mock.method(fs, "fstatSync", (...args: Parameters<typeof fs.fstatSync>) => {
    const stats = real(...args);
    if (typeof stats === "object" && stats !== null && typeof stats.dev === "bigint") {
      return Object.assign(Object.create(Object.getPrototypeOf(stats)), stats, {
        dev: stats.dev + 1n,
      });
    }
    return stats;
  });
}

/**
 * Watch the lock *lock*'s descriptor: the create seam that records it, whether it was closed when
 * the lock's name was removed, and with *failClose* a close of it that closes and then throws.
 */
function watchLock(
  t: TestContext,
  lock: string,
  failClose: boolean,
): { create: (name: string) => number; removal: { closed?: boolean } } {
  let open: number | undefined;
  const removal: { closed?: boolean } = {};
  const close = fs.closeSync;
  t.mock.method(fs, "closeSync", (descriptor: number) => {
    close(descriptor);
    if (descriptor === open) {
      open = undefined;
      if (failClose) {
        throw Object.assign(new Error("flush failed"), { code: "EIO" });
      }
    }
  });
  const unlink = fs.unlinkSync;
  t.mock.method(fs, "unlinkSync", (file: fsTypes.PathLike) => {
    if (file === lock) {
      removal.closed = open === undefined;
    }
    unlink(file);
  });
  const create = (name: string): number => {
    const descriptor = fs.openSync(name, "wx");
    if (name === lock) {
      open = descriptor;
    }
    return descriptor;
  };
  return { create, removal };
}

test("a failed token write removes its lock, closed first, though the descriptor's fstat and the name's lstat disagree", (t) => {
  disagreeingFstat(t);
  const dir = project(false);
  ensureStore(dir);
  const watched = watchLock(t, lockPath(dir, SERVICE), false);
  const store = new LinkingStore(dir, {
    seams: {
      age: lockAge,
      create: watched.create,
      writeToken: () => {
        throw Object.assign(new Error("refused"), { code: "EIO" });
      },
    },
  });
  chooseInService(store.load(VIEW));
  assert.deepEqual(store.flush(), [writeFailedLine(nameOf(SERVICE), { code: "EIO" })]);
  assert.deepEqual(watched.removal, { closed: true }, "removed once its descriptor was closed");
  assert.deepEqual(entries(dir), [GITIGNORE_FILE], "no lock left, nothing written");
});

test("a failed close of the lock removes it and is this run's own error, though fstat and lstat disagree", (t) => {
  disagreeingFstat(t);
  const dir = project(false);
  ensureStore(dir);
  const watched = watchLock(t, lockPath(dir, SERVICE), true);
  const store = new LinkingStore(dir, { seams: { age: lockAge, create: watched.create } });
  chooseInService(store.load(VIEW));
  assert.deepEqual(store.flush(), [writeFailedLine(nameOf(SERVICE), { code: "EIO" })]);
  assert.deepEqual(watched.removal, { closed: true }, "removed once its descriptor was closed");
  assert.deepEqual(entries(dir), [GITIGNORE_FILE], "no lock left, nothing written");
});

test("a held lock runs nothing", () => {
  const dir = project(false);
  const directory = ensureStore(dir);
  aged(lockPath(dir, SERVICE), 1);
  let ran = false;
  assert.throws(
    () =>
      holdingLock(directory, stemOf(SERVICE), () => {
        ran = true;
      }),
    (error: Error) =>
      error instanceof StoreWriteRefusal &&
      error.message ===
        `another write of this document is under way (requirement-links/${lockName(stemOf(SERVICE))} exists)`,
  );
  assert.equal(ran, false);
});

test("a file changed since it was read refuses the write, saying so, and writes nothing", () => {
  const dir = project(true);
  const file = linkingApprovalsPath(dir, PLANT);
  const read = fs.readFileSync(file);
  fs.writeFileSync(file, Buffer.concat([read, Buffer.from("\n")]));
  assert.throws(
    () => writeApprovalsFile(dir, stemOf(PLANT), Buffer.from("{}\n"), read),
    (error: Error) =>
      error instanceof StoreWriteRefusal && error.message === "changed on disk since it was read",
  );
  assert.deepEqual(fs.readFileSync(file), Buffer.concat([read, Buffer.from("\n")]));
});
