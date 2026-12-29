// The requirements import's form, its last pages: the summary page (*Check before the import*) a new
// source is shown, the changes page (*N new, N changed, N removed*) a known source is shown, the
// report view behind **Show changes**, and the done page, as the accepted mock-up lays them out.
// Pure: no `vscode` import, no file system, no process; the flow (importTabCore.ts'
// `importRequirementsFlow`) runs the summary and the import and owns this state.
//
// The pages hold no rule. What they show is the summary's (`swcraft import requirements --dry-run
// --summary`): every count, the levels and their spellings, the empty fields, the other answers,
// what is kept and what is not, the example, the delivery, the source and the digest. The done page
// is drawn from the summary it was approved from.
//
// The needs file is another team's, so every value it gives is untrusted: each is HTML-escaped
// where it is placed. The rendered Markdown report of **Show changes** is the one piece placed as
// it is, under the page's CSP, as the imports' report tab places it. A message is a plain object of
// closed keys, checked here against the page it was made on and by `ImportTabs` against the page's
// token and generation.

import * as path from "node:path";

import {
  type FieldQuestion,
  REMOVES,
  type RequirementsSummary,
  type SummaryType,
} from "./commandCore";
import { keysAre, levelLabel, NOTHING_WRITTEN_YET } from "./importQuestionsPage";
import { attribute, escapeHtml, plural } from "./reviewCore";

// --- The words ------------------------------------------------------------------------

/** The summary page's heading. */
export const SUMMARY_HEADING = "Check before the import";
/** The changes page's and the report view's button that runs the import. */
export const IMPORT_BUTTON = "Import";
/** The button that opens the questions page with all six questions and the answers in effect. */
export const CHANGE_ANSWERS = "Change answers";
/** The changes page's button that shows the summary's Markdown report. */
export const SHOW_CHANGES = "Show changes";
/** The report view's button back to the changes page. */
export const BACK = "Back";
/** The changes page's line when the import would change nothing. */
export const NOTHING_CHANGES = "Nothing changes.";
/** The changes page's line when the counts are zero and the answers change. */
export const ANSWERS_CHANGE = "The answers change: the import stores them.";
/** The changes page's line when the counts are zero and the import still writes: Show changes lists it. */
export const OTHER_CHANGES = "The import still updates what Show changes lists.";
/** The line a summary shown again after the plan moved (exit 4) carries. */
export const PLAN_MOVED_LINE =
  "The file, the answers or the model changed after this summary was shown. Check it again.";
/** The delivery field's question, asked only when the file names no version. */
export const VERSION_QUESTION = "Which version is this file?";
/** The dim line under the delivery field. */
export const VERSION_NOTE =
  "The file names none. Give the requirements team's baseline or commit of this delivery.";
/** The delivery field's placeholder. */
export const VERSION_PLACEHOLDER = "for example v2.3 or a commit id";
/** The row of the fields kept beside the text and given to the AI. */
export const ALSO_KEPT = "Also kept, and given to the AI";
/** The row of the fields no answer names. */
export const NOT_KEPT = "Not kept";
/** How many names the *Not kept* row shows before *and N more*. */
export const NOT_KEPT_SHOWN = 6;
/** How many imported types the summary page lists, one row each, before one row for the rest. */
export const TYPES_SHOWN = 6;
/** How many left-out types a *Left out* line names before *N more kinds*. */
export const LEFT_OUT_SHOWN = 3;
/** The done page's primary button. */
export const LINK_REQUIREMENTS = "Link Requirements";
/** The done page's secondary button. */
export const CHECK_MODEL = "Check Model";
/** The line beside the buttons while the summary runs again. */
export const PREPARING_SUMMARY = "Preparing the summary…";
/** The line beside the buttons while the import runs. */
export const IMPORTING = "Importing…";
/** The line above a report the Markdown renderer could not render. */
export const REPORT_PLAIN_LINE =
  "The Markdown renderer is not available; the report is shown as plain text.";

// --- The state --------------------------------------------------------------------------

/** The report behind **Show changes**: the renderer's HTML, or the Markdown text when it is absent. */
export type SummaryReport = { kind: "markdown"; html: string } | { kind: "plain"; text: string };

/** The summary step of one needs file: the summary shown, the page, the delivery and the busy line. */
export interface SummaryForm {
  file: string;
  summary: RequirementsSummary;
  /** The summary page (a new source), the changes page (a known one) or the report behind Show changes. */
  page: "summary" | "changes" | "report";
  /** The `--baseline` the summary was run with; absent when the file names its version. */
  baseline?: string;
  /** The delivery field's text, as last sent. */
  version: string;
  /** Whether the summary is shown again because the plan moved (exit 4). */
  moved: boolean;
  /** The line beside the disabled buttons while a run is on. */
  busy?: string;
  /** The last summary run's refusal, shown above the buttons. */
  refusal?: string;
  /** The report behind Show changes, once rendered. */
  report?: SummaryReport;
}

/** Whether *summary*'s source holds requirements already: the changes page, else the summary page. */
export function knownSource(summary: RequirementsSummary): boolean {
  return summary.source.heldRequirements > 0;
}

/** A form over *summary*, run with *baseline* when given. */
export function newSummaryForm(
  file: string,
  summary: RequirementsSummary,
  options: { baseline?: string; moved?: boolean } = {},
): SummaryForm {
  return {
    file,
    summary,
    page: knownSource(summary) ? "changes" : "summary",
    baseline: options.baseline,
    version: options.baseline ?? "",
    moved: options.moved === true,
  };
}

/** Whether the page asks the delivery version: the file names none. */
export function versionAsked(form: SummaryForm): boolean {
  return form.summary.delivery.origin !== "file";
}

/**
 * Whether the import changes nothing: the CLI's own verdict, which counts every file the plan writes
 * or removes, `swcraft.yaml` included (a new project or file name, links that follow a parent's
 * version, a stub described again), not only the counts and the answers.
 */
export function nothingChanges(summary: RequirementsSummary): boolean {
  return summary.plan.changesNothing;
}

/** Whether the page offers **Import**: always, but on a known source that nothing changes. */
export function importOffered(form: SummaryForm): boolean {
  return !(knownSource(form.summary) && nothingChanges(form.summary));
}

/** The summary's total of imported requirements. */
export function importedCount(summary: RequirementsSummary): number {
  return summary.imported.reduce((all, type) => all + type.count, 0);
}

// --- The messages -----------------------------------------------------------------------

/** What the summary step's pages post, beside the page's token and generation. */
export type SummaryMessage =
  | { type: "import"; version: string | null }
  | { type: "answers" }
  | { type: "showChanges" }
  | { type: "back" };

/** What the done page posts. */
export type DoneMessage = { type: "link" } | { type: "checkModel" };

function plainObject(message: unknown): message is Record<string, unknown> {
  return (
    typeof message === "object" &&
    message !== null &&
    !Array.isArray(message) &&
    Object.getPrototypeOf(message) === Object.prototype
  );
}

/**
 * The message *message* is over *form* as rendered, or `undefined`. Fails closed: a plain object of
 * exactly its keys and the frame's, a button the page shows, nothing while a run is on; **Import**
 * carries the delivery field's text, a non-blank string, where the page shows the field, and `null`
 * where it does not.
 */
export function acceptSummaryMessage(
  message: unknown,
  form: SummaryForm,
): SummaryMessage | undefined {
  if (!plainObject(message) || form.busy !== undefined) {
    return undefined;
  }
  switch (message.type) {
    case "import": {
      if (!keysAre(message, ["type", "version"]) || !importOffered(form)) {
        return undefined;
      }
      const asked = versionAsked(form);
      const ok = asked
        ? typeof message.version === "string" && message.version.trim() !== ""
        : message.version === null;
      return ok ? (message as SummaryMessage) : undefined;
    }
    case "answers":
      return keysAre(message, ["type"]) && form.page !== "report"
        ? (message as SummaryMessage)
        : undefined;
    case "showChanges":
      return keysAre(message, ["type"]) && form.page === "changes"
        ? (message as SummaryMessage)
        : undefined;
    case "back":
      return keysAre(message, ["type"]) && form.page === "report"
        ? (message as SummaryMessage)
        : undefined;
    default:
      return undefined;
  }
}

/** The done page's message, or `undefined`: a plain object of exactly its keys and the frame's. */
export function acceptDoneMessage(message: unknown): DoneMessage | undefined {
  if (!plainObject(message) || !keysAre(message, ["type"])) {
    return undefined;
  }
  return message.type === "link" || message.type === "checkModel"
    ? (message as DoneMessage)
    : undefined;
}

// --- The pages ---------------------------------------------------------------------------

function bold(names: readonly string[]): string {
  return names.map((name) => `<b>${escapeHtml(name)}</b>`).join(", ");
}

function row(label: string, value: string): string {
  return `<div class="r"><span>${label}</span><div>${value}</div></div>`;
}

function sentence(text: string): string {
  return /[.!?]$/.test(text) ? text : `${text}.`;
}

function button(
  id: string,
  label: string,
  post: Record<string, unknown>,
  options: { primary?: boolean; disabled?: boolean; needs?: string } = {},
): string {
  const cls = options.primary ? ' class="pri"' : "";
  const needs = options.needs === undefined ? "" : attribute("data-needs", options.needs);
  const disabled = options.disabled ? " disabled" : "";
  return `<button type="button"${cls} id="${id}"${attribute("data-post", JSON.stringify(post))}${needs}${disabled}>${escapeHtml(label)}</button>`;
}

/** A type as a row names it: its `type_name`s, then its code in brackets; the code alone without one. */
export function typeLabel(type: SummaryType): string {
  return type.typeNames.length === 0 ? type.code : `${type.typeNames.join(" / ")} (${type.code})`;
}

function typeName(summary: RequirementsSummary, code: string): string {
  const type = [...summary.imported, ...summary.leftOut.types].find((each) => each.code === code);
  return type === undefined || type.typeNames.length === 0 ? code : type.typeNames[0];
}

/**
 * What the import leaves out, as one line: the first {@link LEFT_OUT_SHOWN} types not imported
 * with their counts, *N more kinds* for the rest, then each status value answered *removes* with
 * its count; *nothing* when nothing is.
 */
export function leftOutText(summary: RequirementsSummary): string {
  const { types, statuses } = summary.leftOut;
  const parts = types
    .slice(0, LEFT_OUT_SHOWN)
    .map((type) => `${type.count} ${type.typeNames[0] ?? type.code}`);
  if (types.length > LEFT_OUT_SHOWN) {
    parts.push(`${types.length - LEFT_OUT_SHOWN} more kinds`);
  }
  for (const status of statuses) {
    parts.push(`${status.count} ${status.value}`);
  }
  return parts.length === 0 ? "nothing" : parts.join(", ");
}

/** The fields an answer names, in the answer's order. */
function answerFields(summary: RequirementsSummary, topic: FieldQuestion): string[] {
  const answer = summary.answers[topic];
  if (answer === null) {
    return [];
  }
  return Array.isArray(answer) ? answer : Object.keys(answer);
}

/** The consequence sentence of a field question answered none, if it is. */
function noneSentence(summary: RequirementsSummary, topic: FieldQuestion): string | undefined {
  return summary.consequences.find((each) => each.answer === topic)?.sentence;
}

/** The amber *No value* rows of *topic*: per type, how many requirements fill none of its fields. */
function emptyRows(summary: RequirementsSummary, topic: FieldQuestion): string {
  const fields = answerFields(summary, topic).join(", ");
  return summary.emptyFields
    .filter((each) => each.answer === topic)
    .map((each) =>
      row(
        '<span class="warn">No value</span>',
        `<span class="warn">${escapeHtml(`${each.count} ${typeName(summary, each.code)} ${each.count === 1 ? "has" : "have"} nothing in ${fields}`)}</span>`,
      ),
    )
    .join("");
}

/** A level's spellings: the values, each with its field when the spellings come from several. */
function spellings(list: readonly { field: string; value: string }[]): string {
  const several = new Set(list.map((each) => each.field)).size > 1;
  return list.map((each) => (several ? `${each.value} (${each.field})` : each.value)).join(", ");
}

function importedSection(summary: RequirementsSummary): string {
  const count = importedCount(summary);
  const rows = summary.imported
    .slice(0, TYPES_SHOWN)
    .map((type) => row(escapeHtml(typeLabel(type)), String(type.count)));
  const rest = summary.imported.slice(TYPES_SHOWN);
  if (rest.length > 0) {
    const total = rest.reduce((all, type) => all + type.count, 0);
    rows.push(row(escapeHtml(`${rest.length} more kinds`), String(total)));
  }
  rows.push(row("Left out", escapeHtml(leftOutText(summary))));
  return `<div class="q"><h2>${escapeHtml(`${plural(count, "requirement")} will be imported`)}</h2>${rows.join("")}${sourceLines(summary)}</div>`;
}

function asilSection(summary: RequirementsSummary): string {
  const none = noneSentence(summary, "asil");
  if (none !== undefined) {
    return `<div class="q"><h2>ASIL</h2><p>${escapeHtml(sentence(none))}</p></div>`;
  }
  // The highest level first, as the mock-up lists them.
  const rows = [...summary.asil.levels]
    .reverse()
    .map((level) =>
      row(
        escapeHtml(levelLabel(level.level)),
        `${level.count} <span class="dim">${escapeHtml(`from ${spellings(level.spellings)}`)}</span>`,
      ),
    );
  const { notSet } = summary.asil;
  if (notSet.count > 0) {
    rows.push(
      row(
        "No level",
        `${notSet.count} <span class="dim">${escapeHtml(`from ${spellings(notSet.spellings)}`)}</span>`,
      ),
    );
  }
  const empty = emptyRows(summary, "asil");
  const body =
    rows.length === 0 && empty === ""
      ? "<p>No requirement gets a level.</p>"
      : rows.join("") + empty;
  return `<div class="q"><h2>ASIL</h2>${body}</div>`;
}

function fieldRow(summary: RequirementsSummary, topic: "parent" | "document", label: string) {
  const none = noneSentence(summary, topic);
  const value =
    none !== undefined ? escapeHtml(sentence(none)) : `from ${bold(answerFields(summary, topic))}`;
  return row(label, value) + (none === undefined ? emptyRows(summary, topic) : "");
}

function statusRow(summary: RequirementsSummary): string {
  const none = noneSentence(summary, "status");
  if (none !== undefined) {
    return row("Status", escapeHtml(sentence(none)));
  }
  const status = summary.answers.status ?? {};
  const removes = Object.values(status).flatMap((meanings) =>
    Object.keys(meanings).filter((value) => meanings[value] === REMOVES),
  );
  const leftOut = removes.length === 0 ? "" : `, left out: ${bold(removes)}`;
  return (
    row("Status", `from ${bold(answerFields(summary, "status"))}${leftOut}`) +
    emptyRows(summary, "status")
  );
}

/** The line under *Not kept* that counts the fields every read need leaves empty, which it does not name. */
export function emptyFieldsLine(count: number): string {
  return `${plural(count, "field")} empty in every need`;
}

function notKeptText(summary: RequirementsSummary): string {
  const { names, count } = summary.notKept;
  const empty = summary.emptyKeys.count;
  const emptyLine =
    empty === 0 ? "" : `<div class="dim">${escapeHtml(emptyFieldsLine(empty))}</div>`;
  if (count === 0) {
    return empty === 0 ? "nothing" : emptyLine;
  }
  const shown = names.slice(0, NOT_KEPT_SHOWN);
  const more = count - shown.length;
  return (
    escapeHtml(more > 0 ? `${shown.join(", ")} and ${more} more` : shown.join(", ")) + emptyLine
  );
}

function answersSection(summary: RequirementsSummary): string {
  const { source } = summary;
  const rename =
    source.rename === null
      ? ""
      : `, its project ${source.rename.from === null ? "set" : `renamed from ${bold([source.rename.from])}`} to ${bold([source.rename.to])}`;
  return [
    '<div class="q"><h2>Other answers</h2>',
    row("Source", `${bold([source.key])}${rename}`),
    fieldRow(summary, "parent", "Parents"),
    fieldRow(summary, "document", "Document"),
    statusRow(summary),
    row(ALSO_KEPT, bold(summary.kept)),
    row(NOT_KEPT, notKeptText(summary)),
    "</div>",
  ].join("");
}

/** A value of the file as the example shows it: text as written, anything else as JSON. */
function exampleValue(value: unknown): string {
  return typeof value === "string" ? value : JSON.stringify(value);
}

/** The example's *In the file* side: `id`, `type` and `title` first, then the need's keys as delivered. */
export function deliveredText(delivered: Record<string, unknown>): string {
  const first = ["id", "type", "title"].filter((key) => Object.hasOwn(delivered, key));
  const rest = Object.keys(delivered).filter((key) => !first.includes(key));
  return [...first, ...rest].map((key) => `${key}: ${exampleValue(delivered[key])}`).join("\n");
}

/** The line under the example's *In the file* side that counts the keys it leaves out, empty in every need. */
export function emptyKeysLine(count: number): string {
  return `and ${plural(count, "key")} empty in every need`;
}

function exampleSection(summary: RequirementsSummary): string {
  const { example } = summary;
  if (example === null) {
    return "";
  }
  const builtLine =
    example.leftOut === 0
      ? ""
      : `<p class="dim">${escapeHtml(`and ${plural(example.leftOut, "key")} Sphinx-Needs wrote itself`)}</p>`;
  const emptyLine =
    example.leftOutEmpty === 0
      ? ""
      : `<p class="dim">${escapeHtml(emptyKeysLine(example.leftOutEmpty))}</p>`;
  return `<div class="q"><h2>One requirement as an example</h2><div class="cmp"><div><p class="dim">In the file</p><pre>${escapeHtml(deliveredText(example.delivered))}</pre>${builtLine}${emptyLine}</div><div><p class="dim">In SWCraft</p><pre>${escapeHtml(example.stored.replace(/\n$/, ""))}</pre></div></div></div>`;
}

/** The lines of what the import does with other sources' requirements and with those of none. */
function sourceLines(summary: RequirementsSummary): string {
  const { source } = summary;
  const lines: string[] = [];
  if (source.keptAsStub > 0) {
    lines.push(
      `${plural(source.keptAsStub, "requirement")} the file removes ${source.keptAsStub === 1 ? "stays" : "stay"} as a stub, because a requirement names ${source.keptAsStub === 1 ? "it" : "them"}.`,
    );
  }
  if (source.leftOutShared > 0) {
    lines.push(
      `${plural(source.leftOutShared, "need")} left out ${source.leftOutShared === 1 ? "shares" : "share"} an id with a requirement of another file and ${source.leftOutShared === 1 ? "is" : "are"} left alone.`,
    );
  }
  if (source.takenOver > 0) {
    lines.push(
      `${plural(source.takenOver, "requirement")} that came from no file ${source.takenOver === 1 ? "becomes" : "become"} this file's.`,
    );
  }
  if (source.withoutSource > 0) {
    lines.push(
      `${plural(source.withoutSource, "requirement")} that came from no file ${source.withoutSource === 1 ? "is" : "are"} not in this file and ${source.withoutSource === 1 ? "stays" : "stay"} as ${source.withoutSource === 1 ? "it is" : "they are"}.`,
    );
  }
  for (const orphan of source.orphanKeys) {
    lines.push(
      `${plural(orphan.count, "requirement")} ${orphan.count === 1 ? "names" : "name"} the source ${orphan.key}, which the project does not hold.`,
    );
  }
  return lines.map((line) => `<p class="dim">${escapeHtml(line)}</p>`).join("");
}

/** The delivery: a plain line when the file names its version, else the one required field. */
function deliveryBlock(form: SummaryForm): string {
  const { delivery } = form.summary;
  if (!versionAsked(form)) {
    return `<p class="line">Delivery: <b>${escapeHtml(delivery.version ?? "")}</b>, from the file</p>`;
  }
  const disabled = form.busy === undefined ? "" : " disabled";
  return `<div class="q"><h2>${VERSION_QUESTION}</h2><input type="text" id="version"${attribute("value", form.version)} placeholder="${VERSION_PLACEHOLDER}" aria-label="${VERSION_QUESTION}" autocomplete="off" spellcheck="false"${disabled}><p class="eg">${VERSION_NOTE}</p></div>`;
}

/** The import button of *form*'s page: disabled while a run is on, and while the field is blank. */
function importButton(form: SummaryForm, label: string): string {
  if (!importOffered(form)) {
    return "";
  }
  const busy = form.busy !== undefined;
  const asked = versionAsked(form);
  return button(
    "import",
    label,
    { type: "import" },
    {
      primary: true,
      disabled: busy || (asked && form.version.trim() === ""),
      needs: asked && !busy ? "version" : undefined,
    },
  );
}

/** The buttons' row: *buttons*, then the busy line. */
function goRow(form: SummaryForm, buttons: readonly string[]): string {
  const refusal =
    form.refusal === undefined ? "" : `<p class="bad" role="alert">${escapeHtml(form.refusal)}</p>`;
  return `${refusal}<div class="go">${buttons.join("")}<span class="dim" role="status">${escapeHtml(form.busy ?? "")}</span></div>`;
}

function movedLine(form: SummaryForm): string {
  return form.moved ? `<p class="bad" role="alert">${PLAN_MOVED_LINE}</p>` : "";
}

/** The summary page: what a first import of a source does, before **Import N requirements**. */
export function summaryBody(form: SummaryForm): string {
  const { summary } = form;
  const busy = form.busy !== undefined;
  return [
    `<div class="wrap"><h1>${SUMMARY_HEADING}</h1><p class="dim">${NOTHING_WRITTEN_YET}</p>`,
    movedLine(form),
    importedSection(summary),
    asilSection(summary),
    answersSection(summary),
    exampleSection(summary),
    deliveryBlock(form),
    goRow(form, [
      importButton(form, `Import ${plural(importedCount(summary), "requirement")}`),
      button("answers", CHANGE_ANSWERS, { type: "answers" }, { disabled: busy }),
    ]),
    "</div>",
  ].join("");
}

/** The changes page's heading: the file the source records, else the file read. */
function changesHeading(form: SummaryForm): string {
  const { source } = form.summary;
  return `New version of ${source.recordedFile ?? path.basename(form.file)}`;
}

/**
 * *N new, N changed, N removed*, or *Nothing changes.*; with zero counts, the line that says why
 * there is still something to import.
 */
function countsLine(summary: RequirementsSummary): string {
  if (nothingChanges(summary)) {
    return `<p class="line">${NOTHING_CHANGES}</p>`;
  }
  const { added, changed, removed } = summary.plan.counts;
  const line = `<p class="line"><b>${added}</b> new, <b>${changed}</b> changed, <b>${removed}</b> removed</p>`;
  if (added !== 0 || changed !== 0 || removed !== 0) {
    return line;
  }
  return `${line}<p class="dim">${summary.answersChange ? ANSWERS_CHANGE : OTHER_CHANGES}</p>`;
}

/** The changes page's sentence for a source the file renames: the project it is recognised by. */
function renameLine(summary: RequirementsSummary): string {
  const { key, rename } = summary.source;
  if (rename === null) {
    return "";
  }
  const was = rename.from === null ? "it recorded none" : `it was ${bold([rename.from])}`;
  return `<p class="dim">${bold([key])} is recognised by the project ${bold([rename.to])} from now on (${was}).</p>`;
}

/** The changes page: a later delivery's counts, **Import**, **Show changes** and **Change answers**. */
export function changesBody(form: SummaryForm): string {
  const { summary } = form;
  const busy = form.busy !== undefined;
  return [
    `<div class="wrap"><h1>${escapeHtml(changesHeading(form))}</h1>`,
    movedLine(form),
    countsLine(summary),
    renameLine(summary),
    sourceLines(summary),
    deliveryBlock(form),
    goRow(form, [
      importButton(form, IMPORT_BUTTON),
      button("show", SHOW_CHANGES, { type: "showChanges" }, { disabled: busy }),
      button("answers", CHANGE_ANSWERS, { type: "answers" }, { disabled: busy }),
    ]),
    "</div>",
  ].join("");
}

/** The report behind **Show changes**: the summary's Markdown report, **Import** and **Back** under it. */
export function reportBody(form: SummaryForm): string {
  const report = form.report;
  const shown =
    report === undefined
      ? ""
      : report.kind === "markdown"
        ? `<div id="report" class="markdown">\n${report.html}\n</div>`
        : `<p class="dim">${REPORT_PLAIN_LINE}</p><pre id="report">${escapeHtml(report.text)}</pre>`;
  const busy = form.busy !== undefined;
  return [
    `<div class="wrap"><h1>${escapeHtml(changesHeading(form))}</h1>`,
    movedLine(form),
    shown,
    deliveryBlock(form),
    goRow(form, [
      importButton(form, IMPORT_BUTTON),
      button("back", BACK, { type: "back" }, { disabled: busy }),
    ]),
    "</div>",
  ].join("");
}

/** The body of *form*'s page now. */
export function summaryFormBody(form: SummaryForm): string {
  if (form.page === "report") {
    return reportBody(form);
  }
  return form.page === "changes" ? changesBody(form) : summaryBody(form);
}

/**
 * The done page, drawn from the summary the import was approved from: *N requirements imported*,
 * what was left out, a later delivery's counts, the consequence lines, **Link Requirements** and
 * **Check Model**. *ended* renders both buttons disabled.
 */
export function doneBody(summary: RequirementsSummary, ended = false): string {
  const counts = knownSource(summary) ? countsLine(summary) : "";
  const consequences = summary.consequences
    .map((each) => `<p class="line">${escapeHtml(sentence(each.sentence))}</p>`)
    .join("");
  return [
    `<div class="wrap"><h1>${escapeHtml(`${plural(importedCount(summary), "requirement")} imported`)}</h1>`,
    `<p class="dim">${escapeHtml(`Left out: ${leftOutText(summary)}.`)}</p>`,
    counts,
    consequences,
    '<div class="go">',
    button("link", LINK_REQUIREMENTS, { type: "link" }, { primary: true, disabled: ended }),
    button("check", CHECK_MODEL, { type: "checkModel" }, { disabled: ended }),
    "</div></div>",
  ].join("");
}

/** The body of a page that waits for a run: the file's name and what runs. */
export function workingBody(file: string, line: string): string {
  return `<div class="wrap"><h1>${escapeHtml(path.basename(file))}</h1><p class="dim" role="status">${escapeHtml(line)}</p></div>`;
}

/**
 * The summary pages' rules beside the questions page's (`REQUIREMENTS_FORM_STYLE`): the mock-up's
 * rows, the amber warning, the example's two sides and the line, and the rendered report's rules as
 * the imports' report tab gives them, over VS Code's theme variables.
 */
export const SUMMARY_STYLE = `.r{display:grid;grid-template-columns:230px minmax(0,1fr);gap:16px;padding:4px 0}.r>div{color:var(--strong)}.r .dim{font-weight:400}
.warn{color:var(--vscode-editorWarning-foreground)}
.cmp{display:grid;grid-template-columns:1fr 1fr;gap:16px}.cmp p{margin:0 0 4px}.cmp pre{margin:0;padding:10px 12px;background:var(--side);border:1px solid var(--line);border-radius:4px;white-space:pre-wrap;overflow-wrap:anywhere;color:var(--strong);font-size:13px;line-height:1.6}
.line{padding:10px 0;border-bottom:1px solid var(--line)}.line b{color:var(--strong)}
#version{display:block;width:100%;max-width:420px;font-size:15px;color:var(--strong)}
.markdown{display:grid;gap:10px;min-width:0;padding:16px 0}.markdown>*{margin:0}
.markdown h1,.markdown h2,.markdown h3,.markdown h4{margin:0;font-size:14px;font-weight:600}
.markdown ul,.markdown ol{margin:0;padding-left:22px}
.markdown code{font-family:var(--vscode-editor-font-family);font-size:var(--vscode-editor-font-size)}
.markdown :not(pre)>code{padding:1px 4px;border-radius:3px;background:var(--vscode-textCodeBlock-background)}
.markdown pre code{padding:0;background:none}
#report{overflow-wrap:anywhere}pre#report{white-space:pre-wrap}
@media(max-width:760px){.r,.cmp{grid-template-columns:minmax(0,1fr);gap:2px}}`;
