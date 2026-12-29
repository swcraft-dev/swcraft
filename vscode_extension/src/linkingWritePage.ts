// The pages of *Write links to the model*: before the write, built from `swcraft links apply
// --dry-run --format json`'s document — the counts and the raised levels first, then the links
// folded by element with their number, what is already in the model as one line, and the stale and
// the not-written entries folded the same way; after it, built the same way from the applied run's
// document (`--expect-plan … --format json`) — the counts written, what the model already held as
// one line, the raised levels, the links folded by element, the left-out entries, then the time.
// Every value is escaped here; no path is named. The Markdown report file stays the full list.
//
// No `vscode` import: it runs under plain `node --test`.

import type { ApplyDocument, ApplyItem, ApplyTarget } from "./applyCore";
import { addressKey, formatCount, kindWord, type LinkingState, mainText } from "./linkingCore";
import { shownText } from "./linkingMarkup";
import { addressOrder } from "./linkingRows";
import { escapeHtml } from "./reviewCore";

/** How the page names an element and a requirement: the link view's words, when it holds them. */
export interface WriteNames {
  /** The element's name and the words of its kind (*component*, *port of Valve*). */
  element(target: ApplyTarget): { name: string; kind: string };
  /** The requirement's main text, or `undefined` for one the link view does not hold. */
  text(requirement: string): string | undefined;
}

/** The address's own words: its owner and name, and its kind's word. */
function addressWords(target: ApplyTarget): { name: string; kind: string } {
  const word = kindWord(target.kind);
  return target.owner === null
    ? { name: target.name, kind: word }
    : { name: `${target.owner}.${target.name}`, kind: `${word} of ${target.owner}` };
}

/**
 * The names of *state*'s link view: an element by its full name and kind, matched by its address,
 * one the view no longer holds by its address's words; a requirement by its main text, its source
 * markup shown as words. With no state, the address's words and no text.
 */
export function linkingWriteNames(state: LinkingState | undefined): WriteNames {
  const elements = new Map(
    [...(state?.elements.values() ?? [])].map((element) => [addressKey(element.address), element]),
  );
  const texts = new Map<string, string>();
  for (const doc of state?.docs ?? []) {
    for (const row of doc.rows) {
      texts.set(row.requirement.id, shownText(mainText(row.requirement).text));
    }
  }
  return {
    element: (target) => {
      const element = elements.get(addressKey(target));
      if (element === undefined) {
        return addressWords(target);
      }
      const word = kindWord(element.kind);
      const owner = element.address.owner;
      return { name: element.fullName, kind: owner === null ? word : `${word} of ${owner}` };
    },
    text: (requirement) => texts.get(requirement),
  };
}

function plural(count: number, noun: string): string {
  return `${formatCount(count)} ${noun}${count === 1 ? "" : "s"}`;
}

/** The heading over the links: *N links for M elements*. */
export function writeHeading(links: number, elements: number): string {
  return `${plural(links, "link")} for ${plural(elements, "element")}`;
}

/** The heading over the links written: *N links written for M elements*. */
export function writtenHeading(links: number, elements: number): string {
  return `${plural(links, "link")} written for ${plural(elements, "element")}`;
}

/** The line under the heading of a plan that writes. */
export const NOTHING_WRITTEN_YET = "Nothing is written until you press Write.";
/** The heading of a plan that writes nothing. */
export const NOTHING_TO_WRITE = "No change: there is no link to write.";
/** The heading of a write that wrote no link (its plan marked approvals alone). */
export const NO_LINK_WRITTEN = "No link was written.";

function twoDigits(value: number): string {
  return String(value).padStart(2, "0");
}

/**
 * The last line of the page after the write: *Written 2026-12-27 20:15 (UTC+01:00).*, *when* in
 * this machine's local time with its offset, the form of the Markdown report's time line.
 */
export function writtenTimeLine(when: Date): string {
  const offset = -when.getTimezoneOffset();
  const sign = offset < 0 ? "-" : "+";
  const hours = twoDigits(Math.floor(Math.abs(offset) / 60));
  const minutes = twoDigits(Math.abs(offset) % 60);
  const day = `${when.getFullYear()}-${twoDigits(when.getMonth() + 1)}-${twoDigits(when.getDate())}`;
  const time = `${twoDigits(when.getHours())}:${twoDigits(when.getMinutes())}`;
  return `Written ${day} ${time} (UTC${sign}${hours}:${minutes}).`;
}

/** The line of the links the model already holds: one line, never a list. */
export function alreadyLine(count: number): string {
  return `Already in the model: ${formatCount(count)}`;
}

/** *items* by their element, the elements in the address order, each element's items as given. */
function byElement(items: readonly ApplyItem[]): ApplyItem[][] {
  const groups = new Map<string, ApplyItem[]>();
  for (const item of items) {
    const key = addressKey(item.target);
    groups.set(key, [...(groups.get(key) ?? []), item]);
  }
  return [...groups.values()].sort((a, b) => addressOrder(a[0].target, b[0].target));
}

/** One item's line: the requirement's id, then its text, or *what* for an item that says why. */
function itemLine(names: WriteNames, item: ApplyItem, what: string | undefined): string {
  const words = what ?? names.text(item.requirement) ?? "";
  return `<p><span>${escapeHtml(item.requirement)}</span>${escapeHtml(words)}</p>`;
}

/** The items of one section, folded by element, each element's name, kind and number in its summary. */
function folded(
  names: WriteNames,
  items: readonly ApplyItem[],
  what: (item: ApplyItem) => string | undefined,
): string {
  return byElement(items)
    .map((group) => {
      const { name, kind } = names.element(group[0].target);
      const lines = group.map((item) => itemLine(names, item, what(item))).join("");
      return `<details class="wd"><summary><b>${escapeHtml(name)}</b><small>${escapeHtml(kind)}</small><span>${formatCount(group.length)}</span></summary>${lines}</details>`;
    })
    .join("");
}

/** A confirm's words: the link stays, moved (*moves*, before the write) to the requirement's version. */
function confirmWords(names: WriteNames, item: ApplyItem, verb: "moves" | "moved"): string {
  const text = names.text(item.requirement);
  const moved = `the link ${verb} to version ${item.version}`;
  return text === undefined ? moved : `${text} (${moved})`;
}

/** The links a document writes, its writes and its confirms, and how many elements they fall on. */
function linksOf(document: ApplyDocument): { links: ApplyItem[]; elements: number } {
  const links = [...document.write, ...document.confirm];
  return { links, elements: byElement(links).length };
}

/** The raised levels' columns before the write and after it. */
const LEVEL_COLUMNS = {
  preview: ["Component", "Now", "After writing"],
  result: ["Component", "Before", "After"],
} as const;

/** *Allocated levels raised* as a table (component, its level before and after); nothing for none. */
function raisedParts(document: ApplyDocument, columns: readonly string[]): string[] {
  const raised = document.raisedLevels;
  if (raised.length === 0) {
    return [];
  }
  const rows = raised
    .map(
      (level) =>
        `<tr><td>${escapeHtml(level.component)}</td><td>${escapeHtml(level.before)}</td><td><b>${escapeHtml(level.after)}</b></td></tr>`,
    )
    .join("");
  return [
    `<h3 class="wh">Allocated levels raised: ${formatCount(raised.length)}</h3>`,
    `<table class="wt"><thead><tr>${columns.map((column) => `<th>${column}</th>`).join("")}</tr></thead><tbody>${rows}</tbody></table>`,
  ];
}

/** *Links by element*, a confirm reading its move in *verb*'s tense; nothing for no link. */
function linkParts(
  names: WriteNames,
  document: ApplyDocument,
  links: readonly ApplyItem[],
  verb: "moves" | "moved",
): string[] {
  if (links.length === 0) {
    return [];
  }
  const confirms = new Set(document.confirm);
  return [
    `<h3 class="wh">Links by element</h3>`,
    folded(names, links, (item) =>
      confirms.has(item) ? confirmWords(names, item, verb) : undefined,
    ),
  ];
}

/** *Already in the model: N* as one line; nothing for none. */
function alreadyParts(document: ApplyDocument): string[] {
  const count = document.alreadyDone.length;
  return count === 0 ? [] : [`<p class="wl">${escapeHtml(alreadyLine(count))}</p>`];
}

/** The stale and the not-written entries, folded by element with their reasons. */
function leftOutParts(names: WriteNames, document: ApplyDocument): string[] {
  const reasoned: [string, readonly ApplyItem[]][] = [
    ["Stale, skipped", document.stale],
    ["Not written, edit by hand", document.notWritten],
  ];
  return reasoned.flatMap(([heading, items]) =>
    items.length === 0
      ? []
      : [
          `<h3 class="wh">${escapeHtml(heading)}: ${formatCount(items.length)}</h3>`,
          folded(names, items, (item) => item.reason ?? ""),
        ],
  );
}

/**
 * The page of *document*, a dry run's: the counts (*N links for M elements*, the links to write and
 * to move to their requirement's version), *Nothing is written until you press Write.*, the raised
 * levels as a table, *Links by element* folded by element, *Already in the model: N* as one line,
 * then the stale and the not-written entries folded by element with their reasons. A plan that
 * writes nothing says so in place of the counts.
 */
export function writePreviewHtml(document: ApplyDocument, names: WriteNames): string {
  const { links, elements } = linksOf(document);
  const heading =
    links.length === 0
      ? [`<h2 class="wn">${escapeHtml(NOTHING_TO_WRITE)}</h2>`]
      : [
          `<h2 class="wn">${escapeHtml(writeHeading(links.length, elements))}</h2>`,
          `<p class="dim wl">${escapeHtml(NOTHING_WRITTEN_YET)}</p>`,
        ];
  return [
    ...heading,
    ...raisedParts(document, LEVEL_COLUMNS.preview),
    ...linkParts(names, document, links, "moves"),
    ...alreadyParts(document),
    ...leftOutParts(names, document),
  ].join("\n");
}

/**
 * The page of *document*, an applied run's, written at *when*: *N links written for M elements*
 * (*No link was written.* for a run that marked approvals alone), *Already in the model: N* as one
 * line, the raised levels as a table (before, after), *Links by element* folded by element with its number, a
 * confirm reading *(the link moved to version N)*, the stale and the not-written entries folded by
 * element with their reasons, then the time ({@link writtenTimeLine}).
 */
export function writeResultHtml(document: ApplyDocument, names: WriteNames, when: Date): string {
  const { links, elements } = linksOf(document);
  const heading = links.length === 0 ? NO_LINK_WRITTEN : writtenHeading(links.length, elements);
  return [
    `<h2 class="wn">${escapeHtml(heading)}</h2>`,
    ...alreadyParts(document),
    ...raisedParts(document, LEVEL_COLUMNS.result),
    ...linkParts(names, document, links, "moved"),
    ...leftOutParts(names, document),
    `<p class="dim wtime">${escapeHtml(writtenTimeLine(when))}</p>`,
  ].join("\n");
}

/**
 * The page's style, after the shared page's: the accepted mock-up's classes over VS Code's theme
 * variables. Every line and cell wraps inside the width, so the page never slides sideways.
 */
export const WRITE_PAGE_STYLE = `.page { display: grid; gap: 4px; min-width: 0; overflow-wrap: anywhere; }
.page .wn { margin: 0; font-size: 15px; font-weight: 600; }
.page .wl { margin: 4px 0 0; }
.page .dim { color: var(--vscode-descriptionForeground); }
.page .wh { margin: 20px 0 4px; font-size: 13px; font-weight: 600; }
.page .wtime { margin: 20px 0 0; }
.page .wt { border-collapse: collapse; max-width: 620px; }
.page .wt th { font-weight: 400; color: var(--vscode-descriptionForeground); }
.page .wt th, .page .wt td { padding: 6px 16px 6px 0; text-align: left;
  border-bottom: 1px solid var(--vscode-panel-border); }
.page .wd { border-bottom: 1px solid var(--vscode-panel-border); max-width: 860px; }
.page .wd summary { cursor: pointer; padding: 6px 0; }
.page .wd summary small { margin-left: 8px; color: var(--vscode-descriptionForeground); }
.page .wd summary span { margin-left: 10px; color: var(--vscode-descriptionForeground); }
.page .wd p { margin: 0; padding: 4px 0 4px 18px; }
.page .wd p span { margin-right: 10px; color: var(--vscode-descriptionForeground); }`;

/** *document*'s preview page in the shared page's form: its HTML and its style. */
export function writePreviewPage(
  document: ApplyDocument,
  names: WriteNames,
): { html: string; style: string } {
  return { html: writePreviewHtml(document, names), style: WRITE_PAGE_STYLE };
}

/** *document*'s page after the write, written at *when*, in the shared page's form: its HTML and its style. */
export function writeResultPage(
  document: ApplyDocument,
  names: WriteNames,
  when: Date,
): { html: string; style: string } {
  return { html: writeResultHtml(document, names, when), style: WRITE_PAGE_STYLE };
}
