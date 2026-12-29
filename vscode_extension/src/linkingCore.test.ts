// The Link Requirements tab's pure core: the link view and the store's files read into one state,
// every transition with its undo and the counts after it, where `next` lands, the next-step and
// button words, a row's main text and filled fields, and the marked words. The input is the
// committed fixture `src/fixtures/linking/`, which
// `packages/tools/tests/test_requirement_link_view.py` holds to what `swcraft links view` prints
// and the store's writer writes, so what is read here is what Python writes.
//
// What no test here reaches: the page, and the tab's reads and writes of the store.

import assert from "node:assert/strict";
import * as path from "node:path";
import { test } from "node:test";

import {
  agentLine,
  aiProgress,
  aiRowLines,
  aiShortlist,
  proposedForOtherFields,
  proposePrompt,
} from "./linkingAgent";
import {
  type Approval,
  type ApprovalsFile,
  allDocuments,
  allExpanded,
  approvalsFileOf,
  approvalsOf,
  approvalsText,
  approvedElements,
  approveLabel,
  approveShown,
  closePick,
  commonWords,
  countWord,
  type DocumentCounts,
  decideLater,
  documentNames,
  END,
  elementKind,
  elementMatches,
  elementName,
  expandAll,
  filledFields,
  idOrder,
  isWritten,
  KEPT_FIELDS_SHOWN,
  keepPlace,
  keptFields,
  kindWord,
  LINKS_STORE_DIRECTORY,
  LinkingReadError,
  type LinkingState,
  type LinkRow,
  type LinkView,
  linkingState,
  listView,
  MODEL_STATEMENT_LENGTH,
  type ModelLink,
  mainText,
  markedPieces,
  markedWords,
  modelLinkLine,
  moreFieldsLabel,
  movedLabel,
  NEVER_LINKED,
  NO_ELEMENT,
  NOT_STARTED,
  NOT_STARTED_AGENT_LINE,
  NOT_STARTED_LINE,
  nextStep,
  notStartedLine,
  openDocumentAt,
  openPick,
  PROPOSALS_KIND,
  PROPOSALS_SUFFIX,
  type Proposal,
  parseApprovals,
  parseLinkView,
  parseProposals,
  pendingLinks,
  proposeLinks,
  put,
  putBack,
  readyCount,
  readyElements,
  reasonLine,
  reloadDocument,
  rowButton,
  SHOWN_STEP,
  type StoredDocument,
  selectView,
  sharedReason,
  showAllKept,
  showMore,
  shownApproval,
  sourceLine,
  theseRequirements,
  toggleRow,
  UNCLEAR,
  unclearLabel,
  unclearView,
  undo,
  unreadableApprovalsLine,
  type ViewElement,
  type ViewRequirement,
  writeLabel,
} from "./linkingCore";
import {
  AGENT_CONTEXT,
  AGENT_FINGERPRINT,
  AGENT_TOKEN,
  agentLinkingState,
  agentLinkView,
  agentStored,
  aiGroup,
  aiNoElement,
  aiUnclear,
  component,
  handedPart,
  largeLinkingState,
  linkingFixtureStores,
  linkingFixtureView,
  openPlant,
  PLANT,
  PLATFORM,
  personApproval,
  readLinkingFixture,
  SERVICE,
  topicLinkingState,
} from "./linkingTestSupport";
import { elementTopics, openTopics, SPLIT_BAR, TOPIC_LENGTH, topicKey } from "./linkingTopics";

function fixtureState(): LinkingState {
  const view = linkingFixtureView();
  return linkingState(view, linkingFixtureStores(view));
}

/** *index*'s counts but `all`. */
function counts(state: LinkingState, index: number): Omit<DocumentCounts, "all"> {
  const { all: _all, ...rest } = state.docs[index].counts;
  return rest;
}

function row(state: LinkingState, index: number, identifier: string) {
  const found = state.docs[index].byId.get(identifier);
  assert.ok(found, identifier);
  return found;
}

function ids(rows: readonly { requirement: ViewRequirement }[]): string[] {
  return rows.map((entry) => entry.requirement.id);
}

// --- Reading ------------------------------------------------------------------------

test("the fixture's link view and store files are read", () => {
  const view = linkingFixtureView();
  assert.deepEqual(
    view.documents.map((document) => document.document),
    ["Plant Spec", "Platform Spec", "Service Spec"],
  );
  const stores = linkingFixtureStores(view);
  assert.equal(stores.get(view.documents[PLANT].stem)?.proposals?.proposals.length, 8);
  assert.equal(stores.get(view.documents[PLATFORM].stem)?.approvals?.approvals.length, 5);
});

test("a link view of another kind, version or shape is refused", () => {
  const text = readLinkingFixture("link-view.json");
  const document = JSON.parse(text);
  for (const broken of [
    { ...document, kind: "trace-proposals" },
    { ...document, schemaVersion: 2 },
    { ...document, extra: true },
    { ...document, requirements: [{ ...document.requirements[0], fingerprint: "sha256:0" }] },
    ...[0, 1.5, "1", -1].map((version) => ({
      ...document,
      requirements: [{ ...document.requirements[0], links: [{ element: "swc:Pump", version }] }],
    })),
    ...[-1, 1.5, "1", null].map((count) => ({
      ...document,
      documents: [{ ...document.documents[0], counts: { requirements: count } }],
    })),
    ...[
      { name: "type" },
      { name: "", value: "req" },
      { name: "type", value: "req", extra: 1 },
      { name: "rev", value: null },
      { name: "rev", value: { a: 1 } },
      { name: "rev", value: [["a"]] },
      { name: "rev", value: [null] },
    ].map((field) => ({
      ...document,
      requirements: [{ ...document.requirements[0], delivered: [field] }],
    })),
    { ...document, requirements: [{ ...document.requirements[0], delivered: { type: "req" } }] },
  ]) {
    assert.throws(
      () => parseLinkView(JSON.stringify(broken)),
      LinkingReadError,
      JSON.stringify(broken).slice(0, 80),
    );
  }
  assert.throws(() => parseLinkView("{not json"), LinkingReadError);
  assert.throws(() => parseLinkView("[]"), LinkingReadError);
  const bare = {
    ...document,
    requirements: [
      { ...document.requirements[0], links: [{ element: "swc:Pump", version: null }] },
    ],
  };
  assert.equal(parseLinkView(JSON.stringify(bare)).requirements[0].links[0].version, null);
});

test("the kept fields are read with every value the team's field may hold", () => {
  const document = JSON.parse(readLinkingFixture("link-view.json"));
  const delivered = [
    { name: "type", value: "sysreq" },
    { name: "effort", value: 3.5 },
    { name: "safety_relevant", value: true },
    { name: "tags", value: ["brake", 2, false] },
  ];
  const view = parseLinkView(
    JSON.stringify({ ...document, requirements: [{ ...document.requirements[0], delivered }] }),
  );
  assert.deepEqual(view.requirements[0].delivered, delivered);
  assert.deepEqual(linkingFixtureView().requirements[0].delivered, [
    { name: "type", value: "req" },
  ]);
});

test("a link view whose version JSON.parse cannot hold exactly is refused; 2^53 - 1 is read", () => {
  const text = readLinkingFixture("link-view.json");
  // PL-1's own version and its one model link's, each the only value changed in Python's text.
  const own = '"title": "Pump flow",\n      "version": 2\n';
  const link = '"element": "swc:Pump",\n          "version": 1\n';
  assert.equal(text.split(own).length, 2);
  assert.equal(text.split(link).length, 2);
  const at = (piece: string, from: string, to: string) =>
    text.replace(piece, piece.replace(from, to));
  for (const [piece, from] of [
    [own, "2"],
    [link, "1"],
  ] as const) {
    const big = at(piece, `"version": ${from}`, '"version": 9007199254740993');
    assert.notEqual(big, text);
    // JSON.parse reads it as its neighbour, which an approval would carry as another number.
    assert.ok(
      big.includes("9007199254740993") &&
        JSON.stringify(JSON.parse(big)).includes("9007199254740992"),
    );
    assert.throws(() => parseLinkView(big), LinkingReadError);
    const safe = parseLinkView(at(piece, `"version": ${from}`, '"version": 9007199254740991'));
    const pl1 = safe.requirements.find((requirement) => requirement.id === "PL-1");
    assert.ok(pl1);
    assert.ok([pl1.version, pl1.links[0].version].includes(Number.MAX_SAFE_INTEGER));
  }
});

test("a store file outside its closed form is refused, naming the file", () => {
  const view = linkingFixtureView();
  const stem = view.documents[PLANT].stem;
  const proposals = JSON.parse(readLinkingFixture(`store/${stem}.proposals.json`));
  const approvals = JSON.parse(readLinkingFixture(`store/${stem}.approvals.json`));
  const [first] = approvals.approvals;
  const brokenApprovals = [
    { ...approvals, approvals: [first, first] },
    { ...approvals, approvals: [{ ...first, extra: 1 }] },
    { ...approvals, approvals: [{ ...first, target: null, applied: true }] },
    { ...approvals, approvals: [{ ...first, applied: true, stale: "gone" }] },
    { ...approvals, approvals: [{ ...first, instead: null }] },
    { ...approvals, approvals: [{ ...first, instead: "swc:Pump" }] },
    { ...approvals, approvals: [{ ...first, instead: { ...first.target, extra: 1 } }] },
    { ...approvals, kind: PROPOSALS_KIND },
  ];
  for (const broken of brokenApprovals) {
    assert.throws(
      () => parseApprovals(JSON.stringify(broken), "the-file"),
      (error: Error) => error instanceof LinkingReadError && error.message.startsWith("the-file: "),
    );
  }
  const unclear = proposals.proposals.find((entry: { unclear?: unknown }) => entry.unclear);
  const brokenProposals = [
    { ...proposals, parts: [1] },
    { ...proposals, proposals: [{ ...unclear, unclear: unclear.unclear.slice(0, 1) }] },
    {
      ...proposals,
      proposals: [{ ...unclear, unclear: [unclear.unclear[0], unclear.unclear[0]] }],
    },
    { ...proposals, proposals: [{ ...unclear, group: { target: null, reason: "r" } }] },
  ];
  for (const broken of brokenProposals) {
    assert.throws(() => parseProposals(JSON.stringify(broken), "the-file"), LinkingReadError);
  }
});

// --- The state ----------------------------------------------------------------------

test("each requirement is approved, ready, unclear or not started, as the store holds it", () => {
  const state = fixtureState();
  assert.deepEqual(counts(state, PLANT), {
    approved: 1,
    ready: 5,
    unclear: 2,
    notStarted: 0,
    pending: 1,
  });
  // PF-1 and PF-2 are linked in the model at an older version than they have now: decided again.
  assert.deepEqual(counts(state, PLATFORM), {
    approved: 1,
    ready: 0,
    unclear: 4,
    notStarted: 0,
    pending: 1,
  });
  assert.deepEqual(counts(state, SERVICE), {
    approved: 0,
    ready: 0,
    unclear: 0,
    notStarted: 2,
    pending: 0,
  });
  // Where nothing came back to be decided, the tab counts what the link view counts.
  const plant = linkingFixtureView().documents[PLANT].counts;
  const tab = state.docs[PLANT].counts;
  assert.deepEqual(
    [tab.all, tab.approved, tab.ready, tab.unclear],
    [plant.requirements, plant.approved, plant.proposed, plant.unclear],
  );
  assert.equal(row(state, PLANT, "PL-1").to, "swc:Pump");
  assert.equal(row(state, PLANT, "PL-1").proposedBy, "ai");
  assert.equal(row(state, PLANT, "PL-7").proposed, NO_ELEMENT);
  // PL-8 and PL-3 stand in Valve's group as the AI's proposals.
  for (const id of ["PL-3", "PL-8"]) {
    const proposed = row(state, PLANT, id);
    assert.deepEqual(
      [proposed.proposed, proposed.aiGroup, proposed.hasProposal],
      ["swc:Valve", "swc:Valve", true],
      id,
    );
  }
  assert.deepEqual(row(state, PLANT, "PL-4").candidates, [
    { label: "port:Valve.pFlowIn", reason: "it takes the flow in" },
    { label: "swc:Pump", reason: "it is one of the units" },
    { label: "swc:Valve", reason: "it is the other unit" },
  ]);
});

test("an approval written into the model is not counted again; one the model lacks is", () => {
  const view = linkedNow(linkingFixtureView(), ["PF-1", "PF-2"]);
  const state = linkingState(view, linkingFixtureStores(view));
  assert.equal(isWritten(row(state, PLATFORM, "PF-1")), true);
  assert.equal(isWritten(row(state, PLATFORM, "PF-2")), true);
  const lacking = row(state, PLATFORM, "PF-4");
  assert.equal(lacking.stored?.applied, true);
  assert.equal(lacking.to, "core:Core0");
  assert.equal(isWritten(lacking), false);
  assert.equal(pendingLinks(state), 2);
});

test("an approval that went stale or changed comes back to be decided, with its reason", () => {
  const state = fixtureState();
  const stale = row(state, PLATFORM, "PF-3");
  assert.equal(stale.proposed, UNCLEAR);
  assert.equal(stale.to, null);
  assert.equal(reasonLine(stale.reason ?? ""), "Memory 'Ram' is declared twice.");
  const changed = row(state, PLATFORM, "PF-5");
  assert.equal(reasonLine(changed.reason ?? ""), "Changed since you approved it.");
  assert.deepEqual(changed.candidates, []);
  assert.equal(state.docs[PLATFORM].lines.length, 1);
  assert.match(state.docs[PLATFORM].lines[0], /^requirement-links\/platform-spec-.*PF-5/);
  assert.deepEqual(state.problems, []);
});

// --- When an approval no longer holds: Apply's rule ------------------------------------

/** The fixture with the Platform approval of *id* replaced by *patch* over it, and its stores. */
function withApproval(
  id: string,
  patch: (approval: Approval, view: LinkView) => Approval,
  view: LinkView = linkingFixtureView(),
): { view: LinkView; stores: Map<string, StoredDocument>; file: ApprovalsFile } {
  const stores = linkingFixtureStores(view);
  const stem = view.documents[PLATFORM].stem;
  const stored = stores.get(stem);
  assert.ok(stored?.approvals);
  const file = {
    ...stored.approvals,
    approvals: stored.approvals.approvals.map((approval) =>
      approval.requirement === id ? patch(approval, view) : approval,
    ),
  };
  stores.set(stem, { ...stored, approvals: file });
  return { view, stores, file };
}

function fingerprintOf(view: LinkView, id: string): string {
  const found = view.requirements.find((requirement) => requirement.id === id);
  assert.ok(found, id);
  return found.fingerprint;
}

/** The view with requirement *id*'s version raised by one, its fingerprint kept. */
function versionMoved(view: LinkView, id: string): LinkView {
  return {
    ...view,
    requirements: view.requirements.map((requirement) =>
      requirement.id === id ? { ...requirement, version: requirement.version + 1 } : requirement,
    ),
  };
}

/** The view with the model's links of each of *identifiers* at its requirement's version. */
function linkedNow(view: LinkView, identifiers: readonly string[]): LinkView {
  return {
    ...view,
    requirements: view.requirements.map((requirement) =>
      identifiers.includes(requirement.id)
        ? {
            ...requirement,
            links: requirement.links.map((link) => ({ ...link, version: requirement.version })),
          }
        : requirement,
    ),
  };
}

/** The view with requirement *id* linked to *links* in the model. */
function linkedTo(view: LinkView, id: string, links: ModelLink[]): LinkView {
  return {
    ...view,
    requirements: view.requirements.map((requirement) =>
      requirement.id === id ? { ...requirement, links } : requirement,
    ),
  };
}

test("an approval whose version alone moved stays approved and is written back unchanged", () => {
  const view = versionMoved(linkingFixtureView(), "PF-5");
  const { stores, file } = withApproval(
    "PF-5",
    (approval) => ({ ...approval, fingerprint: fingerprintOf(view, "PF-5") }),
    view,
  );
  const state = linkingState(view, stores);
  const kept = row(state, PLATFORM, "PF-5");
  assert.equal(kept.requirement.version, (kept.stored?.version ?? 0) + 1);
  assert.deepEqual([kept.to, kept.reason, kept.storedHolds], ["processor:Mcu", null, true]);
  assert.equal(approvalsText(approvalsFileOf(state, state.docs[PLATFORM])), approvalsText(file));
});

test("an approval whose fingerprint moved comes back, unless Apply marked it applied", () => {
  const { view, stores } = withApproval(
    "PF-1",
    (approval, read) => ({ ...approval, fingerprint: fingerprintOf(read, "PF-5") }),
    linkedNow(linkingFixtureView(), ["PF-1"]),
  );
  const state = linkingState(view, stores);
  // The link view never calls an applied approval changed: the link it wrote is the model's.
  const applied = row(state, PLATFORM, "PF-1");
  assert.deepEqual([applied.to, applied.reason], ["port:Valve.pFlowIn", null]);
  assert.equal(isWritten(applied), true);
  const changed = row(state, PLATFORM, "PF-5");
  assert.deepEqual([changed.to, changed.proposed], [null, UNCLEAR]);
  assert.equal(reasonLine(changed.reason ?? ""), "Changed since you approved it.");
});

test("an applied approval whose link the model no longer holds is checked again as Apply does", () => {
  // PF-4 is approved for Core0 and marked applied, and the model links it to nothing: Python's
  // recorded dry run over this store writes the link again (trace_apply.py::_approval_item, then
  // _approval_outcome's plan).
  const runs = JSON.parse(readLinkingFixture("apply/runs.json")) as { dryRun: { stdout: string } };
  assert.deepEqual(JSON.parse(runs.dryRun.stdout).write, [
    {
      member: "PF-4@1",
      requirement: "PF-4",
      target: { kind: "core", name: "Core0", owner: null },
      version: 1,
    },
  ]);
  const plain = fixtureState();
  const unchanged = row(plain, PLATFORM, "PF-4");
  assert.equal(unchanged.stored?.applied, true);
  assert.deepEqual(unchanged.requirement.links, []);
  assert.deepEqual(
    [unchanged.to, unchanged.reason, isWritten(unchanged)],
    ["core:Core0", null, false],
  );
  // Its fingerprint changed since: Apply re-checks it in full and marks it stale, writing nothing,
  // so the row is decided again and leaves the count of links to write.
  const { view, stores, file } = withApproval("PF-4", (approval, read) => ({
    ...approval,
    fingerprint: fingerprintOf(read, "PF-5"),
  }));
  const state = linkingState(view, stores);
  const changed = row(state, PLATFORM, "PF-4");
  assert.deepEqual([changed.to, changed.proposed, changed.storedHolds], [null, UNCLEAR, false]);
  assert.equal(reasonLine(changed.reason ?? ""), "Changed since you approved it.");
  const before = counts(plain, PLATFORM);
  assert.deepEqual(counts(state, PLATFORM), {
    ...before,
    approved: before.approved - 1,
    unclear: before.unclear + 1,
    pending: before.pending - 1,
  });
  assert.equal(pendingLinks(state), pendingLinks(plain) - 1);
  assert.equal(approvalsText(approvalsFileOf(state, state.docs[PLATFORM])), approvalsText(file));
});

test("an approval whose element is gone comes back, unchanged on disk, and holds once it is back", () => {
  const gone = { kind: "processor", owner: null, name: "Spare" };
  const { view, stores, file } = withApproval("PF-5", (approval, read) => ({
    ...approval,
    fingerprint: fingerprintOf(read, "PF-5"),
    target: gone,
  }));
  const state = linkingState(view, stores);
  const returned = row(state, PLATFORM, "PF-5");
  assert.deepEqual([returned.to, returned.proposed], [null, UNCLEAR]);
  assert.equal(reasonLine(returned.reason ?? ""), "Processor:Spare is no longer in the model.");
  const written = approvalsFileOf(state, state.docs[PLATFORM]);
  assert.equal(approvalsText(written), approvalsText(file));
  const mcu = view.elements.find((element) => element.label === "processor:Mcu");
  assert.ok(mcu);
  const back = { ...mcu, address: gone, label: "processor:Spare", fullName: "Spare" };
  const again = linkingState({ ...view, elements: [...view.elements, back] }, stores);
  const held = row(again, PLATFORM, "PF-5");
  assert.deepEqual([held.to, held.reason], ["processor:Spare", null]);
});

test("an approval of a composition comes back, unchanged on disk, and no choice offers one", () => {
  const plant = { kind: "composition", owner: null, name: "Plant" };
  const { view, stores, file } = withApproval("PF-5", (approval, read) => ({
    ...approval,
    fingerprint: fingerprintOf(read, "PF-5"),
    target: plant,
  }));
  const state = linkingState(view, stores);
  const returned = row(state, PLATFORM, "PF-5");
  assert.deepEqual(
    [returned.to, returned.proposed, returned.reason],
    [null, UNCLEAR, NEVER_LINKED],
  );
  assert.equal(approvalsText(approvalsFileOf(state, state.docs[PLATFORM])), approvalsText(file));
  const kinds = new Set(state.choices.map((choice) => choice.label.split(":")[0]));
  assert.ok(
    !kinds.has("composition") && kinds.has("interface") && kinds.has("task"),
    [...kinds].join(),
  );
  openDocumentAt(state, PLATFORM);
  assert.equal(put(state, "PF-5", "composition:Plant"), false);
});

test("an approval of a composition marked applied comes back once the model no longer links it", () => {
  const plant = { kind: "composition", owner: null, name: "Plant" };
  const { view, stores } = withApproval("PF-5", (approval, read) => ({
    ...approval,
    fingerprint: fingerprintOf(read, "PF-5"),
    target: plant,
    applied: true,
  }));
  const state = linkingState(view, stores);
  assert.equal(row(state, PLATFORM, "PF-5").reason, NEVER_LINKED);
});

test("a proposal of an element the AI does not propose holds no more, though a person may choose it", () => {
  const view = linkingFixtureView();
  const stores = linkingFixtureStores(view);
  const stem = view.documents[PLANT].stem;
  const stored = stores.get(stem);
  assert.ok(stored?.proposals);
  const flow = { kind: "interface", owner: null, name: "IFlow" };
  const proposals = stored.proposals.proposals.map((proposal) =>
    proposal.requirement === "PL-3" && proposal.group !== undefined
      ? { ...proposal, group: { ...proposal.group, target: flow } }
      : proposal,
  );
  stores.set(stem, { ...stored, proposals: { ...stored.proposals, proposals } });
  const state = linkingState(view, stores);
  const again = row(state, PLANT, "PL-3");
  assert.deepEqual([again.hasProposal, again.proposedGone, again.aiGroup], [false, true, null]);
  assert.ok(state.choices.some((choice) => choice.label === "interface:IFlow"));
});

test("the link view's own sentences: an approval of an external stub comes back with the plain reason, a file it refuses as a whole is read as holding nothing", () => {
  // Python's link view over the refused store: Plant's approvals file holds a repeated key, its
  // proposals file `2.0` for an integer, and SV-1's approval names the external component Outside.
  const view = linkingFixtureView("refused");
  const state = linkingState(view, linkingFixtureStores(view, "refused"));
  const stub = view.problems.find((line) => line.includes("'SV-1'"));
  assert.ok(stub !== undefined, view.problems.join("\n"));
  const returned = row(state, SERVICE, "SV-1");
  assert.equal(reasonLine(returned.reason ?? ""), "An external stub is never linked.");
  assert.deepEqual(state.docs[SERVICE].lines, [stub]);
  assert.equal(state.docs[SERVICE].writable, true);
  // The Plant file JSON.parse reads: neither side reads its approvals, and the tab never writes it.
  const plant = state.docs[PLANT];
  assert.equal(plant.writable, false);
  assert.equal(plant.counts.approved, 0);
  assert.equal(row(state, PLANT, "PL-1").stored, null);
  const plain = linkingFixtureView();
  const plainState = linkingState(plain, linkingFixtureStores(plain));
  const before = plainState.docs[PLANT];
  assert.equal(before.counts.approved, 1);
  // Its proposals file JSON.parse reads too: none of its proposals is offered, as the CLI counts
  // none, and the view's sentence is the document's line.
  const document = view.documents[PLANT];
  assert.ok(linkingFixtureStores(view, "refused").get(document.stem)?.proposals);
  assert.deepEqual([document.counts.proposed, document.counts.unclear], [0, 0]);
  assert.ok(before.counts.ready > 0);
  assert.equal(plant.counts.ready, 0);
  // PL-2's unclear proposal is not offered; PL-1 is unclear by the model's older link alone.
  assert.equal(row(plainState, PLANT, "PL-2").proposed, UNCLEAR);
  assert.equal(row(state, PLANT, "PL-2").proposed, NOT_STARTED);
  assert.deepEqual(
    plant.rows
      .filter((each) => each.proposed === UNCLEAR)
      .map((each) => [each.requirement.id, each.model]),
    [["PL-1", "older"]],
  );
  const proposals = `${LINKS_STORE_DIRECTORY}/${document.stem}${PROPOSALS_SUFFIX}: `;
  assert.equal(
    plant.lines.filter((line) => line.startsWith(proposals)).length,
    1,
    plant.lines.join("\n"),
  );
});

test("an applied approval whose requirement moved document counts nowhere and is kept as read", () => {
  const linked = linkedNow(linkingFixtureView(), ["PF-1"]);
  const before = linkingState(linked, linkingFixtureStores(linked));
  const moved = linked;
  const view: LinkView = {
    ...moved,
    requirements: moved.requirements.map((requirement) =>
      requirement.id === "PF-1" ? { ...requirement, document: "Service Spec" } : requirement,
    ),
  };
  const stores = linkingFixtureStores(view);
  const state = linkingState(view, stores);
  // The old document's approvals file holds PF-1 (applied); the view counts it under neither document.
  assert.equal(state.docs[PLATFORM].byId.has("PF-1"), false);
  assert.equal(state.docs[PLATFORM].counts.approved, before.docs[PLATFORM].counts.approved - 1);
  assert.equal(state.docs[PLATFORM].counts.pending, before.docs[PLATFORM].counts.pending);
  // In its new document it is what the model holds: linked, with nothing to write.
  const arrived = row(state, SERVICE, "PF-1");
  assert.deepEqual(
    [arrived.to, arrived.stored, arrived.model],
    ["port:Valve.pFlowIn", null, "linked"],
  );
  assert.deepEqual(
    [state.docs[SERVICE].counts.approved, state.docs[SERVICE].counts.pending],
    [1, 0],
  );
  // No line of its own: the old document's lines are the view's, as before the move.
  assert.deepEqual(
    [state.docs[PLATFORM].lines, state.docs[SERVICE].lines, state.problems],
    [before.docs[PLATFORM].lines, [], before.problems],
  );
  const file = stores.get(view.documents[PLATFORM].stem)?.approvals;
  assert.ok(file);
  assert.equal(approvalsText(approvalsFileOf(state, state.docs[PLATFORM])), approvalsText(file));
});

test("an approval naming a stub requirement, marked stale by Apply, is counted nowhere and kept", () => {
  const before = fixtureState();
  const view = linkingFixtureView();
  const stores = linkingFixtureStores(view);
  const stem = view.documents[PLATFORM].stem;
  const stored = stores.get(stem);
  assert.ok(stored?.approvals);
  const stub: Approval = {
    fingerprint: fingerprintOf(view, "PF-1"),
    proposedBy: "person",
    requirement: "ST-1",
    stale: "'ST-1' is a stub requirement, which is never linked",
    target: { kind: "swc", owner: null, name: "Pump" },
    version: 1,
  };
  const file = parseApprovals(
    approvalsText({ ...stored.approvals, approvals: [...stored.approvals.approvals, stub] }),
    stem,
  );
  stores.set(stem, { ...stored, approvals: file });
  const state = linkingState(view, stores);
  assert.equal(
    state.docs.some((doc) => doc.byId.has("ST-1")),
    false,
  );
  assert.deepEqual(
    state.docs.map((doc) => doc.counts),
    before.docs.map((doc) => doc.counts),
  );
  assert.equal(approvalsText(approvalsFileOf(state, state.docs[PLATFORM])), approvalsText(file));
});

test("an approval with a stale mark comes back with the mark's reason, whatever else holds", () => {
  const { view, stores } = withApproval("PF-5", (approval, read) => ({
    ...approval,
    fingerprint: fingerprintOf(read, "PF-5"),
    stale: "PF-5 moved to another document since you approved it",
  }));
  const returned = row(linkingState(view, stores), PLATFORM, "PF-5");
  assert.equal(returned.to, null);
  assert.equal(
    reasonLine(returned.reason ?? ""),
    "PF-5 moved to another document since you approved it.",
  );
});

test("a proposal whose version alone moved is kept; one whose fingerprint moved is not", () => {
  const moved = linkingState(
    versionMoved(linkingFixtureView(), "PL-1"),
    linkingFixtureStores(linkingFixtureView()),
  );
  assert.equal(row(moved, PLANT, "PL-1").proposed, "swc:Pump");
  const view = linkingFixtureView();
  const stores = linkingFixtureStores(view);
  const stem = view.documents[PLANT].stem;
  const stored = stores.get(stem);
  assert.ok(stored?.proposals);
  const proposals = stored.proposals.proposals.map((proposal) =>
    proposal.requirement === "PL-1"
      ? { ...proposal, fingerprint: fingerprintOf(view, "PL-2") }
      : proposal,
  );
  stores.set(stem, { ...stored, proposals: { ...stored.proposals, proposals } });
  assert.equal(row(linkingState(view, stores), PLANT, "PL-1").proposed, NOT_STARTED);
});

// --- A requirement the model already links --------------------------------------------

/** The fixture's view with Service Spec linked in the model: SV-1 to Pump, SV-2 to Valve and a port. */
function serviceLinked(): LinkView {
  const one = linkedTo(linkingFixtureView(), "SV-1", [{ element: "swc:Pump", version: 1 }]);
  return linkedTo(one, "SV-2", [
    { element: "port:Pump.pService", version: 1 },
    { element: "swc:Valve", version: null },
  ]);
}

test("a requirement linked in the model counts as approved, once, with nothing to write", () => {
  const view = serviceLinked();
  const state = linkingState(view, linkingFixtureStores(view));
  // On another computer the store is empty: the model's links alone make the document approved.
  assert.deepEqual(counts(state, SERVICE), {
    approved: 2,
    ready: 0,
    unclear: 0,
    notStarted: 0,
    pending: 0,
  });
  assert.deepEqual(nextStep(state.docs[SERVICE].counts), { label: "Approved", action: "open" });
  assert.equal(pendingLinks(state), pendingLinks(fixtureState()));
  // A requirement with two links is listed under each element and counted once.
  assert.deepEqual(approvedElements(state.docs[SERVICE]), [
    ["swc:Pump", 1],
    ["port:Pump.pService", 1],
    ["swc:Valve", 1],
  ]);
  proposeLinks(state, SERVICE);
  assert.equal(state.view, END);
  selectView(state, "=swc:Valve");
  assert.deepEqual(ids(listView(state)?.rows ?? []), ["SV-2"]);
  // Nothing of the store changes: the model holds the links, no approval is invented.
  assert.deepEqual(approvalsOf(state, state.docs[SERVICE]), []);
});

test("an applied approval whose link the model holds counts once and is kept as read", () => {
  const view = linkedNow(linkingFixtureView(), ["PF-1"]);
  const stores = linkingFixtureStores(view);
  const state = linkingState(view, stores);
  const applied = row(state, PLATFORM, "PF-1");
  assert.deepEqual(
    [applied.to, applied.model, isWritten(applied)],
    ["port:Valve.pFlowIn", "linked", true],
  );
  assert.deepEqual(approvedElements(state.docs[PLATFORM]), [
    ["port:Valve.pFlowIn", 1],
    ["core:Core0", 1],
  ]);
  assert.deepEqual(counts(state, PLATFORM), {
    approved: 2,
    ready: 0,
    unclear: 3,
    notStarted: 0,
    pending: 1,
  });
  const file = stores.get(view.documents[PLATFORM].stem)?.approvals;
  assert.ok(file);
  assert.equal(approvalsText(approvalsFileOf(state, state.docs[PLATFORM])), approvalsText(file));
});

test("a row the model links is never picked again: no Change, no other element, no no element", () => {
  const view = serviceLinked();
  const state = linkingState(view, linkingFixtureStores(view));
  openDocumentAt(state, SERVICE);
  selectView(state, "=swc:Pump");
  openPick(state, "SV-1");
  assert.equal(state.pick, null);
  for (const label of ["swc:Valve", NO_ELEMENT, "swc:Pump"]) {
    put(state, "SV-1", label);
    assert.equal(row(state, SERVICE, "SV-1").to, "swc:Pump");
  }
  assert.equal(state.undo.length, 0);
  assert.equal(
    modelLinkLine(state, row(state, SERVICE, "SV-1")),
    "The link is in the model; to change it, edit Pump's file.",
  );
  assert.equal(
    modelLinkLine(state, row(state, SERVICE, "SV-2")),
    "The links are in the model; to change them, edit Pump.pService in Pump's file and Valve's file.",
  );
  assert.equal(modelLinkLine(state, row(state, PLANT, "PL-5")), "");
});

test("an approval of another element than the model's link is decided again and never written beside it", () => {
  // PL-1's approval of Pump is not yet written; git brought the model's link to Valve.
  const view = linkedTo(linkingFixtureView(), "PL-1", [{ element: "swc:Valve", version: 2 }]);
  const stores = linkingFixtureStores(view);
  const state = linkingState(view, stores);
  const plain = fixtureState();
  const second = row(state, PLANT, "PL-1");
  assert.deepEqual([second.to, second.proposed, second.model], [null, UNCLEAR, "second"]);
  assert.equal(
    reasonLine(second.reason ?? ""),
    "Linked in the model to Valve; your approval of Pump is not written.",
  );
  assert.equal(
    modelLinkLine(state, second),
    "The link is in the model; to change it, edit Valve's file.",
  );
  assert.deepEqual(second.candidates, [
    { label: "swc:Valve", reason: "The model's own link: nothing to write." },
  ]);
  // Out of the Write count, under Needs your decision, until decided.
  const before = counts(plain, PLANT);
  assert.deepEqual(counts(state, PLANT), {
    ...before,
    approved: before.approved - 1,
    unclear: before.unclear + 1,
    pending: before.pending - 1,
  });
  // The approval of Pump stays on disk as read.
  const file = stores.get(view.documents[PLANT].stem)?.approvals;
  assert.ok(file);
  assert.equal(approvalsText(approvalsFileOf(state, state.docs[PLANT])), approvalsText(file));
  openDocumentAt(state, PLANT);
  selectView(state, UNCLEAR);
  assert.equal(unclearView(state)?.row.requirement.id, "PL-1");
  decideLater(state);
  assert.equal(approvalsText(approvalsFileOf(state, state.docs[PLANT])), approvalsText(file));
  // Only the model's element is taken: Pump again, another element or no element would add a link.
  openPick(state, "PL-1");
  assert.equal(state.pick, null);
  for (const label of ["swc:Pump", "port:Pump.pService", NO_ELEMENT]) {
    put(state, "PL-1", label);
    assert.equal(second.to, null, label);
  }
  put(state, "PL-1", "swc:Valve");
  assert.equal(second.to, "swc:Valve");
  assert.equal(isWritten(second), true, "it matches the model: nothing to write");
  assert.equal(counts(state, PLANT).pending, before.pending - 1);
  assert.deepEqual(
    approvalsOf(state, state.docs[PLANT]).find((entry) => entry.requirement === "PL-1"),
    {
      requirement: "PL-1",
      version: second.requirement.version,
      fingerprint: second.requirement.fingerprint,
      target: { kind: "swc", owner: null, name: "Valve" },
      proposedBy: "person",
    },
  );
  undo(state);
  assert.equal(second.to, null);
  assert.equal(approvalsText(approvalsFileOf(state, state.docs[PLANT])), approvalsText(file));
});

test("an approval of a linked element waits for Write unless the link names the requirement's version alone", () => {
  // PL-1's approval of Pump is not yet written; the model links Pump by a member Apply confirms
  // (`test_requirement_links_apply.py::test_a_link_held_at_another_version_is_confirmed`, its bare
  // case), or at the version itself, which Apply counts as already done. Beside another member the
  // version's is done or confirmed by the members' order (`trace_apply.py::held_link`, the first),
  // which the link view does not carry: it waits, so no write of Apply's is hidden.
  const plain = fixtureState();
  const before = counts(plain, PLANT);
  const version = row(plain, PLANT, "PL-1").requirement.version;
  for (const [links, written] of [
    [[null], false],
    [[version + 1], false],
    [[version], true],
    [[null, version], false],
    [[version, version + 1], false],
  ] as const) {
    const link = String(links);
    const view = linkedTo(
      linkingFixtureView(),
      "PL-1",
      links.map((each) => ({ element: "swc:Pump", version: each })),
    );
    const stores = linkingFixtureStores(view);
    const state = linkingState(view, stores);
    const linked = row(state, PLANT, "PL-1");
    assert.deepEqual([linked.to, linked.model], ["swc:Pump", "linked"], String(link));
    assert.equal(isWritten(linked), written, String(link));
    assert.equal(counts(state, PLANT).pending, before.pending - (written ? 1 : 0), String(link));
    assert.equal(pendingLinks(state), pendingLinks(plain) - (written ? 1 : 0), String(link));
    // The approval stays as read: Apply judges it, never the tab.
    const file = stores.get(view.documents[PLANT].stem)?.approvals;
    assert.ok(file);
    assert.equal(approvalsText(approvalsFileOf(state, state.docs[PLANT])), approvalsText(file));
  }
});

test("a second-link row offers a bare model link as Apply's confirm, never as nothing to write", () => {
  const view = linkedTo(linkingFixtureView(), "PL-1", [{ element: "swc:Valve", version: null }]);
  const state = linkingState(view, linkingFixtureStores(view));
  const second = row(state, PLANT, "PL-1");
  assert.equal(second.model, "second");
  assert.deepEqual(second.candidates, [
    {
      label: "swc:Valve",
      reason: `Approving it again moves the link to version ${second.requirement.version}.`,
    },
  ]);
  const pending = counts(state, PLANT).pending;
  openDocumentAt(state, PLANT);
  put(state, "PL-1", "swc:Valve");
  assert.equal(isWritten(second), false);
  assert.equal(counts(state, PLANT).pending, pending + 1);
});

test("a second-link row whose model link is at the version beside a bare member offers Apply's confirm", () => {
  const view = linkedTo(linkingFixtureView(), "PL-1", [
    { element: "swc:Valve", version: null },
    { element: "swc:Valve", version: 2 },
  ]);
  const state = linkingState(view, linkingFixtureStores(view));
  const second = row(state, PLANT, "PL-1");
  assert.equal(second.model, "second");
  assert.deepEqual(second.candidates, [
    { label: "swc:Valve", reason: "Approving it again moves the link to version 2." },
  ]);
  const pending = counts(state, PLANT).pending;
  openDocumentAt(state, PLANT);
  put(state, "PL-1", "swc:Valve");
  assert.equal(isWritten(second), false);
  assert.equal(counts(state, PLANT).pending, pending + 1);
});

test("a second-link row whose model link is at an older version offers Apply's confirm", () => {
  const view = linkedTo(linkingFixtureView(), "PL-1", [{ element: "swc:Valve", version: 1 }]);
  const state = linkingState(view, linkingFixtureStores(view));
  const second = row(state, PLANT, "PL-1");
  assert.equal(second.model, "second");
  assert.deepEqual(second.candidates, [
    {
      label: "swc:Valve",
      reason: "Linked at version 1; approving it again moves the link to version 2.",
    },
  ]);
  const pending = counts(state, PLANT).pending;
  openDocumentAt(state, PLANT);
  put(state, "PL-1", "swc:Valve");
  assert.equal(isWritten(second), false);
  assert.equal(counts(state, PLANT).pending, pending + 1);
});

test("an applied approval of another element than the model's link is a second-link row too", () => {
  // PF-1's approval of Valve.pFlowIn carries Apply's mark; the model now links Pump instead.
  const view = linkedTo(linkingFixtureView(), "PF-1", [
    { element: "swc:Pump", version: 2 },
    { element: "swc:Valve", version: null },
  ]);
  const state = linkingState(view, linkingFixtureStores(view));
  const second = row(state, PLATFORM, "PF-1");
  assert.equal(second.stored?.applied, true);
  assert.deepEqual([second.to, second.model], [null, "second"]);
  assert.equal(
    reasonLine(second.reason ?? ""),
    "Linked in the model to Pump and Valve; your approval of Valve.pFlowIn is not written.",
  );
  assert.deepEqual(second.candidates, [
    { label: "swc:Pump", reason: "The model's own link: nothing to write." },
    { label: "swc:Valve", reason: "Approving it again moves the link to version 2." },
  ]);
  assert.equal(
    modelLinkLine(state, second),
    "The links are in the model; to change them, edit Pump's file and Valve's file.",
  );
});

test("a link at an older version than the requirement's is decided again, by its element alone", () => {
  const state = fixtureState();
  const older = row(state, PLATFORM, "PF-1");
  assert.deepEqual([older.to, older.proposed, older.model], [null, UNCLEAR, "older"]);
  assert.equal(reasonLine(older.reason ?? ""), "Changed since it was linked to Valve.pFlowIn.");
  assert.deepEqual(older.candidates, [
    {
      label: "port:Valve.pFlowIn",
      reason: "Linked at version 1; approving it again moves the link to version 2.",
    },
  ]);
  assert.equal(
    modelLinkLine(state, older),
    "The link is in the model; to change it, edit Valve.pFlowIn in Valve's file.",
  );
  openDocumentAt(state, PLATFORM);
  assert.equal(unclearView(state)?.row.requirement.id, "PF-1");
  // Another element or no element would add a second link beside the old one, or none at all.
  put(state, "PF-1", "swc:Pump");
  put(state, "PF-1", NO_ELEMENT);
  assert.equal(older.to, null);
  put(state, "PF-1", "port:Valve.pFlowIn");
  assert.equal(older.to, "port:Valve.pFlowIn");
  assert.equal(isWritten(older), false);
  assert.equal(counts(state, PLATFORM).pending, 2);
  // The approval is new, at the version and fingerprint read now: Apply turns it into its confirm.
  const approval = approvalsOf(state, state.docs[PLATFORM]).find(
    (entry) => entry.requirement === "PF-1",
  );
  assert.deepEqual(approval, {
    requirement: "PF-1",
    version: older.requirement.version,
    fingerprint: older.requirement.fingerprint,
    target: { kind: "port", owner: "Valve", name: "pFlowIn" },
    proposedBy: "person",
  });
  // Once written back and read again, it waits as an approval of the linked element, still locked.
  undo(state);
  assert.equal(older.to, null);
  assert.equal(
    approvalsOf(state, state.docs[PLATFORM]).find((entry) => entry.requirement === "PF-1")?.applied,
    true,
  );
});

test("an approval of the linked element at the requirement's version waits to move the link", () => {
  const state = fixtureState();
  const confirm = row(state, PLANT, "PL-1");
  assert.deepEqual([confirm.to, confirm.model, isWritten(confirm)], ["swc:Pump", "linked", false]);
  assert.equal(counts(state, PLANT).pending, 1);
  openDocumentAt(state, PLANT);
  openPick(state, "PL-1");
  assert.equal(state.pick, null);
});

test("each document's next step is the mock-up's, its button reading Review N since it only opens", () => {
  const state = fixtureState();
  assert.deepEqual(nextStep(state.docs[PLANT].counts), {
    label: "Review 5, decide 2",
    action: "open",
  });
  assert.deepEqual(nextStep(state.docs[PLATFORM].counts), { label: "Decide 4", action: "open" });
  assert.deepEqual(nextStep(state.docs[SERVICE].counts), {
    label: "Propose links",
    action: "propose",
  });
  const done = { all: 3, approved: 3, ready: 0, unclear: 0, notStarted: 0, pending: 0 };
  assert.deepEqual(nextStep(done), { label: "Approved", action: "open" });
  const ready = { ...done, approved: 1, ready: 2 };
  assert.deepEqual(nextStep(ready), { label: "Review 2", action: "open" });
});

// --- Where next lands, and the transitions ------------------------------------------

/**
 * The agent fixture's document of eight requirements: R-01 and R-02 for A, R-03 for no element,
 * R-04 unclear between B and C, R-05 to R-08 without a proposal, less those *without* names.
 */
function mixedState(without: readonly string[] = []): LinkingState {
  const proposals = [
    aiGroup("R-01", "A"),
    aiGroup("R-02", "A"),
    aiNoElement("R-03"),
    aiUnclear("R-04", "B", "C"),
  ].filter((proposal) => !without.includes(proposal.requirement));
  return agentLinkingState(8, agentStored({ parts: [handedPart(["R-01"])], proposals }));
}

test("a document of ready groups, no element, not started and unclear ones opens on its first ready element", () => {
  const state = mixedState();
  assert.deepEqual(readyElements(state.docs[0]), ["swc:A", NO_ELEMENT]);
  openDocumentAt(state, 0);
  assert.equal(state.view, "swc:A");
  approveShown(state);
  assert.equal(state.view, NO_ELEMENT);
  // The ready groups approved, the document goes on with its not started ones, then its unclear one.
  approveShown(state);
  assert.equal(state.view, NOT_STARTED);
  selectView(state, UNCLEAR);
  put(state, "R-04", "swc:B");
  assert.equal(state.view, NOT_STARTED);
});

test("a document of unclear requirements alone opens on them; one of not started and unclear ones on Not started", () => {
  const unclear = agentLinkingState(
    1,
    agentStored({ parts: [handedPart(["R-01"])], proposals: [aiUnclear("R-01", "B", "C")] }),
  );
  openDocumentAt(unclear, 0);
  assert.equal(unclear.view, UNCLEAR);
  const both = mixedState(["R-01", "R-02", "R-03"]);
  assert.deepEqual(
    [both.docs[0].counts.notStarted, both.docs[0].counts.unclear, readyElements(both.docs[0])],
    [7, 1, []],
  );
  openDocumentAt(both, 0);
  assert.equal(both.view, NOT_STARTED);
});

test("the documents table's Decide N counts the unclear requirements alone", () => {
  const state = mixedState();
  const counts = state.docs[0].counts;
  assert.deepEqual([counts.ready, counts.unclear, counts.notStarted], [3, 1, 4]);
  assert.deepEqual(nextStep(counts), { label: "Review 3, decide 1", action: "open" });
  const unclearOnly = mixedState(["R-01", "R-02", "R-03"]);
  assert.deepEqual(nextStep(unclearOnly.docs[0].counts), { label: "Decide 1", action: "open" });
});

test("a document opens on its first ready element, each next one, no element last, then its unclear ones", () => {
  const state = fixtureState();
  assert.deepEqual(readyElements(state.docs[PLANT]), ["swc:Valve", "swc:Pump", NO_ELEMENT]);
  openDocumentAt(state, PLANT);
  assert.equal(state.view, "swc:Valve");
  approveShown(state);
  assert.equal(state.message, "2 requirements approved for Valve.");
  assert.equal(state.view, "swc:Pump");
  assert.equal(counts(state, PLANT).ready, 3);
  approveShown(state);
  assert.equal(state.message, "2 requirements approved for Pump.");
  assert.equal(state.view, NO_ELEMENT);
  assert.equal(counts(state, PLANT).pending, 5);
  approveShown(state);
  assert.equal(state.message, "1 requirement confirmed without an element.");
  // An approved no element writes nothing, so the footer does not count it.
  assert.deepEqual(counts(state, PLANT), {
    approved: 6,
    ready: 0,
    unclear: 2,
    notStarted: 0,
    pending: 5,
  });
  assert.equal(state.view, UNCLEAR);
  assert.equal(unclearView(state)?.row.requirement.id, "PL-2");
  put(state, "PL-2", "port:Pump.pService");
  assert.equal(state.message, "PL-2: Pump.pService.");
  assert.equal(state.view, UNCLEAR);
  const second = unclearView(state);
  assert.deepEqual([second?.row.requirement.id, second?.position, second?.count], ["PL-4", 2, 2]);
  put(state, "PL-4", "port:Valve.pFlowIn");
  assert.equal(state.view, END);
  assert.deepEqual(counts(state, PLANT), {
    approved: 8,
    ready: 0,
    unclear: 0,
    notStarted: 0,
    pending: 7,
  });
  assert.deepEqual(nextStep(state.docs[PLANT].counts), { label: "Approved", action: "open" });
  allDocuments(state);
  assert.equal(state.docIndex, null);
  openDocumentAt(state, PLANT);
  assert.equal(state.view, END);
});

test("approving a group, and its undo", () => {
  const state = fixtureState();
  openDocumentAt(state, PLANT);
  selectView(state, "swc:Pump");
  approveShown(state);
  assert.equal(row(state, PLANT, "PL-5").to, "swc:Pump");
  assert.equal(row(state, PLANT, "PL-5").proposedBy, "ai");
  assert.equal(counts(state, PLANT).approved, 3);
  // The document goes on with its first ready element.
  assert.equal(state.view, "swc:Valve");
  undo(state);
  assert.equal(state.message, "Undone.");
  assert.equal(state.view, "swc:Pump");
  assert.equal(row(state, PLANT, "PL-5").to, null);
  assert.deepEqual(counts(state, PLANT), counts(fixtureState(), PLANT));
  assert.equal(state.undo.length, 0);
});

test("Not here puts a row on another element; it shows as moved until put back", () => {
  const state = fixtureState();
  openDocumentAt(state, PLANT);
  selectView(state, "swc:Pump");
  openPick(state, "PL-5");
  assert.equal(state.pick, "PL-5");
  assert.equal(state.stay, true);
  put(state, "PL-5", "swc:Valve");
  const moved = row(state, PLANT, "PL-5");
  assert.deepEqual([moved.to, moved.moved, moved.proposedBy], ["swc:Valve", true, "person"]);
  assert.equal(state.message, "PL-5: Valve.");
  assert.equal(state.pick, null);
  assert.equal(movedLabel(state, "swc:Valve"), "Moved to Valve. Put back");
  const list = listView(state);
  assert.deepEqual(ids(list?.rows ?? []), ["PL-5", "PL-6"]);
  assert.deepEqual([list?.pendingShown, list?.pendingTotal], [1, 1]);
  assert.equal(counts(state, PLANT).ready, 4);
  assert.equal(counts(state, PLANT).approved, 2);

  putBack(state, "PL-5");
  assert.deepEqual([moved.to, moved.moved], [null, false]);
  assert.equal(counts(state, PLANT).ready, 5);
  undo(state);
  assert.deepEqual([moved.to, moved.moved], ["swc:Valve", true]);
  undo(state);
  assert.deepEqual([moved.to, moved.moved, moved.proposedBy], [null, false, null]);
  assert.deepEqual(counts(state, PLANT), counts(fixtureState(), PLANT));
});

test("approving a group leaves a moved row on its new element", () => {
  const state = fixtureState();
  openDocumentAt(state, PLANT);
  selectView(state, "swc:Pump");
  put(state, "PL-5", "swc:Valve");
  approveShown(state);
  assert.equal(state.message, "1 requirement approved for Pump.");
  assert.deepEqual(
    [row(state, PLANT, "PL-5").to, row(state, PLANT, "PL-5").moved],
    ["swc:Valve", false],
  );
  assert.equal(row(state, PLANT, "PL-6").to, "swc:Pump");
  undo(state);
  assert.equal(row(state, PLANT, "PL-5").moved, true);
  assert.equal(row(state, PLANT, "PL-6").to, null);
});

test("Change in an approved element's list, and the list's end moving on", () => {
  // PL-1 without its model link: an approval not yet written, which Change may move.
  const view = linkedTo(linkingFixtureView(), "PL-1", []);
  const state = linkingState(view, linkingFixtureStores(view));
  openDocumentAt(state, PLANT);
  assert.deepEqual(approvedElements(state.docs[PLANT]), [["swc:Pump", 1]]);
  selectView(state, "=swc:Pump");
  const list = listView(state);
  assert.deepEqual([list?.approved, ids(list?.rows ?? [])], [true, ["PL-1"]]);
  assert.equal(rowButton(list?.key ?? "", true), "Change");
  assert.equal(sourceLine(list?.key ?? "", true), "Approved by you.");
  put(state, "PL-1", "swc:Valve");
  assert.deepEqual(
    [row(state, PLANT, "PL-1").to, row(state, PLANT, "PL-1").moved],
    ["swc:Valve", false],
  );
  // The approved list emptied: the document goes on with its first ready element.
  assert.equal(state.view, "swc:Valve");
  undo(state);
  assert.equal(state.view, "=swc:Pump");
  assert.equal(row(state, PLANT, "PL-1").to, "swc:Pump");
});

test("a hand choice of a requirement nothing proposed is approved by the person", () => {
  const state = fixtureState();
  proposeLinks(state, SERVICE);
  assert.equal(state.view, NOT_STARTED);
  const list = listView(state);
  assert.deepEqual(ids(list?.rows ?? []), ["SV-1", "SV-2"]);
  assert.equal(rowButton(NOT_STARTED, false), "Choose element");
  assert.equal(sourceLine(NOT_STARTED, false), NOT_STARTED_LINE);
  approveShown(state);
  assert.equal(counts(state, SERVICE).approved, 0);
  put(state, "SV-1", "port:Pump.pService");
  const chosen = row(state, SERVICE, "SV-1");
  assert.deepEqual(
    [chosen.to, chosen.moved, chosen.proposedBy],
    ["port:Pump.pService", true, "person"],
  );
  assert.deepEqual(approvedElements(state.docs[SERVICE]), [["port:Pump.pService", 1]]);
  assert.deepEqual(counts(state, SERVICE), {
    approved: 1,
    ready: 0,
    unclear: 0,
    notStarted: 1,
    pending: 1,
  });
  const [approval] = approvalsOf(state, state.docs[SERVICE]);
  const requirement = chosen.requirement;
  assert.deepEqual(approval, {
    requirement: "SV-1",
    version: requirement.version,
    fingerprint: requirement.fingerprint,
    target: { kind: "port", owner: "Pump", name: "pService" },
    proposedBy: "person",
  });
});

test("a choice among an unclear row's candidates is the AI's; another is the person's", () => {
  const state = fixtureState();
  openDocumentAt(state, PLANT);
  selectView(state, UNCLEAR);
  put(state, "PL-2", "runnable:Pump.Run_Pump");
  assert.equal(row(state, PLANT, "PL-2").proposedBy, "ai");
  assert.equal(row(state, PLANT, "PL-2").moved, false);
  put(state, "PL-4", "task:Task10ms");
  assert.equal(row(state, PLANT, "PL-4").proposedBy, "person");
  // The last unclear one decided, the document goes on with its first ready element.
  assert.equal(state.view, "swc:Valve");
});

test("Decide later puts the unclear requirement behind the others and is no undo step", () => {
  const state = fixtureState();
  openDocumentAt(state, PLANT);
  selectView(state, UNCLEAR);
  assert.equal(unclearLabel(1, 2, "PL-2"), "Unclear requirement 1 of 2, PL-2");
  decideLater(state);
  const shown = unclearView(state);
  assert.deepEqual([shown?.row.requirement.id, shown?.position, shown?.count], ["PL-4", 1, 2]);
  assert.equal(state.undo.length, 0);
  decideLater(state);
  assert.equal(unclearView(state)?.row.requirement.id, "PL-2");
});

test("a returned approval is decided again in the one-at-a-time view", () => {
  const view = linkedNow(linkingFixtureView(), ["PF-1", "PF-2"]);
  const state = linkingState(view, linkingFixtureStores(view));
  openDocumentAt(state, PLATFORM);
  assert.equal(state.view, UNCLEAR);
  assert.equal(unclearView(state)?.row.requirement.id, "PF-3");
  put(state, "PF-3", "memory:Ram");
  put(state, "PF-5", NO_ELEMENT);
  assert.equal(state.message, "PF-5: No element.");
  assert.equal(state.view, END);
  const written = approvalsOf(state, state.docs[PLATFORM]);
  const pf3 = written.find((approval) => approval.requirement === "PF-3");
  assert.equal(pf3?.stale, undefined);
  assert.deepEqual(pf3?.target, { kind: "memory", owner: null, name: "Ram" });
  const pf1 = written.find((approval) => approval.requirement === "PF-1");
  assert.equal(pf1?.applied, true);
  const pf5 = written.find((approval) => approval.requirement === "PF-5");
  assert.equal(pf5?.target, null);
  assert.equal(pf5?.fingerprint, row(state, PLATFORM, "PF-5").requirement.fingerprint);
});

test("an approval not yet decided again is kept as read", () => {
  const state = fixtureState();
  const view = linkingFixtureView();
  const stored = linkingFixtureStores(view).get(view.documents[PLATFORM].stem)?.approvals
    ?.approvals;
  assert.deepEqual(approvalsOf(state, state.docs[PLATFORM]), stored);
});

test("unfolding a row, Expand all and Collapse all are no undo steps", () => {
  const state = fixtureState();
  openDocumentAt(state, PLANT);
  selectView(state, "swc:Pump");
  toggleRow(state, "PL-5");
  assert.equal(row(state, PLANT, "PL-5").open, true);
  const list = listView(state);
  assert.ok(list);
  assert.equal(allExpanded(list), false);
  expandAll(state);
  assert.equal(allExpanded(list), true);
  expandAll(state);
  assert.deepEqual(
    list.rows.map((entry) => entry.open),
    [false, false],
  );
  assert.equal(state.undo.length, 0);
  assert.equal(state.stay, true);
  closePick(state);
  assert.equal(state.pick, null);
});

test("an action outside a document, or on a requirement it does not hold, changes nothing", () => {
  const state = fixtureState();
  put(state, "PL-5", "swc:Valve");
  approveShown(state);
  openDocumentAt(state, PLANT);
  put(state, "SV-1", "swc:Valve");
  put(state, "PL-5", "swc:Gone");
  putBack(state, "PL-5");
  assert.deepEqual(counts(state, PLANT), counts(fixtureState(), PLANT));
  assert.equal(state.undo.length, 0);
});

// --- Approving only what was rendered -----------------------------------------------

test("Approve N approves the rendered rows alone, and a larger group says how many of all", () => {
  const state = largeLinkingState(812);
  openDocumentAt(state, 0);
  const list = listView(state);
  assert.deepEqual(
    [list?.rows.length, list?.pendingShown, list?.pendingTotal],
    [SHOWN_STEP, 500, 812],
  );
  assert.equal(approveLabel("swc:Big", 500, 812), "Approve these 500 of 812 links");
  approveShown(state);
  assert.equal(state.message, "500 requirements approved for Big.");
  assert.deepEqual([counts(state, 0).approved, counts(state, 0).ready], [500, 312]);
  assert.equal(state.view, "swc:Big");
  const rest = listView(state);
  assert.deepEqual([rest?.pendingShown, rest?.pendingTotal], [312, 312]);
  assert.equal(approveLabel("swc:Big", 312, 312), "Approve 312 links");
  undo(state);
  assert.equal(counts(state, 0).ready, 812);
});

test("Show the next 500 renders more rows, and they are approved with the rest", () => {
  const state = largeLinkingState(1200);
  openDocumentAt(state, 0);
  showMore(state);
  assert.equal(listView(state)?.rows.length, 1000);
  approveShown(state);
  assert.equal(counts(state, 0).approved, 1000);
  assert.equal(listView(state)?.rows.length, 200);
});

// --- The words ----------------------------------------------------------------------

test("the counted words of the buttons and lines", () => {
  assert.equal(countWord(1, "requirement"), "1 requirement");
  assert.equal(countWord(13000, "requirement"), "13,000 requirements");
  assert.equal(writeLabel(1234), "Write 1,234 approved to the model…");
  assert.equal(approveLabel(NO_ELEMENT, 3, 3), "Confirm: no element for 3");
  assert.equal(approveLabel(NO_ELEMENT, 500, 700), "Confirm: no element for these 500 of 700");
  assert.equal(approveLabel("swc:Pump", 1, 1), "Approve 1 link");
  assert.equal(approveLabel("swc:Pump", 1300, 1300), "Approve 1,300 links");
  assert.equal(theseRequirements(1), "this requirement");
  assert.equal(theseRequirements(1300), "these 1,300 requirements");
  assert.equal(rowButton("swc:Pump", false), "Not here");
  assert.equal(rowButton(NO_ELEMENT, false), "Choose element");
  assert.equal(
    sourceLine(NO_ELEMENT, false),
    "No element of the model fits these. They are not software, or something is missing in the model.",
  );
  const state = fixtureState();
  assert.equal(elementName(state, "port:Pump.pFlow"), "Pump.pFlow");
  assert.equal(elementName(state, NO_ELEMENT), "No element");
  assert.equal(elementName(state, "swc:Gone"), "Gone");
});

test("an element's kind beside its name: a component, a port or a runnable of its owner, the rest", () => {
  const state = fixtureState();
  const kinds = [
    "swc:Pump",
    "port:Pump.pFlow",
    "runnable:Valve.Run_Valve",
    "interface:IFlow",
    "task:Task10ms",
    "processor:Mcu",
    "core:Core0",
    "memory:Ram",
    "partition:AppPart",
    NO_ELEMENT,
    "swc:Gone",
  ].map((label) => elementKind(state, label));
  assert.deepEqual(kinds, [
    "component",
    "port of Pump",
    "runnable of Valve",
    "interface",
    "task",
    "processor",
    "core",
    "memory",
    "partition",
    "",
    "",
  ]);
  assert.equal(kindWord("swc"), "component");
});

test("a proposed group's line is the AI's reason its shown rows share, else the general line", () => {
  const general =
    "Proposed by the AI. Read the texts, take out what does not belong, approve the rest.";
  const rows = (...reasons: string[]) => reasons.map((why) => ({ why }) as LinkRow);
  const same = sharedReason(rows("it runs the pump", "it runs the pump"));
  assert.equal(same, "it runs the pump");
  assert.equal(
    sourceLine("swc:Pump", false, false, same),
    "Why the AI proposes it: \u2068it runs the pump\u2069",
  );
  assert.equal(sharedReason(rows("it runs the pump", "it offers the reset")), "");
  assert.equal(sharedReason(rows("", "")), "");
  assert.equal(sharedReason([]), "");
  assert.equal(sourceLine("swc:Pump", false, false, ""), general);
  assert.equal(sourceLine("swc:Pump", true, false, same), "Approved by you.");
  assert.notEqual(
    sourceLine(NO_ELEMENT, false, false, same),
    sourceLine("swc:Pump", false, false, same),
  );
  const state = fixtureState();
  const pump = state.docs[PLANT].rows.filter((row) => row.proposed === "swc:Pump");
  assert.deepEqual(
    pump.map((row) => row.why),
    pump.map(() => "it carries this behaviour"),
  );
  assert.ok(
    state.docs[PLANT].rows.filter((row) => row.proposed === UNCLEAR).every((row) => row.why === ""),
  );
});

// --- A document's name --------------------------------------------------------------

test("a document's name: the last segment of its value that is not generic, longer where two collide", () => {
  const table: [string[], string[]][] = [
    [["baselibs/score/bitmanipulation/docs/requirements/index.rst"], ["bitmanipulation"]],
    [["score/docs/features/communication/ipc/requirements/index.rst"], ["ipc"]],
    [["time/score/time_daemon/docs/requirements/index.rst"], ["time_daemon"]],
    [
      ["a/x/docs/index.rst", "b/x/docs/index.rst"],
      ["a / x", "b / x"],
    ],
    [
      ["score/time/docs/index.rst", "other/time/index.rst"],
      ["score / time", "other / time"],
    ],
    [
      ["a/b/x/index.rst", "c/b/x/index.rst"],
      ["a / b / x", "c / b / x"],
    ],
    [
      ["x/docs/index.rst", "x/index.rst"],
      ["x", "x"],
    ],
    [
      ["ipc", "a/ipc/index.rst"],
      ["ipc", "a / ipc"],
    ],
    [["index"], ["index"]],
    [["Brake System Specification"], ["Brake System Specification"]],
    [["Spec v1.2"], ["Spec v1.2"]],
    [["specs/Brake System Specification.md"], ["Brake System Specification"]],
    [["specs/Brake v1.2"], ["Brake v1.2"]],
    [["docs/requirements/index.rst"], ["index"]],
    [["docs/Feature-Requirements/README.md"], ["README"]],
    [["pump/Component_Requirements/index.rst"], ["pump"]],
    [["src/pump/doc/index.rst"], ["pump"]],
    [["Pump/INDEX.RST"], ["Pump"]],
    [["/pump/index.rst/"], ["pump"]],
  ];
  for (const [values, names] of table) {
    const derived = documentNames(values);
    assert.deepEqual(
      values.map((value) => derived.get(value)),
      names,
      values.join(", "),
    );
  }
});

test("documentNames names the shared vector's documents as the trace page's port does", () => {
  // src/fixtures/linking/document-names.json: each value and the name trace_page.py::document_names gives it.
  const pairs = JSON.parse(readLinkingFixture("document-names.json")) as [string, string][];
  assert.equal(pairs.length, 14, "every value of the vector is read");
  const derived = documentNames(pairs.map(([value]) => value));
  assert.deepEqual(
    pairs.map(([value]) => [value, derived.get(value)]),
    pairs,
  );
});

test("a document is shown by its name and known by its value; none is No document", () => {
  const raw = JSON.parse(readLinkingFixture("link-view.json"));
  const values = ["plant/x/docs/index.rst", "platform/x/docs/index.rst"];
  raw.documents.forEach((document: { document: string | null }, index: number) => {
    const old = document.document;
    document.document = index < 2 ? values[index] : null;
    for (const each of raw.requirements) {
      if (each.document === old) {
        each.document = document.document ?? undefined;
      }
    }
  });
  const view = parseLinkView(JSON.stringify(raw));
  const state = linkingState(view, new Map());
  assert.deepEqual(
    state.docs.map((doc) => [doc.name, doc.document]),
    [
      ["plant / x", values[0]],
      ["platform / x", values[1]],
      ["No document", null],
    ],
  );
  assert.equal(
    state.docs[0].rows.length,
    view.requirements.filter((r) => r.document === values[0]).length,
  );
  reloadDocument(state, view, 1, { proposals: null, approvals: null, lines: [], writable: true });
  assert.equal(state.docs[1].name, "platform / x");
});

// --- What a row shows ---------------------------------------------------------------

function requirement(fields: Partial<ViewRequirement>): ViewRequirement {
  return {
    id: "R-1",
    title: "",
    description: "",
    version: 1,
    fingerprint: `sha256:${"0".repeat(64)}`,
    context: `sha256:${"0".repeat(64)}`,
    links: [],
    ...fields,
  };
}

test("the main text is the description, its title above unless it is a heading of the text", () => {
  const text = "The Valve shall close on a stored fault.";
  assert.deepEqual(mainText(requirement({ title: "Valve closing", description: text })), {
    title: "Valve closing",
    text,
  });
  for (const title of [
    "",
    "R-1",
    "The Valve shall close",
    "the  valve SHALL close on a stored fault.",
  ]) {
    assert.deepEqual(
      mainText(requirement({ title, description: text })),
      { title: null, text },
      title,
    );
  }
  assert.deepEqual(mainText(requirement({ title: "Valve closing", description: "" })), {
    title: null,
    text: "Valve closing",
  });
  const state = fixtureState();
  assert.equal(mainText(row(state, SERVICE, "SV-1").requirement).title, null);
  assert.equal(mainText(row(state, PLANT, "PL-1").requirement).title, "Pump flow");
});

test("an unfolded row shows its filled fields in order and hides the empty ones, never its document", () => {
  const state = fixtureState();
  // Every view shows one document's requirements, named above them: no row has a Document line.
  assert.equal(row(state, PLANT, "PL-2").requirement.document, "Plant Spec");
  assert.deepEqual(filledFields(row(state, PLANT, "PL-2").requirement), [
    { label: "Safety level", value: "ASIL B" },
    { label: "Derived from", value: "PL-1@2" },
    { label: "Version", value: String(row(state, PLANT, "PL-2").requirement.version) },
    { label: "Revision", value: "r7" },
  ]);
  assert.deepEqual(
    filledFields(row(state, PLANT, "PL-3").requirement).map((field) => field.label),
    ["Version"],
  );
  const bare = requirement({ asil: "QM", derived_from: [], revision: "" });
  assert.deepEqual(filledFields(bare), [
    { label: "Safety level", value: "QM" },
    { label: "Version", value: "1" },
  ]);
  assert.equal(filledFields(requirement({ asil: "B(D)" }))[0].value, "ASIL B(D)");
});

test("the kept fields keep the link view's order under the team's names, the empty ones hidden", () => {
  assert.deepEqual(keptFields(requirement({})), [], "none");
  assert.deepEqual(
    keptFields(
      requirement({
        delivered: [
          { name: "type", value: "sysreq" },
          { name: "reviewer", value: "A. Lang" },
          { name: "rev", value: 4 },
          { name: "note", value: "" },
          { name: "tags", value: [] },
          { name: "state", value: "approved" },
        ],
      }),
    ),
    [
      { label: "type", value: "sysreq" },
      { label: "reviewer", value: "A. Lang" },
      { label: "rev", value: "4" },
      { label: "state", value: "approved" },
    ],
  );
  assert.deepEqual(
    keptFields(requirement({ delivered: [{ name: "links", value: ["SR-1", true, 2.5] }] })),
    [{ label: "links", value: "SR-1, true, 2.5" }],
  );
  // SWCraft's own fields stay the filled fields: a kept `revision` is not the model's revision.
  const both = requirement({ revision: "r7", delivered: [{ name: "revision", value: "r9" }] });
  assert.deepEqual(filledFields(both).at(-1), { label: "Revision", value: "r7" });
  assert.deepEqual(keptFields(both), [{ label: "revision", value: "r9" }]);
});

test("Show N more fields shows every kept field of its row alone, and is kept across a read", () => {
  assert.equal(KEPT_FIELDS_SHOWN, 5);
  assert.equal(moreFieldsLabel(1), "Show 1 more field");
  assert.equal(moreFieldsLabel(7), "Show 7 more fields");
  const state = fixtureState();
  openDocumentAt(state, PLANT);
  assert.equal(row(state, PLANT, "PL-2").allKept, false);
  showAllKept(state, "PL-2");
  assert.equal(row(state, PLANT, "PL-2").allKept, true);
  assert.equal(row(state, PLANT, "PL-3").allKept, false);
  assert.equal(state.stay, true);
  showAllKept(state, "NO-SUCH");
  const again = fixtureState();
  keepPlace(again, state);
  assert.equal(row(again, PLANT, "PL-2").allKept, true);
  assert.equal(row(again, PLANT, "PL-3").allKept, false);
});

/** An element of *name* and *description*, as the link view gives it. */
function described(name: string, description: string): ViewElement {
  return {
    address: component(name),
    kind: "swc",
    label: `swc:${name}`,
    fullName: name,
    description,
  };
}

test("the marked words are the element's own words found whole in two of the shown texts", () => {
  const texts = ["The Pump shall deliver the coolant flow.", "Coolant-flow is in l/h."];
  const pump = described("Pump", "delivers the coolant flow");
  const words = markedWords(pump, texts, new Set());
  assert.deepEqual([...words].sort(), ["coolant", "flow"]);
  assert.deepEqual(markedPieces(texts[1], words), [
    { text: "Coolant", marked: true },
    { text: "-", marked: false },
    { text: "flow", marked: true },
    { text: " is in l/h.", marked: false },
  ]);
  // In one text of two: no mark; in the one text shown: marked.
  const the = new Set(["the"]);
  assert.deepEqual([...markedWords(pump, ["The Pump runs.", "It stops."], the)], []);
  assert.deepEqual([...markedWords(pump, ["The Pump runs."], the)], ["pump"]);
  // A name's camel case parts are its words; a common word is never marked.
  const manager = described("LaunchManager", "Starts the programs.");
  const launch = ["Launch each program.", "The launch manager stops."];
  assert.deepEqual([...markedWords(manager, launch, new Set())].sort(), ["launch"]);
  assert.deepEqual([...markedWords(manager, launch, new Set(["launch"]))], []);
});

test("the common words are those of more than a tenth of the elements or of the documents", () => {
  const view = agentLinkView(0);
  const elements = Array.from({ length: 20 }, (_, index) =>
    described(`Swc${index}`, index < 3 ? "A View of the component." : `Unit ${index}.`),
  );
  const requirement = (id: string, document: string, description: string) => ({
    id,
    title: "",
    description,
    version: 1,
    fingerprint: AGENT_FINGERPRINT,
    context: AGENT_CONTEXT,
    links: [],
    document,
  });
  const documents = Array.from({ length: 12 }, (_, index) => `Doc${index}`);
  const common = commonWords({
    ...view,
    elements,
    // "shall" stands in every document; "launch" in all of one document's requirements alone.
    requirements: [
      ...documents.map((document, index) => requirement(`R${index}`, document, "It shall run.")),
      requirement("L1", "Doc0", "The launch manager shall start."),
      requirement("L2", "Doc0", "The launch manager shall stop."),
    ],
  });
  // "view" and "component" stand in 3 of 20 elements, "unit" in 17: over a tenth, so common.
  assert.ok(common.has("view") && common.has("component") && common.has("unit"));
  assert.ok(common.has("shall") && common.has("run"));
  assert.ok(!common.has("launch") && !common.has("manager") && !common.has("swc1"));
});

test("a component's own word in every text is marked: component, View and the are common, Filesystem stands in one", () => {
  const kvs = described(
    "persistency_kvs",
    "persistency::kvs. Belongs to the feature Persistency. View 'Component Name (Static View)'. Uses: Filesystem.",
  );
  const texts = [
    "The component shall hold key-value pairs in a KVS instance.",
    "The component shall open the KVS from the filesystem.",
    "The component shall flush.",
  ];
  const common = new Set([
    "the",
    "component",
    "view",
    "persistency",
    "belongs",
    "feature",
    "uses",
    "name",
  ]);
  assert.deepEqual([...markedWords(kvs, texts, common)], ["kvs"]);
});

// --- The approvals file's bytes and a document read again ---------------------------

test("each committed approvals file, written by Python, is the tab's text of its content", () => {
  const view = linkingFixtureView();
  const stores = linkingFixtureStores(view);
  let compared = 0;
  for (const { stem } of view.documents) {
    const name = path.join("store", `${stem}.approvals.json`);
    const file = stores.get(stem)?.approvals;
    if (file) {
      assert.equal(approvalsText(file), readLinkingFixture(name));
      compared += 1;
    }
  }
  assert.equal(compared, 2);
});

test("the tab's approvals file of a document read and not changed is the file read", () => {
  const view = linkingFixtureView();
  const state = linkingState(view, linkingFixtureStores(view));
  for (const index of [PLANT, PLATFORM]) {
    const doc = state.docs[index];
    const text = readLinkingFixture(path.join("store", `${doc.stem}.approvals.json`));
    assert.equal(approvalsText(approvalsFileOf(state, doc)), text);
  }
});

test("the requirement id order folds case first, then orders exactly, by code point", () => {
  const ids = ["b", "B", "Straße", "STRASSE", "a-10", "A-2", "\u{1D538}", "\uFFFD"];
  assert.deepEqual([...ids].sort(idOrder), [
    "a-10",
    "A-2",
    "B",
    "b",
    "STRASSE",
    "Straße",
    "\uFFFD",
    "\u{1D538}",
  ]);
});

test("a document read again replaces its rows, drops their undo steps and their pick", () => {
  const view = linkingFixtureView();
  const stores = linkingFixtureStores(view);
  const state = linkingState(view, stores);
  proposeLinks(state, SERVICE);
  put(state, "SV-1", "port:Pump.pService");
  openPlant(state);
  approveShown(state);
  assert.equal(state.undo.length, 2);
  openPick(state, "PL-8");
  assert.equal(state.pick, "PL-8");
  const before = state.docs[PLANT];
  const plant = stores.get(before.stem);
  assert.ok(plant);
  reloadDocument(state, view, PLANT, plant);
  assert.notEqual(state.docs[PLANT], before);
  assert.deepEqual(counts(state, PLANT), counts(linkingState(view, stores), PLANT));
  assert.deepEqual(
    state.undo.map((entry) => entry.docIndex),
    [SERVICE],
  );
  assert.equal(state.pick, null);
  assert.equal(row(state, SERVICE, "SV-1").to, "port:Pump.pService");
});

test("a file the tab could not read replaces the link view's lines naming it", () => {
  const view = linkingFixtureView();
  const stores = linkingFixtureStores(view);
  const platform = view.documents[PLATFORM].stem;
  const file = `requirement-links/${platform}.approvals.json`;
  const stored = stores.get(platform);
  assert.ok(stored);
  stores.set(platform, {
    ...stored,
    approvals: null,
    lines: [`${file}: not JSON`],
    writable: false,
  });
  const state = linkingState(view, stores);
  assert.deepEqual(state.docs[PLATFORM].lines, [`${file}: not JSON`]);
  assert.equal(linkingState(view, linkingFixtureStores(view)).docs[PLATFORM].lines.length, 1);
});

// --- Another element…: one searchable list ------------------------------------------

/** The labels *Another element…* lists for *typed*, in its order; the first is the one marked. */
function found(state: LinkingState, typed: string): string[] {
  return state.choices
    .filter((choice) => elementMatches(typed, choice.name))
    .map((choice) => choice.label);
}

test("Another element… lists every element of the link view by full name, each with its kind", () => {
  const view = linkingFixtureView();
  const choices = fixtureState().choices;
  assert.deepEqual(
    choices.map((choice) => choice.label).sort(),
    view.elements.map((element) => element.label).sort(),
  );
  const names = choices.map((choice) => choice.name);
  assert.deepEqual(names, [...names].sort());
  const byLabel = new Map(choices.map((choice) => [choice.label, choice]));
  assert.deepEqual(byLabel.get("runnable:Pump.Run_Pump"), {
    label: "runnable:Pump.Run_Pump",
    name: "Pump.Run_Pump",
    kind: "runnable",
  });
  assert.equal(byLabel.get("swc:Pump")?.kind, "component");
  assert.equal(byLabel.get("port:Valve.pFlowIn")?.kind, "port");
  for (const element of view.elements) {
    assert.equal(byLabel.get(element.label)?.kind, kindWord(element.kind), element.label);
  }
});

test("a runnable is found by Owner.name in one step, a port by its owner's name", () => {
  const state = fixtureState();
  assert.deepEqual(found(state, "Pump.Run"), ["runnable:Pump.Run_Pump"]);
  assert.deepEqual(found(state, "Run_Pump"), ["runnable:Pump.Run_Pump"]);
  assert.deepEqual(found(state, "  pump.run_PUMP "), ["runnable:Pump.Run_Pump"]);
  assert.deepEqual(found(state, "Pump"), [
    "swc:Pump",
    "runnable:Pump.Run_Pump",
    "port:Pump.pFlow",
    "port:Pump.pService",
  ]);
  assert.deepEqual(found(state, "Valve"), [
    "swc:Valve",
    "runnable:Valve.Run_Valve",
    "port:Valve.pFlowIn",
  ]);
  assert.deepEqual(found(state, "pflow"), ["port:Pump.pFlow", "port:Valve.pFlowIn"]);
  assert.equal(found(state, "").length, state.elements.size);
  assert.deepEqual(found(state, "component"), [], "the kind is shown, never matched");
});

test("the list is in the code point order of the full names, never by a requirement", () => {
  // UTF-16 units put U+FF21 (a fullwidth A) after U+1D400 (a mathematical bold A); code points do not.
  const view = linkingFixtureView();
  const names = ["\u{1D400}x", "\uFF21x", "Ab"];
  const elements = view.elements.slice(0, 3).map((element, index) => ({
    ...element,
    fullName: names[index],
  }));
  const state = linkingState({ ...view, elements }, linkingFixtureStores(view));
  assert.deepEqual(
    state.choices.map((choice) => choice.name),
    ["Ab", "\uFF21x", "\u{1D400}x"],
  );
  openDocumentAt(state, PLANT);
  openPick(state, "PL-5");
  assert.deepEqual(
    state.choices.map((choice) => choice.name),
    ["Ab", "\uFF21x", "\u{1D400}x"],
  );
});

// --- A document whose approvals file could not be read ------------------------------

/** The fixture's state with the Plant Spec's approvals file unread: not writable. */
function unreadablePlant(): LinkingState {
  const view = linkingFixtureView();
  const stores = linkingFixtureStores(view);
  const plant = stores.get(view.documents[PLANT].stem);
  assert.ok(plant);
  stores.set(view.documents[PLANT].stem, {
    ...plant,
    approvals: null,
    lines: [`requirement-links/${view.documents[PLANT].stem}.approvals.json: not JSON`],
    writable: false,
  });
  return linkingState(view, stores);
}

test("no action changes a document whose approvals file could not be read: one line says why", () => {
  const state = unreadablePlant();
  const before = counts(state, PLANT);
  openDocumentAt(state, PLANT);
  assert.equal(approveShown(state), false);
  assert.equal(state.message, unreadableApprovalsLine("Plant Spec"));
  put(state, "PL-5", "swc:Valve");
  put(state, "PL-2", NO_ELEMENT);
  assert.deepEqual(counts(state, PLANT), before);
  assert.deepEqual(state.undo, []);
  assert.equal(state.docs[PLANT].unsaved, false);
  assert.deepEqual(approvalsOf(state, state.docs[PLANT]), []);
  // The view actions still work: the rows can be read.
  toggleRow(state, "PL-5");
  assert.equal(row(state, PLANT, "PL-5").open, true);
});

// --- Approve N over what was shown --------------------------------------------------

test("Approve N given what the page rendered approves only while the same view approves exactly those rows", () => {
  const state = fixtureState();
  openPlant(state);
  const shown = shownApproval(state);
  assert.ok(shown.ids.length > 0);
  const before = counts(state, PLANT);
  assert.equal(approveShown(state, { ...shown, view: `=${shown.view}` }), false);
  assert.equal(approveShown(state, { ...shown, ids: shown.ids.slice(1) }), false);
  assert.equal(approveShown(state, { ...shown, ids: [...shown.ids, "PL-8"] }), false);
  assert.equal(approveShown(state, { ...shown, generation: shown.generation + 1 }), false);
  assert.deepEqual(counts(state, PLANT), before);
  assert.equal(approveShown(state, shown), true);
  assert.notDeepEqual(counts(state, PLANT), before);
  // The same click again: the view moved on to the next group, which is not approved unseen.
  const after = counts(state, PLANT);
  assert.equal(approveShown(state, shown), false);
  assert.deepEqual(counts(state, PLANT), after);
});

test("Approve N rendered before its document was read again approves nothing, though the same view shows the same rows", () => {
  const view = linkingFixtureView();
  const stores = linkingFixtureStores(view);
  const state = linkingState(view, stores);
  openPlant(state);
  const shown = shownApproval(state);
  const [first] = shown.ids;
  assert.ok(first !== undefined);
  // The requirement's text and version moved, its fingerprint kept: its proposal still holds.
  const moved = versionMoved(view, first);
  const read: LinkView = {
    ...moved,
    requirements: moved.requirements.map((requirement) =>
      requirement.id === first
        ? { ...requirement, description: `${requirement.description} Changed.` }
        : requirement,
    ),
  };
  const plant = stores.get(view.documents[PLANT].stem);
  assert.ok(plant !== undefined);
  reloadDocument(state, read, PLANT, plant);
  const now = shownApproval(state);
  assert.deepEqual([now.view, now.ids], [shown.view, shown.ids], "the same view, the same rows");
  assert.equal(now.generation, shown.generation + 1);
  const before = counts(state, PLANT);
  assert.equal(approveShown(state, shown), false);
  assert.deepEqual(counts(state, PLANT), before);
  assert.equal(row(state, PLANT, first).to, null);
  // The page rendered from the read: its click approves the row as read now.
  assert.equal(approveShown(state, now), true);
  assert.equal(row(state, PLANT, first).to, shown.view);
  const was = view.requirements.find((requirement) => requirement.id === first);
  assert.equal(row(state, PLANT, first).requirement.version, (was?.version ?? 0) + 1);
});

test("a put from the page rendered before its document was read again approves nothing; one from the page as read now approves at the version read now", () => {
  const view = linkingFixtureView();
  const stores = linkingFixtureStores(view);
  const state = linkingState(view, stores);
  openPlant(state);
  const shown = state.generation;
  const [first] = shownApproval(state).ids;
  assert.ok(first !== undefined);
  const label = state.view;
  // The requirement's text and version moved, its fingerprint kept: its proposal still holds.
  const moved = versionMoved(view, first);
  const read: LinkView = {
    ...moved,
    requirements: moved.requirements.map((requirement) =>
      requirement.id === first
        ? { ...requirement, description: `${requirement.description} Changed.` }
        : requirement,
    ),
  };
  const plant = stores.get(view.documents[PLANT].stem);
  assert.ok(plant !== undefined);
  const was = approvalsOf(state, state.docs[PLANT]);
  reloadDocument(state, read, PLANT, plant);
  assert.equal(state.generation, shown + 1);
  assert.equal(row(state, PLANT, first).to, null, "the same row, still to approve");
  const before = counts(state, PLANT);
  for (const to of [label, NO_ELEMENT]) {
    assert.equal(put(state, first, to, shown), false, to);
    assert.equal(row(state, PLANT, first).to, null, to);
  }
  assert.deepEqual(counts(state, PLANT), before);
  assert.deepEqual(approvalsOf(state, state.docs[PLANT]), was, "nothing to write");
  assert.equal(state.undo.length, 0);
  // The page rendered from the read: its put approves the row at the version read now.
  assert.equal(put(state, first, label, state.generation), true);
  const now = row(state, PLANT, first).requirement;
  const original = view.requirements.find((requirement) => requirement.id === first);
  assert.equal(now.version, (original?.version ?? 0) + 1);
  assert.equal(now.fingerprint, original?.fingerprint, "the fingerprint is the fixture's, kept");
  const approval = approvalsOf(state, state.docs[PLANT]).find(
    (entry) => entry.requirement === first,
  );
  assert.equal(approval?.version, now.version);
});

// --- The place kept across a read ---------------------------------------------------

test("a store read again keeps the open document, its view, rendered rows, unfolded rows, pick and line", () => {
  const view = linkingFixtureView();
  const before = fixtureState();
  openDocumentAt(before, PLANT);
  selectView(before, NO_ELEMENT);
  toggleRow(before, "PL-7");
  showMore(before);
  openPick(before, "PL-7");
  before.message = "a line";
  const state = linkingState(view, linkingFixtureStores(view));
  keepPlace(state, before);
  assert.equal(state.docIndex, PLANT);
  assert.equal(state.view, NO_ELEMENT);
  assert.equal(state.shown, SHOWN_STEP * 2);
  assert.equal(row(state, PLANT, "PL-7").open, true);
  assert.equal(state.pick, "PL-7");
  assert.equal(state.message, "a line");
  assert.equal(state.stay, true);
  assert.deepEqual(state.undo, []);
});

test("a store read again moves on when the view kept shows nothing, and stays on the list of all documents", () => {
  const view = linkingFixtureView();
  const before = fixtureState();
  openDocumentAt(before, PLANT);
  selectView(before, "swc:Valve");
  // Valve's group is approved elsewhere meanwhile: its list holds nothing any more.
  const stores = linkingFixtureStores(view);
  const plant = stores.get(view.documents[PLANT].stem);
  assert.ok(plant?.approvals && plant.proposals);
  const valve = plant.proposals.proposals.filter(
    (proposal) => proposal.group?.target?.name === "Valve",
  );
  assert.deepEqual(
    valve.map((proposal) => proposal.requirement),
    ["PL-3", "PL-8"],
    "the premise: Valve's group",
  );
  plant.approvals = {
    ...plant.approvals,
    approvals: [
      ...plant.approvals.approvals,
      ...valve.map((proposal) => ({
        requirement: proposal.requirement,
        version: proposal.version,
        fingerprint: proposal.fingerprint,
        target: proposal.group?.target ?? null,
        proposedBy: "ai" as const,
      })),
    ],
  };
  const state = linkingState(view, stores);
  keepPlace(state, before);
  assert.equal(state.docIndex, PLANT);
  assert.notEqual(state.view, "swc:Valve");
  const fresh = linkingState(view, stores);
  openDocumentAt(fresh, PLANT);
  assert.equal(state.view, fresh.view, "where the document opens");
  assert.equal(state.stay, false);

  const all = fixtureState();
  const read = fixtureState();
  keepPlace(read, all);
  assert.equal(read.docIndex, null);
});

test("a document read again that leaves its view with nothing opens where its next step is", () => {
  const view = linkingFixtureView();
  const stores = linkingFixtureStores(view);
  const state = linkingState(view, stores);
  openDocumentAt(state, PLANT);
  selectView(state, UNCLEAR);
  assert.ok(unclearView(state) !== null);
  const plant = stores.get(view.documents[PLANT].stem);
  assert.ok(plant?.proposals);
  // Read again with no proposal: nothing is unclear any more.
  reloadDocument(state, view, PLANT, { ...plant, proposals: null });
  assert.notEqual(state.view, UNCLEAR);
  const fresh = linkingState(
    view,
    new Map([...stores, [view.documents[PLANT].stem, { ...plant, proposals: null }]]),
  );
  openDocumentAt(fresh, PLANT);
  assert.equal(state.view, fresh.view);
});

// --- A link the link view's elements do not hold ------------------------------------

test("an older link's candidates are only the elements the link view lists, numbered without a gap", () => {
  const view = linkingFixtureView();
  const pf1 = view.requirements.find((each) => each.id === "PF-1");
  assert.ok(pf1);
  pf1.links = [
    { element: "swc:Outside", version: 1 },
    { element: "port:Valve.pFlowIn", version: 1 },
  ];
  const state = linkingState(view, linkingFixtureStores(view));
  const found = row(state, PLATFORM, "PF-1");
  assert.equal(found.model, "older");
  assert.deepEqual(
    found.candidates.map((candidate) => candidate.label),
    ["port:Valve.pFlowIn"],
  );
  assert.match(found.reason ?? "", /Outside/, "the reason names every linked element");
});

// --- The AI agent ---------------------------------------------------------------------

test("a proposals file holding parts and an open part is read", () => {
  const file = {
    kind: PROPOSALS_KIND,
    formatVersion: 1,
    document: "Spec",
    proposals: [aiGroup("R-02", "B")],
    parts: [handedPart(["R-01", "R-02"], "x".repeat(MODEL_STATEMENT_LENGTH), null)],
    openPart: {
      token: "f".repeat(32),
      requirements: [{ requirement: "R-03", version: 1, fingerprint: AGENT_FINGERPRINT }],
    },
  };
  const read = parseProposals(JSON.stringify(file), "the-file");
  assert.equal(read.parts.length, 1);
  assert.equal(read.openPart?.requirements[0].requirement, "R-03");
  // An astral character is one of the hundred, as Python counts it.
  const astral = { ...file, parts: [handedPart(["R-02"], "\u{1D538}".repeat(100))] };
  assert.equal(parseProposals(JSON.stringify(astral), "f").parts[0].model.length, 200);

  const broken = [
    { ...file, parts: [handedPart(["R-02"], "x".repeat(MODEL_STATEMENT_LENGTH + 1))] },
    { ...file, parts: [handedPart(["R-02"], "")] },
    { ...file, parts: [{ ...handedPart([]), token: AGENT_TOKEN }] },
    { ...file, parts: [{ ...handedPart(["R-02"]), token: "NOT-A-TOKEN" }] },
    { ...file, parts: [{ ...handedPart(["R-02"]), client: "" }] },
    { ...file, openPart: { ...file.openPart, requirements: [] } },
    { ...file, openPart: { ...file.openPart, extra: 1 } },
  ];
  for (const each of broken) {
    assert.throws(() => parseProposals(JSON.stringify(each), "the-file"), LinkingReadError);
  }
});

test("the client line says who proposed, by the client table's label, and the model only when known", () => {
  const stored = agentStored({
    parts: [handedPart(["R-01"], "first"), handedPart(["R-02"], "Model X 2", "Claude Code")],
  });
  const state = agentLinkingState(4, stored);
  assert.equal(
    agentLine(state, state.docs[0]),
    // The client's own name and the agent's statement are isolated: their direction never
    // reorders the sentence's words.
    "Proposed by \u2068Claude Code\u2069; the agent says it runs \u2068Model X 2\u2069.",
  );
  const unnamed = agentLinkingState(4, agentStored({ parts: [handedPart(["R-01"], "m", null)] }));
  assert.equal(
    agentLine(unnamed, unnamed.docs[0]),
    "Proposed by a client that gave no name; the agent says it runs \u2068m\u2069.",
  );
  // A part from Copilot, by its handshake name, whose agent did not know its model.
  const copilot = agentLinkingState(
    4,
    agentStored({ parts: [handedPart(["R-01"], "unknown", "vscode-agent-host")] }),
  );
  // A name the table does not hold is shown as it stands.
  assert.equal(agentLine(copilot, copilot.docs[0]), "Proposed by \u2068vscode-agent-host\u2069.");
  const labels = { "vscode-agent-host": "GitHub Copilot" };
  copilot.clientLabels = labels;
  assert.equal(agentLine(copilot, copilot.docs[0]), "Proposed by GitHub Copilot.");
  for (const model of ["", "  ", "Unknown"]) {
    const part = handedPart(["R-01"], model, "vscode-agent-host");
    const said = agentLinkingState(4, agentStored({ parts: [part] }));
    said.clientLabels = labels;
    assert.equal(agentLine(said, said.docs[0]), "Proposed by GitHub Copilot.", model);
  }
  // Before the first part is handed in nothing is said of the agent.
  const opened = agentLinkingState(
    4,
    agentStored({
      openPart: {
        token: AGENT_TOKEN,
        requirements: [{ requirement: "R-01", version: 1, fingerprint: AGENT_FINGERPRINT }],
      },
    }),
  );
  assert.equal(agentLine(opened, opened.docs[0]), null);
  assert.equal(agentLinkingState(4, agentStored({})).docs[0].agent, null);
});

test("the AI's progress counts its proposals for the text now, of those and the requirements left", () => {
  const stored = agentStored(
    {
      parts: [handedPart(["R-01", "R-02", "R-03"])],
      proposals: [
        aiGroup("R-01", "A"),
        aiGroup("R-02", "B"),
        { ...aiGroup("R-03", "B"), fingerprint: `sha256:${"d".repeat(64)}` },
      ],
    },
    [personApproval("R-04", "A")],
    new Date(2026, 11, 24, 14, 2).getTime(),
  );
  const state = agentLinkingState(6, stored);
  const doc = state.docs[0];
  // R-01 and R-02 proposed; R-03 changed since proposed, R-05 and R-06 left; R-04 approved.
  assert.deepEqual(aiProgress(doc), { proposed: 2, total: 5 });
  assert.deepEqual(aiRowLines(doc, new Date(2026, 11, 24, 18, 0)), [
    "The AI has proposed 2 of 5.",
    "The AI's last part was saved at 14:02.",
  ]);
  assert.deepEqual(aiRowLines(doc, new Date(2026, 11, 25, 9, 0)), [
    "The AI has proposed 2 of 5.",
    "The AI's last part was saved on 2026-12-24 at 14:02.",
  ]);
  assert.equal(row(state, 0, "R-03").changedSinceProposed, true);
  assert.equal(row(state, 0, "R-03").proposed, NOT_STARTED, "it is in the queue again");
  assert.equal(row(state, 0, "R-01").changedSinceProposed, false);
  // No part handed out: no line.
  assert.deepEqual(aiRowLines(agentLinkingState(6, agentStored({})).docs[0], new Date()), []);
});

test("a proposal naming an element the model no longer has is no proposal: not started, queued and counted as left", () => {
  const gone = aiGroup("R-02", "Gone");
  const state = agentLinkingState(
    3,
    agentStored({ parts: [handedPart(["R-01", "R-02"])], proposals: [aiGroup("R-01", "A"), gone] }),
  );
  const doc = state.docs[0];
  const r2 = row(state, 0, "R-02");
  assert.equal(r2.proposed, NOT_STARTED);
  assert.equal(r2.hasProposal, false);
  assert.equal(r2.proposedGone, true);
  assert.equal(r2.changedSinceProposed, false);
  assert.equal(row(state, 0, "R-01").proposedGone, false);
  assert.equal(row(state, 0, "R-03").proposedGone, false, "no proposal at all");
  // As propose_links counts: R-01 proposed; R-02 and R-03 left to propose.
  assert.deepEqual(aiProgress(doc), { proposed: 1, total: 3 });
});

test("a proposal made for other team fields is shown as before, counted as not proposed and offered again; a settled one stays proposed", () => {
  const other = `sha256:${"e".repeat(64)}`;
  // R-03's proposal was stored without a context fingerprint: made for none known.
  const bare: Proposal = {
    requirement: "R-03",
    version: 1,
    fingerprint: AGENT_FINGERPRINT,
    by: "ai",
    group: { target: component("B"), reason: "it does what B does" },
  };
  const proposals = [
    aiGroup("R-01", "A"),
    aiGroup("R-02", "B"),
    aiGroup("R-03", "B"),
    aiGroup("R-04", "A"),
  ];
  const parts = [handedPart(["R-01", "R-02", "R-03", "R-04"])];
  const approvals = [personApproval("R-04", "A")];
  const same = agentLinkingState(5, agentStored({ parts, proposals }, approvals));
  const changed = agentLinkingState(
    5,
    agentStored(
      {
        parts,
        proposals: [
          proposals[0],
          { ...proposals[1], context: other },
          bare,
          { ...proposals[3], context: other },
        ],
      },
      approvals,
    ),
  );
  for (const id of ["R-01", "R-02", "R-03", "R-04", "R-05"]) {
    const { contextChanged: before, ...shown } = row(same, 0, id);
    const { contextChanged: after, ...now } = row(changed, 0, id);
    assert.equal(before, false, id);
    assert.equal(after, ["R-02", "R-03", "R-04"].includes(id), id);
    assert.deepEqual(now, shown, `${id} is shown as before`);
  }
  assert.deepEqual(counts(changed, 0), counts(same, 0));
  // As propose_links counts: R-01 and the approved R-04 proposed; R-02, R-03 and R-05 left.
  assert.deepEqual(aiProgress(same.docs[0]), { proposed: 4, total: 5 });
  assert.deepEqual(aiProgress(changed.docs[0]), { proposed: 2, total: 5 });
  assert.equal(proposedForOtherFields(same.docs[0]), false);
  assert.equal(proposedForOtherFields(changed.docs[0]), true);
});

test("the tab reads the context fingerprint the link view gives and computes none", () => {
  // Any digest the link view gives is the one compared: nothing of the requirement is hashed here.
  const given = `sha256:${"7".repeat(64)}`;
  const view = agentLinkView(1);
  view.requirements[0].context = given;
  const proposal = { ...aiGroup("R-01", "A"), context: given };
  const stored = agentStored({ parts: [handedPart(["R-01"])], proposals: [proposal] });
  assert.equal(
    linkingState(view, new Map([["spec-1", stored]])).docs[0].rows[0].contextChanged,
    false,
  );
  view.requirements[0].context = AGENT_CONTEXT;
  assert.equal(
    linkingState(view, new Map([["spec-1", stored]])).docs[0].rows[0].contextChanged,
    true,
  );
  // The fixtures Python wrote: each proposal carries its requirement's context as the link view gives it.
  const state = fixtureState();
  const proposed = state.docs.flatMap((doc) => doc.rows.filter((each) => each.hasProposal));
  assert.ok(proposed.length > 0);
  assert.ok(proposed.every((each) => !each.contextChanged));
});

test("an unclear proposal stands only while every element it names is in the model, as propose_links reads it", () => {
  const unclear = (id: string, names: string[]): Proposal => ({
    requirement: id,
    version: 1,
    fingerprint: AGENT_FINGERPRINT,
    context: AGENT_CONTEXT,
    by: "ai",
    unclear: names.map((name) => ({ target: component(name), reason: `maybe ${name}` })),
  });
  const state = agentLinkingState(
    2,
    agentStored({
      parts: [handedPart(["R-01", "R-02"])],
      proposals: [unclear("R-01", ["A", "B"]), unclear("R-02", ["A", "Gone"])],
    }),
  );
  assert.equal(row(state, 0, "R-01").proposed, UNCLEAR);
  assert.equal(row(state, 0, "R-02").proposed, NOT_STARTED);
  assert.equal(row(state, 0, "R-02").proposedGone, true);
  assert.deepEqual(aiProgress(state.docs[0]), { proposed: 1, total: 2 });
});

test("Not here on an AI group offers the three elements with the most AI proposals besides its own", () => {
  const proposals = [
    aiGroup("R-01", "A"),
    aiGroup("R-02", "B"),
    aiGroup("R-03", "B"),
    aiGroup("R-04", "C"),
    aiGroup("R-05", "D"),
    aiGroup("R-06", "D"),
    { ...aiGroup("R-07", "A"), group: { target: null, reason: "not software" } },
  ];
  const doc = agentLinkingState(8, agentStored({ proposals })).docs[0];
  assert.deepEqual(aiShortlist(doc, "swc:A"), ["swc:B", "swc:D", "swc:C"]);
  assert.deepEqual(aiShortlist(doc, "swc:B"), ["swc:D", "swc:A", "swc:C"]);
  assert.deepEqual(aiShortlist(doc, NO_ELEMENT), ["swc:B", "swc:D", "swc:A"]);
});

test("the prompt is the same fixed sentence for every client, naming the document", () => {
  const doc = agentLinkingState(1, agentStored({})).docs[0];
  assert.equal(
    proposePrompt(doc),
    'Propose requirement links for the document "Spec" with SWCraft\'s propose_links tool, part by part, until it answers done.',
  );
});

test("the Not started line asks for an agent until one is set up", () => {
  const state = agentLinkingState(2, agentStored({}));
  assert.equal(notStartedLine(state), NOT_STARTED_LINE);
  assert.equal(
    NOT_STARTED_LINE,
    "No AI agent is set up for this project: choose each requirement's element, or set one up with Onboard Project.",
  );
  state.agents = ["Claude Code"];
  assert.equal(notStartedLine(state), NOT_STARTED_AGENT_LINE);
});

// --- Topics -------------------------------------------------------------------------

const BIG = "swc:Big";
const SMALL = "swc:Small";

/** The ids of *state*'s rows approved for *label*, in the document's order. */
function approvedFor(state: LinkingState, label: string): string[] {
  return state.docs[0].rows.filter((each) => each.to === label).map((each) => each.requirement.id);
}

/** The ids `T-<from>` to `T-<to>`, as topicLinkingState numbers them. */
function topicIds(from: number, to: number): string[] {
  return Array.from(
    { length: to - from + 1 },
    (_, at) => `T-${String(from + at).padStart(4, "0")}`,
  );
}

test("a group's topic is read, one line of 1 to 60 code points; any other key of a group is refused", () => {
  const view = linkingFixtureView();
  const stem = view.documents[PLANT].stem;
  const proposals = JSON.parse(readLinkingFixture(`store/${stem}.proposals.json`));
  const grouped = proposals.proposals.find(
    (entry: Proposal) => entry.group !== undefined && entry.group.target !== null,
  );
  const withGroup = (group: Record<string, unknown>) =>
    JSON.stringify({
      ...proposals,
      proposals: proposals.proposals.map((entry: Proposal) =>
        entry === grouped ? { ...entry, group: { ...entry.group, ...group } } : entry,
      ),
    });
  const read = parseProposals(withGroup({ topic: "Pump limits" }), "the-file");
  const topicOf = (file: ReturnType<typeof parseProposals>) =>
    file.proposals.find((entry) => entry.requirement === grouped.requirement)?.group?.topic;
  assert.equal(topicOf(read), "Pump limits");
  // Python counts code points: sixty astral characters are a topic of sixty.
  const astral = "\u{1D538}".repeat(TOPIC_LENGTH);
  assert.equal(topicOf(parseProposals(withGroup({ topic: astral }), "the-file")), astral);
  // As Python's store reader reads them: a format character and white space alone are read; only
  // propose_links refuses them, in a hand-in.
  for (const topic of ["a\u202eb", "a\u200bb", "a\u2069b", "   "]) {
    assert.equal(topicOf(parseProposals(withGroup({ topic }), "the-file")), topic);
  }
  for (const topic of [
    "",
    "x".repeat(TOPIC_LENGTH + 1),
    "two\nlines",
    "a\ttab",
    "a\u2028b",
    "a\u2029b",
    "a\ud800b",
    // The C1 controls and DEL, as Python's reader refuses them.
    "a\u0085b",
    "a\u007fb",
    null,
    3,
  ]) {
    assert.throws(
      () => parseProposals(withGroup({ topic }), "the-file"),
      LinkingReadError,
      JSON.stringify(topic),
    );
  }
  assert.throws(
    () => parseProposals(withGroup({ topic: "Pump limits", label: "x" }), "the-file"),
    (error: Error) =>
      error instanceof LinkingReadError &&
      /proposals\/\d+\/group\/label \(not a key of the format\)/.test(error.message),
  );
  // A file without topics reads as before: no row carries one.
  assert.ok(fixtureState().docs.every((doc) => doc.rows.every((each) => each.topic === null)));
});

test("a group of 51 with a topic is split; one of 50, or of 51 with no topic, is not", () => {
  assert.equal(SPLIT_BAR, 50);
  const split = topicLinkingState([
    ["Faults", 30],
    [null, 21],
  ]);
  assert.deepEqual(elementTopics(split.docs[0], BIG), ["Faults", null]);
  openDocumentAt(split, 0);
  assert.equal(split.view, topicKey(BIG, "Faults"));
  assert.equal(listView(split)?.total, 30);
  const fifty = topicLinkingState([
    ["Faults", 30],
    ["Tester", 20],
  ]);
  assert.equal(elementTopics(fifty.docs[0], BIG), null);
  openDocumentAt(fifty, 0);
  assert.equal(fifty.view, BIG);
  assert.equal(listView(fifty)?.topic, null);
  assert.equal(listView(fifty)?.total, 50);
  assert.equal(elementTopics(topicLinkingState([[null, 51]]).docs[0], BIG), null);
});

test("the topics: the most requirements first, ties in their text's order, Other last; approving moves none", () => {
  const state = topicLinkingState([
    ["Tester", 10],
    [null, 30],
    ["Faults", 20],
    ["Bounds", 10],
    ["Alarms", 10],
  ]);
  const order = ["Faults", "Alarms", "Bounds", "Tester", null];
  assert.deepEqual(elementTopics(state.docs[0], BIG), order);
  openDocumentAt(state, 0);
  assert.equal(state.view, topicKey(BIG, "Faults"));
  assert.deepEqual(listView(state)?.topic, { topic: "Faults", position: 1, count: 5 });
  assert.ok(approveShown(state, shownApproval(state)));
  assert.deepEqual(elementTopics(state.docs[0], BIG), order);
  assert.deepEqual(openTopics(state.docs[0], BIG), [
    ["Alarms", 10],
    ["Bounds", 10],
    ["Tester", 10],
    [null, 30],
  ]);
  // A plain element key of a split group is shown one topic at a time.
  selectView(state, BIG);
  assert.equal(state.view, topicKey(BIG, "Alarms"));
});

test("a split group stays split while it is approved, and after a read again, with fewer than 51 left open", () => {
  const groups: [string, number][] = [
    ["Faults", 40],
    ["Tester", 15],
  ];
  const state = topicLinkingState(groups);
  openDocumentAt(state, 0);
  assert.ok(approveShown(state, shownApproval(state)));
  assert.equal(readyCount(state.docs[0], BIG), 15);
  assert.equal(state.view, topicKey(BIG, "Tester"));
  assert.deepEqual(listView(state)?.topic, { topic: "Tester", position: 2, count: 2 });
  const again = topicLinkingState(groups, [], approvalsOf(state, state.docs[0]));
  assert.equal(again.docs[0].counts.approved, 40);
  openDocumentAt(again, 0);
  assert.equal(again.view, topicKey(BIG, "Tester"));
  assert.deepEqual(elementTopics(again.docs[0], BIG), ["Faults", "Tester"]);
});

test("Approve on a topic approves its rows alone and names the topic; then its next topic, then the next element", () => {
  const state = topicLinkingState(
    [
      ["Faults", 30],
      ["Tester", 21],
    ],
    [[null, 2]],
  );
  openDocumentAt(state, 0);
  const shown = shownApproval(state);
  assert.deepEqual(shown.ids, topicIds(1, 30));
  assert.ok(approveShown(state, shown));
  assert.deepEqual(approvedFor(state, BIG), topicIds(1, 30));
  assert.equal(
    state.message,
    "30 requirements approved for Big, topic \u201c\u2068Faults\u2069\u201d.",
  );
  assert.equal(state.view, topicKey(BIG, "Tester"));
  assert.ok(approveShown(state, shownApproval(state)));
  assert.deepEqual(approvedFor(state, BIG), topicIds(1, 51));
  assert.equal(state.view, SMALL);
});

test("Other holds a split group's requirements with no topic, last of the element's topics", () => {
  const state = topicLinkingState([
    ["Faults", 45],
    [null, 6],
  ]);
  openDocumentAt(state, 0);
  selectView(state, topicKey(BIG, null));
  const list = listView(state);
  assert.ok(list !== null && list.topic !== null);
  assert.deepEqual(
    list.rows.map((each) => each.requirement.id),
    topicIds(46, 51),
  );
  assert.deepEqual(list.topic, { topic: null, position: 2, count: 2 });
  assert.ok(approveShown(state, shownApproval(state)));
  assert.equal(state.message, "6 requirements approved for Big, topic \u201cOther\u201d.");
  // The next topic still to approve, from the start again.
  assert.equal(state.view, topicKey(BIG, "Faults"));
});

test("Not here inside a topic moves one requirement out; Approve leaves it there, and Undo puts it back into its topic", () => {
  const state = topicLinkingState([
    ["Faults", 30],
    ["Tester", 21],
  ]);
  openDocumentAt(state, 0);
  // One of Faults goes elsewhere before Tester is shown.
  assert.ok(put(state, "T-0002", SMALL, state.generation));
  selectView(state, topicKey(BIG, "Tester"));
  assert.ok(put(state, "T-0031", SMALL, state.generation));
  assert.equal(state.view, topicKey(BIG, "Tester"));
  const list = listView(state);
  assert.equal(list?.total, 21);
  assert.equal(list?.pendingShown, 20);
  assert.deepEqual(openTopics(state.docs[0], BIG), [
    ["Faults", 29],
    ["Tester", 20],
  ]);
  undo(state);
  assert.equal(state.view, topicKey(BIG, "Tester"));
  assert.equal(row(state, 0, "T-0031").to, null);
  assert.equal(listView(state)?.pendingShown, 21);
  assert.ok(put(state, "T-0031", SMALL, state.generation));
  assert.ok(approveShown(state, shownApproval(state)));
  assert.equal(row(state, 0, "T-0031").to, SMALL);
  assert.equal(row(state, 0, "T-0031").moved, false);
  // The moved row of the other topic is still shown there as moved.
  assert.equal(row(state, 0, "T-0002").moved, true);
  assert.equal(state.view, topicKey(BIG, "Faults"));
  assert.ok(listView(state)?.rows.some((each) => each.requirement.id === "T-0002"));
});
