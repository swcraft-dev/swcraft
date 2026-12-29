// The topics of the *Link Requirements* tab: an element's AI group of more than SPLIT_BAR of a
// document's requirements is shown one topic at a time, each with its own *Approve*.
//
// No `vscode` import, like linkingCore.ts, which imports it. It reads the core's rows through their
// types alone, so no import cycle forms at run time.

import { codePointOrder } from "./canonicalJson";
import type { LinkDocument, LinkRow, ProposalGroup } from "./linkingCore";

// --- A group's topic -----------------------------------------------------------------

/** The longest topic of a group, in code points. */
export const TOPIC_LENGTH = 60;

/** The words a person reads of the requirements without a topic. */
const OTHER = "Other";

/**
 * Whether *value* is a topic as Python's store reader takes one (`requirement_links.py::is_topic`):
 * 1 to {@link TOPIC_LENGTH} code points of one line, no control character (`Cc`: the C0 and C1
 * ranges `TOPIC_PATTERN` refuses), no line or paragraph separator and no lone surrogate. The
 * pattern does not name a surrogate; `is_topic` refuses one all the same, as its string validation
 * cannot read it. A format character and white space alone are read:
 * `propose_links` refuses them in a hand-in, so only a file edited by hand holds one, and the page
 * shows every topic isolated (`<bdi>`), so none reorders the page's words.
 */
export function isTopic(value: unknown): value is string {
  if (typeof value !== "string" || !/^[^\p{Cc}\p{Cs}\u2028\u2029]+$/u.test(value)) {
    return false;
  }
  // Python counts code points; a string's length counts UTF-16 units.
  return [...value].length <= TOPIC_LENGTH;
}

/**
 * *topic* folded to be compared with *Other*: each run of white space one space and the ends
 * trimmed, as `propose_links` folds a topic handed in (`requirement_link_parts.py::_topic`), then
 * case folded as `requirement_link_parts.py::_folded` folds it before its comparison with *other*
 * (upper then lower case, `str.casefold()`'s approximation). The white space matters only for a
 * file edited by hand: every topic handed in is saved folded.
 */
function folded(topic: string): string {
  return topic.trim().split(/\s+/u).join(" ").toUpperCase().toLowerCase();
}

/**
 * The topic the requirements of *group* stand under; `null`: none, so *Other*. Python saves no
 * topic for a group of no element and none that folds to *other*; a proposals file written by hand
 * may hold either, and they are read as Python would have saved them, so a second *Other* never
 * stands beside the first.
 */
export function groupTopic(group: ProposalGroup): string | null {
  const topic = group.topic;
  if (group.target === null || topic === undefined) {
    return null;
  }
  return folded(topic) === OTHER.toLowerCase() ? null : topic;
}

/** The words a person reads of *topic*: its text, or *Other* for the requirements without one. */
export function topicName(topic: string | null): string {
  return topic ?? OTHER;
}

// --- The split -----------------------------------------------------------------------

/** How many of a document's requirements the AI may propose for one element before its group is split by topic. */
export const SPLIT_BAR = 50;

/** The topic a view of a split group shows, and its place among the element's topics. */
export interface ListTopic {
  /** The topic; `null`: *Other*. */
  topic: string | null;
  /** Its place in the element's topics, from 1. */
  position: number;
  /** How many topics the element has. */
  count: number;
}

/** The order of an element's topics with their counts: the most first, ties in code point order, *Other* last. */
function topicOrder(
  [first, many]: [string | null, number],
  [second, more]: [string | null, number],
): number {
  if ((first === null) !== (second === null)) {
    return first === null ? 1 : -1;
  }
  return more - many || codePointOrder(first ?? "", second ?? "");
}

/**
 * Each document's split, by the document read: its rows' groups and topics change after the read
 * only when a check's answer is shown or hidden again, which forgets it ({@link forgetSplit}).
 */
const SPLITS = new WeakMap<LinkDocument, ReadonlyMap<string, readonly (string | null)[]>>();

/** Forget *doc*'s split: a row's group or topic changed, so the next read of it computes it again. */
export function forgetSplit(doc: LinkDocument): void {
  SPLITS.delete(doc);
}

/**
 * The topics of each element whose AI group in *doc* is split, in {@link topicOrder}: the AI proposes
 * more than {@link SPLIT_BAR} of the document's requirements for it, at least one with a topic. Each
 * is counted open, approved, moved or decided again alike, so neither the split nor the order moves
 * while the group is approved or after a read again. *No element* is never split: its rows carry no
 * topic ({@link groupTopic}). Computed once per document read, and again after a check's answer is
 * shown or hidden ({@link forgetSplit}): the order of its rows changes no count.
 */
export function splitTopics(doc: LinkDocument): ReadonlyMap<string, readonly (string | null)[]> {
  const known = SPLITS.get(doc);
  if (known !== undefined) {
    return known;
  }
  const split = computeSplit(doc);
  SPLITS.set(doc, split);
  return split;
}

function computeSplit(doc: LinkDocument): Map<string, (string | null)[]> {
  const counts = new Map<string, Map<string | null, number>>();
  for (const row of doc.rows) {
    if (row.aiGroup === null) {
      continue;
    }
    const topics = counts.get(row.aiGroup) ?? new Map<string | null, number>();
    topics.set(row.topic, (topics.get(row.topic) ?? 0) + 1);
    counts.set(row.aiGroup, topics);
  }
  const split = new Map<string, (string | null)[]>();
  for (const [label, topics] of counts) {
    const all = [...topics.values()].reduce((sum, count) => sum + count, 0);
    const named = [...topics.keys()].some((topic) => topic !== null);
    if (all > SPLIT_BAR && named) {
      const ordered = [...topics].sort(topicOrder).map(([topic]) => topic);
      split.set(label, ordered);
    }
  }
  return split;
}

/** Element *label*'s topics in their order when its group in *doc* is split, else `null`. */
export function elementTopics(doc: LinkDocument, label: string): readonly (string | null)[] | null {
  return splitTopics(doc).get(label) ?? null;
}

/** Element *label*'s topics with requirements still to approve, each with that count, in the topics' order. */
export function openTopics(doc: LinkDocument, label: string): [string | null, number][] {
  const open = new Map<string | null, number>();
  for (const row of doc.rows) {
    if (row.to === null && row.proposed === label) {
      open.set(row.topic, (open.get(row.topic) ?? 0) + 1);
    }
  }
  const topics = (elementTopics(doc, label) ?? []).filter((topic) => open.has(topic));
  return topics.map((topic) => [topic, open.get(topic) ?? 0]);
}

/** The place of *topic* among *topics*, an element's topics in their order; `null` when they do not hold it. */
export function topicPlace(
  topics: readonly (string | null)[] | null,
  topic: string | null,
): ListTopic | null {
  const position = topics === null ? 0 : topics.indexOf(topic) + 1;
  return topics === null || position === 0 ? null : { topic, position, count: topics.length };
}

/**
 * Sort *rows*, approved for element *label* whose topics are *topics*, topic by topic; the rows the AI
 * did not propose for the element first. The sort is stable, so a topic's rows keep their order.
 */
export function sortByTopic(
  rows: LinkRow[],
  label: string,
  topics: readonly (string | null)[],
): void {
  const rank = (row: LinkRow) => (row.aiGroup === label ? topics.indexOf(row.topic) : -1);
  rows.sort((a, b) => rank(a) - rank(b));
}

// --- The view of a topic -------------------------------------------------------------

/**
 * The view key of element *label*'s topic *topic* (`null`: *Other*): the two apart by a line
 * break, which a topic, one line, never holds.
 */
export function topicKey(label: string, topic: string | null): string {
  return `${label}\n${topic ?? ""}`;
}

/** The element and the topic a topic's view key names, or `null` for any other view. */
export function topicOfView(view: string): { label: string; topic: string | null } | null {
  const at = view.lastIndexOf("\n");
  if (at < 0) {
    return null;
  }
  const topic = view.slice(at + 1);
  return { label: view.slice(0, at), topic: topic === "" ? null : topic };
}

/**
 * The view *label* opens on: a split group shows one topic at a time, its first still to approve
 * (after *after*, the next one, from the start again after the last); any other view is itself.
 */
export function elementView(doc: LinkDocument, label: string, after?: string | null): string {
  const open = openTopics(doc, label).map(([topic]) => topic);
  if (open.length === 0) {
    return label;
  }
  const topics = elementTopics(doc, label) ?? [];
  const from = after === undefined ? -1 : topics.indexOf(after);
  const next = open.find((topic) => topics.indexOf(topic) > from);
  return topicKey(label, next === undefined ? open[0] : next);
}
