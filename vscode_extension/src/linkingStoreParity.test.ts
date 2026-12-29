// The Link Requirements tab's store writer beside the store's Python writer
// (`swcraft_tools.requirement_links`), on one folder: each respects the other's lock, and both
// write one approvals file to the same bytes. Python runs as the repository's `.venv`
// interpreter, one short process per case.
//
// `npm run test` therefore needs the repository's `.venv` with `swcraft_tools` installed: true
// inside `dev.py test`; a bare `npm ci && npm run test` checkout FAILS (never skips), naming both
// interpreter paths and the `python scripts/dev.py install` remedy.
//
// What it does not reach: a requirement id whose `str.casefold()` differs from upper-then-lower
// case (a few scripts, Cherokee among them): the two writers would order such ids differently.

import assert from "node:assert/strict";
import { spawn, spawnSync } from "node:child_process";
import * as fs from "node:fs";
import * as path from "node:path";
import { test } from "node:test";

import { temporaryDirectories } from "./hostFakes";
import {
  APPROVALS_KIND,
  APPROVALS_SUFFIX,
  type Approval,
  type ApprovalsFile,
  approvalsText,
  type LinkAddress,
  LinkingReadError,
  PROPOSALS_KIND,
  type Proposal,
  parseApprovals,
  parseProposals,
  proposeLinks,
  put,
  STORE_FORMAT_VERSION,
} from "./linkingCore";
import { ensureStore, holdingLock, LinkingStore, lockHeldLine, lockName } from "./linkingStore";
import { linkingFixtureView, SERVICE } from "./linkingTestSupport";
import { isTopic, TOPIC_LENGTH } from "./linkingTopics";
import { venvPython } from "./testSupport";

const REPO_ROOT = path.resolve(__dirname, "..", "..");

const temporaryDirectory = temporaryDirectories("swcraft-linking-parity-");

const PYTHON = venvPython(
  REPO_ROOT,
  "this test runs the store's Python writer from the repository's .venv",
);

/** Hold the lock with `held_locks`, say so, and free it when stdin closes. */
const HOLD = `
import sys
from pathlib import Path
from swcraft_tools.requirement_links import held_locks
with held_locks(Path(sys.argv[1]), [(sys.argv[2], "f")]):
    print("held", flush=True)
    sys.stdin.read()
`;

/** Try to take the lock with `held_locks` and say which it was. */
const TRY = `
import sys
from pathlib import Path
from swcraft_tools.requirement_links import StoreWriteRefusal, held_locks
try:
    with held_locks(Path(sys.argv[1]), [(sys.argv[2], "f")]):
        print("taken")
except StoreWriteRefusal:
    print("refused")
`;

/** The canonical bytes the Python writer writes for the approvals file on stdin. */
const BYTES = `
import sys
from swcraft_tools.requirement_links import approvals_bytes, parse_approvals
sys.stdout.buffer.write(approvals_bytes(parse_approvals(sys.stdin.buffer.read(), "f")))
`;

/** A bound on one short Python process: a hung one fails the test, naming its error. */
const PYTHON_TIMEOUT_MS = 60_000;

function runPython(script: string, args: string[], input = ""): Buffer {
  const run = spawnSync(PYTHON, ["-c", script, ...args], {
    input,
    cwd: temporaryDirectory(),
    timeout: PYTHON_TIMEOUT_MS,
  });
  assert.equal(run.error, undefined, String(run.error));
  assert.equal(run.status, 0, String(run.stderr));
  return run.stdout;
}

const VIEW = linkingFixtureView();
const STEM = VIEW.documents[SERVICE].stem;

// `held_locks` is the lock `swcraft links apply` takes (`trace_apply.py`), so these two cases are
// the tab and Apply excluding each other on the approvals file's lock, `.<stem>.lock`.
test("a lock Python holds refuses the tab's write and keeps the change; once freed, the same change lands", async () => {
  const dir = temporaryDirectory();
  const directory = ensureStore(dir);
  const holder = spawn(PYTHON, ["-c", HOLD, directory, STEM], {
    cwd: temporaryDirectory(),
    stdio: ["pipe", "pipe", "inherit"],
  });
  const exited = new Promise<number | null>((resolve) => holder.on("exit", resolve));
  // A holder that fails before it says `held` fails the test with its exit, never a pending promise.
  await new Promise<void>((resolve, reject) => {
    holder.on("error", reject);
    holder.on("exit", (code, signal) => {
      reject(new Error(`the Python holder exited (${code ?? signal}) before it held the lock`));
    });
    holder.stdout.on("data", (data: Buffer) => {
      if (data.toString("utf8").includes("held")) {
        resolve();
      }
    });
  });
  const store = new LinkingStore(dir);
  const lock = path.join(directory, lockName(STEM));
  try {
    const token = fs.readFileSync(lock, "latin1");
    assert.match(token, /^[0-9a-f]{32}$/, "Python's lock holds the token the tab's holds");
    const state = store.load(VIEW);
    proposeLinks(state, SERVICE);
    put(state, "SV-1", "port:Pump.pService");
    // The final flush, so no timer tries again while Python still holds the lock.
    assert.deepEqual(store.finalFlush(), [lockHeldLine("Service Spec")]);
    assert.equal(fs.existsSync(path.join(directory, `${STEM}${APPROVALS_SUFFIX}`)), false);
    assert.equal(fs.readFileSync(lock, "latin1"), token, "the tab leaves Python's lock as it was");
    assert.equal(state.docs[SERVICE].unsaved, true, "the change is kept, still to save");
  } finally {
    holder.stdin.end();
  }
  assert.equal(await exited, 0);
  assert.equal(fs.existsSync(lock), false);
  assert.deepEqual(store.flush(), []);
  assert.ok(fs.existsSync(path.join(directory, `${STEM}${APPROVALS_SUFFIX}`)));
  assert.equal(store.state?.docs[SERVICE].unsaved, false);
});

test("a lock the tab holds refuses Python's held_locks; once freed, Python takes it", () => {
  const directory = ensureStore(temporaryDirectory());
  const answer = holdingLock(directory, STEM, () => runPython(TRY, [directory, STEM]));
  assert.equal(answer.toString("utf8").trim(), "refused");
  assert.equal(runPython(TRY, [directory, STEM]).toString("utf8").trim(), "taken");
});

function approval(requirement: string, marks: Partial<Approval> = {}): Approval {
  return {
    requirement,
    version: 3,
    fingerprint: `sha256:${"ab".repeat(32)}`,
    target: { kind: "runnable", owner: "Pump", name: "Run_Pump" },
    proposedBy: "person",
    ...marks,
  };
}

test("the tab and the Python writer write one approvals file to the same bytes", () => {
  const file: ApprovalsFile = {
    kind: APPROVALS_KIND,
    formatVersion: STORE_FORMAT_VERSION,
    document: 'Spéc "quoted"\n\ttabbed',
    approvals: [
      approval("b-2"),
      approval("B-10", { applied: true }),
      approval("Straße-1", { proposedBy: "ai" }),
      approval("STRASSE-0", { stale: "gone\u0001 – \u2028 ✓" }),
      approval("é", { target: null }),
      approval("E"),
      approval("\u{1D538}-astral"),
      approval("\uFFFD-replacement"),
      approval("a", { target: { kind: "core", owner: null, name: "Core0" } }),
    ],
  };
  const python = runPython(BYTES, [], JSON.stringify(file));
  assert.equal(approvalsText(file), python.toString("utf8"));
});

const PUMP: LinkAddress = { kind: "swc", owner: null, name: "Pump" };
const P_FLOW: LinkAddress = { kind: "port", owner: "Pump", name: "pFlow" };
const RUN: LinkAddress = { kind: "runnable", owner: "Pump", name: "Run_Pump" };
const TASK: LinkAddress = { kind: "task", owner: null, name: "Task10ms" };
const CORE: LinkAddress = { kind: "core", owner: null, name: "Core0" };
const LAMP: LinkAddress = { kind: "swc", owner: null, name: "lamp" };

test("a requirement of several links is written to Python's bytes: its links in the address order, no element first", () => {
  const file: ApprovalsFile = {
    kind: APPROVALS_KIND,
    formatVersion: STORE_FORMAT_VERSION,
    document: "Spec",
    approvals: [
      approval("R-2", { target: null, instead: CORE }),
      approval("R-2", { target: TASK, instead: P_FLOW }),
      approval("R-2", { target: LAMP, proposedBy: "ai", applied: true }),
      approval("R-2", { target: RUN }),
      approval("R-2", { target: PUMP, proposedBy: "ai" }),
      approval("r-10", { target: CORE }),
      approval("R-1"),
      approval("R-1", { target: null, instead: LAMP }),
    ],
  };
  const python = runPython(BYTES, [], JSON.stringify(file));
  assert.equal(approvalsText(file), python.toString("utf8"));
  const written = parseApprovals(approvalsText(file), "f").approvals;
  assert.deepEqual(
    written.map((entry) => `${entry.requirement} ${(entry.instead ?? entry.target)?.name}`),
    [
      "R-1 lamp",
      "R-1 Run_Pump",
      "r-10 Core0",
      "R-2 lamp",
      "R-2 Pump",
      "R-2 pFlow",
      "R-2 Run_Pump",
      "R-2 Core0",
    ],
  );
  // The writer orders what the reader refuses too: an approval of no element alone, first.
  const lone = {
    ...file,
    approvals: [approval("R-3", { target: TASK }), approval("R-3", { target: null })],
  };
  assert.equal(approvalsText(lone), canonicalBytes(lone));
});

/** Python's writer over a model it builds without the reader's rules across entries. */
const MODEL_BYTES = `
import sys
from swcraft_tools.requirement_links import ApprovalsFile, approvals_bytes
sys.stdout.buffer.write(approvals_bytes(ApprovalsFile.model_validate_json(sys.stdin.buffer.read())))
`;

function canonicalBytes(file: ApprovalsFile): string {
  return runPython(MODEL_BYTES, [], JSON.stringify(file)).toString("utf8");
}

/** Python's store readers' pointer for each `[kind, document]` of the JSON list on stdin; `null`: read. */
const POINTERS = `
import json, sys
from swcraft_tools.requirement_links import StoreFileError, parse_approvals, parse_proposals
answers = []
for kind, document in json.load(sys.stdin.buffer):
    parse = parse_proposals if kind == "proposals" else parse_approvals
    try:
        parse(json.dumps(document).encode("utf-8"), "f")
        answers.append(None)
    except StoreFileError as refusal:
        answers.append(refusal.pointer)
print(json.dumps(answers))
`;

function groupOf(
  requirement: string,
  target: LinkAddress | null,
  marks: Partial<Proposal> = {},
): Proposal {
  return {
    requirement,
    version: 1,
    fingerprint: `sha256:${"ab".repeat(32)}`,
    by: "ai",
    group: { target, reason: "it does" },
    ...marks,
  };
}

const UNCLEAR_R1 = groupOf("R-1", null, {
  group: undefined,
  unclear: [
    { target: PUMP, reason: "a" },
    { target: TASK, reason: "b" },
  ],
});

function proposalsOf(proposals: Proposal[]): unknown {
  // A key set to undefined is left out, as JSON.stringify leaves it out.
  return JSON.parse(
    JSON.stringify({
      kind: PROPOSALS_KIND,
      formatVersion: STORE_FORMAT_VERSION,
      document: "Spec",
      proposals,
      parts: [],
      openPart: null,
    }),
  );
}

function approvalsOf(approvals: Approval[]): unknown {
  return { kind: APPROVALS_KIND, formatVersion: STORE_FORMAT_VERSION, document: "Spec", approvals };
}

/** The place the tab's reader names in its refusal of *text*; `null`: read. */
function tabPlace(kind: string, text: string): string | null {
  try {
    (kind === "proposals" ? parseProposals : parseApprovals)(text, "f");
    return null;
  } catch (error) {
    assert.ok(error instanceof LinkingReadError);
    const where = error.message.slice("f: ".length).split(" is not what")[0];
    return `/${where.split(" (")[0]}`;
  }
}

test("a requirement's several entries are read and refused by the tab at the places Python's readers name", () => {
  const two = [groupOf("R-1", PUMP), groupOf("R-1", TASK)];
  const links = [
    approval("R-1", { target: PUMP }),
    approval("R-1", { target: TASK, instead: P_FLOW }),
    approval("R-1", { target: null, instead: CORE }),
  ];
  const cases: [string, unknown][] = [
    ["proposals", proposalsOf(two)],
    ["proposals", proposalsOf([groupOf("R-1", PUMP), groupOf("R-1", PUMP)])],
    ["proposals", proposalsOf([groupOf("R-1", PUMP), groupOf("R-1", null)])],
    ["proposals", proposalsOf([groupOf("R-1", null), groupOf("R-1", PUMP)])],
    ["proposals", proposalsOf([groupOf("R-1", null), groupOf("R-1", null)])],
    ["proposals", proposalsOf([...two, UNCLEAR_R1])],
    ["proposals", proposalsOf([UNCLEAR_R1, ...two])],
    ["proposals", proposalsOf([UNCLEAR_R1, UNCLEAR_R1])],
    ["proposals", proposalsOf([two[0], { ...two[1], version: 2 }])],
    ["proposals", proposalsOf([two[0], { ...two[1], fingerprint: `sha256:${"cd".repeat(32)}` }])],
    ["proposals", proposalsOf([two[0], { ...two[1], context: `sha256:${"cd".repeat(32)}` }])],
    ["proposals", proposalsOf([groupOf("R-1", PUMP), groupOf("R-2", PUMP), groupOf("R-1", PUMP)])],
    ["approvals", approvalsOf(links)],
    ["approvals", approvalsOf([...links, approval("R-1", { target: PUMP, instead: LAMP })])],
    ["approvals", approvalsOf([...links, approval("R-1", { target: LAMP, instead: P_FLOW })])],
    ["approvals", approvalsOf([...links, approval("R-1", { target: null, instead: P_FLOW })])],
    ["approvals", approvalsOf([...links, approval("R-1", { target: P_FLOW })])],
    ["approvals", approvalsOf([...links, approval("R-1", { target: null })])],
    ["approvals", approvalsOf([approval("R-1", { target: null }), ...links])],
    [
      "approvals",
      approvalsOf([approval("R-1", { target: null }), approval("R-1", { target: null })]),
    ],
    ["approvals", approvalsOf([approval("R-1", { target: TASK, instead: TASK })])],
    [
      "approvals",
      approvalsOf([approval("R-2", { target: null }), approval("R-1", { target: null })]),
    ],
  ];
  const python: (string | null)[] = JSON.parse(
    runPython(POINTERS, [], JSON.stringify(cases)).toString("utf8"),
  );
  const tab = cases.map(([kind, document]) => tabPlace(kind, JSON.stringify(document)));
  assert.deepEqual(tab, python);
  assert.deepEqual(
    python.map((pointer) => pointer === null),
    [
      true,
      false,
      false,
      false,
      false,
      false,
      false,
      false,
      false,
      false,
      false,
      false,
      true,
    ].concat([false, false, false, false, false, false, false, false, true]),
    "each case is read or refused as meant",
  );
});

// Keys this format does not hold, from stores no release wrote: refused at their pointer, never converted.
test("a key the store's format does not hold is refused by the tab at the pointer Python's readers name", () => {
  const part = { token: "1".repeat(32), requirements: ["R-1"], client: null, model: "unknown" };
  const proposals = proposalsOf([groupOf("R-1", PUMP)]) as Record<string, unknown>;
  const approvals = approvalsOf([approval("R-1")]) as Record<string, unknown>;
  const cases: [string, unknown, string][] = [
    ["proposals", { ...proposals, controls: [] }, "/controls"],
    [
      "proposals",
      { ...proposals, proposals: [{ ...groupOf("R-1", PUMP), check: part.token }] },
      "/proposals/0/check",
    ],
    [
      "proposals",
      { ...proposals, parts: [{ ...part, at: "2026-12-27T09:15:00Z" }] },
      "/parts/0/at",
    ],
    ["approvals", { ...approvals, shown: ["R-1"] }, "/shown"],
    [
      "approvals",
      { ...approvals, approvals: [{ ...approval("R-1"), kept: true }] },
      "/approvals/0/kept",
    ],
  ];
  const documents = cases.map(([kind, document]) => [kind, document]);
  const python: (string | null)[] = JSON.parse(
    runPython(POINTERS, [], JSON.stringify(documents)).toString("utf8"),
  );
  assert.deepEqual(
    python,
    cases.map(([, , pointer]) => pointer),
    "Python's pointers",
  );
  const tab = cases.map(([kind, document]) => tabPlace(kind, JSON.stringify(document)));
  assert.deepEqual(tab, python);
});

/** Python's store reader's verdict on each topic of the JSON list on stdin. */
const TOPICS = `
import json, sys
from swcraft_tools.requirement_links import is_topic
print(json.dumps([is_topic(text) for text in json.load(sys.stdin.buffer)]))
`;

test("a stored topic is read by the tab exactly as by Python's store reader", () => {
  const topics = [
    "Faults",
    " spaced  out ",
    "   ",
    "x".repeat(TOPIC_LENGTH),
    "x".repeat(TOPIC_LENGTH + 1),
    "\u{1D538}".repeat(TOPIC_LENGTH),
    "\u{1D538}".repeat(TOPIC_LENGTH + 1),
    "\u0645\u06cc\u200c\u062e\u0648\u0627\u0647\u0645",
    "a\u200db",
    "a\u202eb",
    "a\u200bb",
    "a\u2069b",
    "a\ufeffb",
    "",
    "two\nlines",
    "a\ttab",
    "a\u0085b",
    "a\u007fb",
    "a\u009fb",
    "a\u2028b",
    "a\u2029b",
    "a\ud800b",
  ];
  const python = JSON.parse(runPython(TOPICS, [], JSON.stringify(topics)).toString("utf8"));
  assert.deepEqual(
    topics.map((topic) => isTopic(topic)),
    python,
  );
});
