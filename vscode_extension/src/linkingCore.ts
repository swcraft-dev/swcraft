// Pure logic of the *Link Requirements* tab: the link view `swcraft links view --format json`
// prints and the links store's two files per document, read into one state; every transition of
// the accepted mock-up (approve a group, put, put back, change, decide later, undo, expand) with
// its counts; each document's next step; a row's main text and filled fields; the marked words.
// How a requirement becomes a row is `linkingRows.ts`'s, re-exported here.
//
// No `vscode` import: it runs under plain `node --test`. The core judges nothing: a proposal is
// the AI's, an approval the person's, and a link exists only once `swcraft links apply` has
// written it into the model.

import { canonicalJsonText, codePointOrder } from "./canonicalJson";
import {
  addressOrder,
  heldLabels,
  idOrder,
  isWritten,
  joinNames,
  type LinkRow,
  labelOf,
  linkedLabels,
  linkRemoved,
  NO_ELEMENT,
  NOT_STARTED,
  nameIn,
  requirementRows,
  UNCLEAR,
} from "./linkingRows";
import {
  elementTopics,
  elementView,
  forgetSplit,
  isTopic,
  type ListTopic,
  sortByTopic,
  topicName,
  topicOfView,
  topicPlace,
} from "./linkingTopics";

export {
  addressOrder,
  idOrder,
  isWritten,
  type LinkRow,
  labelOf,
  linkRemoved,
  NEVER_LINKED,
  NO_ELEMENT,
  NO_ELEMENT_NAME,
  NOT_STARTED,
  proposable,
  proposalLabels,
  type RequirementEntries,
  type RowSlot,
  requirementRows,
  requirementSlots,
  rowKey,
  UNCLEAR,
} from "./linkingRows";

// --- The link view ------------------------------------------------------------------

/** The link view's `kind` and `schemaVersion`. */
export const LINK_VIEW_KIND = "link-view";
export const LINK_VIEW_SCHEMA_VERSION = 1;

/** An element's address: `owner` names the component of a port or a runnable, `null` otherwise. */
export interface LinkAddress {
  kind: string;
  owner: string | null;
  name: string;
}

/** One `satisfies` member of the model naming a requirement: the element's label and the version. */
export interface ModelLink {
  element: string;
  version: number | null;
}

/** A value the requirements team's field holds: a scalar or a list of scalars. */
export type KeptValue = string | number | boolean | (string | number | boolean)[];

/** One field the import kept under the team's own name (`delivered`): its name and its value. */
export interface KeptField {
  name: string;
  value: KeptValue;
}

/** A requirement of the link view; the filled fields are absent when empty. */
export interface ViewRequirement {
  id: string;
  title: string;
  description: string;
  version: number;
  fingerprint: string;
  /**
   * The digest of what a part hands the AI beside the text (`requirement_links.py::context_fingerprint`):
   * a proposal made for another is proposed again unless approved. The tab compares it, never computes it.
   */
  context: string;
  links: ModelLink[];
  document?: string;
  asil?: string;
  derived_from?: string[];
  revision?: string;
  /** The kept fields in the link view's order: the team's type, the context fields, then the status fields. */
  delivered?: KeptField[];
}

/** An element that can carry `satisfies`; a component names its ports and runnables. */
export interface ViewElement {
  address: LinkAddress;
  kind: string;
  label: string;
  fullName: string;
  description: string;
  ports?: string[];
  runnables?: string[];
}

/** A document of the link view: its store stem, its value (`null`: none) and its counts. */
export interface ViewDocument {
  stem: string;
  document: string | null;
  counts: Record<string, number>;
}

/** `swcraft links view --format json`'s document. */
export interface LinkView {
  kind: typeof LINK_VIEW_KIND;
  schemaVersion: typeof LINK_VIEW_SCHEMA_VERSION;
  documents: ViewDocument[];
  requirements: ViewRequirement[];
  elements: ViewElement[];
  problems: string[];
}

/** A file the tab reads that does not hold what it must: one sentence naming the file. */
export class LinkingReadError extends Error {}

type Json = Record<string, unknown>;

function isRecord(value: unknown): value is Json {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

function expect(condition: boolean, file: string, where: string): asserts condition {
  if (!condition) {
    throw new LinkingReadError(`${file}: ${where} is not what this version of SWCraft reads`);
  }
}

function closedKeys(
  value: unknown,
  file: string,
  where: string,
  required: readonly string[],
  optional: readonly string[] = [],
): asserts value is Json {
  expect(isRecord(value), file, where);
  for (const key of required) {
    expect(Object.hasOwn(value, key), file, `${where} (no '${key}')`);
  }
  for (const key of Object.keys(value)) {
    expect(required.includes(key) || optional.includes(key), file, `${where} ('${key}')`);
  }
}

/** Where a store file's reader names the whole file. */
const STORE_TOP = "the document";

/**
 * {@link closedKeys} for an object of a store file at the place *where* (`proposals/0`, or
 * {@link STORE_TOP}): a key the format does not hold is named at its own place, `proposals/0/note`,
 * as Python's reader names it.
 */
function storeKeys(
  value: unknown,
  file: string,
  where: string,
  required: readonly string[],
  optional: readonly string[] = [],
): asserts value is Json {
  expect(isRecord(value), file, where);
  const prefix = where === STORE_TOP ? "" : `${where}/`;
  for (const key of Object.keys(value)) {
    const known = required.includes(key) || optional.includes(key);
    expect(known, file, `${prefix}${key} (not a key of the format)`);
  }
  for (const key of required) {
    expect(Object.hasOwn(value, key), file, `${where} (no '${key}')`);
  }
}

function isText(value: unknown): value is string {
  return typeof value === "string" && value.length > 0;
}

/**
 * Whether *value* is a version: a safe integer of at least 1. Python reads and prints a version of
 * any size, and `JSON.parse` rounds one beyond 2^53 to a neighbour; the link view's requirement
 * version is what an approval is written with, so the link view and both store files refuse such
 * a version alike and the tab never writes one its own reader would refuse.
 */
function isVersion(value: unknown): value is number {
  return Number.isSafeInteger(value) && (value as number) >= 1;
}

function isCount(value: unknown): value is number {
  return Number.isSafeInteger(value) && (value as number) >= 0;
}

function isStrings(value: unknown): value is string[] {
  return Array.isArray(value) && value.every((item) => typeof item === "string");
}

const DIGEST = /^sha256:[0-9a-f]{64}$/;

function isDigest(value: unknown): value is string {
  return typeof value === "string" && DIGEST.test(value);
}

/** Whether an element of *kind* is owned by a component, which its address names: a port or a runnable. */
function isOwnedKind(kind: unknown): boolean {
  return kind === "port" || kind === "runnable";
}

function checkAddress(value: unknown, file: string, where: string): asserts value is LinkAddress {
  closedKeys(value, file, where, ["kind", "owner", "name"]);
  const owned = isOwnedKind(value.kind);
  expect(isText(value.kind) && isText(value.name), file, where);
  expect(owned ? isText(value.owner) : value.owner === null, file, where);
}

const VIEW_FILE = "the link view";

function checkViewRequirement(value: unknown, where: string): asserts value is ViewRequirement {
  closedKeys(
    value,
    VIEW_FILE,
    where,
    ["id", "title", "description", "version", "fingerprint", "context", "links"],
    ["document", "asil", "derived_from", "revision", "delivered"],
  );
  expect(isText(value.id) && typeof value.title === "string", VIEW_FILE, where);
  expect(typeof value.description === "string" && isVersion(value.version), VIEW_FILE, where);
  expect(isDigest(value.fingerprint) && isDigest(value.context), VIEW_FILE, where);
  expect(Array.isArray(value.links), VIEW_FILE, where);
  for (const link of value.links) {
    closedKeys(link, VIEW_FILE, `${where}'s link`, ["element", "version"]);
    expect(isText(link.element), VIEW_FILE, `${where}'s link`);
    expect(link.version === null || isVersion(link.version), VIEW_FILE, `${where}'s link`);
  }
  for (const key of ["document", "asil", "revision"]) {
    expect(value[key] === undefined || typeof value[key] === "string", VIEW_FILE, where);
  }
  expect(value.derived_from === undefined || isStrings(value.derived_from), VIEW_FILE, where);
  expect(value.delivered === undefined || Array.isArray(value.delivered), VIEW_FILE, where);
  for (const field of value.delivered ?? []) {
    closedKeys(field, VIEW_FILE, `${where}'s kept field`, ["name", "value"]);
    expect(isText(field.name) && isKeptValue(field.value), VIEW_FILE, `${where}'s kept field`);
  }
}

function isKeptScalar(value: unknown): boolean {
  return (
    typeof value === "string" ||
    typeof value === "boolean" ||
    (typeof value === "number" && Number.isFinite(value))
  );
}

function isKeptValue(value: unknown): value is KeptValue {
  return isKeptScalar(value) || (Array.isArray(value) && value.every(isKeptScalar));
}

function checkViewElement(value: unknown, where: string): asserts value is ViewElement {
  closedKeys(
    value,
    VIEW_FILE,
    where,
    ["address", "kind", "label", "fullName", "description"],
    ["ports", "runnables"],
  );
  checkAddress(value.address, VIEW_FILE, where);
  expect(isText(value.label) && isText(value.fullName), VIEW_FILE, where);
  expect(
    value.kind === value.address.kind && typeof value.description === "string",
    VIEW_FILE,
    where,
  );
  expect(value.ports === undefined || isStrings(value.ports), VIEW_FILE, where);
  expect(value.runnables === undefined || isStrings(value.runnables), VIEW_FILE, where);
}

/** Parse `swcraft links view --format json`'s output, or throw a {@link LinkingReadError}. */
export function parseLinkView(text: string): LinkView {
  const value = parseJsonObject(text, VIEW_FILE);
  closedKeys(value, VIEW_FILE, "the document", [
    "kind",
    "schemaVersion",
    "documents",
    "requirements",
    "elements",
    "problems",
  ]);
  expect(value.kind === LINK_VIEW_KIND, VIEW_FILE, "its kind");
  expect(value.schemaVersion === LINK_VIEW_SCHEMA_VERSION, VIEW_FILE, "its schemaVersion");
  const { documents, requirements, elements, problems } = value;
  expect(Array.isArray(documents) && Array.isArray(requirements), VIEW_FILE, "the document");
  expect(Array.isArray(elements) && isStrings(problems), VIEW_FILE, "the document");
  for (const [index, document] of documents.entries()) {
    const where = `documents/${index}`;
    closedKeys(document, VIEW_FILE, where, ["stem", "document", "counts"]);
    expect(isText(document.stem) && isRecord(document.counts), VIEW_FILE, where);
    expect(Object.values(document.counts).every(isCount), VIEW_FILE, `${where}'s counts`);
    expect(document.document === null || isText(document.document), VIEW_FILE, where);
  }
  requirements.forEach((requirement, index) => {
    checkViewRequirement(requirement, `requirements/${index}`);
  });
  elements.forEach((element, index) => {
    checkViewElement(element, `elements/${index}`);
  });
  return value as unknown as LinkView;
}

// --- The store's two files ----------------------------------------------------------

/** The store's folder beside `swcraft.yaml`, as the link view's sentences name its files. */
export const LINKS_STORE_DIRECTORY = "requirement-links";

/** *text* as a regular expression's literal. */
function literal(text: string): string {
  return text.replace(/[.*+?^${}()|[\]\\/-]/g, "\\$&");
}

/** The store's files of one document: `<stem>.proposals.json` and `<stem>.approvals.json`. */
export const PROPOSALS_SUFFIX = ".proposals.json";
export const APPROVALS_SUFFIX = ".approvals.json";
export const PROPOSALS_KIND = "requirement-link-proposals";
export const APPROVALS_KIND = "requirement-link-approvals";
/** The `formatVersion` of both store files. */
export const STORE_FORMAT_VERSION = 1;

/** A proposal's group: its element (`null`: no element), why, and the topic it was handed in under. */
export interface ProposalGroup {
  target: LinkAddress | null;
  reason: string;
  topic?: string;
}

/** One element an unclear proposal names, and why. */
export interface ProposalCandidate {
  target: LinkAddress;
  reason: string;
}

/** The AI's proposal for one requirement: a group, or two or three candidates. */
export interface Proposal {
  requirement: string;
  version: number;
  fingerprint: string;
  /** The context fingerprint its part was issued with; absent: made for none known. */
  context?: string;
  by: "ai";
  group?: ProposalGroup;
  unclear?: ProposalCandidate[];
}

/** A part the AI handed in: its token, its requirements, the client and the model it says it runs. */
export interface HandedPart {
  token: string;
  requirements: string[];
  /** The client as the MCP handshake named it; `null` when it named none. */
  client: string | null;
  /** The agent's own statement of the model it runs on. */
  model: string;
}

/** A requirement of the open part, at the version and fingerprint it was issued with. */
export interface IssuedRequirement {
  requirement: string;
  version: number;
  fingerprint: string;
  context?: string;
}

/** The part handed out and not yet handed in. */
export interface OpenPart {
  token: string;
  requirements: IssuedRequirement[];
}

/** `<stem>.proposals.json`, `formatVersion` 1. */
export interface ProposalsFile {
  kind: typeof PROPOSALS_KIND;
  formatVersion: typeof STORE_FORMAT_VERSION;
  document: string | null;
  proposals: Proposal[];
  parts: HandedPart[];
  openPart: OpenPart | null;
}

/** The longest statement of its model an agent may hand in, in characters (`MODEL_STATEMENT_LENGTH`). */
export const MODEL_STATEMENT_LENGTH = 100;

/** Who proposed an approved element: the AI, or the person. */
export type ProposedBy = "ai" | "person";

/** A person's approval of one link of a requirement: its element (`null`: no element), with Apply's marks. */
export interface Approval {
  requirement: string;
  version: number;
  fingerprint: string;
  target: LinkAddress | null;
  proposedBy: ProposedBy;
  /**
   * The AI's element the approval decides against: with a `target` it moves that link there, with
   * `target` `null` it takes only that link away.
   */
  instead?: LinkAddress;
  applied?: true;
  stale?: string;
}

/** `<stem>.approvals.json`, `formatVersion` 1. */
export interface ApprovalsFile {
  kind: typeof APPROVALS_KIND;
  formatVersion: typeof STORE_FORMAT_VERSION;
  document: string | null;
  approvals: Approval[];
}

function parseJsonObject(text: string, file: string): Json {
  let value: unknown;
  try {
    value = JSON.parse(text);
  } catch {
    throw new LinkingReadError(`${file}: not JSON`);
  }
  expect(isRecord(value), file, "the document");
  return value;
}

function checkEntry(entry: Json, file: string, where: string): void {
  expect(isText(entry.requirement) && isVersion(entry.version), file, where);
  expect(isDigest(entry.fingerprint), file, where);
  expect(entry.context === undefined || isDigest(entry.context), file, where);
}

function checkOnce(identifiers: readonly string[], file: string, slot: string): void {
  const seen = new Set<string>();
  identifiers.forEach((identifier, index) => {
    expect(!seen.has(identifier), file, `${slot}/${index} (a second entry of '${identifier}')`);
    seen.add(identifier);
  });
}

function checkProposal(value: unknown, file: string, where: string): asserts value is Proposal {
  storeKeys(
    value,
    file,
    where,
    ["requirement", "version", "fingerprint", "by"],
    ["context", "group", "unclear"],
  );
  checkEntry(value, file, where);
  expect(value.by === "ai", file, where);
  expect((value.group === undefined) !== (value.unclear === undefined), file, where);
  if (value.group !== undefined) {
    storeKeys(value.group, file, `${where}/group`, ["target", "reason"], ["topic"]);
    if (value.group.target !== null) {
      checkAddress(value.group.target, file, `${where}/group`);
    }
    expect(isText(value.group.reason), file, `${where}/group`);
    expect(value.group.topic === undefined || isTopic(value.group.topic), file, `${where}/group`);
    return;
  }
  const candidates = value.unclear;
  expect(Array.isArray(candidates), file, `${where}/unclear`);
  expect(candidates.length >= 2 && candidates.length <= 3, file, `${where}/unclear`);
  const named = new Set<string>();
  for (const candidate of candidates) {
    closedKeys(candidate, file, `${where}/unclear`, ["target", "reason"]);
    checkAddress(candidate.target, file, `${where}/unclear`);
    expect(isText(candidate.reason), file, `${where}/unclear`);
    const label = labelOf(candidate.target);
    expect(!named.has(label), file, `${where}/unclear`);
    named.add(label);
  }
}

const TOKEN = /^[0-9a-f]{32}$/;

function isToken(value: unknown): value is string {
  return typeof value === "string" && TOKEN.test(value);
}

/** A client as the store holds it: a name, or `null` when the handshake named none. */
function isClient(value: unknown): boolean {
  return value === null || isText(value);
}

function checkPart(value: unknown, file: string, where: string): asserts value is HandedPart {
  storeKeys(value, file, where, ["token", "requirements", "client", "model"]);
  expect(isToken(value.token) && isClient(value.client), file, where);
  const requirements = value.requirements;
  expect(Array.isArray(requirements) && requirements.length > 0, file, where);
  expect(requirements.every(isText), file, where);
  const model = value.model;
  // Python counts code points, as the spread does.
  const length = typeof model === "string" ? [...model].length : 0;
  expect(length >= 1 && length <= MODEL_STATEMENT_LENGTH, file, `${where} (its model)`);
}

function checkOpenPart(value: unknown, file: string): asserts value is OpenPart {
  const where = "openPart";
  storeKeys(value, file, where, ["token", "requirements"]);
  expect(isToken(value.token), file, where);
  const { requirements } = value;
  expect(Array.isArray(requirements) && requirements.length > 0, file, where);
  for (const entry of requirements) {
    closedKeys(
      entry,
      file,
      `${where}/requirements`,
      ["requirement", "version", "fingerprint"],
      ["context"],
    );
    checkEntry(entry, file, `${where}/requirements`);
  }
}

/**
 * Refuse a token naming two parts, the handed ones and the open one, and an open part holding a
 * requirement twice.
 */
function checkPartsOnce(
  parts: readonly HandedPart[],
  openPart: OpenPart | null,
  file: string,
): void {
  const tokens: [string, string][] = parts.map((part, index) => [
    `parts/${index}/token`,
    part.token,
  ]);
  if (openPart !== null) {
    tokens.push(["openPart/token", openPart.token]);
  }
  const seen = new Set<string>();
  for (const [where, token] of tokens) {
    expect(!seen.has(token), file, `${where} (a second part of the token '${token}')`);
    seen.add(token);
  }
  if (openPart !== null) {
    checkOnce(
      openPart.requirements.map((entry) => entry.requirement),
      file,
      "openPart/requirements",
    );
  }
}

/** An address as one value, for a comparison of two. */
export function addressKey(address: LinkAddress): string {
  return JSON.stringify([address.kind, address.owner, address.name]);
}

/** The slots every proposal of one requirement shares: they come from one part. */
const PART_SLOTS = ["version", "fingerprint", "context"] as const;

/**
 * Refuse a requirement's proposals unless each is a group of another element, all from one part,
 * at the places Python's reader names (`requirement_links.py::_refuse_mixed_proposals`).
 */
function checkProposalGroups(proposals: readonly Proposal[], file: string): void {
  const first = new Map<string, number>();
  const named = new Map<string, number>();
  proposals.forEach((proposal, index) => {
    const { requirement, group } = proposal;
    const earlier = first.get(requirement);
    if (earlier === undefined) {
      first.set(requirement, index);
    } else {
      const other = proposals[earlier];
      const elsewhere = `'${requirement}' is proposed at proposals/${earlier} too`;
      const slot = group === undefined ? "unclear" : "group";
      expect(
        group !== undefined && other.group !== undefined,
        file,
        `proposals/${index}/${slot} (${elsewhere}: an unclear proposal stands alone)`,
      );
      expect(
        group.target !== null && other.group.target !== null,
        file,
        `proposals/${index}/group/target (${elsewhere}: a proposal of no element stands alone)`,
      );
      for (const part of PART_SLOTS) {
        expect(
          proposal[part] === other[part],
          file,
          `proposals/${index}/${part} (${elsewhere}, with another ${part})`,
        );
      }
    }
    if (group?.target !== undefined && group.target !== null) {
      const key = JSON.stringify([requirement, addressKey(group.target)]);
      const seen = named.get(key);
      expect(
        seen === undefined,
        file,
        `proposals/${index}/group/target (this element is proposals/${seen}/group/target already)`,
      );
      named.set(key, index);
    }
  });
}

/**
 * Parse a proposals file's text, or throw a {@link LinkingReadError} naming *file*. Every field is
 * checked as Python's reader checks it, those the tab never reads too: an agent's part is read
 * from this file alone, without the link view, so until the next link view this reader's verdict is
 * the only one. So are the rules across entries: a requirement's several proposals each a group of
 * another element from one part ({@link checkProposalGroups}), one token per part, one requirement
 * per open part and an unclear proposal's elements distinct.
 */
export function parseProposals(text: string, file: string): ProposalsFile {
  const value = parseJsonObject(text, file);
  storeKeys(value, file, STORE_TOP, [
    "kind",
    "formatVersion",
    "document",
    "proposals",
    "parts",
    "openPart",
  ]);
  expect(
    value.kind === PROPOSALS_KIND && value.formatVersion === STORE_FORMAT_VERSION,
    file,
    "its kind",
  );
  expect(value.document === null || isText(value.document), file, "its document");
  const { parts } = value;
  expect(Array.isArray(parts), file, "parts");
  parts.forEach((part, index) => {
    checkPart(part, file, `parts/${index}`);
  });
  if (value.openPart !== null) {
    checkOpenPart(value.openPart, file);
  }
  checkPartsOnce(parts as HandedPart[], value.openPart as OpenPart | null, file);
  const proposals = value.proposals;
  expect(Array.isArray(proposals), file, "proposals");
  proposals.forEach((proposal, index) => {
    checkProposal(proposal, file, `proposals/${index}`);
  });
  checkProposalGroups(proposals as Proposal[], file);
  return value as unknown as ProposalsFile;
}

function checkApproval(value: unknown, file: string, where: string): asserts value is Approval {
  storeKeys(
    value,
    file,
    where,
    ["requirement", "version", "fingerprint", "target", "proposedBy"],
    ["instead", "applied", "stale"],
  );
  checkEntry(value, file, where);
  if (value.target !== null) {
    checkAddress(value.target, file, where);
  }
  if (value.instead !== undefined) {
    checkAddress(value.instead, file, `${where}/instead`);
  }
  expect(value.proposedBy === "ai" || value.proposedBy === "person", file, where);
  expect(value.applied === undefined || value.applied === true, file, where);
  expect(value.stale === undefined || isText(value.stale), file, where);
  expect(value.applied === undefined || value.stale === undefined, file, where);
  const marked = value.applied !== undefined || value.stale !== undefined;
  expect(value.target !== null || !marked, file, where);
}

/** The link *approval* decides: its `instead` when given, else its `target`. */
export function approvalSlot(approval: Approval): LinkAddress | null {
  return approval.instead ?? approval.target;
}

/**
 * Refuse two approvals of one link or one element of a requirement, an approval of no element
 * without `instead` beside another and an `instead` naming the target, at the places Python's
 * reader names (`requirement_links.py::_refuse_mixed_approvals`).
 */
function checkApprovalLinks(approvals: readonly Approval[], file: string): void {
  const first = new Map<string, number>();
  const whole = new Map<string, number>();
  const decided = new Map<string, number>();
  const approved = new Map<string, number>();
  approvals.forEach((approval, index) => {
    const { requirement, instead, target } = approval;
    const at = `approvals/${index}`;
    expect(
      instead === undefined || target === null || addressKey(instead) !== addressKey(target),
      file,
      `${at}/instead (it names the target)`,
    );
    const slot = approvalSlot(approval);
    const earlier = whole.get(requirement) ?? (slot === null ? first.get(requirement) : undefined);
    expect(
      earlier === undefined,
      file,
      `${at}/${slot === null ? "target" : "requirement"} ('${requirement}' is approved at approvals/${earlier} too: an approval of no element without 'instead' stands alone)`,
    );
    if (!first.has(requirement)) {
      first.set(requirement, index);
    }
    if (slot === null) {
      whole.set(requirement, index);
      return;
    }
    const link = JSON.stringify([requirement, addressKey(slot)]);
    const twice = decided.get(link);
    expect(
      twice === undefined,
      file,
      `${at}/${instead === undefined ? "target" : "instead"} (this link is decided at approvals/${twice} already)`,
    );
    decided.set(link, index);
    if (target !== null) {
      const element = JSON.stringify([requirement, addressKey(target)]);
      const again = approved.get(element);
      expect(
        again === undefined,
        file,
        `${at}/target (this element is approved at approvals/${again} already)`,
      );
      approved.set(element, index);
    }
  });
}

/** Parse an approvals file's text, or throw a {@link LinkingReadError} naming *file*. */
export function parseApprovals(text: string, file: string): ApprovalsFile {
  const value = parseJsonObject(text, file);
  storeKeys(value, file, STORE_TOP, ["kind", "formatVersion", "document", "approvals"]);
  expect(
    value.kind === APPROVALS_KIND && value.formatVersion === STORE_FORMAT_VERSION,
    file,
    "its kind",
  );
  expect(value.document === null || isText(value.document), file, "its document");
  const approvals = value.approvals;
  expect(Array.isArray(approvals), file, "approvals");
  approvals.forEach((approval, index) => {
    checkApproval(approval, file, `approvals/${index}`);
  });
  checkApprovalLinks(approvals as Approval[], file);
  return value as unknown as ApprovalsFile;
}

// --- The state ----------------------------------------------------------------------

/** The view key of a document whose every requirement is approved. */
export const END = "?end";
/** The prefix of an approved element's view key. */
export const APPROVED_PREFIX = "=";
/** How many rows a list renders at once; *Show the next 500* renders as many more. */
export const SHOWN_STEP = 500;

/** A document's counts, kept by every action. */
export interface DocumentCounts {
  all: number;
  approved: number;
  ready: number;
  unclear: number;
  notStarted: number;
  /** Approved links not yet in the model: what *Write N approved to the model…* counts. */
  pending: number;
}

/** One document of the tab. */
export interface LinkDocument {
  readonly stem: string;
  readonly document: string | null;
  readonly name: string;
  readonly rows: LinkRow[];
  /** Its rows by key ({@link rowKey}). */
  readonly byId: ReadonlyMap<string, LinkRow>;
  /** Its rows by requirement id, a requirement's in the address order of their links ({@link rowsOf}). */
  readonly byRequirement: ReadonlyMap<string, readonly LinkRow[]>;
  /** Its proposals file's entries by requirement id, as read; none when it was not read. */
  readonly proposalsOf: ReadonlyMap<string, readonly Proposal[]>;
  /** The elements the link view's sentences name external stubs. */
  readonly stubs: ReadonlySet<string>;
  readonly counts: DocumentCounts;
  /** The link view's and the reader's sentences about this document's files. */
  readonly lines: readonly string[];
  /** Those of {@link lines} that name a file as a whole, not one entry of it: the documents table's. */
  readonly fileLines: readonly string[];
  /** `false` when its approvals file could not be read: it is never written, and no action changes it. */
  readonly writable: boolean;
  /** Approvals of requirements this document no longer holds, kept as read. */
  readonly foreign: readonly Approval[];
  /** What its proposals file says of the AI agent; `null` when it holds no part. */
  readonly agent: AgentRecord | null;
  /** Whether an action changed its rows since its approvals file was last read or written. */
  unsaved: boolean;
}

/** What the store holds of one document, as the reader read it. */
export interface StoredDocument {
  proposals: ProposalsFile | null;
  approvals: ApprovalsFile | null;
  /** One sentence per file that could not be read. */
  lines: string[];
  /** `false` when the approvals file could not be read. */
  writable: boolean;
  /** The proposals file's own modification time in milliseconds; absent or `null` when unknown. */
  proposalsSavedAt?: number | null;
}

/** What the proposals file says of the AI agent that proposes for one document. */
export interface AgentRecord {
  /** The parts handed in. */
  parts: number;
  /** Whether a part is handed out and not yet handed in. */
  open: boolean;
  /** The last part's client, as the MCP handshake named it; `null` when it named none. */
  client: string | null;
  /** The last part's statement of the agent's model; `null` before any part. */
  model: string | null;
  /** The proposals file's modification time in milliseconds; `null` when unknown. */
  savedAt: number | null;
}

/** A row as an undo step holds it: by key, with the approval it was read with and what the person made of it. */
interface RowSnapshot {
  key: string;
  requirement: string;
  stored: Approval | null;
  to: string | null;
  moved: boolean;
  proposedBy: ProposedBy | null;
}

interface UndoEntry {
  /** The index of the document the action changed, open when it was made. */
  docIndex: number;
  view: string;
  /** Every row of each requirement the action changed. */
  rows: RowSnapshot[];
  /** Each of those requirements' approvals as the state held them: its rows are built again from them. */
  approvals: Map<string, Approval[]>;
}

/** The tab's whole state; the transitions below change it in place. */
export interface LinkingState {
  readonly docs: LinkDocument[];
  readonly elements: ReadonlyMap<string, ViewElement>;
  /** *Another element…*'s list: every element of the link view by full name in code point order. */
  readonly choices: readonly ElementChoice[];
  /** The link view's sentences that name no one document's file. */
  readonly problems: readonly string[];
  /** The open document's index; `null`: the list of all documents. */
  docIndex: number | null;
  /** The open document's view: an element's label, `=label`, {@link UNCLEAR}, {@link NOT_STARTED}, {@link END}. */
  view: string;
  /** The row whose *Where does it belong?* is open, by its key. */
  pick: string | null;
  /** How many rows the list renders. */
  shown: number;
  /** The status line. */
  message: string;
  /** Whether the page keeps its scroll position on the next render. */
  stay: boolean;
  readonly undo: UndoEntry[];
  /**
   * The read the state shows: advanced by every read of the store or of a document again
   * ({@link linkingState}'s *generation*, {@link reloadDocument}), so a page rendered before it is
   * told apart by the two messages that approve, *Approve N* ({@link ShownApproval}) and a put
   * ({@link put}). The others need no binding, as none approves: *Put back* and *Undo* only take
   * back what the person did on rows not read since (a read gives no row `moved` and drops the undo
   * steps of the rows it reads; a read of a proposals file alone, {@link reloadProposals}, keeps
   * both, each row over the approval read before), and the rest only move the view or the pick.
   */
  generation: number;
  /**
   * The AI agents the project is set up for, by the words a person reads (`agentClients.ts`'s
   * `clientsSetUp`); empty: none, so a person links by hand. The tab sets it after each read.
   */
  agents: readonly string[];
  /**
   * The words a person reads for a client, by the name it gives itself in the MCP handshake (the
   * client table's `handshakeNames`); a name not in it is shown as it stands. The tab sets it.
   */
  clientLabels: Readonly<Record<string, string>>;
  /** The words no view marks ({@link commonWords}), read with the view. */
  readonly common: ReadonlySet<string>;
  /** *Find a document*'s text: the list of all documents shows the documents it matches ({@link documentMatches}). */
  filter: string;
}

/** The name a document without one is shown by. */
const NO_DOCUMENT_NAME = "No document";

function emptyCounts(): DocumentCounts {
  return { all: 0, approved: 0, ready: 0, unclear: 0, notStarted: 0, pending: 0 };
}

/** The link view's sentence naming an element an external stub; its label is the first group. */
const STUB_LINE = new RegExp(
  `^${literal(LINKS_STORE_DIRECTORY)}/[^:]+: '.*' names (.+), an external stub, which is never linked$`,
);

/** The labels the link view's sentences *lines* name external stubs: never among its elements. */
function stubLabels(lines: readonly string[]): Set<string> {
  const labels = new Set<string>();
  for (const line of lines) {
    const match = STUB_LINE.exec(line);
    if (match !== null) {
      labels.add(match[1]);
    }
  }
  return labels;
}

/**
 * The labels *row* is listed under as approved: each linked element of a `"linked"` row, a link
 * taken away its own once read again ({@link linkRemoved}), else the approved element.
 */
function approvedUnder(row: LinkRow): readonly string[] {
  if (row.to === null) {
    return [];
  }
  if (linkRemoved(row)) {
    return row.moved || row.slot === null ? [] : [row.slot.label];
  }
  return row.model === "linked" ? row.linked : [row.to];
}

/** Where a requirement counts in its document: one of {@link DocumentCounts}' tallies. */
export type RequirementCount = "approved" | "ready" | "unclear" | "notStarted";

/**
 * Where the requirement of *rows* counts: approved when every row is decided, else under the first
 * of its undecided rows that holds of *to decide*, *not started* and *ready*.
 */
export function requirementCount(rows: readonly LinkRow[]): RequirementCount {
  const open = new Set(rows.flatMap((row) => (row.to === null ? [row.proposed] : [])));
  if (open.size === 0) {
    return "approved";
  }
  if (open.has(UNCLEAR)) {
    return "unclear";
  }
  return open.has(NOT_STARTED) ? "notStarted" : "ready";
}

/**
 * Count requirement *rows* into *counts* by *sign*: each approved link not in the model, and the
 * requirement once ({@link requirementCount}).
 */
function share(counts: DocumentCounts, rows: readonly LinkRow[], sign: 1 | -1): void {
  for (const row of rows) {
    if (row.to !== null && row.to !== NO_ELEMENT && !isWritten(row)) {
      counts.pending += sign;
    }
  }
  counts[requirementCount(rows)] += sign;
}

/** The rows of requirement *id* in *doc*: one, or one per link ({@link requirementRows}). */
export function rowsOf(doc: LinkDocument, id: string): readonly LinkRow[] {
  return doc.byRequirement.get(id) ?? [];
}

/** Whether another row of *row*'s requirement in *doc* keeps its link ({@link linkRemoved}). */
export function keepsAnotherLink(doc: LinkDocument, row: LinkRow): boolean {
  return rowsOf(doc, row.requirement.id).some((other) => other !== row && !linkRemoved(other));
}

/** Change *row* of *doc* by *patch*, its document's counts with it: an unsaved change. */
export function setRow(
  doc: LinkDocument,
  row: LinkRow,
  patch: Partial<Pick<LinkRow, "to" | "moved" | "proposedBy">>,
): void {
  // The requirement's share of the counts moves with its row.
  const rows = rowsOf(doc, row.requirement.id);
  share(doc.counts, rows, -1);
  Object.assign(row, patch);
  share(doc.counts, rows, 1);
  doc.unsaved = true;
}

/** *entries* by their requirement, each requirement's in their order. */
function entriesBy<T extends { requirement: string }>(entries: readonly T[] | undefined) {
  const by = new Map<string, T[]>();
  for (const entry of entries ?? []) {
    by.set(entry.requirement, [...(by.get(entry.requirement) ?? []), entry]);
  }
  return by;
}

/**
 * Whether the link view refuses document *stem*'s store file *suffix* as a whole: Python's reader
 * names the file, then a JSON pointer or `(top level)`; an entry that no longer holds names its id
 * instead.
 */
function refusesFile(line: string, stem: string, suffix: string): boolean {
  const head = `${LINKS_STORE_DIRECTORY}/${stem}${suffix}: `;
  return line.startsWith(head) && /^(?:\/|\(top level\): )/.test(line.slice(head.length));
}

function documentOf(
  viewDocument: ViewDocument,
  requirements: readonly ViewRequirement[],
  stored: StoredDocument | undefined,
  elements: ReadonlyMap<string, ViewElement>,
  lines: string[],
  name: string,
): LinkDocument {
  // A file Python refuses (a repeated key, `1.0` for an integer) is read by neither side.
  const refuses = (suffix: string) =>
    lines.some((line) => refusesFile(line, viewDocument.stem, suffix));
  const refused = refuses(APPROVALS_SUFFIX);
  const file = refuses(PROPOSALS_SUFFIX) ? null : (stored?.proposals ?? null);
  const proposals = entriesBy(file?.proposals);
  const approvalsRead = !refused && (stored?.writable ?? true);
  const approvals = entriesBy(approvalsRead ? stored?.approvals?.approvals : undefined);
  const counts = emptyCounts();
  const stubs = stubLabels(lines);
  const byRequirement = new Map<string, LinkRow[]>();
  const rows = requirements.flatMap((requirement) => {
    const { id } = requirement;
    const entries = { proposals: proposals.get(id) ?? [], approvals: approvals.get(id) ?? [] };
    const own = requirementRows(requirement, entries, elements, stubs);
    byRequirement.set(id, own);
    counts.all += 1;
    share(counts, own, 1);
    return own;
  });
  const held = new Set(requirements.map((requirement) => requirement.id));
  const foreign = [...approvals.values()].flat().filter((each) => !held.has(each.requirement));
  // A file the tab could not read is named once, by the tab's own line.
  const unread = new Set((stored?.lines ?? []).map(lineFile));
  const all = [...lines.filter((line) => !unread.has(lineFile(line))), ...(stored?.lines ?? [])];
  return {
    stem: viewDocument.stem,
    document: viewDocument.document,
    name,
    rows,
    byId: new Map(rows.map((row) => [row.key, row])),
    byRequirement,
    proposalsOf: proposals,
    stubs,
    counts,
    lines: all,
    fileLines: all.filter((line) => !ENTRY_LINE.test(line)),
    writable: (stored?.writable ?? true) && !refused,
    foreign,
    agent: agentRecord(file, stored?.proposalsSavedAt ?? null),
    unsaved: false,
  };
}

/**
 * What proposals file *file* says of the agent: its parts, and the last part's client and model;
 * `null` with no part and no open part.
 */
function agentRecord(file: ProposalsFile | null, savedAt: number | null): AgentRecord | null {
  if (file === null || (file.parts.length === 0 && file.openPart === null)) {
    return null;
  }
  const last = file.parts[file.parts.length - 1];
  return {
    parts: file.parts.length,
    open: file.openPart !== null,
    client: last?.client ?? null,
    model: last?.model ?? null,
    savedAt,
  };
}

// --- A document's name --------------------------------------------------------------

/** Words that name no document of their own: a path segment made only of them is skipped. */
const GENERIC_DOCUMENT_WORDS = new Set([
  "index",
  "readme",
  "doc",
  "docs",
  "req",
  "reqs",
  "requirement",
  "requirements",
  "feature",
  "features",
  "component",
  "components",
  "module",
  "modules",
  "src",
  "architecture",
]);

/** *segment* without a file extension: a dot, not the first character, then a letter and more. */
function withoutExtension(segment: string): string {
  const match = /^(.+)\.[A-Za-z][A-Za-z0-9]*$/.exec(segment);
  return match === null ? segment : match[1];
}

/** Whether every word of *segment* (split at `_`, `-` and spaces) is a generic one, case ignored. */
function isGenericSegment(segment: string): boolean {
  return segment
    .split(/[_\- ]+/)
    .every((word) => word === "" || GENERIC_DOCUMENT_WORDS.has(word.toLowerCase()));
}

/**
 * The segments a document value's name is taken from, in the value's order: the value itself when it
 * holds no `/`; else its segments that are not generic, the last one's extension dropped; else that
 * last segment alone.
 */
function nameSegments(value: string): string[] {
  const segments = value.split("/").filter((segment) => segment !== "");
  if (!value.includes("/") || segments.length === 0) {
    return [value];
  }
  segments[segments.length - 1] = withoutExtension(segments[segments.length - 1]);
  const kept = segments.filter((segment) => !isGenericSegment(segment));
  return kept.length > 0 ? kept : segments.slice(-1);
}

/**
 * The name the tab shows of each document value of *values*, by value: the last kept segment of
 * {@link nameSegments}; names that collide take the next kept segment in front (`score / time`),
 * until they differ or a value's segments run out, so two names can stay equal. Derived, never
 * stored: a document is still known by its value.
 */
export function documentNames(values: readonly string[]): Map<string, string> {
  const segments = new Map(values.map((value) => [value, nameSegments(value)]));
  const depth = new Map(values.map((value) => [value, 1]));
  const nameOf = (value: string) =>
    (segments.get(value) ?? []).slice(-(depth.get(value) ?? 1)).join(" / ");
  let grew = true;
  while (grew) {
    grew = false;
    const holders = new Map<string, string[]>();
    for (const value of segments.keys()) {
      holders.set(nameOf(value), [...(holders.get(nameOf(value)) ?? []), value]);
    }
    const colliding = [...holders.values()].filter((group) => group.length > 1).flat();
    for (const value of colliding) {
      const at = depth.get(value) ?? 1;
      if (at < (segments.get(value) ?? []).length) {
        depth.set(value, at + 1);
        grew = true;
      }
    }
  }
  return new Map([...segments.keys()].map((value) => [value, nameOf(value)]));
}

/** The shown name of each document of *view*, in its order; *No document* for a document of none. */
function viewDocumentNames(view: LinkView): string[] {
  const values = view.documents.flatMap((document) =>
    document.document === null ? [] : [document.document],
  );
  const names = documentNames(values);
  return view.documents.map((document) =>
    document.document === null
      ? NO_DOCUMENT_NAME
      : (names.get(document.document) ?? document.document),
  );
}

/** A sentence naming a document's store file: `requirement-links/<stem>.…`, the stem its group. */
const STORE_FILE_LINE = new RegExp(
  `^${literal(LINKS_STORE_DIRECTORY)}/([^/:]+?)\\.(?:proposals|approvals)\\.json: `,
);

/** Each sentence's store stem when it names a file of a document's. */
function problemStem(problem: string, stems: ReadonlySet<string>): string | null {
  const match = STORE_FILE_LINE.exec(problem);
  return match !== null && stems.has(match[1]) ? match[1] : null;
}

/**
 * A sentence naming one entry of a store file (`<file>: '<id>' …`): an approval that no longer
 * holds is its row's reason under *Needs your decision*, a proposal that no longer holds leaves its
 * row not started. The documents table shows only the other lines, of a file that could not be read.
 */
const ENTRY_LINE = /^[^:]*\.json: '/;

/** The file a sentence names: what comes before its first `: `. */
function lineFile(line: string): string {
  const end = line.indexOf(": ");
  return end < 0 ? line : line.slice(0, end);
}

/** The link view's sentences by the stem of the document whose file each names, and the rest. */
function viewLines(view: LinkView): { lines: Map<string, string[]>; problems: string[] } {
  const stems = new Set(view.documents.map((document) => document.stem));
  const lines = new Map<string, string[]>();
  const problems: string[] = [];
  for (const problem of view.problems) {
    const stem = problemStem(problem, stems);
    if (stem === null) {
      problems.push(problem);
    } else {
      lines.set(stem, [...(lines.get(stem) ?? []), problem]);
    }
  }
  return { lines, problems };
}

/**
 * The state of a freshly read tab: one document per document of *view*, its rows in the link view's
 * order, each read with the store's files *stores* holds by stem, and the list of all documents shown;
 * *generation* the read it is (the store's: one past the state it replaces).
 */
export function linkingState(
  view: LinkView,
  stores: ReadonlyMap<string, StoredDocument>,
  generation = 0,
): LinkingState {
  const elements = new Map(view.elements.map((element) => [element.label, element]));
  const { lines, problems } = viewLines(view);
  const members = new Map<string | null, ViewRequirement[]>();
  for (const requirement of view.requirements) {
    const key = requirement.document ?? null;
    members.set(key, [...(members.get(key) ?? []), requirement]);
  }
  const names = viewDocumentNames(view);
  const choices = view.elements
    .map((element) => ({
      label: element.label,
      name: element.fullName,
      kind: kindWord(element.kind),
    }))
    .sort((a, b) => codePointOrder(a.name, b.name));
  const docs = view.documents.map((document, index) =>
    documentOf(
      document,
      members.get(document.document) ?? [],
      stores.get(document.stem),
      elements,
      lines.get(document.stem) ?? [],
      names[index],
    ),
  );
  return {
    docs,
    elements,
    choices,
    problems,
    docIndex: null,
    view: END,
    pick: null,
    shown: SHOWN_STEP,
    message: "",
    stay: false,
    undo: [],
    generation,
    agents: [],
    clientLabels: {},
    common: commonWords(view),
    filter: "",
  };
}

// --- The words ----------------------------------------------------------------------

/** A count as the page writes it: `13,000`. */
export function formatCount(count: number): string {
  return count.toLocaleString("en-US");
}

/** *count* and *noun*, plural but for one: `1 requirement`, `12 requirements`, `1,500 links`. */
export function countWord(count: number, noun: string): string {
  return `${formatCount(count)} ${noun}${count === 1 ? "" : "s"}`;
}

/** The name a person reads of the element *label*: its full name, or *No element*. */
export function elementName(state: LinkingState, label: string): string {
  return nameIn(state.elements, label);
}

/** The element whose file holds *label*'s `satisfies`: a port's or a runnable's component, else itself. */
function fileElement(state: LinkingState, label: string): string | null {
  const address = state.elements.get(label)?.address;
  if (address !== undefined) {
    return address.owner;
  }
  const kind = label.slice(0, label.indexOf(":"));
  const name = label.slice(label.indexOf(":") + 1);
  return isOwnedKind(kind) ? name.slice(0, name.indexOf(".")) : null;
}

/**
 * The line of a row the model's links decide, in place of *Change*: where its links are changed,
 * each element's file named by its element, never by a path, a moved link's by the element that
 * holds it ({@link heldLabels}); `""` for any other row.
 */
export function modelLinkLine(state: LinkingState, row: LinkRow): string {
  if (row.model === null) {
    return "";
  }
  const labels = heldLabels(row);
  const places = labels.map((label) => {
    const name = elementName(state, label);
    const owner = fileElement(state, label);
    return owner === null ? `${name}'s file` : `${name} in ${owner}'s file`;
  });
  return places.length === 1
    ? `The link is in the model; to change it, edit ${places[0]}.`
    : `The links are in the model; to change them, edit ${joinNames(places)}.`;
}

/** An element *Another element…* lists: its label, its full name and the word of its kind. */
export interface ElementChoice {
  label: string;
  name: string;
  kind: string;
}

/** The words of a kind that differ from the link view's own: a `swc` is a component. */
const KIND_WORDS: Readonly<Record<string, string>> = { swc: "component" };

/** The word *Another element…* shows beside an element of *kind*. */
export function kindWord(kind: string): string {
  return KIND_WORDS[kind] ?? kind;
}

/**
 * The words of element *label*'s kind beside its name: *component*, *port of Valve*, *runnable of
 * Valve*; `""` for *no element* or an element the link view does not hold.
 */
export function elementKind(state: LinkingState, label: string): string {
  const element = state.elements.get(label);
  if (element === undefined) {
    return "";
  }
  const word = kindWord(element.kind);
  return element.address.owner === null ? word : `${word} of ${element.address.owner}`;
}

/**
 * Whether *name* is listed for what the person typed, *query*: the typed text, without its outer
 * spaces, anywhere in the full name, case ignored. So `Owner.name`, `name` and the owner's name
 * each find a port or a runnable. The page's script runs this function's own source.
 */
export function elementMatches(query: string, name: string): boolean {
  return name.toLowerCase().includes(query.trim().toLowerCase());
}

/**
 * Whether *Find a document*'s *query* matches a document of *name* and *path* (its value, else its
 * name), case ignored: without `*` or `?`, a part of the name or the path; with them, a mask over
 * the whole path (`*` any run of characters, `?` one). An empty query matches every document.
 *
 * The page runs this function's own source (`linkingPage.ts::FIND_DOCUMENT_SCRIPT`), as it runs
 * {@link elementMatches}'s, so it names nothing outside it: the rows narrow as the person types,
 * with no render that would take the caret, by the one rule the render hides them by. A script
 * asset of its own would hold a second copy of the rule beside the render's.
 */
export function documentMatches(query: string, name: string, path: string): boolean {
  const asked = query.trim().toLowerCase();
  if (!/[*?]/.test(asked)) {
    return name.toLowerCase().includes(asked) || path.toLowerCase().includes(asked);
  }
  // The mask as a regular expression: `*` any run, `?` one character, every other character by its
  // code point, so none is read as the expression's own.
  const mask = [...asked]
    .map((char) =>
      char === "*" ? ".*" : char === "?" ? "." : `\\u{${(char.codePointAt(0) ?? 0).toString(16)}}`,
    )
    .join("");
  return new RegExp(`^${mask}$`, "su").test(path.toLowerCase());
}

/**
 * The line beside *Find a document*: none while it is empty, *3 of 48* while it matches, the
 * sentence when nothing does. The page runs this function's own source too.
 */
export function documentFilterLine(query: string, shown: number, all: number): string {
  if (query.trim() === "") {
    return "";
  }
  return shown === 0
    ? `No document matches "${query.trim()}".`
    : `${shown.toLocaleString("en-US")} of ${all.toLocaleString("en-US")}`;
}

/** A document's next step in the table of all documents, and what its button does. */
export interface NextStep {
  label: string;
  action: "open" | "propose";
}

/**
 * The next step of a document with *counts*: *Review N, decide M*, *Approved* or *Propose links*.
 * The button only opens the document, so it reads *Review N*, never *Approve N*: it approves
 * nothing. *Decide M* counts the unclear requirements.
 */
export function nextStep(counts: DocumentCounts): NextStep {
  const decide = counts.unclear;
  if (counts.ready + decide > 0) {
    const parts = [
      counts.ready > 0 ? `Review ${formatCount(counts.ready)}` : "",
      decide > 0 ? `decide ${formatCount(decide)}` : "",
    ];
    const label = parts.filter(Boolean).join(", ").replace(/^d/, "D");
    return { label, action: "open" };
  }
  if (counts.approved === counts.all) {
    return { label: "Approved", action: "open" };
  }
  return { label: "Propose links", action: "propose" };
}

/** The footer's button: the approved links not yet in the model. */
export function writeLabel(count: number): string {
  return `Write ${formatCount(count)} approved to the model…`;
}

/** The list's main button: *Approve N links*, *Confirm: no element for N*, or of a part. */
export function approveLabel(key: string, shown: number, total: number): string {
  if (key === NO_ELEMENT) {
    return shown < total
      ? `Confirm: no element for these ${formatCount(shown)} of ${formatCount(total)}`
      : `Confirm: no element for ${formatCount(shown)}`;
  }
  return shown < total
    ? `Approve these ${formatCount(shown)} of ${formatCount(total)} links`
    : `Approve ${countWord(shown, "link")}`;
}

/** The words a list's heading names its rows by: *this requirement*, *these N requirements*. */
export function theseRequirements(count: number): string {
  return count === 1 ? "this requirement" : `these ${formatCount(count)} requirements`;
}

/** The AI's reason the rows *rows* share, or `""` when they hold none or more than one. */
export function sharedReason(rows: readonly LinkRow[]): string {
  const reasons = new Set(rows.map((row) => row.why));
  return reasons.size === 1 ? [...reasons][0] : "";
}

/** The line of a proposed group whose rows share the AI's reason. */
const WHY_PREFIX = "Why the AI proposes it: ";

/** The line of the requirements nothing proposes, while no AI agent is set up. */
export const NOT_STARTED_LINE =
  "No AI agent is set up for this project: choose each requirement's element, or set one up with Onboard Project.";

/** The line of the requirements nothing proposes, where an AI agent is set up. */
export const NOT_STARTED_AGENT_LINE =
  "Not proposed yet: Propose links asks your AI agent to propose them, or choose each requirement's element.";

/** The line of the requirements nothing proposes: {@link NOT_STARTED_LINE} unless an agent is set up. */
export function notStartedLine(state: LinkingState): string {
  return state.agents.length > 0 ? NOT_STARTED_AGENT_LINE : NOT_STARTED_LINE;
}

/** The left heading and the item of the requirements nothing proposes. */
export const NOT_STARTED_HEADING = "Not started";
export const NOT_STARTED_ITEM = "Without a proposal";

/** The line of an approved list whose every row the model links with no approval of the person's. */
const LINKED_SOURCE_LINE = "Linked in the model.";

/**
 * The line under a list's title, by what the list holds; *linkedOnly*: an approved list whose every
 * row is linked in the model with no approval of the person's naming a linked element (an approval
 * of no element, or one that no longer holds, is none); *why*: the AI's reason the proposed
 * group's rows share ({@link sharedReason}).
 */
export function sourceLine(key: string, approved: boolean, linkedOnly = false, why = ""): string {
  if (approved) {
    return linkedOnly ? LINKED_SOURCE_LINE : "Approved by you.";
  }
  if (key === NO_ELEMENT) {
    return "No element of the model fits these. They are not software, or something is missing in the model.";
  }
  if (key === NOT_STARTED) {
    return NOT_STARTED_LINE;
  }
  return why === ""
    ? "Proposed by the AI. Read the texts, take out what does not belong, approve the rest."
    : `${WHY_PREFIX}${isolated(why)}`;
}

/**
 * *text*, written by the AI agent or named by its client, between Unicode's first strong isolate
 * and its pop (U+2068, U+2069): inside one of the page's sentences its direction never reorders the
 * sentence's own words, as `<bdi>` keeps a value standing alone. What it does not reach: a pop
 * inside *text* itself (a format character, which a hand-in's topic, model and reason may not
 * hold, but a hand-edited file or a client's name may) ends the isolate early.
 */
export function isolated(text: string): string {
  return `\u2068${text}\u2069`;
}

/**
 * Whether *row*'s approval in the store names one of the elements the model links it to and still
 * holds: approved by the person, so the list does not read *Linked in the model.* An approval of no
 * element, or one that no longer holds, is not.
 */
function ownLink(row: LinkRow): boolean {
  const stored = row.stored;
  return (
    stored !== null &&
    row.storedHolds &&
    stored.target !== null &&
    row.linked.includes(labelOf(stored.target))
  );
}

/** {@link sourceLine}'s *linkedOnly* of *list*: approved, every row linked in the model, none {@link ownLink}. */
export function linkedOnly(list: ListView): boolean {
  return list.approved && list.rows.every((row) => row.model === "linked" && !ownLink(row));
}

/** A row's own button in a list: *Change*, *Choose element* or *Not here*. */
export function rowButton(key: string, approved: boolean): string {
  if (approved) {
    return "Change";
  }
  return key === NO_ELEMENT || key === NOT_STARTED ? "Choose element" : "Not here";
}

/** A moved row's line: *Moved to X. Put back*. */
export function movedLabel(state: LinkingState, to: string): string {
  return `Moved to ${elementName(state, to)}. Put back`;
}

/** The one-at-a-time view's line: *Unclear requirement k of n, ID*. */
export function unclearLabel(position: number, count: number, identifier: string): string {
  return `Unclear requirement ${formatCount(position)} of ${formatCount(count)}, ${identifier}`;
}

/** A returned approval's line: its reason with a capital and a full stop. */
export function reasonLine(reason: string): string {
  return reason === "" ? "" : `${reason[0].toUpperCase()}${reason.slice(1)}.`;
}

// --- What a row shows ---------------------------------------------------------------

/** A row's main text and the title above it (`null`: the title is a mere heading of the text). */
export interface MainText {
  title: string | null;
  text: string;
}

function folded(text: string): string {
  return text.toLowerCase().replace(/\s+/g, " ").trim();
}

/**
 * The row's main text is the requirement's description, the title above it unless it is a heading
 * of the text: empty, the id, or, case and spaces aside, the description or its start. With no
 * description the title is the main text.
 */
export function mainText(requirement: ViewRequirement): MainText {
  const text = requirement.description.trim();
  const title = requirement.title.trim();
  if (text === "") {
    return { title: null, text: title };
  }
  const heading =
    title === "" || title === requirement.id || folded(text).startsWith(folded(title));
  return { title: heading ? null : title, text };
}

/** One filled field of an unfolded row. */
export interface FilledField {
  label: string;
  value: string;
}

/** `ASIL B`, `ASIL B(D)`; a `QM` level as it is. */
function safetyLevelText(level: string): string {
  return level.startsWith("QM") ? level : `ASIL ${level}`;
}

/**
 * The requirement's filled fields in the schema's order; an empty one is left out. Its `document`
 * is not one of them: every view shows one document's requirements, named above them, and the path
 * stands in the list of documents.
 */
export function filledFields(requirement: ViewRequirement): FilledField[] {
  const fields: [string, string | undefined][] = [
    ["Safety level", requirement.asil && safetyLevelText(requirement.asil)],
    ["Derived from", requirement.derived_from?.join(", ")],
    ["Version", String(requirement.version)],
    ["Revision", requirement.revision],
  ];
  return fields
    .filter((field): field is [string, string] => typeof field[1] === "string" && field[1] !== "")
    .map(([label, value]) => ({ label, value }));
}

/** How many kept fields an unfolded row shows before *Show N more fields*. */
export const KEPT_FIELDS_SHOWN = 5;

function keptText(value: KeptValue): string {
  return Array.isArray(value) ? value.map(String).join(", ") : String(value);
}

/**
 * The requirement's kept fields under the team's own names, in the link view's order (the team's
 * type, the context fields, then the status fields); an empty one (`""`, `[]`) is left out.
 */
export function keptFields(requirement: ViewRequirement): FilledField[] {
  return (requirement.delivered ?? [])
    .map((field) => ({ label: field.name, value: keptText(field.value) }))
    .filter((field) => field.value !== "");
}

/** *Show N more fields*: the control under the first {@link KEPT_FIELDS_SHOWN} kept fields. */
export function moreFieldsLabel(hidden: number): string {
  return `Show ${formatCount(hidden)} more ${hidden === 1 ? "field" : "fields"}`;
}

const WORD = /[\p{L}\p{N}]+/gu;

function letters(word: string): number {
  return (word.match(/\p{L}/gu) ?? []).length;
}

/** The share of the elements, or of the documents, above which a word is common. */
const COMMON_SHARE = 0.1;

/** In how many of a view's shown texts an element's word stands to be marked (all, when fewer are shown). */
const MARKED_TEXTS = 2;

/**
 * *text*'s words of three letters or more, case-folded, as {@link markedPieces} finds them; with
 * *camel*, a name's camel case parts apart too (`LaunchManager`: `launch`, `manager`).
 */
function wordsOf(text: string, camel = false): Set<string> {
  const words = new Set<string>();
  const split = camel ? text.replace(/(\p{Ll})(\p{Lu})/gu, "$1 $2") : text;
  for (const [word] of split.matchAll(WORD)) {
    if (letters(word) >= 3) {
      words.add(word.toLowerCase());
    }
  }
  return words;
}

/** An element's own words: its name's and its description's. */
function elementWords(element: ViewElement): Set<string> {
  return new Set([...wordsOf(element.fullName, true), ...wordsOf(element.description)]);
}

/** The words of *groups* (each one set of words) found in more than *share* of them, and in more than one. */
function commonIn(groups: readonly ReadonlySet<string>[], share: number): Set<string> {
  const counts = new Map<string, number>();
  for (const group of groups) {
    for (const word of group) {
      counts.set(word, (counts.get(word) ?? 0) + 1);
    }
  }
  const bar = Math.max(1, share * groups.length);
  return new Set([...counts].filter(([, count]) => count > bar).map(([word]) => word));
}

/**
 * The words that tell no element from the others, case-folded, derived from the view alone: those
 * in more than a tenth of its elements (name or description), and those in the requirements of
 * more than a tenth of its documents (and of more than one).
 */
export function commonWords(view: LinkView): Set<string> {
  const byDocument = new Map<string | null, Set<string>>();
  for (const requirement of view.requirements) {
    const key = requirement.document ?? null;
    const words = byDocument.get(key) ?? new Set<string>();
    for (const word of wordsOf(`${requirement.title} ${requirement.description}`)) {
      words.add(word);
    }
    byDocument.set(key, words);
  }
  return new Set([
    ...commonIn(view.elements.map(elementWords), COMMON_SHARE),
    ...commonIn([...byDocument.values()], COMMON_SHARE),
  ]);
}

/**
 * The marked words of one view, case-folded: *element*'s own words that are not *common* and stand
 * in at least {@link MARKED_TEXTS} of the shown requirement *texts* (in the one, when one is shown). A word in one
 * text of several tells nothing of the group. For display only.
 */
export function markedWords(
  element: ViewElement,
  texts: readonly string[],
  common: ReadonlySet<string>,
): Set<string> {
  const own = [...elementWords(element)].filter((word) => !common.has(word));
  const counts = new Map<string, number>();
  for (const text of texts) {
    const words = wordsOf(text);
    for (const word of own) {
      if (words.has(word)) {
        counts.set(word, (counts.get(word) ?? 0) + 1);
      }
    }
  }
  const needed = Math.min(MARKED_TEXTS, texts.length);
  return new Set([...counts].filter(([, count]) => count >= needed).map(([word]) => word));
}

/** One piece of a text, marked or not. */
export interface TextPiece {
  text: string;
  marked: boolean;
}

/** *text* cut into pieces, each whole word of *words* (case-folded) a marked piece of its own. */
export function markedPieces(text: string, words: ReadonlySet<string>): TextPiece[] {
  const pieces: TextPiece[] = [];
  let from = 0;
  for (const match of text.matchAll(WORD)) {
    if (!words.has(match[0].toLowerCase())) {
      continue;
    }
    const at = match.index;
    if (at > from) {
      pieces.push({ text: text.slice(from, at), marked: false });
    }
    pieces.push({ text: match[0], marked: true });
    from = at + match[0].length;
  }
  if (from < text.length) {
    pieces.push({ text: text.slice(from), marked: false });
  }
  return pieces;
}

// --- What each view holds -----------------------------------------------------------

/** The document open, or `null` on the list of all documents. */
export function openDocument(state: LinkingState): LinkDocument | null {
  return state.docIndex === null ? null : (state.docs[state.docIndex] ?? null);
}

/** The sum of every document's counts, for the list of all documents. */
export function totals(state: LinkingState): DocumentCounts {
  const sum = emptyCounts();
  for (const doc of state.docs) {
    for (const key of Object.keys(sum) as (keyof DocumentCounts)[]) {
      sum[key] += doc.counts[key];
    }
  }
  return sum;
}

/** The elements of a document still ready to approve, in the order they first occur, *no element* last. */
export function readyElements(doc: LinkDocument): string[] {
  const seen = new Set<string>();
  for (const row of doc.rows) {
    const own = row.proposed === UNCLEAR || row.proposed === NOT_STARTED;
    if (row.to === null && !own) {
      seen.add(row.proposed);
    }
  }
  return [...seen].sort((a, b) => Number(a === NO_ELEMENT) - Number(b === NO_ELEMENT));
}

/**
 * The approved elements of a document, in the order they first occur, each with its count of links
 * approved: a link taken away is listed under its element and counted under none.
 */
export function approvedElements(doc: LinkDocument): [string, number][] {
  const approved = new Map<string, number>();
  for (const row of doc.rows) {
    for (const label of approvedUnder(row)) {
      approved.set(label, (approved.get(label) ?? 0) + Number(!linkRemoved(row)));
    }
  }
  return [...approved];
}

/** The count of one ready element's rows still to approve. */
export function readyCount(doc: LinkDocument, label: string): number {
  return doc.rows.filter((row) => row.to === null && row.proposed === label).length;
}

/** The list a view of an element shows: its rows as rendered, and what its main button counts. */
export interface ListView {
  key: string;
  approved: boolean;
  /** The topic a view of a split group shows, and its place among the element's; `null` otherwise. */
  topic: ListTopic | null;
  /** The element's topics in their order while its group is split; `null` otherwise. */
  topics: readonly (string | null)[] | null;
  /** The rows rendered: at most {@link LinkingState.shown}. */
  rows: LinkRow[];
  /** The rows the list holds, rendered or not. */
  total: number;
  /** The rendered rows still to approve: what *Approve N* approves. */
  pendingShown: number;
  /** Every row of the list still to approve. */
  pendingTotal: number;
}

/** The list of the open document's view, or `null` when the view is no list. */
export function listView(state: LinkingState): ListView | null {
  const doc = openDocument(state);
  const view = state.view;
  if (doc === null || view === UNCLEAR || view === END) {
    return null;
  }
  const approved = view.startsWith(APPROVED_PREFIX);
  const at = approved ? null : topicOfView(view);
  const key = at?.label ?? (approved ? view.slice(APPROVED_PREFIX.length) : view);
  const topics = elementTopics(doc, key);
  const topic = at === null ? null : topicPlace(topics, at.topic);
  const all = doc.rows.filter((row) =>
    approved
      ? approvedUnder(row).includes(key)
      : row.proposed === key &&
        (row.to === null || row.moved) &&
        // A topic of a group that is not split, or no longer holds the topic, shows nothing.
        (at === null || (topic !== null && row.topic === topic.topic)),
  );
  if (approved && topics !== null) {
    sortByTopic(all, key, topics);
  }
  if (approved) {
    // A link taken away stands at the end of its element's list, where *Put back* reaches it.
    all.sort((a, b) => Number(linkRemoved(a)) - Number(linkRemoved(b)));
  }
  const rows = all.slice(0, state.shown);
  const pending = (list: LinkRow[]) =>
    approved ? 0 : list.filter((row) => row.to === null).length;
  return {
    key,
    approved,
    topic,
    topics,
    rows,
    total: all.length,
    pendingShown: pending(rows),
    pendingTotal: pending(all),
  };
}

/** The one-at-a-time view: the first unclear row not decided, its place and the count. */
export interface UnclearView {
  row: LinkRow;
  position: number;
  count: number;
}

/** The open document's unclear view, or `null` when the view is another or nothing is left. */
export function unclearView(state: LinkingState): UnclearView | null {
  const doc = openDocument(state);
  if (doc === null || state.view !== UNCLEAR) {
    return null;
  }
  const unclear = doc.rows.filter((row) => row.proposed === UNCLEAR);
  const waiting = unclear.filter((row) => row.to === null);
  if (waiting.length === 0) {
    return null;
  }
  return { row: waiting[0], position: unclear.length - waiting.length + 1, count: unclear.length };
}

/** Every document's approved links not yet in the model: the footer's count. */
export function pendingLinks(state: LinkingState): number {
  return state.docs.reduce((sum, doc) => sum + doc.counts.pending, 0);
}

/** The panel item's line while *count* approved links wait to be written; none when none do. */
export function pendingLinksLine(count: number): string | undefined {
  return count > 0 ? `${formatCount(count)} approved, not in the model` : undefined;
}

// --- The transitions ----------------------------------------------------------------

/**
 * The undo step of an action on *rows* of document *docIndex*, the one open: every row of their
 * requirements by key, those requirements' approvals and the view.
 */
export function keep(state: LinkingState, docIndex: number, rows: readonly LinkRow[]): void {
  const doc = state.docs[docIndex];
  const approvals = new Map<string, Approval[]>();
  const kept: LinkRow[] = [];
  for (const row of rows) {
    const id = row.requirement.id;
    if (doc !== undefined && !approvals.has(id)) {
      approvals.set(id, requirementApprovals(state, doc, id));
      kept.push(...rowsOf(doc, id));
    }
  }
  state.undo.push({
    docIndex,
    view: state.view,
    rows: kept.map((row) => ({
      key: row.key,
      requirement: row.requirement.id,
      stored: row.stored,
      to: row.to,
      moved: row.moved,
      proposedBy: row.proposedBy,
    })),
    approvals,
  });
}

/**
 * The line an action that would change the approvals of *doc* shows when its approvals file could
 * not be read: nothing is changed, so nothing is counted that could not be saved.
 */
export function unreadableApprovalsLine(name: string): string {
  return `SWCraft: nothing was changed: the approvals file of ${name} cannot be read; All documents shows why.`;
}

/**
 * Refuse a change of *doc*'s approvals when its file could not be read, saying so in the status
 * line; whether it refused.
 */
export function refuseUnwritable(state: LinkingState, doc: LinkDocument): boolean {
  if (doc.writable) {
    return false;
  }
  state.message = unreadableApprovalsLine(doc.name);
  state.stay = true;
  return true;
}

/**
 * Where a document opens, in the order of its left list: its first ready element, its not started
 * ones, its unclear ones, the end.
 */
export function next(state: LinkingState): void {
  const doc = openDocument(state);
  if (doc === null) {
    return;
  }
  const ready = readyElements(doc);
  if (ready.length > 0) {
    state.view = elementView(doc, ready[0]);
  } else if (doc.counts.notStarted > 0) {
    state.view = NOT_STARTED;
  } else if (doc.counts.unclear > 0) {
    state.view = UNCLEAR;
  } else {
    state.view = END;
  }
  state.pick = null;
  state.shown = SHOWN_STEP;
}

/**
 * Whether the open document's view still shows something: a list holding rows or an unclear
 * requirement not decided. The end view never counts: {@link next} lands there when nothing else is.
 */
function viewHolds(state: LinkingState): boolean {
  if (state.view === UNCLEAR) {
    return unclearView(state) !== null;
  }
  return state.view !== END && (listView(state)?.total ?? 0) > 0;
}

/** Keep the open document's view while it still shows something, else go where {@link next} goes. */
function settleView(state: LinkingState): void {
  const doc = openDocument(state);
  state.view = doc === null ? state.view : elementView(doc, state.view);
  if (doc !== null && !viewHolds(state)) {
    next(state);
    state.stay = false;
  }
}

/**
 * The place of *before*, a state the tab showed, in *state*, the same store read again: the open
 * document (by its stem), its view, how many rows it renders, the rows unfolded, an open pick of a
 * row it can still pick, and the status line; the view only while it still shows something, else
 * the document opens where its next step is. The undo steps are not kept: they name rows read before.
 */
export function keepPlace(state: LinkingState, before: LinkingState): void {
  state.message = before.message;
  state.filter = before.filter;
  const was = openDocument(before);
  const index = was === null ? -1 : state.docs.findIndex((doc) => doc.stem === was.stem);
  if (was === null || index < 0) {
    return;
  }
  const doc = state.docs[index];
  for (const row of doc.rows) {
    const kept = sameLink(was, row);
    if (kept !== undefined) {
      row.open = kept.open;
      row.allKept = kept.allKept;
    }
  }
  const picked = before.pick === null ? undefined : doc.byId.get(before.pick);
  state.docIndex = index;
  state.view = before.view;
  state.shown = before.shown;
  state.pick = picked !== undefined && picked.model === null ? picked.key : null;
  state.stay = true;
  settleView(state);
}

/** The row of *doc* that decides the link *row* decides: by its key, else its requirement's of its slot. */
function sameLink(doc: LinkDocument | undefined, row: LinkRow): LinkRow | undefined {
  if (doc === undefined) {
    return undefined;
  }
  const label = row.slot?.label;
  return (
    doc.byId.get(row.key) ??
    rowsOf(doc, row.requirement.id).find(
      (each) => label !== undefined && each.slot?.label === label,
    )
  );
}

/** Open document *index* where its next step is. */
export function openDocumentAt(state: LinkingState, index: number): void {
  if (state.docs[index] === undefined) {
    return;
  }
  state.docIndex = index;
  next(state);
  state.stay = false;
}

/** *Propose links*: with no AI agent, open document *index* on its requirements nothing proposes. */
export function proposeLinks(state: LinkingState, index: number): void {
  openDocumentAt(state, index);
  if (state.docIndex === index && state.docs[index].counts.notStarted > 0) {
    state.view = NOT_STARTED;
  }
}

/** *All documents*. */
export function allDocuments(state: LinkingState): void {
  state.docIndex = null;
  state.pick = null;
  state.stay = false;
}

/** Show the view *key* of the open document: an item of the left list. */
export function selectView(state: LinkingState, key: string): void {
  const doc = openDocument(state);
  if (doc === null) {
    return;
  }
  state.view = elementView(doc, key);
  state.pick = null;
  state.shown = SHOWN_STEP;
  state.stay = false;
}

/** *Show the next 500*. */
export function showMore(state: LinkingState): void {
  state.shown += SHOWN_STEP;
  state.stay = true;
}

/**
 * What *Approve N* was rendered over: the read of the state (its generation), the view and the ids
 * of the rows it approves.
 */
export interface ShownApproval {
  generation: number;
  view: string;
  ids: readonly string[];
}

/** The rendered rows *Approve N* approves now: the list's rows still to approve; none off a list. */
export function shownApproval(state: LinkingState): ShownApproval {
  const list = listView(state);
  const rows = list === null || list.approved ? [] : list.rows.filter((row) => row.to === null);
  return {
    generation: state.generation,
    view: state.view,
    ids: rows.map((row) => row.key),
  };
}

/**
 * *Approve N* (or *Confirm: no element for N*): approve the rendered rows still to approve. With
 * *shown*, what the page rendered the button over, only while the state is still the read it was
 * rendered from and the same view still approves exactly those rows: a click on a page another
 * read or action replaced approves nothing, so no row is approved that was not shown — neither
 * another row nor the same row read again, whose text, version or proposal may have moved since.
 * Answers whether it approved.
 */
export function approveShown(state: LinkingState, shown?: ShownApproval): boolean {
  const doc = openDocument(state);
  const list = listView(state);
  if (doc === null || state.docIndex === null || list === null || list.approved) {
    return false;
  }
  const key = list.key;
  if (key === NOT_STARTED || list.pendingShown === 0) {
    return false;
  }
  const now = shownApproval(state);
  if (
    shown !== undefined &&
    (shown.generation !== now.generation ||
      shown.view !== now.view ||
      shown.ids.length !== now.ids.length ||
      shown.ids.some((id, index) => id !== now.ids[index]))
  ) {
    return false;
  }
  if (refuseUnwritable(state, doc)) {
    return false;
  }
  const approving = list.rows.filter((row) => row.to === null);
  const topic = list.topic;
  const moved = doc.rows.filter(
    (row) => row.proposed === key && row.moved && (topic === null || row.topic === topic.topic),
  );
  keep(state, state.docIndex, [...approving, ...moved]);
  for (const row of approving) {
    setRow(doc, row, { to: key, proposedBy: "ai" });
  }
  for (const row of moved) {
    setRow(doc, row, { moved: false });
  }
  const count = approving.length;
  // A topic is the AI's text, isolated inside the sentence; *Other* is the tab's own word.
  const under =
    topic === null
      ? ""
      : `, topic “${topic.topic === null ? topicName(null) : isolated(topic.topic)}”`;
  state.message =
    key === NO_ELEMENT
      ? `${countWord(count, "requirement")} confirmed without an element.`
      : `${countWord(count, "requirement")} approved for ${elementName(state, key)}${under}.`;
  // A topic approved: the element's next one still to approve, else where the document goes next.
  next(state);
  if (topic !== null && readyCount(doc, key) > 0) {
    state.view = elementView(doc, key, topic.topic);
  }
  state.stay = false;
  return true;
}

/**
 * The elements the pick of *row* of *doc* never offers: on a row of a requirement of several, every
 * other row's element and approved element and every element the model links it to, so a link never
 * stands twice; but the row's own linked elements an `"older"` or `"second"` row offers again, whose
 * approval confirms the row's own link rather than adding one. A requirement of one row excludes
 * nothing.
 */
export function notOffered(doc: LinkDocument, row: LinkRow): ReadonlySet<string> {
  if (row.slot === null) {
    return new Set();
  }
  const labels = new Set(linkedLabels(row.requirement));
  if (row.model === "older" || row.model === "second") {
    for (const candidate of row.candidates) {
      labels.delete(candidate.label);
    }
  }
  for (const other of rowsOf(doc, row.requirement.id)) {
    if (other !== row) {
      labels.add(other.slot?.label ?? NO_ELEMENT);
      labels.add(other.to ?? NO_ELEMENT);
    }
  }
  labels.delete(NO_ELEMENT);
  return labels;
}

/** *Not here*, *Choose element* or *Change*: open the row's *Where does it belong?*. */
export function openPick(state: LinkingState, identifier: string): void {
  const row = openDocument(state)?.byId.get(identifier);
  // Apply never removes a link: a row the model's links decide is not picked again.
  if (row !== undefined && row.model === null) {
    state.pick = identifier;
    state.stay = true;
  }
}

/** *Cancel*, or Escape: close the open pick. */
export function closePick(state: LinkingState): void {
  state.pick = null;
  state.stay = true;
}

/**
 * Who proposed *label* for *row*: on a row the model's links decide, the element of the approval
 * read keeps that approval's author, any other element is the person's; on any other row, the AI's
 * when the row proposes it.
 */
function againBy(row: LinkRow, label: string): ProposedBy {
  if (row.model === null) {
    const byAi =
      row.proposed === label || row.candidates.some((candidate) => candidate.label === label);
    return byAi ? "ai" : "person";
  }
  const earlier =
    row.stored !== null && labelOf(row.stored.target) === label ? row.stored.proposedBy : null;
  return earlier ?? "person";
}

/** The line after one link of requirement *identifier* to the element named *name* is taken away. */
export function linkRemovedLine(identifier: string, name: string): string {
  return `${identifier}: link to ${name} removed.`;
}

/**
 * Put requirement *identifier* on the element *label* (or {@link NO_ELEMENT}): an approval. With
 * *generation*, the read the page that posted it was rendered from, only while the state is still
 * that read: a put from a page since read again approves nothing, so the row is never approved at a
 * text or version it was not shown at. Answers whether it approved.
 */
export function put(
  state: LinkingState,
  identifier: string,
  label: string,
  generation?: number,
): boolean {
  if (generation !== undefined && generation !== state.generation) {
    return false;
  }
  const doc = openDocument(state);
  const row = doc?.byId.get(identifier);
  if (doc === null || row === undefined || state.docIndex === null) {
    return false;
  }
  if ((label !== NO_ELEMENT && !state.elements.has(label)) || notOffered(doc, row).has(label)) {
    return false;
  }
  // A row the model links takes only its own linked element again: another would be a second link.
  const again =
    (row.model === "older" || row.model === "second") &&
    row.candidates.some((other) => other.label === label);
  if ((row.model !== null && !again) || refuseUnwritable(state, doc)) {
    return false;
  }
  keep(state, state.docIndex, [row]);
  const was = state.view;
  const fromApproved = was.startsWith(APPROVED_PREFIX);
  // Taking one link of several away keeps the others: the line names the link, not *No element*.
  const removes = label === NO_ELEMENT && row.slot !== null && keepsAnotherLink(doc, row);
  setRow(doc, row, {
    to: label,
    moved: row.proposed !== UNCLEAR && !fromApproved,
    proposedBy: againBy(row, label),
  });
  state.pick = null;
  state.message = removes
    ? linkRemovedLine(row.requirement.id, elementName(state, row.slot?.label ?? NO_ELEMENT))
    : `${row.requirement.id}: ${elementName(state, label)}.`;
  if (was === UNCLEAR && doc.counts.unclear === 0) {
    next(state);
  } else if (
    was.startsWith(APPROVED_PREFIX) &&
    !doc.rows.some((other) => approvedUnder(other).includes(was.slice(APPROVED_PREFIX.length)))
  ) {
    next(state);
  }
  state.stay = was !== UNCLEAR;
  return true;
}

/**
 * *Moved to X. Put back*, or a link taken away put back: the row is to approve again in the list it
 * was proposed for.
 */
export function putBack(state: LinkingState, identifier: string): void {
  const doc = openDocument(state);
  const row = doc?.byId.get(identifier);
  if (doc === null || row === undefined || state.docIndex === null) {
    return;
  }
  if (!row.moved && !linkRemoved(row)) {
    return;
  }
  if (refuseUnwritable(state, doc)) {
    return;
  }
  keep(state, state.docIndex, [row]);
  setRow(doc, row, { to: null, moved: false, proposedBy: null });
  state.stay = true;
}

/** *Decide later*: the unclear requirement shown goes behind the others. */
export function decideLater(state: LinkingState): void {
  const doc = openDocument(state);
  const shown = unclearView(state);
  if (doc === null || shown === null) {
    return;
  }
  doc.rows.splice(doc.rows.indexOf(shown.row), 1);
  doc.rows.push(shown.row);
  state.stay = false;
}

/** Unfold or fold one row. */
export function toggleRow(state: LinkingState, identifier: string): void {
  const row = openDocument(state)?.byId.get(identifier);
  if (row !== undefined) {
    row.open = !row.open;
    state.stay = true;
  }
}

/** *Show N more fields*: every kept field of one row shown. */
export function showAllKept(state: LinkingState, identifier: string): void {
  const row = openDocument(state)?.byId.get(identifier);
  if (row !== undefined) {
    row.allKept = true;
    state.stay = true;
  }
}

/** *Expand all* / *Collapse all* over the rows rendered: every one open, or none. */
export function expandAll(state: LinkingState): void {
  const list = listView(state);
  if (list === null) {
    return;
  }
  const open = !allExpanded(list);
  for (const row of list.rows) {
    row.open = open;
  }
  state.stay = true;
}

/** Whether *Expand all* reads *Collapse all*: every rendered row is open. */
export function allExpanded(list: ListView): boolean {
  return list.rows.every((row) => row.open);
}

/** *Undo*: the last approval, put or put back, with the view it was made in. */
export function undo(state: LinkingState): void {
  const entry = state.undo[state.undo.length - 1];
  if (entry === undefined || refuseUnwritable(state, state.docs[entry.docIndex])) {
    return;
  }
  state.undo.pop();
  const doc = state.docs[entry.docIndex];
  for (const [id, approvals] of entry.approvals) {
    const snapshots = entry.rows.filter((snapshot) => snapshot.requirement === id);
    const now = rowsOf(doc, id);
    const same =
      now.length === snapshots.length &&
      snapshots.every((snapshot) => doc.byId.get(snapshot.key)?.stored === snapshot.stored);
    if (!same) {
      // Its rows were built again since: build them from the approvals the state held.
      const marks = new Map(snapshots.map((snapshot) => [snapshot.key, snapshot.moved]));
      rebuildRequirement(state, doc, id, approvals, (row) => marks.get(row.key) ?? false);
      continue;
    }
    for (const { key, to, moved, proposedBy } of snapshots) {
      setRow(doc, doc.byId.get(key) as LinkRow, { to, moved, proposedBy });
    }
  }
  state.docIndex = entry.docIndex;
  state.view = entry.view;
  state.pick = null;
  state.shown = SHOWN_STEP;
  state.message = "Undone.";
  state.stay = false;
}

// --- The approvals to write ---------------------------------------------------------

/**
 * The approvals file's entries of *doc* as the state holds them: an approval read that still holds
 * kept as read (its marks too), a new one at the version and fingerprint the person read, an
 * approval that no longer holds kept until it is decided again, a row the model's links decide
 * keeping what it read until its element is approved again, and the foreign ones as read.
 */
export function approvalsOf(state: LinkingState, doc: LinkDocument): Approval[] {
  const approvals = [...doc.byRequirement.keys()].flatMap((id) =>
    requirementApprovals(state, doc, id),
  );
  return [...approvals, ...doc.foreign];
}

/**
 * The approvals of requirement *id* of *doc* as the state holds them: each row's that fits beside
 * the rows' before it, and those it keeps as read ({@link LinkRow.others}) that no row's approval
 * replaces; one approval of no element when every row of a requirement of several has its link
 * taken away.
 */
export function requirementApprovals(
  state: LinkingState,
  doc: LinkDocument,
  id: string,
): Approval[] {
  const rows = rowsOf(doc, id);
  if (rows.length > 1 && rows.every(linkRemoved)) {
    const { version, fingerprint } = rows[0].requirement;
    return [{ requirement: id, version, fingerprint, target: null, proposedBy: "person" }];
  }
  // A row's approval that would name a link or an element twice is dropped, never written: both
  // readers refuse such a file.
  const approvals: Approval[] = [];
  for (const approval of rows.flatMap((row) => rowApproval(state, row) ?? [])) {
    if (fitsBeside(approval, approvals)) {
      approvals.push(approval);
    }
  }
  const others = rows.flatMap((row) => row.others).filter((other) => fitsBeside(other, approvals));
  return [...approvals, ...others];
}

/** Whether *approval* may stand beside *approvals* of its requirement: no slot and no element twice. */
function fitsBeside(approval: Approval, approvals: readonly Approval[]): boolean {
  const key = (address: LinkAddress | null) => (address === null ? null : labelOf(address));
  const alone = (each: Approval) => each.target === null && each.instead === undefined;
  return approvals.every(
    (each) =>
      !alone(each) &&
      !alone(approval) &&
      key(approvalSlot(each)) !== key(approvalSlot(approval)) &&
      (each.target === null || key(each.target) !== key(approval.target)),
  );
}

/** The approval of *row* the state holds, as {@link approvalsOf} writes it; `null`: none. */
function rowApproval(state: LinkingState, row: LinkRow): Approval | null {
  const stored = row.stored;
  const asRead =
    row.to === null
      ? !row.storedHolds || row.model !== null
      : row.model === "linked" ||
        (row.model === null &&
          stored !== null &&
          row.storedHolds &&
          labelOf(stored.target) === row.to);
  if (asRead) {
    return stored;
  }
  // A link of several moved or taken away names the AI's element it decides against.
  const slot = row.slot;
  const instead =
    slot?.ai === true && row.to !== slot.label
      ? state.elements.get(slot.label)?.address
      : undefined;
  if (row.to === null || (slot !== null && row.to === NO_ELEMENT && instead === undefined)) {
    return null;
  }
  // A row approved again: at the version and fingerprint the person read, with no mark.
  const { id, version, fingerprint } = row.requirement;
  const target = row.to === NO_ELEMENT ? null : (state.elements.get(row.to)?.address ?? null);
  const proposedBy = row.proposedBy ?? "person";
  const away = instead === undefined ? {} : { instead };
  return { requirement: id, version, fingerprint, target, proposedBy, ...away };
}

/** The approvals file of *doc* as the state holds it. */
export function approvalsFileOf(state: LinkingState, doc: LinkDocument): ApprovalsFile {
  return {
    kind: APPROVALS_KIND,
    formatVersion: STORE_FORMAT_VERSION,
    document: doc.document,
    approvals: approvalsOf(state, doc),
  };
}

/** Document *index* of *view* read as {@link linkingState} reads it, with its store files *stored*. */
function readDocument(
  state: LinkingState,
  view: LinkView,
  index: number,
  stored: StoredDocument,
): LinkDocument | undefined {
  const viewDocument = view.documents[index];
  if (viewDocument === undefined || state.docs[index] === undefined) {
    return undefined;
  }
  const requirements = view.requirements.filter(
    (requirement) => (requirement.document ?? null) === viewDocument.document,
  );
  const lines = viewLines(view).lines.get(viewDocument.stem) ?? [];
  const name = viewDocumentNames(view)[index];
  return documentOf(viewDocument, requirements, stored, state.elements, lines, name);
}

/**
 * Put *doc*, read again, at *index*, the state's generation advanced; the undo steps of its rows are
 * kept only with *keepUndo* (they name rows by key), and so is a pick open on one of them. When it is
 * the open document and its view shows nothing any more, it opens where its next step is.
 */
function replaceDocument(
  state: LinkingState,
  index: number,
  doc: LinkDocument,
  keepUndo = false,
): void {
  state.docs[index] = doc;
  state.generation += 1;
  if (!keepUndo) {
    const kept = state.undo.filter((entry) => entry.docIndex !== index);
    state.undo.splice(0, state.undo.length, ...kept);
    if (state.pick !== null && doc.byId.has(state.pick)) {
      state.pick = null;
    }
  }
  if (state.docIndex === index) {
    settleView(state);
  }
}

/**
 * Read document *index* again from *view* and its store files *stored*, as {@link linkingState}
 * reads it, the state's generation advanced; the undo steps of its rows go, and so does a pick open
 * on one of them. When it is the open document and its view shows nothing any more, it opens where
 * its next step is.
 */
export function reloadDocument(
  state: LinkingState,
  view: LinkView,
  index: number,
  stored: StoredDocument,
): void {
  const doc = readDocument(state, view, index, stored);
  if (doc !== undefined) {
    replaceDocument(state, index, doc);
  }
}

/**
 * The approvals file of *doc* as its rows read it: each row's approval as the file held it at the
 * last read, whatever the person changed since, and the foreign ones.
 */
function approvalsAsRead(doc: LinkDocument): ApprovalsFile {
  const read = doc.rows.flatMap((row) => [
    ...(row.stored === null ? [] : [row.stored]),
    ...row.others,
  ]);
  return {
    kind: APPROVALS_KIND,
    formatVersion: STORE_FORMAT_VERSION,
    document: doc.document,
    approvals: [...read, ...doc.foreign],
  };
}

/**
 * Build requirement *id*'s rows of *doc* again from *approvals* and its proposals as read, in the
 * place of its rows; each new row unfolded as the row of its link was and
 * marked moved by *moved*. The counts are taken again: an unsaved change.
 */
function rebuildRequirement(
  state: LinkingState,
  doc: LinkDocument,
  id: string,
  approvals: readonly Approval[],
  moved: (row: LinkRow) => boolean = () => false,
): void {
  const old = rowsOf(doc, id);
  if (old.length === 0) {
    return;
  }
  const entries = { proposals: doc.proposalsOf.get(id) ?? [], approvals };
  const rows = requirementRows(old[0].requirement, entries, state.elements, doc.stubs);
  for (const row of rows) {
    const was = old.find((each) => each.key === row.key || each.slot?.label === row.slot?.label);
    row.open = was?.open ?? false;
    row.allKept = was?.allKept ?? false;
    row.moved = moved(row);
  }
  share(doc.counts, old, -1);
  const at = doc.rows.indexOf(old[0]);
  const kept = doc.rows.filter((row) => !old.includes(row));
  kept.splice(Math.min(at, kept.length), 0, ...rows);
  doc.rows.splice(0, doc.rows.length, ...kept);
  const byId = doc.byId as Map<string, LinkRow>;
  for (const row of old) {
    byId.delete(row.key);
  }
  for (const row of rows) {
    byId.set(row.key, row);
  }
  (doc.byRequirement as Map<string, readonly LinkRow[]>).set(id, rows);
  share(doc.counts, rows, 1);
  forgetSplit(doc);
  doc.unsaved = true;
}

/**
 * Read document *index*'s proposals file again, *stored* as read, while its approvals file is as the
 * tab last read or wrote it. Each requirement whose rows keep their keys is built from the approvals
 * its file held at the last read, as before, and each row takes what the person made of it since:
 * its approval, author, `moved` mark and unfolding. So no approval moves, none waiting to be saved
 * is lost, and every undo step stays and restores exactly what it would have restored without the
 * part: an undo step holds what the person changed beside the approval read. A requirement whose
 * rows change shape (a part names another element for it) is built from its approvals as the state
 * holds them, each row's marks kept by its link. The generation advances as at every read, so a page
 * rendered before it approves nothing.
 */
export function reloadProposals(
  state: LinkingState,
  view: LinkView,
  index: number,
  stored: StoredDocument,
): void {
  const before = state.docs[index];
  if (before === undefined) {
    return;
  }
  const approvals = before.writable ? approvalsAsRead(before) : stored.approvals;
  const doc = readDocument(state, view, index, { ...stored, approvals });
  if (doc === undefined) {
    return;
  }
  for (const id of [...doc.byRequirement.keys()]) {
    const was = rowsOf(before, id);
    const now = rowsOf(doc, id);
    if (was.length === 0) {
      continue;
    }
    if (was.length !== now.length || now.some((row) => !before.byId.has(row.key))) {
      const moved = (row: LinkRow) => sameLink(before, row)?.moved ?? false;
      rebuildRequirement(state, doc, id, requirementApprovals(state, before, id), moved);
      continue;
    }
    for (const row of now) {
      const { to, moved, proposedBy, open, allKept } = before.byId.get(row.key) as LinkRow;
      setRow(doc, row, { to, moved, proposedBy });
      row.open = open;
      row.allKept = allKept;
    }
  }
  doc.unsaved = before.unsaved;
  replaceDocument(state, index, doc, true);
}

// --- The canonical bytes ------------------------------------------------------------

/** The order of two links of one requirement: *no element* first, then the address order. */
function slotOrder(left: LinkAddress | null, right: LinkAddress | null): number {
  if (left === null || right === null) {
    return Number(left !== null) - Number(right !== null);
  }
  return addressOrder(left, right);
}

/**
 * The approvals file's text as the store's Python writer writes it (`json.dumps(…, indent=2,
 * ensure_ascii=False, sort_keys=True)` and a final newline; canonicalJson.ts), the approvals in
 * the requirement id order, a requirement's several in the order of the links they decide
 * ({@link approvalSlot}), an approval of no element without `instead` first.
 */
export function approvalsText(file: ApprovalsFile): string {
  const approvals = [...file.approvals].sort(
    (left, right) =>
      idOrder(left.requirement, right.requirement) ||
      slotOrder(approvalSlot(left), approvalSlot(right)),
  );
  return canonicalJsonText({ ...file, approvals });
}
