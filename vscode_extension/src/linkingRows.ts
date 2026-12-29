// The rows of the *Link Requirements* tab: how one requirement of the link view becomes a row of
// its document, from its proposal, its approval and the model's links (rowOf), with the labels,
// the row keys and the words a row is built from. Pure, no `vscode` import. It reads the core's
// store and link view types alone, so the core imports it and no import cycle exists at run time;
// the core re-exports every name of it the core exported before.

import { codePointOrder } from "./canonicalJson";
import type {
  Approval,
  LinkAddress,
  ModelLink,
  Proposal,
  ProposedBy,
  ViewElement,
  ViewRequirement,
} from "./linkingCore";
import { groupTopic } from "./linkingTopics";

/** The label a person reads, as the link view spells it: `kind:Name`, `kind:Owner.name`, `none`. */
export function labelOf(address: LinkAddress | null): string {
  if (address === null) {
    return NO_ELEMENT;
  }
  const name = address.owner === null ? address.name : `${address.owner}.${address.name}`;
  return `${address.kind}:${name}`;
}

/** The key of *no element*: the link view's label of it. */
export const NO_ELEMENT = "none";

/**
 * The kinds the AI may propose: a software component, a port or a runnable of one
 * (`link_identity.py::PROPOSED_KINDS`). A proposal of another element is proposed again.
 */
const PROPOSED_KINDS: ReadonlySet<string> = new Set(["swc", "port", "runnable"]);

/**
 * Why an approval of a composition comes back: nothing is linked to one
 * (`link_identity.py::NEVER_LINKED`). The link view does not list a composition among its elements.
 */
export const NEVER_LINKED =
  "nothing is linked to a composition: link a software component, or a port or a runnable of one";

/** The kind of element *label*, `kind:Name`, as {@link labelOf} spells it. */
function kindOfLabel(label: string): string {
  return label.slice(0, label.indexOf(":"));
}

/** Whether *label* is *no element* or an element the link view lists that the AI may propose. */
export function proposable(label: string, elements: ReadonlyMap<string, ViewElement>): boolean {
  return label === NO_ELEMENT || (elements.has(label) && PROPOSED_KINDS.has(kindOfLabel(label)));
}
/** The view key of the unclear requirements, one at a time. */
export const UNCLEAR = "?unclear";
/** The view key of the requirements nothing proposes. */
export const NOT_STARTED = "?not-started";

/** One element an unclear row offers, and why. */
export interface RowCandidate {
  label: string;
  reason: string;
}

/**
 * What the model's links decide of a row: `"linked"`, approved under each linked element; `"older"`,
 * a link names an older version of the requirement, so it is to be decided again; `"second"`, an
 * approval names another element than the model links it to, a second link Apply leaves as it is
 * (stale), so it is to be decided again; `null`, nothing.
 */
export type ModelHold = "linked" | "older" | "second" | null;

/** What a row shows of the AI's proposal: {@link LinkRow}'s fields of it. */
export interface ProposedFields {
  proposed: string;
  candidates: readonly RowCandidate[];
  why: string;
  aiGroup: string | null;
  topic: string | null;
}

/** The link a row of a requirement of several decides: its element, and whether the AI proposes it. */
export interface RowSlot {
  readonly label: string;
  readonly ai: boolean;
}

/**
 * One row of a document, as the tab shows it: a requirement of one row, or one link of a requirement
 * of several ({@link requirementRows}). The fields of {@link ProposedFields} are its proposal as read.
 */
export interface LinkRow {
  readonly requirement: ViewRequirement;
  /** The row's key ({@link rowKey}): its requirement's id, or the id and its slot's label. */
  readonly key: string;
  /** The link the row decides; `null` for a requirement of one row. */
  readonly slot: RowSlot | null;
  /**
   * The requirement's approvals the row does not decide, kept as read and written back: those of a
   * requirement of one row beside the one its row decides, and any of no link of the rows'.
   */
  readonly others: readonly Approval[];
  /** The proposed element's label, {@link NO_ELEMENT}, {@link UNCLEAR} or {@link NOT_STARTED}. */
  readonly proposed: string;
  /** An unclear row's elements to choose from. */
  readonly candidates: readonly RowCandidate[];
  /** Why the AI proposes the row's group: its proposal's `group.reason`; `""` for any other row. */
  readonly why: string;
  /** Why an approval came back to be decided, as one sentence; `null` otherwise. */
  readonly reason: string | null;
  /** The approval the file holds, and whether it still holds against the link view. */
  readonly stored: Approval | null;
  readonly storedHolds: boolean;
  /** What the model's links decide of the row; such a row is never picked again (Apply adds links only). */
  readonly model: ModelHold;
  /** The labels a `"linked"` row is approved under: the elements the model links it to. */
  readonly linked: readonly string[];
  /** The approved element's label or {@link NO_ELEMENT}; `null` while not approved. */
  to: string | null;
  /** Put to another element from the list it was proposed for: shown there as *Moved to X*. */
  moved: boolean;
  /** Unfolded to its details. */
  open: boolean;
  /** Every kept field shown, not only the first {@link KEPT_FIELDS_SHOWN}. */
  allKept: boolean;
  proposedBy: ProposedBy | null;
  /** The element of the AI's current group proposal, {@link NO_ELEMENT}, or `null`: none. */
  readonly aiGroup: string | null;
  /** The topic of that proposal; `null`: none, or no group proposal. */
  readonly topic: string | null;
  /**
   * Whether a proposal of the AI's holds now: the requirement's link fingerprint, and every element it
   * names is in the link view (`propose_links` counts and queues by the same rule).
   */
  readonly hasProposal: boolean;
  /** Whether the AI's proposal holds the requirement's text but names an element the link view no longer has. */
  readonly proposedGone: boolean;
  /** Whether the AI's proposal was made for another text: *changed since proposed*. */
  readonly changedSinceProposed: boolean;
  /**
   * Whether the held proposal ({@link hasProposal}) was made for other team fields than the link
   * view's context fingerprint: shown as before, and proposed again unless the row is settled.
   */
  readonly contextChanged: boolean;
}

/**
 * Whether *entry* still reads its requirement as the link view does: the link fingerprint alone
 * decides, as Apply's re-check does, so a moved version with the fingerprint kept sends nothing back.
 */
function current(entry: Proposal | Approval, requirement: ViewRequirement): boolean {
  return entry.fingerprint === requirement.fingerprint;
}

/** The elements *proposal* names, by label: its group's, or each candidate's. */
export function proposalLabels(proposal: Proposal): string[] {
  if (proposal.group !== undefined) {
    return [labelOf(proposal.group.target)];
  }
  return (proposal.unclear ?? []).map((candidate) => labelOf(candidate.target));
}

/**
 * Why *approval* comes back to be decided, as one sentence, or `""` while it holds: its stale mark;
 * its fingerprint differs from the link view's, unless Apply marked it applied and its element
 * still holds a link of the requirement (Apply's *applied by an earlier Apply*, before any check;
 * with that link gone Apply re-checks the approval in full); or its element is not among the link
 * view's elements: a composition's with {@link NEVER_LINKED}, since nothing is linked to one, an
 * external stub's (*stubs*: those the link view names so) and a gone one's each with its own. The
 * approval on disk is left as it is.
 */
function returnedReason(
  approval: Approval,
  requirement: ViewRequirement,
  elements: ReadonlyMap<string, ViewElement>,
  stubs: ReadonlySet<string>,
): string {
  if (approval.stale !== undefined) {
    return approval.stale;
  }
  const label = labelOf(approval.target);
  const earlier =
    approval.applied === true && requirement.links.some((link) => link.element === label);
  if (!earlier && !current(approval, requirement)) {
    return "changed since you approved it";
  }
  if (label === NO_ELEMENT || elements.has(label)) {
    return "";
  }
  if (kindOfLabel(label) === "composition") {
    return NEVER_LINKED;
  }
  return stubs.has(label)
    ? "an external stub is never linked"
    : `${label} is no longer in the model`;
}

function proposedRow(proposal: Proposal | undefined): ProposedFields {
  if (proposal?.group !== undefined) {
    const label = labelOf(proposal.group.target);
    return {
      proposed: label,
      candidates: [],
      why: proposal.group.reason,
      aiGroup: label,
      topic: groupTopic(proposal.group),
    };
  }
  if (proposal?.unclear !== undefined) {
    const candidates = proposal.unclear.map((candidate) => ({
      label: labelOf(candidate.target),
      reason: candidate.reason,
    }));
    return { proposed: UNCLEAR, candidates, why: "", aiGroup: null, topic: null };
  }
  return { proposed: NOT_STARTED, candidates: [], why: "", aiGroup: null, topic: null };
}

/** Whether *link* names an older version of *requirement* than it has now; a bare member names none. */
function olderLink(link: ModelLink, requirement: ViewRequirement): boolean {
  return link.version !== null && link.version < requirement.version;
}

/**
 * Whether *link* names *requirement* at the version it has now: the one member Apply counts as
 * already done for an approval (`trace_apply.py::_approval_outcome`, its `member_text` comparison);
 * a bare member, one whose suffix is no version and one at another version are confirmed by it.
 */
function atItsVersion(link: ModelLink, requirement: ViewRequirement): boolean {
  return link.version === requirement.version;
}

/**
 * Whether element *label* holds *requirement* at its version by every member naming it, so no
 * approval of it gives Apply a link to write. Apply compares the element's first such member
 * (`trace_apply.py::held_link`) and the link view carries the members as a set, without their
 * order: an element holding the version beside another member (`[R, R@3]` or `[R@3, R]`, current
 * 3) is one Apply confirms or finds done by that order, and is taken as one it confirms in either
 * order, so no write of Apply's is hidden ({@link isWritten}'s *Not reached*).
 */
function heldAtItsVersion(requirement: ViewRequirement, label: string): boolean {
  const links = requirement.links.filter((link) => link.element === label);
  return links.length > 0 && links.every((link) => atItsVersion(link, requirement));
}

/** Each element the model links *requirement* to, once, in the link view's order. */
export function linkedLabels(requirement: ViewRequirement): string[] {
  return [...new Set(requirement.links.map((link) => link.element))];
}

/**
 * The model's links of *requirement* that decide the row of slot *label* whose approval is
 * *approval*: those of its element and of the element the approval moved its link to, which holds
 * a moved link once it is written.
 */
function slotLinks(
  requirement: ViewRequirement,
  label: string,
  approval: Approval | null | undefined,
): ModelLink[] {
  const to = approval?.target == null ? label : labelOf(approval.target);
  return requirement.links.filter((link) => link.element === label || link.element === to);
}

/**
 * The elements whose model links decide *row*, once, in the link view's order: every linked element
 * of a requirement of one row; on a row of several, its slot's and the one its approval moved the
 * link to ({@link slotLinks}), so a moved and written link names the element that holds it now,
 * never the one it was moved from.
 */
export function heldLabels(row: LinkRow): string[] {
  const links =
    row.slot === null
      ? row.requirement.links
      : slotLinks(row.requirement, row.slot.label, row.stored);
  return [...new Set(links.map((link) => link.element))];
}

export function nameIn(elements: ReadonlyMap<string, ViewElement>, label: string): string {
  if (label === NO_ELEMENT) {
    return NO_ELEMENT_NAME;
  }
  return elements.get(label)?.fullName ?? label.slice(label.indexOf(":") + 1);
}

/** `A`, `A and B`, `A, B and C`. */
export function joinNames(names: readonly string[]): string {
  return names.length < 2
    ? names.join("")
    : `${names.slice(0, -1).join(", ")} and ${names[names.length - 1]}`;
}

type RowBase = Omit<LinkRow, "reason" | "stored" | "storedHolds" | "to" | "proposedBy">;

/**
 * The candidates of an `"older"` or `"second"` row: each linked element of *labels* the link view
 * lists, with its reason. A link held by an element it does not list (an external stub) is offered
 * nothing: no approval could name it; the row's line says where the link is changed.
 */
function againCandidates(
  requirement: ViewRequirement,
  labels: readonly string[],
  elements: ReadonlyMap<string, ViewElement>,
): RowCandidate[] {
  return labels
    .filter((label) => elements.has(label))
    .map((label) => ({ label, reason: againReason(requirement, label) }));
}

/**
 * The candidate reason of a linked element *label* an `"older"` or `"second"` row offers again:
 * nothing to write only while the element holds the link at the requirement's version and by no
 * other member ({@link heldAtItsVersion}); any other member, a bare one included, is one Apply
 * confirms, named by its version when it carries one other than the requirement's.
 */
function againReason(requirement: ViewRequirement, label: string): string {
  if (heldAtItsVersion(requirement, label)) {
    return "The model's own link: nothing to write.";
  }
  const links = requirement.links.filter((each) => each.element === label);
  const moves = `moves the link to version ${requirement.version}.`;
  const version = links.find(
    (link) => link.version !== null && !atItsVersion(link, requirement),
  )?.version;
  return version === undefined || version === null
    ? `Approving it again ${moves}`
    : `Linked at version ${version}; approving it again ${moves}`;
}

/**
 * The `"second"` row: approval *own* that holds names an element the model does not link the
 * requirement to: a second link, which Apply leaves as it is (stale). It is decided again, its
 * candidates the model's linked elements ({@link againCandidates}); the approval stays on disk as
 * read until then.
 */
function secondLinkRow(
  base: RowBase,
  approval: Approval,
  own: string,
  elements: ReadonlyMap<string, ViewElement>,
): LinkRow {
  const requirement = base.requirement;
  const labels = linkedLabels(requirement);
  const names = joinNames(labels.map((label) => nameIn(elements, label)));
  return {
    ...base,
    stored: approval,
    storedHolds: true,
    proposed: UNCLEAR,
    candidates: againCandidates(requirement, labels, elements),
    reason: `linked in the model to ${names}; your approval of ${nameIn(elements, own)} is not written`,
    to: null,
    proposedBy: null,
    model: "second",
    linked: [],
  };
}

/**
 * The row the model's links *links* decide, or `null` when there is none: the requirement's, or the
 * links of the element of one row of several. An approval that
 * holds of an element the model does not link it to is a `"second"` row ({@link secondLinkRow}). A
 * link at an older version than the requirement's sends the row back to be decided, its candidates
 * those elements; otherwise the row is approved under every linked element and has nothing to
 * write, unless an approval of a linked element waits: Apply confirms that one unless the element
 * holds the link at the requirement's version alone ({@link isWritten}).
 */
function modelHeldRow(
  base: RowBase,
  approval: Approval | null,
  holds: boolean,
  elements: ReadonlyMap<string, ViewElement>,
  links: readonly ModelLink[],
): LinkRow | null {
  const requirement = base.requirement;
  const labels = [...new Set(links.map((link) => link.element))];
  const own =
    approval !== null && holds && approval.target !== null ? labelOf(approval.target) : null;
  if (labels.length === 0) {
    return null;
  }
  if (approval !== null && own !== null && !labels.includes(own)) {
    return secondLinkRow(base, approval, own, elements);
  }
  const older = links.filter((link) => olderLink(link, requirement));
  // An approval of a linked element waits for Apply's confirm, unless Apply wrote it.
  const pendingOwn = own !== null && approval?.applied !== true;
  if (pendingOwn || older.length === 0) {
    return {
      ...base,
      stored: approval,
      storedHolds: holds,
      reason: null,
      to: pendingOwn ? own : labels[0],
      proposedBy: approval?.proposedBy ?? null,
      model: "linked",
      linked: labels,
    };
  }
  const olderLabels = [...new Set(older.map((link) => link.element))];
  const names = joinNames(olderLabels.map((label) => nameIn(elements, label)));
  return {
    ...base,
    stored: approval,
    storedHolds: false,
    proposed: UNCLEAR,
    candidates: againCandidates(requirement, olderLabels, elements),
    reason: `changed since it was linked to ${names}`,
    to: null,
    proposedBy: null,
    model: "older",
    linked: [],
  };
}

/**
 * The row of *requirement*, or of its *slot* with the model's *links* of that element: every
 * proposal that holds is shown as the AI's.
 */
export function rowOf(
  requirement: ViewRequirement,
  proposal: Proposal | undefined,
  approval: Approval | undefined,
  elements: ReadonlyMap<string, ViewElement>,
  stubs: ReadonlySet<string>,
  slot: RowSlot | null = null,
  links: readonly ModelLink[] = requirement.links,
): LinkRow {
  // A proposal holds by the same rule as an approval: its fingerprint and its elements.
  const fresh = proposal !== undefined && current(proposal, requirement);
  const held =
    proposal !== undefined && proposalHolds(proposal, requirement, elements) ? proposal : undefined;
  const fromProposal = proposedRow(held);
  const base = {
    requirement,
    key: rowKey(requirement.id, slot?.label ?? null),
    slot,
    others: [],
    open: false,
    allKept: false,
    moved: false,
    model: null,
    linked: [],
    ...fromProposal,
    hasProposal: held !== undefined,
    proposedGone: fresh && held === undefined,
    changedSinceProposed: proposal !== undefined && !fresh,
    contextChanged: held !== undefined && held.context !== requirement.context,
  };
  const reason =
    approval === undefined ? null : returnedReason(approval, requirement, elements, stubs);
  const storedHolds = reason === "";
  const modelRow = modelHeldRow(base, approval ?? null, storedHolds, elements, links);
  if (modelRow !== null) {
    return modelRow;
  }
  if (approval === undefined) {
    return { ...base, reason: null, stored: null, storedHolds: false, to: null, proposedBy: null };
  }
  if (storedHolds) {
    const to = labelOf(approval.target);
    return {
      ...base,
      reason: null,
      stored: approval,
      storedHolds,
      to,
      proposedBy: approval.proposedBy,
    };
  }
  // An approval that no longer holds asks for a decision again, whatever was proposed.
  const candidates =
    fromProposal.proposed === UNCLEAR ||
    fromProposal.proposed === NOT_STARTED ||
    fromProposal.proposed === NO_ELEMENT
      ? fromProposal.candidates
      : [{ label: fromProposal.proposed, reason: held?.group?.reason ?? "" }];
  return {
    ...base,
    proposed: UNCLEAR,
    candidates,
    reason,
    stored: approval,
    storedHolds,
    to: null,
    proposedBy: null,
  };
}

/**
 * Whether *row*'s approved link is in the model already, so Apply writes nothing for it. A
 * `"linked"` row with no approval waiting ({@link waitsToWrite}) gives Apply no item at all, at
 * whatever version its links name; any other row's element must hold the link at the requirement's
 * version and by no other member ({@link heldAtItsVersion}), since Apply confirms every other
 * member, a bare one included.
 *
 * Not reached: Apply compares the element's first member naming the requirement
 * (`trace_apply.py::held_link`), and the link view carries an element's (element, version) pairs
 * as a set, without their order, so the tab cannot tell `[R, R@3]` (Apply's confirm) from
 * `[R@3, R]` (already done), current version 3. Both count here as a link to write, in the footer
 * and on Write: the side that never hides a write of Apply's. With the version's member first the
 * footer counts one link Apply does not write, and Write's preview, which shows Apply's own plan,
 * says there is nothing to write. Matching Apply in both orders needs the members' order in the
 * link view. Such a list names the requirement twice, which `validate` reports as
 * `trace.duplicate-link` (`validator/traceability.py::_duplicate_link_records`).
 */
export function isWritten(row: LinkRow): boolean {
  const to = row.to;
  if (to === null || to === NO_ELEMENT) {
    return false;
  }
  if (row.model === "linked" && !waitsToWrite(row)) {
    return true;
  }
  return heldAtItsVersion(row.requirement, to);
}

/**
 * Whether *row*'s stored approval is one Apply turns into an item for its element: it holds, names
 * the element the row is approved for and carries no `applied` mark ({@link modelHeldRow}'s
 * waiting approval).
 */
function waitsToWrite(row: LinkRow): boolean {
  const stored = row.stored;
  return (
    stored !== null &&
    row.storedHolds &&
    stored.applied !== true &&
    stored.target !== null &&
    labelOf(stored.target) === row.to
  );
}

/** The words of *no element*. */
export const NO_ELEMENT_NAME = "No element";

// --- A requirement's links --------------------------------------------------------------

/**
 * The key of a row: requirement *id*'s own for a requirement of one row (*slot* `null`), so every
 * message of such a row names the id; the id and the slot's label apart by a line break, which no id
 * and no label holds, for each row of a requirement of several.
 */
export function rowKey(id: string, slot: string | null): string {
  return slot === null ? id : `${id}\n${slot}`;
}

/** `str.casefold()`'s approximation: upper then lower folds `ß` to `ss` as casefold does. */
function fold(value: string): string {
  return value.toUpperCase().toLowerCase();
}

/** The requirement id order of the store's writer: case-folded first, then exact. */
export function idOrder(left: string, right: string): number {
  return codePointOrder(fold(left), fold(right)) || codePointOrder(left, right);
}

/** The group kinds, in the order ties between groups are broken (`trace_address.py`'s). */
const GROUP_KIND_ORDER = [
  "swc",
  "composition",
  "interface",
  "task",
  "partition",
  "core",
  "processor",
  "memory",
];

/** A component's members, in the order ties between its rows are broken. */
const MEMBER_RANK: Readonly<Record<string, number>> = { swc: 0, port: 1, runnable: 2 };

/** The target address order (`trace_address.py::address_order_key`): the group, the member, the name. */
export function addressOrder(left: LinkAddress, right: LinkAddress): number {
  const group = (address: LinkAddress) =>
    address.owner === null ? [address.kind, address.name] : ["swc", address.owner];
  const [leftKind, leftGroup] = group(left);
  const [rightKind, rightGroup] = group(right);
  return (
    GROUP_KIND_ORDER.indexOf(leftKind) - GROUP_KIND_ORDER.indexOf(rightKind) ||
    idOrder(leftGroup, rightGroup) ||
    (MEMBER_RANK[left.kind] ?? 0) - (MEMBER_RANK[right.kind] ?? 0) ||
    idOrder(left.name, right.name)
  );
}

/**
 * The address of element *label*: the link view's, or, for one it does not list (an external stub
 * a model link names), read from the label: a port's or a runnable's owner before its first `.`.
 */
function addressOfLabel(label: string, elements: ReadonlyMap<string, ViewElement>): LinkAddress {
  const known = elements.get(label)?.address;
  if (known !== undefined) {
    return known;
  }
  const kind = label.slice(0, label.indexOf(":"));
  const name = label.slice(label.indexOf(":") + 1);
  if (kind !== "port" && kind !== "runnable") {
    return { kind, owner: null, name };
  }
  return { kind, owner: name.slice(0, name.indexOf(".")), name: name.slice(name.indexOf(".") + 1) };
}

/** What a document's store holds of one requirement: its proposals and its approvals. */
export interface RequirementEntries {
  readonly proposals: readonly Proposal[];
  readonly approvals: readonly Approval[];
}

/**
 * One requirement's links as {@link requirementSlots} decides them, each list of labels in the
 * address order: `requirement_links.py::RequirementSlots`.
 */
export interface RequirementSlots {
  /** The elements of its group proposals that hold, *no element* excepted. */
  readonly ai: readonly string[];
  /** One row decided as a whole; its `slots` are empty. */
  readonly whole: boolean;
  /** A slot per link: each of `ai`, each approval's ({@link slotIn}) and each `own` model link. */
  readonly slots: readonly string[];
  /** The model links that are the requirement's own. */
  readonly own: readonly string[];
  /** The other model links, which keep every approval of it from being written. */
  readonly blocking: readonly string[];
}

/**
 * Whether *proposal* reads *requirement* as the link view does and names only elements it lists
 * that the AI may propose ({@link proposable}).
 */
function proposalHolds(
  proposal: Proposal,
  requirement: ViewRequirement,
  elements: ReadonlyMap<string, ViewElement>,
): boolean {
  return (
    current(proposal, requirement) &&
    proposalLabels(proposal).every((label) => proposable(label, elements))
  );
}

/**
 * The link *approval* decides among a requirement whose AI elements are *ai*: its `instead` when
 * that names one of them, else its target; `null` for no element. An `instead` of an element the AI
 * no longer proposes counts as none, so one link is never two slots.
 */
export function slotIn(approval: Approval, ai: readonly string[]): string | null {
  const instead = approval.instead === undefined ? null : labelOf(approval.instead);
  if (instead !== null && ai.includes(instead)) {
    return instead;
  }
  return approval.target === null ? null : labelOf(approval.target);
}

/**
 * What *requirement*'s links are, from its store *entries* and the model's links: whole or a slot
 * per link, and which model links are its own; `requirement_links.py::requirement_slots`, held to
 * it by the shared vector `fixtures/linking/several/`.
 *
 * It is whole when its one approval, without an `instead` naming an element of `ai`, is of an
 * element not in `ai` (*no element* included), or when a model link is not its own. A model link of element E is its own when no approval names E as `instead` and either
 * an approval's target is E, or E is in `ai` while `ai` holds two elements or more and the
 * requirement is not whole by its one approval. The element an approval moves a link of `ai` to is
 * that link's, never a slot of its own.
 */
export function requirementSlots(
  requirement: ViewRequirement,
  entries: RequirementEntries,
  elements: ReadonlyMap<string, ViewElement>,
): RequirementSlots {
  const order = (labels: Iterable<string>) =>
    [...new Set(labels)].sort((left, right) =>
      addressOrder(addressOfLabel(left, elements), addressOfLabel(right, elements)),
    );
  const ai = order(
    entries.proposals.flatMap((proposal) =>
      proposal.group?.target !== undefined &&
      proposal.group.target !== null &&
      proposalHolds(proposal, requirement, elements)
        ? [labelOf(proposal.group.target)]
        : [],
    ),
  );
  const approvals = entries.approvals;
  const only = approvals.length === 1 ? approvals[0] : undefined;
  const onlySlot = only === undefined ? null : slotIn(only, ai);
  const byOne =
    only !== undefined &&
    (only.instead === undefined || !ai.includes(labelOf(only.instead))) &&
    (onlySlot === null || !ai.includes(onlySlot));
  const away = new Set(approvals.flatMap((each) => (each.instead ? [labelOf(each.instead)] : [])));
  const targets = new Set(approvals.map((each) => labelOf(each.target)));
  const links = order(requirement.links.map((link) => link.element));
  const own = links.filter(
    (link) =>
      !away.has(link) && (targets.has(link) || (ai.includes(link) && ai.length > 1 && !byOne)),
  );
  const blocking = links.filter((link) => !own.includes(link));
  if (byOne || blocking.length > 0) {
    return { ai, whole: true, slots: [], own, blocking };
  }
  // The element a link of `ai` was moved to is that link's, never a slot of its own.
  const movedTo = new Set(
    approvals.flatMap((each) =>
      each.target !== null && slotIn(each, ai) !== labelOf(each.target)
        ? [labelOf(each.target)]
        : [],
    ),
  );
  const decided = approvals.flatMap((each) => slotIn(each, ai) ?? []);
  const every = [...ai, ...decided, ...own].filter((label) => !movedTo.has(label));
  return { ai, whole: false, slots: order(every), own, blocking };
}

/**
 * The rows of *requirement* from its store *entries*, the link view's *elements* and its external
 * *stubs*: one row ({@link rowOf}) when it is whole or has fewer than two slots, as a requirement of
 * one element always was; else one row per slot, in the address order, each decided by the approval
 * of its slot, with the model's links of its element and of the element it was moved to, and the
 * AI's group of it. Nothing stored is
 * dropped: an approval no row decides is kept as read on the first row ({@link LinkRow.others}).
 * A requirement of several proposals of which one no longer holds is proposed again as a whole, as
 * `propose_links` queues it, so none of its rows counts as the AI's proposal that holds.
 */
export function requirementRows(
  requirement: ViewRequirement,
  entries: RequirementEntries,
  elements: ReadonlyMap<string, ViewElement>,
  stubs: ReadonlySet<string>,
): LinkRow[] {
  const slots = requirementSlots(requirement, entries, elements);
  const holds = (proposal: Proposal) => proposalHolds(proposal, requirement, elements);
  const slotOf = (approval: Approval) => slotIn(approval, slots.ai);
  let rows: LinkRow[];
  if (slots.whole || slots.slots.length < 2) {
    const proposal = entries.proposals.find(holds) ?? entries.proposals[0];
    const one = slots.slots[0];
    const approval = slots.whole
      ? entries.approvals[0]
      : entries.approvals.find((each) => one !== undefined && slotOf(each) === one);
    rows = [rowOf(requirement, proposal, approval, elements, stubs)];
  } else {
    rows = slots.slots.map((label) => {
      const proposal = entries.proposals.find(
        (each) => each.group?.target != null && labelOf(each.group.target) === label,
      );
      const approval = entries.approvals.find((each) => slotOf(each) === label);
      // A link moved to another element is held in the model by that element.
      const links = slotLinks(requirement, label, approval);
      const slot = { label, ai: slots.ai.includes(label) };
      return rowOf(requirement, proposal, approval, elements, stubs, slot, links);
    });
  }
  const others = entries.approvals.filter((each) => !rows.some((row) => row.stored === each));
  // One proposal of several that no longer holds puts the whole requirement back in the queue.
  const again = entries.proposals.length > 1 && !entries.proposals.every(holds);
  const gone = again && entries.proposals.every((each) => current(each, requirement));
  return rows.map((row, index) => ({
    ...row,
    others: index === 0 ? others : [],
    hasProposal: row.hasProposal && !again,
    proposedGone: row.proposedGone || gone,
  }));
}

/** Whether *row*, a row of a requirement of several, has its link taken away: *Remove link*. */
export function linkRemoved(row: LinkRow): boolean {
  return row.slot !== null && row.to === NO_ELEMENT;
}
