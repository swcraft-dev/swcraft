// Pure logic of the panel review: the pending record's reader, which records a window shows, the
// Pending Change Sets view's nodes, the review tab's page, the approval check and the decision
// record with its first-answer-wins write.
//
// The other half is `packages/mcp/src/swcraft_mcp/panel_review.py`. The server writes
// `<id>.<question>.pending.json` into `<SWCraft home>/reviews/` and waits; this side
// writes `<id>.<question>.decision.json` beside it, accepted only when `format`,
// `change_set_id`, `question`, `wait` and `digest` all equal the server's record. `wait` is drawn
// afresh for every wait, so a decision never answers another wait filed under the same name. The
// record formats are that module's, key for key; `fixtures/review/` holds one record of each kind
// and both halves' tests read them. `panel.json` beside them says which questions this side draws.
//
// No `vscode` import: it runs under plain `node --test`; reviewTabs.ts's `ReviewTabs` drives the
// tabs and the view's rows, reviewAdapter.ts draws the tree, and commands.ts registers the view.
// `writeDecision` and `writePanelRecord` are the functions that write a file, and both take `fs` as a
// parameter.
//
// What it does **not** reach: neither the digest nor the wait token is a secret, so the binding of
// an approval to the shown text holds only against a writer that goes through this tab; a process
// with the user's full rights can write a decision of its own. The panel review's strength is the
// client's confinement to its workspace.

import { createHash, randomBytes } from "node:crypto";
import type * as nodeFs from "node:fs";
import * as path from "node:path";

import { type Platform, platformPath } from "./toolchain";

/** The record format both halves write. Any other value is refused. */
export const REVIEW_FORMAT = 2;

/**
 * How old a pending record's mtime may be and still belong to a live wait: four missed heartbeats
 * (the server refreshes it every 15 s). `panel_review.py`'s `STALE_SECONDS` is the same bound, and
 * the shared-vector tests on both sides assert the same literal.
 */
export const STALE_MS = 60_000;

/** The directory under the SWCraft home both halves meet in. */
export const REVIEWS_DIRNAME = "reviews";

export const PENDING_SUFFIX = ".pending.json";
export const DECISION_SUFFIX = ".decision.json";
const TMP_SUFFIX = ".tmp";

/**
 * The questions this side can draw: a change set's delta, then (only after it) its safety question, a
 * new change plan, and whether to stop a plan under way. `panel.json` names them to the server
 * (`panelRecord`).
 */
export const QUESTIONS = ["delta", "safety", "plan", "plan-stop"] as const;
export type Question = (typeof QUESTIONS)[number];

/** Whether *question* is about a whole plan: its record has a plan's id and no baseline. */
export function isPlanQuestion(question: unknown): boolean {
  return question === "plan" || question === "plan-stop";
}

/** An answer; `canAnswer` says which question takes which. `stop` ends a change plan. */
const DECISIONS = ["approve", "reject", "stop"] as const;
export type Decision = (typeof DECISIONS)[number];

/**
 * The change-set id, as the engine allocates it (`editing/audit.py`'s `CHANGE_SET_ID_PATTERN`). It
 * becomes a file name, so a record carrying any other id is refused first.
 */
export const CHANGE_SET_ID_PATTERN = /^cs-[0-9]{8}T[0-9]{6}Z-[0-9a-f]{6}$/;

/** A change plan's id, the `change_set_id` of a plan question. It becomes a file name too. */
export const PLAN_ID_PATTERN = /^pl-[0-9]{8}T[0-9]{6}Z-[0-9a-f]{6}$/;

const DIGEST_PATTERN = /^sha256:[0-9a-f]{64}$/;
/** `panel_review.new_wait_token`'s shape: 32 lowercase hex digits. */
const WAIT_PATTERN = /^[0-9a-f]{32}$/;
/** `created`, as `panel_review._utc` writes it. */
const UTC_PATTERN = /^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z$/;

/** The line a tab shows when its record vanished. */
export const NO_LONGER_WAITING =
  "No longer waiting: answered elsewhere, or the assistant stopped waiting.";
/** The line a tab shows when another window answered first. */
export const ALREADY_ANSWERED = "This question was already answered.";
/**
 * The line a tab shows, its buttons left live, when the click met an answer to an earlier copy of
 * the question (put back under a fresh wait token) still at the decision name: the server clears
 * that answer, so the question is still open.
 */
export const EARLIER_ANSWER_IN_PLACE =
  "Not sent: an answer to an earlier copy of this question was still in place. Choose again.";
/** A row's label when the assistant stated no intent. */
export const NO_INTENT = "(no intent given)";
/** The tab's header, above the meta line. */
export const REVIEW_HEADER = "Change set waiting for your decision";
/** The header of a plan question's tab. */
export const PLAN_HEADER = "Plan waiting for your decision";
/** The header of the question whether to stop a plan. */
export const PLAN_STOP_HEADER = "Stop this plan?";
/** Why an answer the question does not take writes nothing. */
export const NOT_AN_ANSWER = "This question does not take that answer.";

/** The bound a project or client name is flattened to in the meta line and the tooltip. */
const NAME_LIMIT = 80;

// --- The pending record -----------------------------------------------------

/** One pending question, as `panel_review.pending_record` writes it. */
export interface PendingRecord {
  format: typeof REVIEW_FORMAT;
  /** What the question is about: a change set's id, or the plan's on a question about a whole plan. */
  change_set_id: string;
  question: Question;
  /** The server's token for this one wait; a decision carries it back. */
  wait: string;
  /** The model state the change set starts from; a plan has none. */
  baseline: string | null;
  project: { name: string; manifest: string };
  /** The MCP client's own `clientInfo.name`, for information only; nothing decides on it. */
  client: string | null;
  intent: string | null;
  text: string;
  digest: string;
  created: string;
  /**
   * The warning's lines in `text`, `[start, end)`, present only on a delta question carrying the
   * warning (`review.py::DeltaReview`). `unknown` on purpose: it decides a highlight only, so a bad
   * value costs the highlight (`warningSpan`), never the record.
   */
  warning_lines?: unknown;
  /**
   * The change plan this question is, or belongs to: `{title, items: [{title, state}]}`.
   * `unknown` for the reason `warning_lines` is: `planView` reads it, and a bad value costs the strip
   * and *Stop the plan*, never the record.
   */
  plan?: unknown;
}

/** A file's record, or why it is none, with the `project.manifest` it names when it names one. */
export type ParseResult =
  | { ok: true; record: PendingRecord }
  | { ok: false; reason: string; manifest?: string };

const PENDING_KEYS = [
  "format",
  "change_set_id",
  "question",
  "wait",
  "baseline",
  "project",
  "client",
  "intent",
  "text",
  "digest",
  "created",
] as const;
/** Every key a record may hold; `warning_lines` and `plan` are the two it may leave out. */
const ALLOWED_KEYS: readonly string[] = [...PENDING_KEYS, "warning_lines", "plan"];
const PROJECT_KEYS = ["name", "manifest"] as const;

function isObject(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

function sameKeys(value: Record<string, unknown>, keys: readonly string[]): boolean {
  const own = Object.keys(value);
  return own.length === keys.length && keys.every((key) => Object.hasOwn(value, key));
}

/**
 * The pending record in *text*, or the reason it is not one.
 *
 * Strict, like the server's decision reader: exactly the record's keys (`warning_lines` and `plan`
 * may be absent and are not checked here), each of its type, `format` the number 2 (a boolean is not
 * a format), an id of the question's own kind (a plan's when `isPlanQuestion`, a change set's
 * otherwise), a `baseline` that is `null` with a plan's id and a string otherwise, a 32-hex-digit
 * wait token and a `sha256:<hex>` digest. Whether the digest is the text's is `checkApproval`'s
 * question, at click time.
 */
export function parsePending(text: string): ParseResult {
  let value: unknown;
  try {
    value = JSON.parse(text);
  } catch {
    return { ok: false, reason: "not JSON" };
  }
  if (!isObject(value)) {
    return { ok: false, reason: "not a JSON object" };
  }
  const reason = whyNoRecord(value);
  if (reason === undefined) {
    return { ok: true, record: value as unknown as PendingRecord };
  }
  const manifest = isObject(value.project) ? value.project.manifest : undefined;
  return typeof manifest === "string" ? { ok: false, reason, manifest } : { ok: false, reason };
}

/** The first rule of `parsePending` that *value* breaks, or `undefined` when it is a record. */
function whyNoRecord(value: Record<string, unknown>): string | undefined {
  for (const key of PENDING_KEYS) {
    if (!Object.hasOwn(value, key)) {
      return `no ${key}`;
    }
  }
  // Every key is present, so a set that is not exactly the record's has an unknown one.
  if (!Object.keys(value).every((key) => ALLOWED_KEYS.includes(key))) {
    return "an unknown key";
  }
  if (value.format !== REVIEW_FORMAT) {
    return "an unknown format";
  }
  const id = value.change_set_id;
  const isPlan = isPlanQuestion(value.question);
  const idPattern = isPlan ? PLAN_ID_PATTERN : CHANGE_SET_ID_PATTERN;
  if (typeof id !== "string" || !idPattern.test(id)) {
    return "an invalid change_set_id";
  }
  if (
    typeof value.question !== "string" ||
    !(QUESTIONS as readonly string[]).includes(value.question)
  ) {
    return "an unknown question";
  }
  if (typeof value.wait !== "string" || !WAIT_PATTERN.test(value.wait)) {
    return "an invalid wait";
  }
  const project = value.project;
  if (
    !isObject(project) ||
    !sameKeys(project, PROJECT_KEYS) ||
    typeof project.name !== "string" ||
    typeof project.manifest !== "string"
  ) {
    return "an invalid project";
  }
  for (const key of ["client", "intent"] as const) {
    if (value[key] !== null && typeof value[key] !== "string") {
      return `an invalid ${key}`;
    }
  }
  if (isPlan ? value.baseline !== null : typeof value.baseline !== "string") {
    return "an invalid baseline";
  }
  if (typeof value.text !== "string") {
    return "an invalid text";
  }
  if (typeof value.digest !== "string" || !DIGEST_PATTERN.test(value.digest)) {
    return "an invalid digest";
  }
  const stamp = value.created;
  if (typeof stamp !== "string" || !UTC_PATTERN.test(stamp) || Number.isNaN(Date.parse(stamp))) {
    return "an invalid created";
  }
  return undefined;
}

// --- The change plan a question belongs to ----------------------------------

/** An item's state: in the model, the one in review, or not settled yet. */
const PLAN_ITEM_STATES = ["committed", "in_review", "open"] as const;
export type PlanItemState = (typeof PLAN_ITEM_STATES)[number];

export interface PlanItem {
  title: string;
  state: PlanItemState;
}

/** A record's checked `plan` key. */
export interface PlanView {
  title: string;
  items: PlanItem[];
  /**
   * The item the plan stands at, counted from 1: the one in review, or on the question whether to stop
   * the next one. `null` on a plan that has not started.
   */
  current: number | null;
}

/** How many items a plan may have: `change_plans.MAX_ITEMS`. */
export const PLAN_ITEMS_MAX = 20;
/** How long an item's title may be: `plan_review.TITLE_LIMIT`. */
export const ITEM_TITLE_LIMIT = 120;
/** How long a plan's title, its intent, may be: `plan_review.SENTENCE_LIMIT`. */
export const PLAN_TITLE_LIMIT = 200;

function isPlanItem(value: unknown): value is PlanItem {
  return (
    isObject(value) &&
    typeof value.title === "string" &&
    (PLAN_ITEM_STATES as readonly unknown[]).includes(value.state)
  );
}

/**
 * The item of *items* that *question* asks about, counted from 1: the one in review for an item, the
 * first open one for the question whether to stop, `null` for a new plan; `undefined` when the states
 * are not the question's, since only an item's question has an item in review, and one of them.
 */
function currentItem(question: Question, items: readonly PlanItem[]): number | null | undefined {
  const inReview = items.filter((item) => item.state === "in_review").length;
  if (inReview !== (question === "delta" ? 1 : 0)) {
    return undefined;
  }
  if (question === "plan") {
    return null;
  }
  const state = question === "delta" ? "in_review" : "open";
  return items.findIndex((item) => item.state === state) + 1 || undefined;
}

/**
 * *record*'s `plan` key, or `undefined` when there is none, the question is a safety one, or the
 * value is not a plan: a title and 1 to 20 items in states its question can have (`currentItem`).
 * Titles come out flat and bounded; `reviewHtml` escapes them. Presentation only: what the user
 * answers for is `text`.
 */
export function planView(record: PendingRecord): PlanView | undefined {
  const value = record.plan;
  if (record.question === "safety" || !isObject(value) || typeof value.title !== "string") {
    return undefined;
  }
  const { items } = value;
  if (!Array.isArray(items) || items.length < 1 || items.length > PLAN_ITEMS_MAX) {
    return undefined;
  }
  if (!items.every(isPlanItem)) {
    return undefined;
  }
  const current = currentItem(record.question, items);
  if (current === undefined) {
    return undefined;
  }
  return {
    title: flattenLine(value.title, PLAN_TITLE_LIMIT),
    items: items.map(({ title, state }) => ({
      title: flattenLine(title, ITEM_TITLE_LIMIT),
      state,
    })),
    current,
  };
}

/** The plan and number of the item *record*'s delta question is about, or `undefined`. */
function planItemOf(record: PendingRecord): { plan: PlanView; number: number } | undefined {
  const plan = record.question === "delta" ? planView(record) : undefined;
  return plan === undefined || plan.current === null ? undefined : { plan, number: plan.current };
}

/**
 * Whether *decision* can answer *record*. The question whether to stop a plan takes `stop` and
 * `reject` (keep it), so that `approve` never means *stop*; every other takes `approve` and `reject`,
 * and a plan item's delta question `stop` too.
 */
function canAnswer(record: PendingRecord, decision: Decision): boolean {
  if (record.question === "plan-stop") {
    return decision !== "approve";
  }
  return decision !== "stop" || planItemOf(record) !== undefined;
}

// --- Which records a window shows -------------------------------------------

/** `<SWCraft home>/reviews`, spelled the way *platform* spells paths. */
export function reviewsDir(home: string, platform: Platform): string {
  return platformPath(platform).join(home, REVIEWS_DIRNAME);
}

function normalisedPath(value: string, platform: Platform): string {
  if (platform !== "windows") {
    return value;
  }
  // `/` as the separator, then case-insensitive: the server writes `Path.resolve().as_posix()`
  // (`C:/Users/…`) while `realpathSync.native` answers `C:\Users\…`.
  return value.replace(/\\/g, "/").toLowerCase();
}

/**
 * Whether *a* and *b* name the same file: exact on POSIX; on Windows with `/` as the separator and
 * case-insensitively, the drive letter included. No `..` or link is resolved: both sides are real
 * paths already (`Path.resolve()` on the server, `fs.realpathSync.native` here).
 */
export function samePath(a: string, b: string, platform: Platform): boolean {
  return normalisedPath(a, platform) === normalisedPath(b, platform);
}

/** Whether a pending record last modified at *mtimeMs* belongs to a live wait at *nowMs*. */
export function isLive(mtimeMs: number, nowMs: number): boolean {
  return nowMs - mtimeMs < STALE_MS;
}

/** The key a tab and a row are known by: `<id>.<question>`, the id a change set's or a plan's. */
export function reviewKey(record: Pick<PendingRecord, "change_set_id" | "question">): string {
  return `${record.change_set_id}.${record.question}`;
}

/**
 * The identity of one pending record. The key alone is not one: another project's server can draw the
 * same id in the same second, so a tab answers only the record whose identity it rendered. A record
 * restored after a sweep carries a fresh wait token, so its tab opens afresh.
 */
export function reviewIdentity(record: PendingRecord): string {
  return JSON.stringify([
    record.change_set_id,
    record.question,
    record.wait,
    record.project.manifest,
    record.baseline,
    record.digest,
    record.created,
  ]);
}

/** Whether *a* and *b* are the same pending record by `reviewIdentity`. */
export function sameReview(a: PendingRecord, b: PendingRecord): boolean {
  return reviewIdentity(a) === reviewIdentity(b);
}

/** The pending record's file name. */
export function pendingFileName(record: Pick<PendingRecord, "change_set_id" | "question">): string {
  return `${reviewKey(record)}${PENDING_SUFFIX}`;
}

/** The decision record's file name. */
export function decisionFileName(
  record: Pick<PendingRecord, "change_set_id" | "question">,
): string {
  return `${reviewKey(record)}${DECISION_SUFFIX}`;
}

// --- What the view and the tab say ------------------------------------------

/**
 * *text* as one bounded line: every control, format or separator code point becomes a space.
 * `project.name` is free text an agent's file tools can edit, so it never reaches a line
 * unflattened.
 */
export function flattenLine(text: string, limit: number): string {
  const flat = text.replace(/[\p{Cc}\p{Cf}\p{Zl}\p{Zp}]/gu, " ");
  const points = Array.from(flat);
  return points.length <= limit ? flat : `${points.slice(0, limit - 1).join("")}…`;
}

/** The HH:MM of *iso* at *utcOffsetMinutes* from UTC. */
export function clockTime(iso: string, utcOffsetMinutes: number): string {
  const shifted = new Date(Date.parse(iso) + utcOffsetMinutes * 60_000);
  const hh = String(shifted.getUTCHours()).padStart(2, "0");
  const mm = String(shifted.getUTCMinutes()).padStart(2, "0");
  return `${hh}:${mm}`;
}

/** This machine's offset from UTC at *iso*, for `clockTime`; the host passes it. */
export function localUtcOffsetMinutes(iso: string): number {
  return -new Date(Date.parse(iso)).getTimezoneOffset();
}

function questionWords(record: PendingRecord): string {
  const item = planItemOf(record);
  if (item !== undefined) {
    return `item ${item.number} of ${item.plan.items.length}`;
  }
  if (record.question === "plan-stop") {
    return "stop the plan or keep it";
  }
  // *Safety*, not *weakened check*: the second question can be a partition trust granted, which
  // weakens nothing (`review.py::render_safety_review`).
  return `${record.question} question`;
}

/** The record's intent as one line, or *"(no intent given)"*: a row's label and the tab's title. */
export function intentLabel(record: PendingRecord): string {
  return record.intent ? flattenLine(record.intent, Number.POSITIVE_INFINITY) : NO_INTENT;
}

/**
 * The tab's title, unescaped: *"Review: <intent>"*, flattened, or *"Review: (no intent given)"*;
 * *"Plan: …"* on a plan question, *"Stop the plan? …"* and *"Item 2 of 4: …"* on a plan item's.
 */
export function reviewTabTitle(record: PendingRecord): string {
  const item = planItemOf(record);
  if (item !== undefined) {
    return `Item ${item.number} of ${item.plan.items.length}: ${intentLabel(record)}`;
  }
  if (record.question === "plan-stop") {
    return `Stop the plan? ${intentLabel(record)}`;
  }
  return `${record.question === "plan" ? "Plan" : "Review"}: ${intentLabel(record)}`;
}

/** One item of the meta line under the header: a label and its value, unescaped. */
export interface MetaItem {
  label: string;
  value: string;
}

/**
 * The meta line under the header: the project's name, the client's name (left out when the server
 * did not know it), the change set's or the plan's id and *Waiting since*. Names are flattened; `reviewHtml`
 * escapes everything.
 */
export function metaItems(record: PendingRecord, utcOffsetMinutes: number): MetaItem[] {
  const items: MetaItem[] = [
    { label: "Project", value: flattenLine(record.project.name, NAME_LIMIT) },
  ];
  if (record.client !== null) {
    items.push({ label: "Client", value: flattenLine(record.client, NAME_LIMIT) });
  }
  items.push(
    { label: isPlanQuestion(record.question) ? "Plan" : "Change set", value: record.change_set_id },
    { label: "Waiting since", value: clockTime(record.created, utcOffsetMinutes) },
  );
  return items;
}

/**
 * The sentence beside the buttons until an answer, a refusal or a vanished
 * record replaces it. The wait has no deadline, so it names no time.
 */
export const WAITING_LINE =
  "The assistant waits until you answer. Closing this tab does not answer; the Pending Change Sets view reopens it.";

/** One row of the Pending Change Sets view. */
export interface ReviewNode {
  key: string;
  changeSetId: string;
  /** `undefined` on the row of a question this extension cannot read: there is no tab to open. */
  question: Question | undefined;
  label: string;
  description: string;
  tooltip: string;
}

/** The order the view and the tabs know records in: oldest first, then by id, then delta before safety. */
export function compareRecords(a: PendingRecord, b: PendingRecord): number {
  return (
    a.created.localeCompare(b.created) ||
    a.change_set_id.localeCompare(b.change_set_id) ||
    QUESTIONS.indexOf(a.question) - QUESTIONS.indexOf(b.question)
  );
}

/**
 * The view's rows in `compareRecords`' order: the intent as label, the question and its time as
 * description (*"item 2 of 4"* for a plan's item), the id and project name as tooltip. *records* comes from
 * `windowReviews`, already live and sorted, so the view does not filter again.
 */
export function reviewNodes(
  records: readonly PendingRecord[],
  utcOffsetMinutes: number,
): ReviewNode[] {
  return records.map((record) => ({
    key: reviewKey(record),
    changeSetId: record.change_set_id,
    question: record.question,
    label: intentLabel(record),
    description: `${questionWords(record)}, since ${clockTime(record.created, utcOffsetMinutes)}`,
    tooltip: `${record.change_set_id}\n${flattenLine(record.project.name, NAME_LIMIT)}`,
  }));
}

/** The label of the row of a question this extension cannot read. */
export const UNREADABLE_LABEL = "Question made by another SWCraft release";

/**
 * The rows of the live questions this extension cannot read, by `windowReviews`' *unreadable*: each
 * says what to do, and none opens a tab.
 */
export function unreadableNodes(keys: readonly string[]): ReviewNode[] {
  return keys.map((key) => ({
    key,
    changeSetId: key.slice(0, key.lastIndexOf(".")),
    question: undefined,
    label: UNREADABLE_LABEL,
    description: "cannot be shown here",
    tooltip:
      "An assistant waits for an answer this extension cannot show. Update SWCraft and the " +
      "SWCraft extension to the same release, then ask the assistant again.",
  }));
}

/** *text* with the five HTML-significant characters escaped. */
export function escapeHtml(text: string): string {
  return text
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;")
    .replace(/'/g, "&#39;");
}

/** ` name="value"`, the value escaped: an attribute of a page's element. */
export function attribute(name: string, value: string): string {
  return ` ${name}="${escapeHtml(value)}"`;
}

/** Whether a page's *message* holds exactly *keys*, no more and no fewer. */
export function exactKeys(message: Record<string, unknown>, keys: readonly string[]): boolean {
  const present = Object.keys(message).sort();
  const wanted = [...keys].sort();
  return present.length === wanted.length && wanted.every((key, at) => present[at] === key);
}

/** *count* and *noun*, *many* when the count is not one. */
export function plural(count: number, noun: string, many = `${noun}s`): string {
  return `${count} ${count === 1 ? noun : many}`;
}

/** A CSP nonce's alphabet (base64); anything else could break out of its attribute. */
const NONCE_PATTERN = /^[A-Za-z0-9+/]+={0,2}$/;

/** A fresh nonce for one render of the tab. */
export function newNonce(): string {
  return randomBytes(18).toString("base64");
}

/** The Content Security Policy of the tab: nothing but the one nonce'd style and script. */
export function reviewCsp(nonce: string): string {
  return `default-src 'none'; style-src 'nonce-${nonce}'; script-src 'nonce-${nonce}'`;
}

/**
 * The tab's one script. It computes `sha256` over the `<pre>`'s `textContent` itself and posts
 * `{ decision, digest }`; it never reads a digest from the page. The host answers a refusal with
 * `{ type: "disable", line }` (every button disabled, the line shown), and a click that wrote
 * nothing but may be repeated with `{ type: "note", line }` (the line shown, the buttons live).
 */
export const REVIEW_SCRIPT = `(() => {
  const vscode = acquireVsCodeApi();
  const text = document.getElementById("text");
  const status = document.getElementById("status");
  const buttons = Array.from(document.querySelectorAll("button[data-decision]"));
  const disable = (line) => {
    for (const button of buttons) button.disabled = true;
    status.textContent = line;
  };
  const decide = async (decision) => {
    for (const button of buttons) button.disabled = true;
    try {
      const bytes = new TextEncoder().encode(text.textContent);
      const hash = new Uint8Array(await crypto.subtle.digest("SHA-256", bytes));
      let hex = "";
      for (const byte of hash) hex += byte.toString(16).padStart(2, "0");
      vscode.postMessage({ decision, digest: "sha256:" + hex });
    } catch (error) {
      disable("The answer could not be sent: " + String(error));
    }
  };
  for (const button of buttons) {
    button.addEventListener("click", () => {
      void decide(button.dataset.decision);
    });
  }
  window.addEventListener("message", (event) => {
    const message = event.data;
    if (message && message.type === "disable" && typeof message.line === "string") {
      disable(message.line);
    } else if (message && message.type === "note" && typeof message.line === "string") {
      for (const button of buttons) button.disabled = false;
      status.textContent = message.line;
    }
  });
})();`;

/** The deepest indent with a rule of its own; a deeper line wraps as this one does. */
const DEEPEST_INDENT = 40;

/** One rule per indent: a wrapped line goes on two characters deeper than it began, never at the edge. */
const INDENT_STYLE = Array.from({ length: DEEPEST_INDENT }, (_, index) => {
  const hang = `${index + 3}ch`;
  return `pre .i${index + 1} { padding-left: ${hang}; text-indent: -${hang}; }`;
}).join("\n");

// Every colour is a VS Code theme variable, so the tab follows the user's
// theme; the three operation tints are the theme's chart colours.
const REVIEW_STYLE = `body { font-family: var(--vscode-font-family); font-size: var(--vscode-font-size);
  color: var(--vscode-foreground); background: var(--vscode-editor-background);
  margin: 0; padding: 18px 24px 24px; display: grid; gap: 14px; }
header { display: grid; gap: 4px; }
h1 { margin: 0; font-size: 16px; font-weight: 600; color: var(--vscode-foreground); }
.meta { display: flex; flex-wrap: wrap; gap: 6px 18px; font-size: 12px;
  color: var(--vscode-descriptionForeground); }
.meta b { font-weight: 500; color: var(--vscode-foreground); }
pre { margin: 0; padding: 14px 16px; border-radius: 4px; overflow-x: auto; white-space: pre-wrap;
  overflow-wrap: break-word;
  font-family: var(--vscode-editor-font-family); font-size: var(--vscode-editor-font-size);
  line-height: 1.5; color: var(--vscode-foreground);
  background: var(--vscode-textCodeBlock-background); border: 1px solid var(--vscode-panel-border); }
pre .ln { display: block; }
${INDENT_STYLE}
pre .q { font-weight: 600; }
pre .op-create { color: var(--vscode-charts-green); }
pre .op-update { color: var(--vscode-charts-blue); }
pre .op-remove { color: var(--vscode-charts-red); }
pre .warn { display: inline-block; min-width: 100%; box-sizing: border-box; padding: 6px 8px;
  border-radius: 3px; background: var(--vscode-inputValidation-warningBackground);
  border: 1px solid var(--vscode-inputValidation-warningBorder); }
pre .warn::before { content: "⚠ "; color: var(--vscode-editorWarning-foreground); }
.actions { display: flex; flex-wrap: wrap; gap: 10px; align-items: center; }
button { font: inherit; font-weight: 600; padding: 7px 16px; border: none; border-radius: 3px;
  cursor: pointer; }
.approve { color: var(--vscode-button-foreground); background: var(--vscode-button-background); }
.approve:hover:not(:disabled) { background: var(--vscode-button-hoverBackground); }
.reject { color: var(--vscode-button-secondaryForeground);
  background: var(--vscode-button-secondaryBackground); }
.reject:hover:not(:disabled) { background: var(--vscode-button-secondaryHoverBackground); }
button:disabled { opacity: 0.5; cursor: default; }
.wait { margin-left: auto; font-size: 12px; color: var(--vscode-descriptionForeground); }`;

/** A delta entry's headline: its indent and position, then the operation word. */
const ENTRY_LINE = /^(\s+\d+\. )(create|update|remove)\b/;

/**
 * The warning's `[start, end)` lines, or `undefined` when *value* is not two non-negative integers,
 * in order, not empty, within *lineCount*. Anything else is no highlight, never a broken record.
 */
export function warningSpan(value: unknown, lineCount: number): [number, number] | undefined {
  if (!Array.isArray(value) || value.length !== 2) {
    return undefined;
  }
  const [first, past] = value as number[];
  if (!Number.isSafeInteger(first) || !Number.isSafeInteger(past)) {
    return undefined;
  }
  return first >= 0 && first < past && past <= lineCount ? [first, past] : undefined;
}

/**
 * *text* as the `<pre>`'s inner HTML: every line escaped, a delta entry line's operation word
 * (`  <n>. <operation> <address>`) in a tint span, the last non-empty line (the question) in an
 * emphasis span, and the *warningLines* in one warning span. An indented line is a block of its own
 * with a hanging indent, so what wraps stays under its line and cannot pass for another one.
 *
 * Presentation only: the spans wrap already-escaped pieces and every `\n` is kept, so
 * the `textContent` the script digests is exactly *text*; the warning mark is `::before`, outside
 * `textContent`. The highlight comes from the server's *warningLines*, **never** from the words on
 * a line: the text holds the assistant's intent, which can spell `WARNING:` too.
 */
export function textHtml(text: string, warningLines?: unknown): string {
  const lines = text.split("\n");
  const warning = warningSpan(warningLines, lines.length);
  let question = -1;
  for (let index = lines.length - 1; index >= 0; index--) {
    if (lines[index].trim() !== "") {
      question = index;
      break;
    }
  }
  const rendered = lines.map((line, index) => {
    if (index === question) {
      return `<span class="q">${escapeHtml(line)}</span>`;
    }
    const entry = ENTRY_LINE.exec(line);
    if (entry === null) {
      return escapeHtml(line);
    }
    const [head, prefix, operation] = entry;
    return `${escapeHtml(prefix)}<span class="op-${operation}">${operation}</span>${escapeHtml(line.slice(head.length))}`;
  });
  const [start, end] = warning ?? [-1, -1];
  return rendered
    .map((html, index) => {
      const newline = index === lines.length - 1 ? "" : "\n";
      const indent = index === question ? 0 : lines[index].search(/[^ ]/);
      // A block ends its own line, so it holds the newline; the warning's box does not, and the
      // newline after its last line stands outside.
      const inside = index === end - 1 ? "" : newline;
      const shown =
        indent > 0
          ? `<span class="ln i${Math.min(indent, DEEPEST_INDENT)}">${html}${inside}</span>`
          : `${html}${inside}`;
      const opened = index === start ? `<span class="warn">${shown}` : shown;
      return index === end - 1 ? `${opened}</span>${newline}` : opened;
    })
    .join("");
}

/**
 * The review tab's document around *body*: the CSP allowing only the one nonce'd style and script,
 * `REVIEW_STYLE` (plus *style*, when given, in the same `<style>`), *title* escaped, *body* as
 * given (already escaped), then *script* when there is one.
 *
 * Both button tabs are built with it: the review tab and the imports' tab (`importTabCore.ts`),
 * which looks as this one but has no foot (`FOOT_STYLE`). Sharing the page shares nothing of the review channel. A
 * *nonce* outside base64 throws, since it is written into two attributes.
 */
export function reviewTabPage(options: {
  nonce: string;
  title: string;
  body: readonly string[];
  script?: string;
  style?: string;
}): string {
  const { nonce, title, body, script, style } = options;
  if (!NONCE_PATTERN.test(nonce)) {
    throw new Error("a CSP nonce must be base64");
  }
  return [
    "<!DOCTYPE html>",
    '<html lang="en">',
    "<head>",
    '<meta charset="UTF-8">',
    `<meta http-equiv="Content-Security-Policy" content="${reviewCsp(nonce)}">`,
    '<meta name="viewport" content="width=device-width, initial-scale=1.0">',
    `<title>${escapeHtml(title)}</title>`,
    `<style nonce="${nonce}">${REVIEW_STYLE}${style === undefined ? "" : `\n${style}`}</style>`,
    "</head>",
    "<body>",
    ...body,
    ...(script === undefined ? [] : [`<script nonce="${nonce}">${script}</script>`]),
    "</body>",
    "</html>",
    "",
  ].join("\n");
}

/**
 * The review pages' foot, after `REVIEW_STYLE`: it stays at the window's bottom while the document
 * scrolls. Sticky and not fixed, so it keeps its own space after the text and the last line always
 * scrolls clear of it. A sticky grid item cannot leave its row, hence the column. In a low or narrow
 * window only the buttons stay and what they do scrolls with the text. `scroll-padding` is at least
 * the foot's height, so find-in-page and Page Down leave no line under it, and the buttons take it
 * back with their margin, so reaching one with Tab does not scroll the text.
 */
const FOOT_STYLE = `html { scroll-padding-bottom: calc(14 * var(--vscode-font-size)); }
body { display: flex; flex-direction: column; padding-bottom: 0; }
.foot { display: grid; gap: 10px; }
.foot, .actions { background: var(--vscode-editor-background); }
.foot button { scroll-margin-bottom: calc(-14 * var(--vscode-font-size)); }
.foot { position: sticky; bottom: 0; margin: 0 -24px; padding: 12px 24px;
  border-top: 1px solid var(--vscode-panel-border); }
@media (max-height: 699px), (max-width: 899px) {
  html { scroll-padding-bottom: calc(9 * var(--vscode-font-size)); }
  .foot { display: contents; }
  .actions { position: sticky; bottom: 0; margin: 0 -24px; padding: 10px 24px;
    border-top: 1px solid var(--vscode-panel-border); }
}`;

/** The plan's parts of the page, after `REVIEW_STYLE`: theme colours only, and every state in words. */
const PLAN_STYLE = `.note { margin: 0; padding: 8px 12px; border-left: 3px solid var(--vscode-focusBorder);
  background: var(--vscode-textBlockQuote-background); }
.plan { display: grid; gap: 8px; }
.plan-title { margin: 0; color: var(--vscode-descriptionForeground); overflow-wrap: anywhere; }
.plan-title b { font-weight: 600; color: var(--vscode-foreground); }
.steps { list-style: none; margin: 0; padding: 0; display: grid; gap: 10px;
  grid-template-columns: repeat(auto-fit, minmax(170px, 1fr)); }
.steps li { border-top: 3px solid var(--vscode-descriptionForeground); padding-top: 6px;
  display: grid; align-content: start; gap: 2px; overflow-wrap: anywhere; }
.steps .state { font-size: 12px; color: var(--vscode-descriptionForeground); }
.steps .committed { border-top-color: var(--vscode-charts-green); }
.steps .in_review { border-top-color: var(--vscode-focusBorder); }
.steps .next { border-top-color: var(--vscode-foreground); }
.steps .in_review span, .steps .next span { font-weight: 600; color: var(--vscode-foreground); }
.steps .open { border-top-style: dashed; }
.answers { margin: 0; display: grid; grid-template-columns: max-content 1fr; gap: 4px 12px; }
.answers dt { font-weight: 600; }
.answers dd { margin: 0; }
.reject, .stop { border: 1px solid var(--vscode-descriptionForeground); }
.stop { margin-left: 14px; color: var(--vscode-foreground); background: transparent; }
.choice { color: var(--vscode-foreground); background: transparent;
  border: 1px solid var(--vscode-descriptionForeground); }
.stop:hover:not(:disabled), .choice:hover:not(:disabled) {
  background: var(--vscode-toolbar-hoverBackground); }`;

/** How an item reads in the strip, a mark and words; `next` is where a plan stands between items. */
const STEP_WORDS: Readonly<Record<PlanItemState | "next", { mark: string; words: string }>> = {
  committed: { mark: "✓", words: "done" },
  in_review: { mark: "▶", words: "in review now" },
  next: { mark: "▶", words: "next" },
  open: { mark: "○", words: "to come" },
};

/** The plan's strip: its title and every item with its number and its state in words. */
function planStripHtml(plan: PlanView): string[] {
  const steps = plan.items.map(({ title, state }, index) => {
    const isCurrent = index + 1 === plan.current;
    const step = isCurrent && state === "open" ? "next" : state;
    const { mark, words } = STEP_WORDS[step];
    const current = isCurrent ? ' aria-current="step"' : "";
    return (
      `<li class="${step}"${current}><span class="state">${mark} Item ${index + 1}, ${words}</span>` +
      `<span>${escapeHtml(title)}</span></li>`
    );
  });
  return [
    '<section class="plan" aria-label="The plan">',
    `<p class="plan-title">Plan: <b>${escapeHtml(plan.title)}</b></p>`,
    `<ol class="steps">${steps.join("")}</ol>`,
    "</section>",
  ];
}

/** What each button does, one line per button. */
function answersHtml(answers: readonly (readonly [string, string])[]): string {
  const lines = answers.map(([name, effect]) => `<dt>${name}</dt><dd>${effect}</dd>`);
  return `<dl class="answers">${lines.join("")}</dl>`;
}

/** How many items of *plan* are in the model. */
function doneCount(plan: PlanView): number {
  return plan.items.filter((item) => item.state === "committed").length;
}

/** What a stop leaves in the model. */
function keptSentence(done: number): string {
  if (done === 0) {
    return "Nothing of this plan is in the model yet.";
  }
  return done === 1
    ? "The 1 item already done stays in the model."
    : `The ${done} items already done stay in the model.`;
}

/** What a stop drops: the items of *total* that are not among the *done*. */
function droppedSentence(done: number, total: number): string {
  const left = total - done;
  if (left === 1) {
    return `${done === 0 ? "Its only item" : "The other item"} is dropped and will not be done.`;
  }
  return `${done === 0 ? `All ${left}` : `The other ${left}`} items are dropped and will not be done.`;
}

/** What each button does on item *number* of *plan*. */
function itemAnswersHtml(plan: PlanView, number: number): string {
  const total = plan.items.length;
  const kept = keptSentence(doneCount(plan));
  return answersHtml([
    [
      "Approve",
      number < total
        ? `This item goes into the model, then the assistant prepares item ${number + 1}.`
        : `This item goes into the model. It is the ${total === 1 ? "only" : "last"} one of the plan.`,
    ],
    [
      "Reject",
      "This item does not go into the model and stays open. Tell the assistant in the chat what to change; it then proposes the item again.",
    ],
    ["Stop the plan", `This item does not go into the model and no other item follows. ${kept}`],
  ]);
}

/** The page's parts that depend on the question; an ordinary change set adds none. */
interface QuestionParts {
  heading: string;
  /** Between the header and the `<pre>`. */
  above: string[];
  /** Between the `<pre>` and the buttons. */
  below: string[];
  buttons: string[];
  style?: string;
}

const APPROVE_AND_REJECT = [
  '<button type="button" class="approve" data-decision="approve">✓ Approve</button>',
  '<button type="button" class="reject" data-decision="reject">✕ Reject</button>',
];

/** The question whether to stop a plan: two buttons of the same look, named by what they do. */
function planStopParts(record: PendingRecord): QuestionParts {
  const plan = planView(record);
  const stop =
    plan === undefined
      ? "What is already in the model stays there. Every item not done yet is dropped."
      : `${keptSentence(doneCount(plan))} ${droppedSentence(doneCount(plan), plan.items.length)}`;
  const next = plan === undefined ? "" : ` with item ${plan.current}`;
  return {
    heading: PLAN_STOP_HEADER,
    above: [
      '<p class="note"><b>Neither answer changes the model.</b> You decide whether the assistant may go on with this plan.</p>',
      ...(plan === undefined ? [] : planStripHtml(plan)),
    ],
    below: [
      answersHtml([
        ["Stop the plan", stop],
        ["Keep the plan", `The plan stays open and the assistant can go on${next}.`],
      ]),
    ],
    buttons: [
      '<button type="button" class="choice" data-decision="stop">■ Stop the plan</button>',
      '<button type="button" class="choice" data-decision="reject">▶ Keep the plan</button>',
    ],
    style: PLAN_STYLE,
  };
}

function questionParts(record: PendingRecord): QuestionParts {
  const item = planItemOf(record);
  if (item !== undefined) {
    const { plan, number } = item;
    return {
      heading: `Item ${number} of ${plan.items.length} waiting for your decision`,
      above: planStripHtml(plan),
      below: [itemAnswersHtml(plan, number)],
      buttons: [
        ...APPROVE_AND_REJECT,
        '<button type="button" class="stop" data-decision="stop">■ Stop the plan</button>',
      ],
      style: PLAN_STYLE,
    };
  }
  if (record.question === "plan-stop") {
    return planStopParts(record);
  }
  if (record.question !== "plan") {
    return { heading: REVIEW_HEADER, above: [], below: [], buttons: APPROVE_AND_REJECT };
  }
  const plan = planView(record);
  if (plan === undefined) {
    return { heading: PLAN_HEADER, above: [], below: [], buttons: APPROVE_AND_REJECT };
  }
  return {
    heading: PLAN_HEADER,
    above: [
      `<p class="note"><b>Approving this plan changes nothing in the model.</b> ${
        plan.items.length === 1 ? "Its item comes" : `Each of its ${plan.items.length} items comes`
      } back to you as a review of its own, and you approve or reject it there.</p>`,
    ],
    below: [
      answersHtml([
        ["Approve", "The assistant starts with item 1 and shows you its exact changes."],
        [
          "Reject",
          "Nothing starts. Tell the assistant in the chat what to change; it can bring you a new plan.",
        ],
      ]),
    ],
    buttons: APPROVE_AND_REJECT,
    style: PLAN_STYLE,
  };
}

/**
 * The review tab's page: the header and its meta line, the server's `text` in the one `<pre>`, and
 * its buttons with the waiting sentence in the foot that stays in view (`FOOT_STYLE`). The document around it is `reviewTabPage`'s.
 *
 * With a usable `plan` key (`planView`) a new plan's question adds the sentence that approving it
 * changes nothing, a plan item's the strip and *Stop the plan*, and both a line per button. The
 * question whether to stop a plan has *Stop the plan* and *Keep the plan* in place of the two buttons,
 * and without the key loses only the strip and the counts.
 *
 * The `text` is HTML-escaped and never interpreted as Markdown or HTML, which keeps `review.py`'s
 * anti-forgery property over plain-text lines. The `<pre>` opens with a newline because the HTML
 * parser drops exactly one leading newline there.
 *
 * What the `<pre>` does **not** reproduce: the parser turns `\r` into `\n` and NUL into U+FFFD, so
 * such a text's approval is refused by `checkApproval`, fail-closed; the server flattens client
 * text, so no such character reaches a real record.
 *
 * No button has `autofocus`: the host opens the tab with `preserveFocus: true`, so a key typed
 * in a chat can never press Approve.
 */
export function reviewHtml(
  record: PendingRecord,
  options: { nonce: string; utcOffsetMinutes: number },
): string {
  const { nonce, utcOffsetMinutes } = options;
  const meta = metaItems(record, utcOffsetMinutes)
    .map((item) => `<span>${escapeHtml(item.label)} <b>${escapeHtml(item.value)}</b></span>`)
    .join("");
  const { heading, above, below, buttons, style } = questionParts(record);
  return reviewTabPage({
    nonce,
    title: reviewTabTitle(record),
    body: [
      "<header>",
      `<h1>${heading}</h1>`,
      `<div class="meta">${meta}</div>`,
      "</header>",
      ...above,
      `<pre id="text">\n${textHtml(record.text, record.warning_lines)}</pre>`,
      '<div class="foot">',
      ...below,
      '<div class="actions">',
      ...buttons,
      `<span id="status" class="wait" role="status">${escapeHtml(WAITING_LINE)}</span>`,
      "</div>",
      "</div>",
    ],
    script: REVIEW_SCRIPT,
    style: style === undefined ? FOOT_STYLE : `${FOOT_STYLE}\n${style}`,
  });
}

// --- The decision -----------------------------------------------------------

/** `sha256:<hex>` of *text* as UTF-8: `panel_review.text_digest`'s twin. */
export function textDigest(text: string): string {
  return `sha256:${createHash("sha256").update(text, "utf8").digest("hex")}`;
}

export type ApprovalCheck = { ok: true; digest: string } | { ok: false; reason: string };

/**
 * The digest an approval is written with, or why it is refused.
 *
 * Three digests must equal `textDigest(record.text)` of the record re-read at click time: the
 * record's own `digest`, the digest of *renderedText* (what the host put into the tab) and
 * *postedDigest* (what the tab's script computed). A rejection needs none of this: it commits
 * nothing.
 */
export function checkApproval(
  record: PendingRecord,
  renderedText: string,
  postedDigest: unknown,
): ApprovalCheck {
  const expected = textDigest(record.text);
  if (record.digest !== expected) {
    return { ok: false, reason: "The waiting question's digest does not match its text." };
  }
  if (textDigest(renderedText) !== expected) {
    return { ok: false, reason: "The question changed since this tab was opened." };
  }
  if (postedDigest !== expected) {
    return { ok: false, reason: "The text this tab shows does not match the waiting question." };
  }
  return { ok: true, digest: expected };
}

/**
 * The decision record's JSON, in `panel_review`'s key order with its trailing newline: exactly the
 * six keys its reader accepts. Throws when *digest* is not the record's own, or for an answer the
 * question does not take (`canAnswer`), since the server would only refuse it.
 */
export function decisionRecord(record: PendingRecord, decision: Decision, digest: string): string {
  if (digest !== record.digest) {
    throw new Error("a decision carries the digest of its own pending record");
  }
  if (!canAnswer(record, decision)) {
    throw new Error(`a ${record.question} question does not take ${decision}`);
  }
  const document = {
    format: REVIEW_FORMAT,
    change_set_id: record.change_set_id,
    question: record.question,
    wait: record.wait,
    digest,
    decision,
  };
  return `${JSON.stringify(document, null, 2)}\n`;
}

/**
 * A temporary name for *name* in *dir*, unique per write. It matches neither record's suffix, and the
 * server's sweep removes one a crash left behind.
 */
function temporaryPath(dir: string, name: string): string {
  return path.join(dir, `.${name}.${process.pid}.${randomBytes(8).toString("hex")}${TMP_SUFFIX}`);
}

/** The part of `node:fs` `writeDecision` uses, so a test can hand it the real one. */
export type DecisionFs = Pick<
  typeof nodeFs,
  "writeFileSync" | "linkSync" | "unlinkSync" | "readFileSync"
>;

/**
 * A write's outcome. A refusal with `live: true` leaves the tab's buttons live:
 * nothing answered this question yet, and the click may be made again.
 */
export type WriteOutcome = { ok: true; file: string } | { ok: false; reason: string; live?: true };

/**
 * Write the decision on *record* into *dir*, the first answer winning.
 *
 * The JSON goes to `.<final name>.<pid>.<random hex>.tmp` (mode `0o600`, matching neither glob),
 * created with `wx` (never truncating a file, which once linked *is* a final record), then
 * **linked** to the final name: `linkSync` refuses an existing target, so a second window's answer
 * is refused with `ALREADY_ANSWERED`. The temporary file is removed whenever the name is still the
 * file this call created.
 *
 * A refused link reads the file at the name (`answersRecord`): only a decision carrying *record*'s
 * own wait token answers this question. Anything else (an earlier copy's answer, which the server
 * clears after re-filing the record, a non-decision, an unreadable or vanished file) answers
 * nothing yet, so the refusal is `EARLIER_ANSWER_IN_PLACE` with `live: true`: disabling the tab
 * would leave a question nobody can answer from it.
 *
 * Any other failure is a refusal naming the error's code and no path.
 */
export function writeDecision(
  fs: DecisionFs,
  dir: string,
  record: PendingRecord,
  decision: Decision,
  digest: string,
): WriteOutcome {
  const json = decisionRecord(record, decision, digest);
  const name = decisionFileName(record);
  const final = path.join(dir, name);
  const tmp = temporaryPath(dir, name);
  try {
    fs.writeFileSync(tmp, json, { flag: "wx", mode: 0o600, encoding: "utf8" });
  } catch (error) {
    const code = (error as NodeJS.ErrnoException).code;
    // `EEXIST`: the name is another write's file. Any other failure came after this call created the
    // file (a full disk), so it is this call's to remove.
    if (code !== "EEXIST") {
      removeQuietly(fs, tmp);
    }
    return { ok: false, reason: `The answer could not be written (${code ?? "unknown error"}).` };
  }
  try {
    fs.linkSync(tmp, final);
    return { ok: true, file: final };
  } catch (error) {
    const code = (error as NodeJS.ErrnoException).code;
    if (code === "EEXIST") {
      return answersRecord(fs, final, record)
        ? { ok: false, reason: ALREADY_ANSWERED }
        : { ok: false, reason: EARLIER_ANSWER_IN_PLACE, live: true };
    }
    return { ok: false, reason: `The answer could not be written (${code ?? "unknown error"}).` };
  } finally {
    removeQuietly(fs, tmp);
  }
}

/**
 * Whether the decision file at *file* answers *record*: a JSON object naming its change set, its
 * question and its own wait token, which only a reader of this very record can have. An unreadable
 * or unparsable file answers nothing.
 */
export function answersRecord(
  fs: Pick<DecisionFs, "readFileSync">,
  file: string,
  record: PendingRecord,
): boolean {
  let parsed: unknown;
  try {
    parsed = JSON.parse(fs.readFileSync(file, { encoding: "utf8" }));
  } catch {
    return false;
  }
  return (
    isObject(parsed) &&
    parsed.change_set_id === record.change_set_id &&
    parsed.question === record.question &&
    parsed.wait === record.wait
  );
}

function removeQuietly(fs: Pick<DecisionFs, "unlinkSync">, file: string): void {
  try {
    fs.unlinkSync(file);
  } catch {
    // Never created, or already gone: nothing to withdraw.
  }
}

// --- What this side tells the server ----------------------------------------

/** The file in the reviews directory that says which questions the installed extension draws. */
export const PANEL_FILE = "panel.json";

/** `panel.json`'s text: the questions a server may ask this extension, in the records' JSON shape. */
export function panelRecord(): string {
  return `${JSON.stringify({ format: 1, questions: QUESTIONS }, null, 2)}\n`;
}

/** The part of `node:fs` `writePanelRecord` uses. */
export type PanelFs = Pick<
  typeof nodeFs,
  "mkdirSync" | "writeFileSync" | "renameSync" | "unlinkSync"
>;

/**
 * Put `panel.json` into *dir*, replacing the one there, and answer the error's code or `undefined`.
 *
 * Written like a decision (a `wx` temporary file, mode `0o600`), then renamed over the name, so a
 * reader sees the old text or the new one whole. An absent *dir* is created as the server creates it,
 * mode `0o700`. Two windows starting at once both succeed, the last one standing.
 */
export function writePanelRecord(fs: PanelFs, dir: string): string | undefined {
  const tmp = temporaryPath(dir, PANEL_FILE);
  try {
    fs.mkdirSync(dir, { recursive: true, mode: 0o700 });
    fs.writeFileSync(tmp, panelRecord(), { flag: "wx", mode: 0o600, encoding: "utf8" });
    fs.renameSync(tmp, path.join(dir, PANEL_FILE));
    return undefined;
  } catch (error) {
    const code = (error as NodeJS.ErrnoException).code;
    // `EEXIST`: the name is another write's file, never this call's to remove.
    if (code !== "EEXIST") {
      removeQuietly(fs, tmp);
    }
    return code ?? "unknown error";
  }
}

// --- What the host decides ----------------------------------------------------------

/** The Pending Change Sets view's id (`package.json`'s `views.swcraft`). */
export const REVIEW_VIEW_ID = "swcraftReview";
/** The review tab's webview view type. */
export const REVIEW_TAB_VIEW_TYPE = "swcraft.review";
/** The context key the view's `when` reads: a project is detected in this window. */
export const REVIEW_AVAILABLE_KEY = "swcraft.review.available";
/** How often the view re-reads the reviews directory while a project is detected. */
export const REVIEW_REREAD_MS = 3_000;

/** A row's click: opens or reveals its tab. It decides nothing. */
export const REVIEW_OPEN_COMMAND = "swcraft.reviewOpen";
/** The view's title-bar Refresh. */
export const REVIEW_REFRESH_COMMAND = "swcraft.reviewRefresh";
/**
 * The view's commands, all of them: neither approves or rejects. Approve and Reject exist only as
 * the tab's buttons, so an assistant that can run VS Code commands has nothing to call.
 */
export const REVIEW_VIEW_COMMANDS: readonly string[] = [
  REVIEW_OPEN_COMMAND,
  REVIEW_REFRESH_COMMAND,
];

/** One file of the reviews directory; its mtime is the waiting server's heartbeat (`isLive`). */
export interface ReviewEntry {
  name: string;
  parsed: ParseResult;
  mtimeMs: number;
}

/** What `readReviewEntry` needs of `node:fs`, injected so a test can fail either call. */
export type EntryFs = Pick<typeof nodeFs, "statSync" | "readFileSync">;

/**
 * One file of the reviews directory with its mtime, or `undefined` when it cannot be stat'ed or
 * read now (gone, or not a file); the next re-read decides. The stat comes first, so the mtime is
 * never newer than the content.
 */
export function readReviewEntry(fs: EntryFs, dir: string, name: string): ReviewEntry | undefined {
  const file = path.join(dir, name);
  try {
    const { mtimeMs } = fs.statSync(file);
    return { name, parsed: parsePending(fs.readFileSync(file, { encoding: "utf8" })), mtimeMs };
  } catch {
    return undefined;
  }
}

/** Whether *name* can be a pending record's file: `*.pending.json`, no leading `.` (temporary). */
export function isPendingFileName(name: string): boolean {
  return !name.startsWith(".") && name.endsWith(PENDING_SUFFIX);
}

/**
 * The review keys a directory listing's *names* hold a pending record for,
 * whether or not the record parses: `reviewTransitions`' *listed*.
 */
export function listedReviewKeys(names: readonly string[]): Set<string> {
  return new Set(
    names.filter(isPendingFileName).map((name) => name.slice(0, -PENDING_SUFFIX.length)),
  );
}

/** What a window shows of the reviews directory. */
export interface WindowReviews {
  /** The questions to answer, in `compareRecords`' order. */
  records: PendingRecord[];
  /**
   * The keys, sorted, of the questions `parsePending` refuses: of another SWCraft release, which an
   * assistant waits on and this extension cannot show.
   */
  unreadable: string[];
}

/**
 * The live pending records of the projects whose manifests are at *manifestRealPaths* (one per
 * workspace folder with a root manifest). Records under another record's name and temporary files are
 * left out silently: the server's sweep owns them. So is a file that names no manifest, which belongs
 * to no window.
 *
 * *realPath* canonicalises the record's `manifest` first (the host passes
 * `fs.realpathSync.native`): the server's `Path.resolve()` keeps the letter case it was given on
 * macOS, while the window's side is the case on disk. On Windows `samePath` also ignores case.
 */
export function windowReviews(
  entries: readonly ReviewEntry[],
  manifestRealPaths: readonly string[],
  platform: Platform,
  nowMs: number,
  realPath: (manifest: string) => string = (manifest) => manifest,
): WindowReviews {
  const records: PendingRecord[] = [];
  const unreadable: string[] = [];
  for (const { name, parsed, mtimeMs } of entries) {
    const stated = parsed.ok ? parsed.record.project.manifest : parsed.manifest;
    if (!isPendingFileName(name) || !isLive(mtimeMs, nowMs) || stated === undefined) {
      continue;
    }
    const manifest = realPath(stated);
    if (!manifestRealPaths.some((own) => samePath(manifest, own, platform))) {
      continue;
    }
    if (!parsed.ok) {
      unreadable.push(name.slice(0, -PENDING_SUFFIX.length));
    } else if (pendingFileName(parsed.record) === name) {
      records.push(parsed.record);
    }
  }
  return { records: records.sort(compareRecords), unreadable: unreadable.sort() };
}

/** What one re-read changes about the tabs, by key. */
export interface ReviewTransitions {
  /**
   * Open tabs whose key now holds a live record of another identity (a key reused by another
   * project's server): dispose each before `open` opens the new record.
   */
  dispose: string[];
  /**
   * Live records this window has not opened a tab for yet (a new key, or a known key now holding
   * another identity): open each, once.
   */
  open: string[];
  /** Open, enabled tabs whose question is no longer live: disable with `NO_LONGER_WAITING`. */
  disable: string[];
  /**
   * Tabs disabled with `NO_LONGER_WAITING` whose own record (same `reviewIdentity`) is live again: a
   * re-read that failed for a moment made it look gone, so its buttons come back. A tab disabled for
   * another reason stays disabled; another identity at its key never enables it (`dispose`).
   */
  enable: string[];
  /**
   * Opened questions neither live nor in a tab whose pending record a successful listing no longer
   * names: forgotten, so the map does not grow. Never on a failed or skipped listing, which would
   * make a closed tab reopen on the next good re-read.
   */
  forget: string[];
}

/**
 * The tab decisions of one re-read, every map keyed by `reviewKey` and holding `reviewIdentity`
 * values: *live* the records `windowReviews` found, *opened* the record last opened a tab for at
 * each key (a closed tab is not reopened by a re-read), *tabs* the open tabs with their rendered
 * record and disabling line, and *listed* the keys the directory listing named, or `undefined`
 * when it was not listed.
 */
export function reviewTransitions(
  live: ReadonlyMap<string, string>,
  opened: ReadonlyMap<string, string>,
  tabs: ReadonlyMap<string, { identity: string; disabled?: string }>,
  listed: ReadonlySet<string> | undefined,
): ReviewTransitions {
  const transitions: ReviewTransitions = {
    dispose: [],
    open: [],
    disable: [],
    enable: [],
    forget: [],
  };
  for (const [key, identity] of live) {
    if (opened.get(key) !== identity) {
      transitions.open.push(key);
    }
  }
  for (const [key, tab] of tabs) {
    const identity = live.get(key);
    if (identity === undefined) {
      if (tab.disabled === undefined) {
        transitions.disable.push(key);
      }
    } else if (identity !== tab.identity) {
      transitions.dispose.push(key);
    } else if (tab.disabled === NO_LONGER_WAITING) {
      transitions.enable.push(key);
    }
  }
  for (const key of opened.keys()) {
    if (!live.has(key) && !tabs.has(key) && listed !== undefined && !listed.has(key)) {
      transitions.forget.push(key);
    }
  }
  return transitions;
}

/**
 * The view's badge tooltip for *count* waiting questions; no badge at zero. They are *change set
 * questions* unless *mixed* says that a plan or an unreadable question is among them.
 */
export function reviewBadgeTooltip(count: number, mixed = false): string | undefined {
  if (count <= 0) {
    return undefined;
  }
  return `${count} ${mixed ? "" : "change set "}question${count === 1 ? "" : "s"} waiting`;
}

/** What a tab's script posted, once checked: the decision and the digest it computed. */
export interface TabAnswer {
  decision: Decision;
  digest: unknown;
}

/** The tab's message as an answer, or `undefined` for anything else. */
export function parseTabAnswer(message: unknown): TabAnswer | undefined {
  if (!isObject(message)) {
    return undefined;
  }
  const decision = DECISIONS.find((known) => known === message.decision);
  return decision === undefined ? undefined : { decision, digest: message.digest };
}

export type AnswerPlan =
  | { ok: true; record: PendingRecord; decision: Decision; digest: string }
  | { ok: false; reason: string };

/**
 * What a click on a tab writes, or why it writes nothing.
 *
 * *shown* is the tab's own record; nothing of the message chooses the question. *fresh* is the
 * record at that question's file re-read now (`undefined` when gone, unparsable, another project's
 * or stale). It must be *shown* by `reviewIdentity`: another wait under the same name is refused
 * even with an equal digest, since its question was never shown. An answer the question does not take
 * is refused (`canAnswer`). The question's *yes*, an approval or the stop it asks about, then needs
 * `checkApproval`'s three equal digests; a rejection and a stop on a plan's item commit nothing and are
 * written with the record's own digest, which the server's binding check requires.
 */
export function answerPlan(
  shown: PendingRecord,
  fresh: PendingRecord | undefined,
  answer: TabAnswer,
): AnswerPlan {
  if (fresh === undefined || !sameReview(fresh, shown)) {
    return { ok: false, reason: NO_LONGER_WAITING };
  }
  if (!canAnswer(fresh, answer.decision)) {
    return { ok: false, reason: NOT_AN_ANSWER };
  }
  const isYes = answer.decision === (fresh.question === "plan-stop" ? "stop" : "approve");
  if (!isYes) {
    return { ok: true, record: fresh, decision: answer.decision, digest: fresh.digest };
  }
  const check = checkApproval(fresh, shown.text, answer.digest);
  if (!check.ok) {
    return check;
  }
  return { ok: true, record: fresh, decision: answer.decision, digest: check.digest };
}
