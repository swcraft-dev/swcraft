// A requirement the AI names for several elements, in the Link Requirements tab: its links read
// by the predicate Python's link view reads them with (the shared vector `fixtures/linking/several/`,
// written by `packages/tools/tests/test_requirement_link_view.py`), a row per link keyed by the
// requirement and the link, the counts per requirement, *Not here* and the link taken away, the
// approvals each row writes, a proposals file read again and *Undo* across it, and the page's
// buttons posting a row's key and its words, *Remove link* and *Link removed. Put back*.

import assert from "node:assert/strict";
import { test } from "node:test";

import { aiProgress } from "./linkingAgent";
import {
  type Approval,
  approvalsFileOf,
  approvalsOf,
  approvalsText,
  approvedElements,
  approveShown,
  type DocumentCounts,
  type LinkDocument,
  type LinkingState,
  type LinkView,
  linkingState,
  listView,
  modelLinkLine,
  NO_ELEMENT,
  notOffered,
  openDocumentAt,
  openPick,
  type Proposal,
  parseApprovals,
  put,
  putBack,
  type RequirementCount,
  type RequirementEntries,
  reloadProposals,
  requirementApprovals,
  requirementCount,
  requirementSlots,
  rowKey,
  rowsOf,
  type StoredDocument,
  selectView,
  UNCLEAR,
  undo,
} from "./linkingCore";
import {
  alsoLine,
  applyLinkingMessage,
  LINKING_SCRIPT,
  type LinkingMessage,
  linkingRender,
} from "./linkingPage";
import {
  agentLinkView,
  agentStored,
  aiGroup,
  component,
  linkingFixtureStores,
  linkingFixtureView,
  personApproval,
  readLinkingFixture,
  runLinkingScript,
} from "./linkingTestSupport";
import { openTopics, topicKey } from "./linkingTopics";
import { escapeHtml } from "./reviewCore";

// --- The shared vector ------------------------------------------------------------------

/** One case of the vector, as Python wrote it: the predicate's figures and the link view's count. */
interface SeveralCase {
  requirement: string;
  ai: string[];
  whole: boolean;
  slots: string[];
  own: string[];
  blocking: string[];
  count: "approved" | "proposed" | "unclear" | null;
}

const SEVERAL_CASES = JSON.parse(readLinkingFixture("several/expected.json")) as SeveralCase[];

/** The vector's state, read as the tab reads the link view and the store. */
function vectorState(): LinkingState {
  const view = linkingFixtureView("several");
  return linkingState(view, linkingFixtureStores(view, "several"));
}

test("the tab decides each requirement's links as Python does, case for case of the shared vector", () => {
  const view = linkingFixtureView("several");
  const stored = linkingFixtureStores(view, "several").get(view.documents[0].stem);
  assert.ok(stored !== undefined, "the vector's store");
  const elements = new Map(view.elements.map((element) => [element.label, element]));
  assert.equal(SEVERAL_CASES.length, view.requirements.length, "a case per requirement");
  for (const requirement of view.requirements) {
    const id = requirement.id;
    const entries: RequirementEntries = {
      proposals: (stored.proposals?.proposals ?? []).filter((each) => each.requirement === id),
      approvals: (stored.approvals?.approvals ?? []).filter((each) => each.requirement === id),
    };
    const {
      count: _count,
      requirement: _id,
      ...python
    } = SEVERAL_CASES.find((each) => each.requirement === id) as SeveralCase;
    assert.deepEqual({ ...requirementSlots(requirement, entries, elements) }, python, id);
  }
});

/** The tab's tally of each count of Python's link view; `null` counts nowhere: not started. */
const TAB_STATE: Record<string, RequirementCount> = {
  approved: "approved",
  proposed: "ready",
  unclear: "unclear",
  null: "notStarted",
};

/**
 * The cases the tab counts otherwise, each with why: the tab decides the one row by the model's
 * link, as it always has for a requirement of one element, while the link view counts the store.
 */
const TAB_DIFFERS: Record<string, [RequirementCount, string]> = {
  "SE-12": ["unclear", "a link not its own sends the row back; the view counts the open group"],
  "SE-13": ["unclear", "a link at an older version sends the row back; the view, the proposal"],
  "SE-15": ["unclear", "a link moved away sends the row back; the view counts the open group"],
  "SE-18": ["unclear", "a link not its own sends the row back; the view, the approval that holds"],
  "SE-19": ["unclear", "a link at an older version sends its row back; the view, the proposal"],
  "SE-22": ["unclear", "a link not its own sends the row back; the view, both approvals"],
};

test("each requirement of the vector counts in the tab as Python's link view counts it, but where the model's link decides the row", () => {
  const state = vectorState();
  const doc = state.docs[0];
  const tally: Record<RequirementCount, number> = {
    approved: 0,
    ready: 0,
    unclear: 0,
    notStarted: 0,
  };
  for (const { requirement, slots, count } of SEVERAL_CASES) {
    const rows = rowsOf(doc, requirement);
    assert.equal(rows.length, Math.max(slots.length, 1), `${requirement}: a row per slot`);
    const differs = TAB_DIFFERS[requirement];
    const tab = requirementCount(rows);
    assert.equal(tab, differs?.[0] ?? TAB_STATE[String(count)], `${requirement}: ${differs?.[1]}`);
    if (differs !== undefined) {
      assert.notEqual(TAB_STATE[String(count)], tab, `${requirement} differs`);
      assert.notEqual(rows[0].model, null, `${requirement}: the model's link decides its row`);
    }
    tally[tab] += 1;
  }
  const { all, pending, ...counts } = doc.counts;
  assert.deepEqual(counts, tally, "the document counts each requirement once by its rows");
  assert.equal(all, SEVERAL_CASES.length);
  assert.equal(pending, 17, "the links approved and not yet in the model");
});

test("each row of the vector writes back the approval it was read with", () => {
  const state = vectorState();
  const doc = state.docs[0];
  const stem = linkingFixtureView("several").documents[0].stem;
  const read = readLinkingFixture(`several/store/${stem}.approvals.json`);
  const file = parseApprovals(read, stem);
  assert.equal(approvalsText({ ...file, approvals: approvalsOf(state, doc) }), read);
});

// --- A document of several links --------------------------------------------------------

const R1 = "R-01";
const R2 = "R-02";
const R3 = "R-03";
const R1_A = rowKey(R1, "swc:A");
const R1_B = rowKey(R1, "swc:B");

/** An approval of requirement *id* for component *name* (`null`: no element) by the AI. */
function aiApproval(id: string, name: string | null, marks: Partial<Approval> = {}): Approval {
  return {
    ...personApproval(id, "A"),
    target: name === null ? null : component(name),
    proposedBy: "ai",
    ...marks,
  };
}

/** R-01 in the groups of A and B, R-02 in A's, R-03 in C's. */
const PROPOSALS: readonly Proposal[] = [
  aiGroup(R1, "A"),
  aiGroup(R1, "B"),
  aiGroup(R2, "A"),
  aiGroup(R3, "C"),
];

/** The document over *approvals* and *proposals*, open where it opens. */
function several(
  approvals: Approval[] = [],
  proposals: readonly Proposal[] = PROPOSALS,
  view: LinkView = agentLinkView(3),
): LinkingState {
  const state = linkingState(
    view,
    new Map([["spec-1", agentStored({ proposals: [...proposals] }, approvals)]]),
  );
  openDocumentAt(state, 0);
  return state;
}

function doc(state: LinkingState): LinkDocument {
  return state.docs[0];
}

/** R-01's approvals in *state*, after its document's approvals file is read back as written. */
function r1Approvals(state: LinkingState): Approval[] {
  parseApprovals(approvalsText(approvalsFileOf(state, doc(state))), "spec-1");
  return requirementApprovals(state, doc(state), R1);
}

/** The counts but the document's and the links not yet written. */
function shares(state: LinkingState): Omit<DocumentCounts, "all" | "pending"> {
  const { all: _all, pending: _pending, ...rest } = doc(state).counts;
  return rest;
}

test("a requirement in two groups is a row in each, keyed by its id and the link", () => {
  const state = several();
  assert.deepEqual(
    rowsOf(doc(state), R1).map((row) => row.key),
    [R1_A, R1_B],
  );
  assert.deepEqual(
    rowsOf(doc(state), R2).map((row) => row.key),
    [R2],
    "a requirement of one element keeps its id",
  );
  assert.equal(doc(state).counts.all, 3, "the document counts requirements");
  assert.deepEqual(aiProgress(doc(state)), { proposed: 3, total: 3 });
});

test("two groups approved one after the other: the requirement counts once, approved after both", () => {
  const state = several();
  assert.equal(state.view, "swc:A");
  assert.deepEqual(shares(state), { approved: 0, ready: 3, unclear: 0, notStarted: 0 });
  assert.ok(approveShown(state));
  assert.deepEqual(
    rowsOf(doc(state), R1).map((row) => row.to),
    ["swc:A", null],
  );
  assert.deepEqual(shares(state), { approved: 1, ready: 2, unclear: 0, notStarted: 0 });
  assert.equal(doc(state).counts.pending, 2, "a link per row");
  selectView(state, "swc:B");
  assert.ok(approveShown(state));
  assert.deepEqual(shares(state), { approved: 2, ready: 1, unclear: 0, notStarted: 0 });
  assert.equal(doc(state).counts.pending, 3);
  assert.deepEqual(requirementApprovals(state, doc(state), R1), [
    aiApproval(R1, "A"),
    aiApproval(R1, "B"),
  ]);
});

test("Undo from a requirement approved in one group of two puts it back, counted once", () => {
  const state = several();
  const before = { ...doc(state).counts };
  approveShown(state);
  undo(state);
  assert.deepEqual(doc(state).counts, before);
  assert.deepEqual(
    rowsOf(doc(state), R1).map((row) => row.to),
    [null, null],
  );
  assert.deepEqual(r1Approvals(state), []);
  selectView(state, "swc:B");
  approveShown(state);
  selectView(state, "swc:A");
  approveShown(state);
  undo(state);
  assert.deepEqual(
    rowsOf(doc(state), R1).map((row) => row.to),
    [null, "swc:B"],
  );
  assert.deepEqual(r1Approvals(state), [aiApproval(R1, "B")]);
  assert.deepEqual(shares(state), { approved: 0, ready: 3, unclear: 0, notStarted: 0 });
});

test("Not here on a row of two offers no element of the other row, and moves its link alone", () => {
  const state = several();
  openPick(state, R1_A);
  assert.equal(state.pick, R1_A);
  const row = doc(state).byId.get(R1_A);
  assert.ok(row !== undefined);
  assert.deepEqual([...notOffered(doc(state), row)], ["swc:B"]);
  const page = runLinkingScript(LINKING_SCRIPT, linkingRender(state));
  assert.equal(page.document.querySelectorAll('.pick [data-to="swc:B"]').length, 0, "B offered");
  assert.ok(page.document.querySelectorAll('.pick [data-to="swc:C"]').length > 0, "C not offered");
  assert.equal(put(state, R1_A, "swc:B"), false, "the other row's element");
  assert.ok(put(state, R1_A, "swc:C"));
  assert.equal(state.message, "R-01: C.", "the status line names the id, never the key");
  assert.equal(put(state, R1_B, "swc:C"), false, "the other row's approved element");
  assert.deepEqual(requirementApprovals(state, doc(state), R1), [
    { ...personApproval(R1, "C"), instead: component("A") },
  ]);
  assert.ok(doc(state).byId.get(R1_A)?.moved, "Moved to C in its group");
});

test("Remove link, then No element on the last row: read again, one row of no element", () => {
  const state = several();
  assert.ok(put(state, R1_A, NO_ELEMENT));
  assert.deepEqual(requirementApprovals(state, doc(state), R1), [
    { ...personApproval(R1, "A"), target: null, instead: component("A") },
  ]);
  assert.equal(shares(state).approved, 0, "its other link is still to decide");
  assert.ok(put(state, R1_B, NO_ELEMENT));
  const approvals = requirementApprovals(state, doc(state), R1);
  assert.deepEqual(approvals, [{ ...personApproval(R1, "A"), target: null }]);
  assert.equal(shares(state).approved, 1);
  const again = several(approvalsOf(state, doc(state)));
  assert.deepEqual(
    rowsOf(doc(again), R1).map((row) => [row.key, row.to]),
    [[R1, NO_ELEMENT]],
  );
});

test("a link taken away and read again stands last in its element's approved list, put back from there", () => {
  const removed = { ...personApproval(R1, "A"), target: null, instead: component("A") };
  const state = several([removed, aiApproval(R1, "B"), aiApproval(R2, "A")]);
  const row = doc(state).byId.get(R1_A);
  assert.ok(row !== undefined && row.to === NO_ELEMENT && !row.moved);
  assert.equal(shares(state).approved, 2, "both requirements decided");
  assert.deepEqual(approvedElements(doc(state)), [
    ["swc:A", 1],
    ["swc:B", 1],
  ]);
  selectView(state, "=swc:A");
  assert.deepEqual(
    listView(state)?.rows.map((each) => each.key),
    [R2, R1_A],
  );
  selectView(state, `=${NO_ELEMENT}`);
  assert.equal(listView(state)?.rows.length ?? 0, 0, "never under No element");
  selectView(state, "=swc:A");
  const page = runLinkingScript(LINKING_SCRIPT, linkingRender(state));
  page.one(`button[data-a="back"][data-id="${R1_A}"]`).click();
  assert.deepEqual(page.posted, [{ type: "back", id: R1_A }]);
  putBack(state, R1_A);
  assert.equal(doc(state).byId.get(R1_A)?.to, null);
  assert.deepEqual(requirementApprovals(state, doc(state), R1), [aiApproval(R1, "B")]);
});

test("a model link the AI named beside the other approval: a linked row and an approved one", () => {
  const view = agentLinkView(3);
  view.requirements[0].links = [{ element: "swc:A", version: 1 }];
  const state = several([aiApproval(R1, "B")], PROPOSALS, view);
  const [linked, approved] = rowsOf(doc(state), R1);
  assert.equal(linked.model, "linked");
  assert.equal(approved.to, "swc:B");
  assert.equal(shares(state).approved, 1);
  assert.equal(doc(state).counts.pending, 1, "only B is written");
  openPick(state, linked.key);
  assert.equal(state.pick, null, "a link in the model is not picked again");
  assert.ok(notOffered(doc(state), approved).has("swc:A"));
  assert.deepEqual(requirementApprovals(state, doc(state), R1), [aiApproval(R1, "B")]);
});

test("a row of two the model links at an older version is confirmed by its own link, never by the other's", () => {
  const view = agentLinkView(3);
  view.requirements[0].version = 2;
  view.requirements[0].links = [{ element: "swc:A", version: 1 }];
  const state = several([], PROPOSALS, view);
  const [older, other] = rowsOf(doc(state), R1);
  assert.equal(older.key, R1_A);
  assert.equal(older.model, "older");
  assert.deepEqual(
    older.candidates.map((candidate) => candidate.label),
    ["swc:A"],
  );
  assert.deepEqual([...notOffered(doc(state), older)], ["swc:B"], "its own link is offered again");
  assert.ok(notOffered(doc(state), other).has("swc:A"), "the other row never takes A");
  assert.equal(put(state, R1_A, "swc:B"), false, "the other row's element");
  assert.equal(put(state, R1_B, "swc:A"), false, "the model's link of the other row");
  selectView(state, UNCLEAR);
  const page = runLinkingScript(LINKING_SCRIPT, linkingRender(state));
  page.one(`button[data-a="put"][data-id="${R1_A}"][data-to="swc:A"]`).click();
  const [posted] = page.posted as LinkingMessage[];
  assert.ok(posted?.type === "put");
  assert.equal(applyLinkingMessage(state, posted), "approvals", "its own older link, again");
  assert.equal(doc(state).byId.get(R1_A)?.to, "swc:A");
  assert.deepEqual(requirementApprovals(state, doc(state), R1), [
    { ...personApproval(R1, "A"), version: 2 },
  ]);
});

test("a text change, a vanished element and a refused proposals file each keep both approvals", () => {
  const changed = `sha256:${"e".repeat(64)}`;
  const old = [
    aiApproval(R1, "A", { fingerprint: changed }),
    aiApproval(R1, "B", { fingerprint: changed }),
  ];
  const text = several(old);
  assert.deepEqual(
    rowsOf(doc(text), R1).map((row) => row.reason),
    ["changed since you approved it", "changed since you approved it"],
  );
  assert.deepEqual(requirementApprovals(text, doc(text), R1), old);

  const view = agentLinkView(3);
  view.elements = view.elements.filter((element) => element.label !== "swc:B");
  const both = [aiApproval(R1, "A"), aiApproval(R1, "B")];
  const vanished = several(both, PROPOSALS, view);
  assert.deepEqual(
    rowsOf(doc(vanished), R1).map((row) => [row.key, row.reason]),
    [
      [R1_A, null],
      [R1_B, "swc:B is no longer in the model"],
    ],
  );
  assert.deepEqual(requirementApprovals(vanished, doc(vanished), R1), both);

  const stored: StoredDocument = { ...agentStored({}, both), proposals: null };
  const refused = linkingState(agentLinkView(3), new Map([["spec-1", stored]]));
  assert.deepEqual(
    rowsOf(doc(refused), R1).map((row) => row.to),
    ["swc:A", "swc:B"],
  );
  assert.deepEqual(requirementApprovals(refused, doc(refused), R1), both);
});

test("a proposals file read again mid-session keeps the decisions on a half-decided requirement", () => {
  const state = several();
  approveShown(state);
  reloadProposals(state, agentLinkView(3), 0, agentStored({ proposals: [...PROPOSALS] }));
  assert.deepEqual(
    rowsOf(doc(state), R1).map((row) => row.to),
    ["swc:A", null],
  );
  assert.deepEqual(r1Approvals(state), [aiApproval(R1, "A")]);
  assert.deepEqual(shares(state), { approved: 1, ready: 2, unclear: 0, notStarted: 0 });
  undo(state);
  assert.deepEqual(
    rowsOf(doc(state), R1).map((row) => row.to),
    [null, null],
  );
  assert.deepEqual(r1Approvals(state), []);
  assert.deepEqual(shares(state), { approved: 0, ready: 3, unclear: 0, notStarted: 0 });
});

test("a part that names a second element for an approved requirement gives it a row, and Undo takes both back", () => {
  const single = PROPOSALS.filter(
    (each) => !(each.requirement === R1 && each.group?.target?.name === "B"),
  );
  const state = several([], single);
  assert.deepEqual(
    rowsOf(doc(state), R1).map((row) => row.key),
    [R1],
  );
  approveShown(state);
  reloadProposals(state, agentLinkView(3), 0, agentStored({ proposals: [...PROPOSALS] }));
  assert.deepEqual(
    rowsOf(doc(state), R1).map((row) => [row.key, row.to]),
    [
      [R1_A, "swc:A"],
      [R1_B, null],
    ],
  );
  assert.deepEqual(r1Approvals(state), [aiApproval(R1, "A")]);
  assert.ok(doc(state).unsaved);
  const fresh = several([aiApproval(R1, "A"), aiApproval(R2, "A")]);
  assert.deepEqual(doc(state).counts, doc(fresh).counts, "counted as a read counts it");
  undo(state);
  assert.deepEqual(
    rowsOf(doc(state), R1).map((row) => [row.key, row.to]),
    [
      [R1_A, null],
      [R1_B, null],
    ],
  );
  assert.deepEqual(r1Approvals(state), []);
  assert.deepEqual(doc(state).counts, doc(several()).counts);
});

test("every button of a row of several posts the row's key", () => {
  const state = several();
  const page = runLinkingScript(LINKING_SCRIPT, linkingRender(state));
  const posted = (selector: string) => {
    const before = page.posted.length;
    page.one(selector).click();
    return page.posted.slice(before);
  };
  assert.deepEqual(posted(`button[data-a="toggle"][data-id="${R1_A}"]`), [
    { type: "toggle", id: R1_A },
  ]);
  assert.deepEqual(posted(`button[data-a="choose"][data-id="${R1_A}"]`), [
    { type: "choose", id: R1_A },
  ]);
  openPick(state, R1_A);
  page.show(linkingRender(state));
  assert.deepEqual(posted(`.pick button[data-a="put"][data-to="swc:C"]`), [
    { type: "put", generation: state.generation, id: R1_A, to: "swc:C" },
  ]);
  assert.deepEqual(posted(`.pick button[data-a="put"][data-to="${NO_ELEMENT}"]`), [
    { type: "put", generation: state.generation, id: R1_A, to: NO_ELEMENT },
  ]);
  put(state, R1_A, "swc:C");
  page.show(linkingRender(state));
  assert.deepEqual(posted(`button[data-a="back"][data-id="${R1_A}"]`), [
    { type: "back", id: R1_A },
  ]);
  for (const element of page.document.querySelectorAll("[data-id]")) {
    const id = element.getAttribute("data-id") ?? "";
    assert.ok(doc(state).byId.has(id), `a row's key: ${JSON.stringify(id)}`);
  }
});

/** The words of the button of no element in *state*'s rendered pick, and of each row's back button. */
function words(state: LinkingState): { none: string[]; back: string[] } {
  const page = linkingRender(state).page;
  const texts = (pattern: RegExp) => [...page.matchAll(pattern)].map((match) => match[1]);
  return {
    none: texts(/<button data-a="put"[^>]*data-to="none">([^<]*)<\/button>/g),
    back: texts(/<button class="link" data-a="back"[^>]*>([^<]*)<\/button>/g),
  };
}

test("the pick of a row of several offers Remove link while another link stays, No element on the last; a link taken away reads Link removed", () => {
  const state = several();
  openPick(state, R2);
  assert.deepEqual(words(state).none, ["No element"], "a requirement of one row as before");
  openPick(state, R1_A);
  assert.deepEqual(words(state).none, ["Remove link"]);
  assert.ok(put(state, R1_A, NO_ELEMENT));
  assert.equal(state.message, "R-01: link to A removed.", "the requirement keeps its other link");
  assert.deepEqual(words(state).back, ["Link removed. Put back"]);
  selectView(state, "swc:B");
  openPick(state, R1_B);
  assert.deepEqual(words(state).none, ["No element"], "the last row not removed");
  assert.ok(put(state, R1_B, NO_ELEMENT));
  assert.equal(state.message, "R-01: No element.", "the last link: the requirement as a whole");
  assert.deepEqual(
    words(state).back,
    ["Moved to No element. Put back"],
    "the requirement as a whole",
  );
  putBack(state, R1_B);
  selectView(state, "swc:A");
  assert.deepEqual(words(state).back, ["Link removed. Put back"]);
  // A row moved to another element reads as it always did.
  putBack(state, R1_A);
  openPick(state, R1_A);
  assert.ok(put(state, R1_A, "swc:C"));
  assert.deepEqual(words(state).back, ["Moved to C. Put back"]);
  // Read again, the link taken away stands in its element's approved list with the same words.
  const removed = { ...personApproval(R1, "A"), target: null, instead: component("A") };
  const again = several([removed, aiApproval(R1, "B")]);
  selectView(again, "=swc:A");
  assert.deepEqual(words(again).back, ["Link removed. Put back"]);
});

/** The muted line under *Where does it belong?* in *state*'s rendered pick; `undefined`: none. */
function alsoShown(state: LinkingState): string | undefined {
  return /<span class="dim also">([^<]*)<\/span>/.exec(linkingRender(state).page)?.[1];
}

test("the pick of a row of several says what the requirement's other links are: proposed, linked, both", () => {
  const view = agentLinkView(3);
  const third = [aiGroup(R1, "A"), aiGroup(R1, "B"), aiGroup(R1, "C"), aiGroup(R2, "A")];
  const state = several([], third, view);
  openPick(state, R1_A);
  assert.equal(alsoShown(state), "Also proposed for B and C.");
  assert.equal(
    alsoLine(state, doc(state), rowsOf(doc(state), R1)[0]),
    "Also proposed for B and C.",
  );
  const approved = several([aiApproval(R1, "B")], third, view);
  openPick(approved, R1_A);
  assert.equal(alsoShown(approved), "Also proposed for C. Also linked to B.", "both when mixed");
  const both = several([aiApproval(R1, "B"), aiApproval(R1, "C")], third, view);
  openPick(both, R1_A);
  assert.equal(alsoShown(both), "Also linked to B and C.");
  // A link taken away is none; a requirement of one row, and a closed pick, show no line.
  assert.ok(put(both, rowKey(R1, "swc:B"), NO_ELEMENT));
  openPick(both, R1_A);
  assert.equal(alsoShown(both), "Also linked to C.");
  openPick(state, R2);
  assert.equal(alsoShown(state), undefined, "no other link");
  assert.equal(alsoShown(several()), undefined, "no pick open");
});

// --- A topic's count in the nav ------------------------------------------------------------

/** Each nav button's count by the view it selects, as the page draws it. */
function navCounts(state: LinkingState): Map<string, string> {
  const nav =
    /<nav aria-label="Proposals">([\s\S]*?)<\/nav>/.exec(linkingRender(state).page)?.[1] ?? "";
  const counts = new Map<string, string>();
  for (const [, key, count] of nav.matchAll(
    /data-v="([^"]*)"[^>]*><span>[\s\S]*?<\/span><span[^>]*>([^<]*)<\/span><\/button>/g,
  )) {
    counts.set(key, count);
  }
  return counts;
}

test("a topic's count in the nav counts a requirement standing in two groups once, open while its other group is approved", () => {
  // A's group of 51 is split: R-01 to R-30 under Faults, the rest under Other; R-01 and R-02 stand
  // in B's group too.
  const inA = (index: number): Proposal => {
    const proposal = aiGroup(`R-${String(index + 1).padStart(2, "0")}`, "A");
    const group = proposal.group;
    assert.ok(group !== undefined);
    return index < 30 ? { ...proposal, group: { ...group, topic: "Faults" } } : proposal;
  };
  const proposals = [
    ...Array.from({ length: 51 }, (_, index) => inA(index)),
    aiGroup(R1, "B"),
    aiGroup(R2, "B"),
  ];
  const state = several([], proposals, agentLinkView(51));
  const faults = topicKey("swc:A", "Faults");
  const other = topicKey("swc:A", null);
  assert.equal(state.view, faults);
  assert.equal(doc(state).counts.all, 51, "the document counts requirements");
  assert.deepEqual(openTopics(doc(state), "swc:A"), [
    ["Faults", 30],
    [null, 21],
  ]);
  const before = navCounts(state);
  assert.equal(before.get(faults), "30", "R-01 and R-02 once each under Faults");
  assert.equal(before.get(other), "21");
  assert.equal(before.get("swc:B"), "2");
  // B's group approved: R-01 and R-02 still stand open under Faults, and their requirements are not done.
  selectView(state, "swc:B");
  assert.ok(approveShown(state));
  selectView(state, faults);
  const half = navCounts(state);
  assert.equal(half.get(faults), "30");
  assert.equal(half.get(other), "21");
  assert.equal(shares(state).approved, 0, "R-01 and R-02 approved in one group of two");
  assert.equal(half.get("=swc:B"), "✓ 2", "B stands approved while no requirement is done");
  // Faults approved: the topic leaves the nav, A's approved count holds 30, and the 30 requirements are done.
  assert.ok(approveShown(state));
  const after = navCounts(state);
  assert.equal(after.get(faults), undefined);
  assert.equal(after.get(other), "21");
  assert.equal(after.get("=swc:A"), "✓ 30");
  assert.equal(after.get("=swc:B"), "✓ 2");
  assert.equal(shares(state).approved, 30);
});

test("the only approved group stands in the nav while each of its requirements is open in another", () => {
  const state = several(
    [],
    [aiGroup(R1, "A"), aiGroup(R1, "B"), aiGroup(R2, "A"), aiGroup(R2, "B")],
  );
  assert.equal(state.view, "swc:A");
  selectView(state, "swc:B");
  assert.ok(approveShown(state));
  assert.equal(shares(state).approved, 0, "R-01 and R-02 both still open under A");
  const nav = navCounts(state);
  assert.equal(nav.get("swc:A"), "2");
  assert.equal(nav.get("swc:B"), undefined);
  assert.equal(nav.get("=swc:B"), "✓ 2", "B's group approved");
  assert.ok(linkingRender(state).page.includes("<h2>Approved</h2>"), "the Approved heading");
  selectView(state, "=swc:B");
  const list = listView(state);
  assert.ok(list !== null, "B's approved list opens");
  assert.ok(list.approved);
  assert.equal(list.total, 2);
});

// --- A link moved, and the element it was moved to -------------------------------------

/** R-01's link of B moved to C, as a row of several writes it. */
function movedToC(marks: Partial<Approval> = {}): Approval {
  return { ...personApproval(R1, "C"), instead: component("B"), ...marks };
}

/** The agent fixture's view with R-01 linked in the model to each component of *names*. */
function linkedTo(...names: string[]): LinkView {
  const view = agentLinkView(3);
  view.requirements[0].links = names.map((name) => ({ element: `swc:${name}`, version: 1 }));
  return view;
}

test("a link moved and written by Apply reads as linked, once, under the element it was moved to", () => {
  const written = [aiApproval(R1, "A", { applied: true }), movedToC({ applied: true })];
  for (const [approvals, view] of [
    [written, linkedTo("A", "C")],
    // The element it was moved to linked through git before Apply.
    [[aiApproval(R1, "A"), movedToC()], linkedTo("C")],
  ] as const) {
    const state = several([...approvals], PROPOSALS, view);
    assert.deepEqual(
      rowsOf(doc(state), R1).map((row) => [row.key, row.to]),
      [
        [R1_A, "swc:A"],
        [R1_B, "swc:C"],
      ],
      "no row of its own for C",
    );
    assert.equal(doc(state).byId.get(R1_B)?.model, "linked");
    openPick(state, R1_B);
    assert.equal(state.pick, null, "a link in the model is not changed");
    assert.equal(put(state, R1_B, "swc:D"), false);
    assert.deepEqual(
      approvedElements(doc(state)).filter(([label]) => label === "swc:C"),
      [["swc:C", 1]],
    );
    assert.equal(navCounts(state).get("=swc:C"), "✓ 1");
    assert.equal(shares(state).approved, 1, "R-01 is done");
    assert.deepEqual(requirementApprovals(state, doc(state), R1), approvals);
  }
  const state = several(written, PROPOSALS, linkedTo("A", "C"));
  assert.equal(doc(state).counts.pending, 0, "nothing left to write");
});

/** The approved lists of *state*'s open document that hold the row of *key*. */
function approvedListsOf(state: LinkingState, key: string): string[] {
  return approvedElements(doc(state)).flatMap(([label]) => {
    selectView(state, `=${label}`);
    return listView(state)?.rows.some((row) => row.key === key) === true ? [label] : [];
  });
}

test("a link moved and written names the element it was moved to: its model line, its siblings' lines, the list it stands in (SE-20, SE-21)", () => {
  // SE-20: Valve's link moved to Task10ms and written by Apply; SE-21: Task10ms linked through git.
  for (const id of ["SE-20", "SE-21"]) {
    const state = vectorState();
    openDocumentAt(state, 0);
    const key = rowKey(id, "swc:Valve");
    const moved = doc(state).byId.get(key);
    assert.ok(moved !== undefined, `${id}: Valve's row`);
    assert.equal(moved.model, "linked", id);
    assert.equal(moved.to, "task:Task10ms", id);
    const line = modelLinkLine(state, moved);
    assert.match(line, /Task10ms's file/, `${id}: the file that holds the link`);
    assert.doesNotMatch(line, /Valve/, `${id}: never the element it was moved from`);
    assert.equal(moved.reason, null, id);
    const pump = doc(state).byId.get(rowKey(id, "swc:Pump"));
    assert.ok(pump !== undefined);
    assert.equal(alsoLine(state, doc(state), pump), "Also linked to Task10ms.", id);
    assert.deepEqual(approvedListsOf(state, key), ["task:Task10ms"], `${id}: under Task10ms only`);
    selectView(state, "=task:Task10ms");
    const page = linkingRender(state).page;
    assert.ok(page.includes(escapeHtml(line)), `${id}: the page shows the line`);
  }
});

test("a link moved, written and then older names the element it was moved to: its model line, its reason and its candidate, and its sibling's Also linked", () => {
  const view = linkedTo("C");
  view.requirements[0].version = 2;
  const state = several([aiApproval(R1, "A"), movedToC({ applied: true })], PROPOSALS, view);
  const [approved, older] = rowsOf(doc(state), R1);
  assert.deepEqual(
    [approved.key, approved.to, older.key, older.model],
    [R1_A, "swc:A", R1_B, "older"],
  );
  const line = modelLinkLine(state, older);
  assert.match(line, /edit C's file/);
  assert.doesNotMatch(line, /\bB\b/);
  assert.equal(older.reason, "changed since it was linked to C");
  assert.deepEqual(
    older.candidates.map((candidate) => candidate.label),
    ["swc:C"],
  );
  selectView(state, UNCLEAR);
  assert.ok(linkingRender(state).page.includes(escapeHtml(line)), "the one-at-a-time view's line");
  selectView(state, "=swc:A");
  openPick(state, R1_A);
  assert.equal(alsoLine(state, doc(state), approved), "Also linked to C.");
  assert.equal(alsoShown(state), "Also linked to C.");
});

test("a part naming the element a row was moved to, read while the move is unsaved, gives it no row of its own", () => {
  const state = several();
  assert.ok(put(state, R1_B, "swc:C"));
  const three = [...PROPOSALS, aiGroup(R1, "C")];
  reloadProposals(state, agentLinkView(3), 0, agentStored({ proposals: three }));
  assert.deepEqual(
    rowsOf(doc(state), R1).map((row) => [row.key, row.to, row.moved]),
    [
      [R1_A, null, false],
      [R1_B, "swc:C", true],
    ],
  );
  selectView(state, "swc:C");
  approveShown(state);
  const approvals = requirementApprovals(state, doc(state), R1);
  assert.deepEqual(approvals, [movedToC()]);
  const file = approvalsText(approvalsFileOf(state, doc(state)));
  assert.equal(parseApprovals(file, "spec-1").approvals.length, approvals.length + 1);
});

test("the approvals of a requirement never name one link or one element twice, whatever its rows hold", () => {
  const state = several();
  const [first, second] = rowsOf(doc(state), R1);
  // Rows no pick makes (it never offers another row's element): both links moved to C.
  Object.assign(first, { to: "swc:C", moved: true, proposedBy: "person" });
  Object.assign(second, { to: "swc:C", moved: true, proposedBy: "person" });
  const approvals = requirementApprovals(state, doc(state), R1);
  assert.deepEqual(
    approvals,
    [{ ...personApproval(R1, "C"), instead: component("A") }],
    "the later dropped",
  );
  parseApprovals(approvalsText(approvalsFileOf(state, doc(state))), "spec-1");
});

// --- Undo after a row's pick -----------------------------------------------------------

/** R-01's rows as `[key, to, moved]`, and its approvals, in *state*. */
function snapshot(state: LinkingState): [unknown[], Approval[]] {
  return [
    rowsOf(doc(state), R1).map((row) => [row.key, row.to, row.moved]),
    requirementApprovals(state, doc(state), R1),
  ];
}

test("Undo after Not here to another element, Remove link and No element on the last row restores each", () => {
  const removed = { ...personApproval(R1, "A"), target: null, instead: component("A") };
  for (const [approvals, key, to] of [
    [[], R1_A, "swc:C"],
    [[], R1_A, NO_ELEMENT],
    [[removed], R1_B, NO_ELEMENT],
  ] as const) {
    const state = several([...approvals]);
    const before = snapshot(state);
    assert.ok(put(state, key, to), `${key} to ${to}`);
    assert.notDeepEqual(snapshot(state), before);
    undo(state);
    assert.deepEqual(snapshot(state), before, `${key} to ${to} undone`);
    parseApprovals(approvalsText(approvalsFileOf(state, doc(state))), "spec-1");
  }
});

// --- A requirement whole with several approvals, and one written whole ------------------

test("a requirement whole by a link not its own keeps both its approvals, and approving the model's element again names none twice", () => {
  const both = [aiApproval(R1, "A"), aiApproval(R1, "B")];
  const state = several(both, PROPOSALS, linkedTo("C"));
  const [row] = rowsOf(doc(state), R1);
  assert.equal(row.key, R1);
  assert.equal(row.model, "second");
  assert.deepEqual(requirementApprovals(state, doc(state), R1), both);
  assert.ok(put(state, R1, "swc:C"));
  const approvals = requirementApprovals(state, doc(state), R1);
  assert.deepEqual(
    approvals.map((each) => each.target?.name ?? null),
    ["C", "B"],
    "B's approval kept beside the new one",
  );
  parseApprovals(approvalsText(approvalsFileOf(state, doc(state))), "spec-1");
});

test("both links of a requirement written by Apply: two linked rows, nothing to write, approved once", () => {
  const both = [aiApproval(R1, "A", { applied: true }), aiApproval(R1, "B", { applied: true })];
  const state = several(both, PROPOSALS, linkedTo("A", "B"));
  const rows = rowsOf(doc(state), R1);
  assert.deepEqual(
    rows.map((row) => [row.key, row.model]),
    [
      [R1_A, "linked"],
      [R1_B, "linked"],
    ],
  );
  assert.equal(doc(state).counts.pending, 0);
  assert.equal(shares(state).approved, 1);
  assert.ok(linkingRender(state).foot.includes('data-a="write" disabled'), "no Write");
  assert.deepEqual(approvalsOf(state, doc(state)), both);
});

// --- Approve N through the page --------------------------------------------------------

test("Approve on a group holding a row of several posts the rows' keys, and the message approves them", () => {
  const state = several();
  const page = runLinkingScript(LINKING_SCRIPT, linkingRender(state));
  page.one('button[data-a="approve"]').click();
  const [message] = page.posted as LinkingMessage[];
  assert.ok(message !== undefined && message.type === "approve", "an approve message");
  assert.deepEqual(message.ids, [R1_A, R2]);
  assert.equal(applyLinkingMessage(state, message), "approvals");
  assert.deepEqual(
    rowsOf(doc(state), R1).map((row) => row.to),
    ["swc:A", null],
  );
});
