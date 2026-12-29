// The Link Requirements tab's page: the HTML of the accepted mock-up's views from the core's
// state (the list of all documents, a document's lists, the unclear requirements one at a time,
// the end view), its style over VS Code's theme variables, its one script, and the
// messages the script posts. Pure: no `vscode` import, no state but the core's.
//
// The page is built by the review tab's `reviewTabPage()` (its CSP, the nonce the tab makes once
// per page; a render is a message to the page's script).
// Every value is HTML-escaped and the page names no file location. The script posts each action
// by name and the tab answers with the next render; the script keeps only scroll and focus.

import { agentLine, aiRowLines, aiShortlist, proposedForOtherFields } from "./linkingAgent";
import {
  APPROVED_PREFIX,
  allDocuments,
  allExpanded,
  approvedElements,
  approveLabel,
  approveShown,
  closePick,
  countWord,
  type DocumentCounts,
  decideLater,
  documentFilterLine,
  documentMatches,
  END,
  elementKind,
  elementMatches,
  elementName,
  expandAll,
  filledFields,
  formatCount,
  KEPT_FIELDS_SHOWN,
  keepsAnotherLink,
  keptFields,
  kindWord,
  type LinkDocument,
  type LinkingState,
  type LinkRow,
  type ListView,
  linkedOnly,
  linkRemoved,
  listView,
  mainText,
  markedPieces,
  markedWords,
  modelLinkLine,
  moreFieldsLabel,
  movedLabel,
  NO_ELEMENT,
  NO_ELEMENT_NAME,
  NOT_STARTED,
  NOT_STARTED_HEADING,
  NOT_STARTED_ITEM,
  nextStep,
  notOffered,
  notStartedLine,
  openDocument,
  openDocumentAt,
  openPick,
  pendingLinks,
  proposeLinks,
  put,
  putBack,
  readyCount,
  readyElements,
  reasonLine,
  rowButton,
  rowsOf,
  SHOWN_STEP,
  selectView,
  sharedReason,
  showAllKept,
  showMore,
  shownApproval,
  sourceLine,
  theseRequirements,
  toggleRow,
  totals,
  UNCLEAR,
  unclearLabel,
  unclearView,
  undo,
  type ViewElement,
  writeLabel,
} from "./linkingCore";
import { markupPieces, plainPieces, shownText } from "./linkingMarkup";
import { heldLabels, joinNames } from "./linkingRows";
import { openTopics, splitTopics, topicKey, topicName, topicOfView } from "./linkingTopics";
import { attribute, escapeHtml, exactKeys, reviewTabPage } from "./reviewCore";

/** The tab's title. */
export const LINKING_TAB_TITLE = "Link Requirements";

/** The end view's paragraph while links of the document wait to be written. */
export const END_PARAGRAPH =
  "Nothing is in the model yet. Write the links now, or go on with another document and write everything together. Choose an element on the left to look at it again.";
/** The end view's paragraph once every approved link of the document is in the model. */
export const END_WRITTEN_PARAGRAPH =
  "The approved links are in the model. Choose an element on the left to look at it again.";

// --- The messages -------------------------------------------------------------------

/** The messages that carry nothing but their type. */
const BARE = ["cancel", "documents", "expand", "later", "more", "undo", "write"] as const;
/** The messages that name a requirement by its id. */
const BY_ID = ["choose", "back", "toggle", "fields"] as const;

/**
 * What the page's script posts: an action by name, with the document, view or requirement it
 * names; *Approve N* names the read, the view and the rows it was rendered over (the core's
 * `ShownApproval`), a put the read it was rendered from (the core's `put`).
 */
export type LinkingMessage =
  | { type: "open" | "propose"; doc: number }
  | { type: "select"; view: string }
  | { type: (typeof BY_ID)[number]; id: string }
  | { type: "put"; generation: number; id: string; to: string }
  | { type: "approve"; generation: number; view: string; ids: string[] }
  | { type: "filter"; text: string }
  | { type: (typeof BARE)[number] };

/** The message *Approve N* posts over *state* as rendered: what its button carries. */
export function approveMessage(state: LinkingState): LinkingMessage {
  const shown = shownApproval(state);
  return { type: "approve", generation: shown.generation, view: shown.view, ids: [...shown.ids] };
}

/** The message a put of requirement *id* on *to* posts over *state* as rendered. */
export function putMessage(state: LinkingState, id: string, to: string): LinkingMessage {
  return { type: "put", generation: state.generation, id, to };
}

/** The message *message* is, or `undefined`. Fails closed: a plain object of exactly its keys. */
export function acceptLinkingMessage(message: unknown): LinkingMessage | undefined {
  if (typeof message !== "object" || message === null || Array.isArray(message)) {
    return undefined;
  }
  if (Object.getPrototypeOf(message) !== Object.prototype) {
    return undefined;
  }
  const m = message as Record<string, unknown>;
  const type = m.type;
  const text = (key: string) => typeof m[key] === "string";
  const read = () => Number.isSafeInteger(m.generation) && (m.generation as number) >= 0;
  if (typeof type !== "string") {
    return undefined;
  }
  const accepted =
    ((BARE as readonly string[]).includes(type) && exactKeys(m, ["type"])) ||
    ((type === "open" || type === "propose") &&
      exactKeys(m, ["type", "doc"]) &&
      Number.isSafeInteger(m.doc) &&
      (m.doc as number) >= 0) ||
    (type === "select" && exactKeys(m, ["type", "view"]) && text("view")) ||
    (type === "filter" && exactKeys(m, ["type", "text"]) && text("text")) ||
    ((BY_ID as readonly string[]).includes(type) && exactKeys(m, ["type", "id"]) && text("id")) ||
    (type === "put" &&
      exactKeys(m, ["type", "generation", "id", "to"]) &&
      read() &&
      text("id") &&
      text("to")) ||
    (type === "approve" &&
      exactKeys(m, ["type", "generation", "view", "ids"]) &&
      read() &&
      text("view") &&
      Array.isArray(m.ids) &&
      m.ids.every((id) => typeof id === "string"));
  return accepted ? (m as LinkingMessage) : undefined;
}

/**
 * What a message did: changed the approvals (write them), the view alone, asks for the write,
 * asks the AI agent to propose (the tab opens its chat; with no agent set up, the view alone), or
 * changed only what the page already shows (*Find a document*'s text), so nothing is rendered.
 */
export type LinkingEffect = "approvals" | "view" | "write" | "propose" | "shown";

/** Apply *message* to *state* by the core's transitions; *write* is the tab's own flow. */
export function applyLinkingMessage(state: LinkingState, message: LinkingMessage): LinkingEffect {
  switch (message.type) {
    case "approve":
      return approveShown(state, message) ? "approvals" : "view";
    case "put":
      return put(state, message.id, message.to, message.generation) ? "approvals" : "view";
    case "back":
      putBack(state, message.id);
      return "approvals";
    case "undo":
      undo(state);
      return "approvals";
    case "write":
      return "write";
    case "open":
      openDocumentAt(state, message.doc);
      break;
    case "propose":
      proposeLinks(state, message.doc);
      return state.agents.length > 0 ? "propose" : "view";
    case "documents":
      allDocuments(state);
      break;
    case "select":
      selectView(state, message.view);
      break;
    case "filter":
      // The page has already narrowed its rows: the text is kept for the next render.
      state.filter = message.text;
      return "shown";
    case "more":
      showMore(state);
      break;
    case "toggle":
      toggleRow(state, message.id);
      break;
    case "fields":
      showAllKept(state, message.id);
      break;
    case "expand":
      expandAll(state);
      break;
    case "choose":
      openPick(state, message.id);
      break;
    case "cancel":
      closePick(state);
      break;
    case "later":
      decideLater(state);
      break;
  }
  return "view";
}

// --- The parts of the page ----------------------------------------------------------

/** One render: the header's, the page's and the footer's inner HTML, and whether scroll is kept. */
export interface LinkingRender {
  type: "render";
  head: string;
  page: string;
  /** The list of all documents: the page scrolls as one, with no left list. */
  all: boolean;
  foot: string;
  stay: boolean;
}

/** A width as the script sets it, in percent of *all*. */
function share(part: number, all: number): string {
  return all > 0 ? String(Math.round((100000 * part) / all) / 1000) : "0";
}

function bar(counts: DocumentCounts, big = false): string {
  const decide = counts.unclear;
  const parts: [string, number][] = [
    ["ok", counts.approved],
    ["go", counts.ready],
    ["ask", decide],
  ];
  const label = `${formatCount(counts.approved)} approved, ${formatCount(counts.ready)} ready to approve, ${formatCount(decide)} to decide, of ${formatCount(counts.all)}`;
  const cells = parts.map(
    ([cls, part]) => `<i class="${cls}" data-w="${share(part, counts.all)}"></i>`,
  );
  return `<div class="bar${big ? " big" : ""}" role="img"${attribute("aria-label", label)}>${cells.join("")}</div>`;
}

/** *text* escaped, its marked words in `<mark>`; marked words apart only by spaces share one. */
function marked(text: string, words: ReadonlySet<string>): string {
  const pieces = markedPieces(text, words);
  const html: string[] = [];
  let index = 0;
  while (index < pieces.length) {
    const piece = pieces[index];
    index += 1;
    if (!piece.marked) {
      html.push(escapeHtml(piece.text));
      continue;
    }
    let run = piece.text;
    while (pieces[index + 1]?.marked && /^ +$/.test(pieces[index].text)) {
      run += pieces[index].text + pieces[index + 1].text;
      index += 2;
    }
    html.push(`<mark>${escapeHtml(run)}</mark>`);
  }
  return html.join("");
}

/**
 * *name* escaped, with a break opportunity after each underscore, dot and slash and inside each
 * camel case join, so a long name or path breaks at its word parts rather than anywhere.
 */
function breakable(name: string): string {
  return escapeHtml(name)
    .replace(/(\p{Ll})(\p{Lu})/gu, "$1<wbr>$2")
    .replace(/([_./])/g, "$1<wbr>");
}

/**
 * *text* escaped, with a break opportunity after each `_`: a sentence that names a requirement id
 * (`comp_req__launch_man__drop_supervsion`) wraps inside the id at its parts, never inside a word.
 */
function afterUnderscores(text: string): string {
  return escapeHtml(text).replace(/_/g, "_<wbr>");
}

/** A requirement's *title* as it is shown: escaped, its line breaks as `<br>` ({@link plainPieces}). */
function titleText(title: string): string {
  return plainPieces(title)
    .map((piece) => (piece.style === "break" ? "<br>" : escapeHtml(piece.text)))
    .join("");
}

/** The page's element for each style of the source's inline markup. */
const MARKUP_TAGS = { code: "code", em: "em", strong: "strong" } as const;

/**
 * A requirement's *text* as it is shown: its inline markup as the page's own elements
 * ({@link markupPieces}), each piece escaped, the marked words in `<mark>` outside literals; an
 * admonition directive's label in `<strong>`, never marked, since it is the page's word; a line
 * break a `<br>` of its own.
 */
function requirementText(text: string, words: ReadonlySet<string>): string {
  return markupPieces(text)
    .map((piece) => {
      if (piece.style === "plain") {
        return marked(piece.text, words);
      }
      if (piece.style === "label") {
        return `<strong>${escapeHtml(piece.text)}</strong>`;
      }
      if (piece.style === "break") {
        return "<br>";
      }
      const tag = MARKUP_TAGS[piece.style];
      const inner = piece.style === "code" ? escapeHtml(piece.text) : marked(piece.text, words);
      return `<${tag}>${inner}</${tag}>`;
    })
    .join("");
}

function allView(state: LinkingState, now: Date): string {
  const sum = totals(state);
  const rest = sum.all - sum.approved - sum.ready - sum.unclear;
  const key = (cls: string, count: number, words: string) =>
    `<span><i class="${cls}"></i><b>${formatCount(count)}</b> ${words}</span>`;
  const rows = state.docs.map((doc, index) => documentRow(state, doc, index, now));
  const problems = state.problems.map((line) => `<p class="dim">${escapeHtml(line)}</p>`);
  const shown = state.docs.filter((doc) =>
    documentMatches(state.filter, doc.name, doc.document ?? doc.name),
  ).length;
  return [
    `<h1>${countWord(sum.all, "requirement")} in ${countWord(state.docs.length, "document")}</h1>`,
    bar(sum, true),
    `<div class="key">${key("ok", sum.approved, "approved")}${key("go", sum.ready, "ready to approve")}${key("ask", sum.unclear, "need your decision")}${key("none", rest, "not started")}</div>`,
    `<div class="finddoc"><input id="${FIND_DOCUMENT}" type="search" aria-label="Find a document" placeholder="Find a document, e.g. persistency/*" autocomplete="off" spellcheck="false"${attribute("value", state.filter)}${attribute("data-all", String(state.docs.length))}><span id="found" class="dim" role="status">${escapeHtml(documentFilterLine(state.filter, shown, state.docs.length))}</span></div>`,
    `<table><thead><tr><th>Document</th><th>Requirements</th><th></th><th>Next step</th></tr></thead><tbody>${rows.join("")}</tbody></table>`,
    ...problems,
  ].join("");
}

/** The id of *Find a document*'s field. */
const FIND_DOCUMENT = "find-document";

/** *Propose links* on document *index*: its button. */
function proposeButton(index: number, cls = ""): string {
  return `<button${cls === "" ? "" : ` class="${cls}"`} data-a="propose" data-v="${index}">Propose links</button>`;
}

function documentRow(state: LinkingState, doc: LinkDocument, index: number, now: Date): string {
  const step = nextStep(doc.counts);
  // With an agent set up, *Propose links* stays on the row while requirements wait for a proposal.
  const waiting = doc.counts.notStarted > 0 || proposedForOtherFields(doc);
  const again =
    state.agents.length > 0 && step.action !== "propose" && waiting ? proposeButton(index) : "";
  const button = `<div class="acts"><button data-a="${step.action}" data-v="${index}">${escapeHtml(step.label)}</button>${again}</div>`;
  const lines = [...doc.fileLines, ...aiRowLines(doc, now)]
    .map((line) => `<span class="dim line">${escapeHtml(line)}</span>`)
    .join("");
  const value =
    doc.document === null || doc.document === doc.name
      ? ""
      : `<small class="dp">${breakable(doc.document)}</small>`;
  const path = doc.document ?? doc.name;
  const hidden = documentMatches(state.filter, doc.name, path) ? "" : " hidden";
  return `<tr${attribute("data-n", doc.name)}${attribute("data-p", path)}${hidden}><td><b class="dn">${breakable(doc.name)}</b>${value}${lines}</td><td>${formatCount(doc.counts.all)}</td><td>${bar(doc.counts)}</td><td>${button}</td></tr>`;
}

function documentHead(doc: LinkDocument): string {
  const counts = doc.counts;
  const value = doc.document ?? doc.name;
  return `<button class="link" data-a="documents">All documents</button><b${attribute("title", value)}>${escapeHtml(doc.name)}</b>${bar(counts)}<span class="dim">${formatCount(counts.approved)} of ${formatCount(counts.all)} approved</span>`;
}

/**
 * An item of the left list: its view *key*, its name's HTML (*name*), the *count* beside it with
 * its class *countClass*, the element's *kind* under the name, the button's own class *button*.
 */
interface NavItem {
  name: string;
  count: string;
  countClass?: string;
  kind?: string;
  button?: string;
}

function navItem(state: LinkingState, key: string, item: NavItem): string {
  const current = state.view === key;
  const small =
    item.kind === undefined || item.kind === "" ? "" : `<small>${breakable(item.kind)}</small>`;
  const button = item.button === undefined ? "" : ` class="${item.button}"`;
  const countClass = item.countClass === undefined ? "" : ` class="${item.countClass}"`;
  return `<button${button} data-a="select"${attribute("data-v", key)} aria-current="${current}"><span>${item.name}${small}</span><span${countClass}>${item.count}</span></button>`;
}

/**
 * A split group's items: the element with *N topics*, N its topics still to approve, the ones the
 * list unfolds under it (*Topic K of M* counts them all), and its count, opening on the topic shown
 * or its first one still to approve; while one of its topics is shown, each topic still to approve
 * under it with its own count.
 */
function topicItems(state: LinkingState, doc: LinkDocument, label: string): string[] {
  const open = openTopics(doc, label);
  const keys = open.map(([topic]) => topicKey(label, topic));
  const on = topicOfView(state.view)?.label === label;
  const target = keys.includes(state.view) ? state.view : (keys[0] ?? label);
  const count = formatCount(readyCount(doc, label));
  const group = `<button class="grp${on ? " on" : ""}" data-a="select"${attribute("data-v", target)}><span>${breakable(elementName(state, label))}<small>${escapeHtml(countWord(open.length, "topic"))}</small></span><span>${count}</span></button>`;
  const subs = on
    ? open.map(([topic, size], index) =>
        // A topic is the AI's text: escaped and isolated, never broken as a name is.
        navItem(state, keys[index], {
          name: `<bdi>${escapeHtml(topicName(topic))}</bdi>`,
          count: formatCount(size),
          button: "sub",
        }),
      )
    : [];
  return [group, ...subs];
}

function navigation(state: LinkingState, doc: LinkDocument): string {
  const counts = doc.counts;
  const ready = readyElements(doc);
  const split = splitTopics(doc);
  const parts: string[] = [];
  if (ready.length > 0) {
    parts.push("<h2>Ready to approve</h2>");
    for (const label of ready) {
      if (split.has(label)) {
        parts.push(...topicItems(state, doc, label));
        continue;
      }
      const count = formatCount(readyCount(doc, label));
      const kind = elementKind(state, label);
      parts.push(
        navItem(state, label, { name: breakable(elementName(state, label)), count, kind }),
      );
    }
  }
  if (counts.notStarted > 0) {
    parts.push(`<h2>${escapeHtml(NOT_STARTED_HEADING)}</h2>`);
    parts.push(
      navItem(state, NOT_STARTED, {
        name: breakable(NOT_STARTED_ITEM),
        count: formatCount(counts.notStarted),
      }),
    );
  }
  if (counts.unclear > 0) {
    parts.push("<h2>Needs your decision</h2>");
    parts.push(
      navItem(state, UNCLEAR, {
        name: breakable("Unclear requirements"),
        count: formatCount(counts.unclear),
        countClass: "q",
      }),
    );
  }
  // An element stands here once any of its rows is approved, though each of its requirements may
  // still stand open in another group and *counts.approved*, which counts requirements done, be 0.
  const approved = approvedElements(doc);
  if (counts.approved > 0 || approved.length > 0) {
    parts.push("<h2>Approved</h2>");
    for (const [label, count] of approved) {
      parts.push(
        navItem(state, `${APPROVED_PREFIX}${label}`, {
          name: breakable(elementName(state, label)),
          count: `✓ ${formatCount(count)}`,
          countClass: "d",
          kind: elementKind(state, label),
        }),
      );
    }
  }
  return `<nav aria-label="Proposals">${parts.join("")}</nav>`;
}

function documentView(state: LinkingState, doc: LinkDocument): string {
  return `${navigation(state, doc)}<main>${documentMain(state, doc)}</main>`;
}

/**
 * The open document's main part: its unclear requirement, the end view once none is left to show,
 * or its list.
 */
function documentMain(state: LinkingState, doc: LinkDocument): string {
  const shown = unclearView(state);
  if (state.view === UNCLEAR && shown !== null) {
    return oneView(state, doc, shown.row, shown.position, shown.count);
  }
  if (state.view === END || state.view === UNCLEAR) {
    return endView(doc);
  }
  return listPage(state, doc);
}

/** SWCraft's filled fields whose value can be one long token: ids joined by commas. */
const BREAKABLE_FIELDS: ReadonlySet<string> = new Set(["Derived from"]);

/**
 * An unfolded row's details: SWCraft's filled fields, then the kept fields under the team's names,
 * the first {@link KEPT_FIELDS_SHOWN} until *Show N more fields* shows the rest.
 */
function fields(row: LinkRow, open: boolean): string {
  const kept = keptFields(row.requirement);
  const shown = row.allKept ? kept : kept.slice(0, KEPT_FIELDS_SHOWN);
  // Each label with its value in one box, so a line never ends on a label. An id list of SWCraft's
  // own fields breaks at its word parts like a document's path; a kept value is the team's
  // text and stays as it is.
  const box = (label: string, value: string) =>
    `<div><dt>${escapeHtml(label)}</dt><dd>${value}</dd></div>`;
  const items = [
    ...filledFields(row.requirement).map((field) =>
      box(
        field.label,
        BREAKABLE_FIELDS.has(field.label) ? breakable(field.value) : escapeHtml(field.value),
      ),
    ),
    ...shown.map((field) => box(field.label, escapeHtml(field.value))),
  ];
  const hidden = kept.length - shown.length;
  const more =
    hidden > 0
      ? `<button class="link" data-a="fields"${attribute("data-id", row.key)}>${escapeHtml(moreFieldsLabel(hidden))}</button>`
      : "";
  return `<div class="full"${open ? "" : " hidden"}><dl>${items.join("")}</dl>${more}</div>`;
}

/** The id of *Another element…*'s list: one pick is open at a time. */
const ELEMENT_LIST = "elements";

/** *Another element…*'s list: every element of the link view but those of *excluded*. */
function elementList(state: LinkingState, excluded: ReadonlySet<string>): string {
  return state.choices
    .filter((choice) => !excluded.has(choice.label))
    .map(
      (choice) =>
        `<li role="option"${attribute("data-to", choice.label)}><span>${breakable(choice.name)}</span><span class="k">${escapeHtml(choice.kind)}</span></li>`,
    )
    .join("");
}

/**
 * *Another element…*: the mock-up's select, an input here, over every element of the link view; the
 * script filters the list as the person types and posts `put` with the chosen element's label and
 * the read the page was rendered from.
 */
function anotherElement(
  state: LinkingState,
  id: string,
  excluded: ReadonlySet<string> = new Set(),
): string {
  return `<span class="find"><input type="text" role="combobox" aria-autocomplete="list" aria-expanded="false" aria-controls="${ELEMENT_LIST}"${attribute("data-g", String(state.generation))}${attribute("data-id", id)} aria-label="Another element" placeholder="Another element…" autocomplete="off" spellcheck="false"><ul id="${ELEMENT_LIST}" role="listbox" aria-label="Elements" hidden>${elementList(state, excluded)}</ul></span>`;
}

/** A put's button: the requirement, the element and the read the page was rendered from. */
function putButton(
  state: LinkingState,
  id: string,
  label: string,
  text: string,
  inner = escapeHtml(text),
): string {
  return `<button data-a="put"${attribute("data-g", String(state.generation))}${attribute("data-id", id)}${attribute("data-to", label)}>${inner}</button>`;
}

/**
 * The elements a row's *Where does it belong?* offers as buttons: an unclear row's candidates; on
 * a row of the AI's group, the three elements with the most AI proposals in the document other than
 * its group's ({@link aiShortlist}); never *no element*, which has its own button, and never one
 * the core does not offer the row ({@link notOffered}).
 */
function pickLabels(doc: LinkDocument, row: LinkRow): string[] {
  const excluded = notOffered(doc, row);
  const labels = row.candidates.map((candidate) => candidate.label);
  const extra = row.aiGroup === null ? [] : aiShortlist(doc, row.aiGroup);
  const added = extra.filter(
    (label) => label !== NO_ELEMENT && label !== row.to && !labels.includes(label),
  );
  return [...labels, ...new Set(added)].filter((label) => !excluded.has(label));
}

/** The pick's button that takes one link of a requirement of several away. */
export const REMOVE_LINK = "Remove link";
/** The line of a link taken away from a requirement whose other links stay. */
export const LINK_REMOVED = "Link removed. Put back";

/**
 * The pick's button of no element: *Remove link* on a row of a requirement of several while another
 * of its rows keeps its link, else *No element*, as on every requirement of one row.
 */
function noElementButton(state: LinkingState, doc: LinkDocument, row: LinkRow): string {
  const words = row.slot !== null && keepsAnotherLink(doc, row) ? REMOVE_LINK : NO_ELEMENT_NAME;
  return putButton(state, row.key, NO_ELEMENT, words);
}

/**
 * The line of a row put elsewhere: *Link removed. Put back* for a link taken away while another
 * link of its requirement is kept, else *Moved to X. Put back*, *No element* included.
 */
function backLabel(state: LinkingState, doc: LinkDocument, row: LinkRow): string {
  const removed = linkRemoved(row) && keepsAnotherLink(doc, row);
  return removed ? LINK_REMOVED : movedLabel(state, row.to ?? NO_ELEMENT);
}

/**
 * The line under *Where does it belong?* of a row whose requirement has other links: *Also proposed
 * for X.* for its other rows still open, *Also linked to Y.* for those approved or in the model,
 * both when mixed; `""` with no other link. A link taken away is none.
 */
export function alsoLine(state: LinkingState, doc: LinkDocument, row: LinkRow): string {
  const proposed: string[] = [];
  const linked: string[] = [];
  for (const other of rowsOf(doc, row.requirement.id)) {
    if (other === row || other.slot === null || linkRemoved(other)) {
      continue;
    }
    if (other.to !== null) {
      linked.push(elementName(state, other.to));
    } else if (other.model !== null) {
      // A row the model's links decide names the elements that hold them: a moved link's new one.
      linked.push(...heldLabels(other).map((label) => elementName(state, label)));
    } else {
      proposed.push(elementName(state, other.slot.label));
    }
  }
  return [
    proposed.length === 0 ? "" : `Also proposed for ${joinNames(proposed)}.`,
    linked.length === 0 ? "" : `Also linked to ${joinNames(linked)}.`,
  ]
    .filter((sentence) => sentence !== "")
    .join(" ");
}

function pick(state: LinkingState, doc: LinkDocument, row: LinkRow): string {
  const id = row.key;
  const candidates = pickLabels(doc, row).map((label) =>
    putButton(state, id, label, elementName(state, label)),
  );
  const another = anotherElement(state, id, notOffered(doc, row));
  const also = alsoLine(state, doc, row);
  const why = also === "" ? "" : `<span class="dim also">${escapeHtml(also)}</span>`;
  return `<div class="pick"><span class="dim">Where does it belong?</span>${why}${candidates.join("")}${another}${noElementButton(state, doc, row)}<button class="link" data-a="cancel">Cancel</button></div>`;
}

/**
 * The lines a row shows under its text: the model's, *Changed since proposed.*, and the line of a
 * proposal naming an element the model no longer has.
 */
function rowLines(state: LinkingState, row: LinkRow): string {
  const held = modelLinkLine(state, row);
  const lines = [
    held === "" ? "" : `<span class="dim line held">${escapeHtml(held)}</span>`,
    row.changedSinceProposed && row.to === null
      ? `<span class="dim line held">${escapeHtml(CHANGED_SINCE_PROPOSED)}</span>`
      : "",
    row.proposedGone && row.to === null
      ? `<span class="dim line held">${escapeHtml(PROPOSED_ELEMENT_GONE)}</span>`
      : "",
  ];
  return lines.join("");
}

/** The line of a requirement whose text changed since the AI proposed for it. */
export const CHANGED_SINCE_PROPOSED = "Changed since proposed.";

/**
 * The line of a requirement whose proposal names an element no longer in the AI's list (one the
 * link view no longer has, or of a kind the AI does not propose): it is not started again, and
 * `propose_links` hands it out again.
 */
export const PROPOSED_ELEMENT_GONE = "The AI proposed an element no longer in its list.";

function rowHtml(
  state: LinkingState,
  doc: LinkDocument,
  list: ListView,
  row: LinkRow,
  words: ReadonlySet<string>,
): string {
  const id = row.key;
  // A link taken away and read again stands in its element's approved list, put back from there.
  const moved = (!list.approved && row.to !== null) || linkRemoved(row);
  const { title, text } = mainText(row.requirement);
  const own = attribute("data-id", id);
  const head = `<button class="t" data-a="toggle"${own} aria-expanded="${row.open}">${breakable(row.requirement.id)}</button>${title === null ? "" : `<small class="h">${titleText(title)}</small>`}`;
  const body = `<p data-a="toggle"${own}>${requirementText(text, words)}</p>${fields(row, row.open)}`;
  const open = state.pick === id && !moved;
  const held = modelLinkLine(state, row);
  const choose = `<button data-a="choose"${own}>${escapeHtml(rowButton(list.key, list.approved))}</button>`;
  const button = moved
    ? `<button class="link" data-a="back"${own}>${escapeHtml(backLabel(state, doc, row))}</button>`
    : open || held !== ""
      ? ""
      : choose;
  return `<div class="r${moved ? " off" : ""}"><div>${head}${body}${rowLines(state, row)}</div>${button}${open ? pick(state, doc, row) : ""}</div>`;
}

/** The agent's line under a heading of the AI's proposals: its client and model. */
function agentHtml(state: LinkingState, doc: LinkDocument): string {
  const client = agentLine(state, doc);
  return client === null ? "" : `<p class="ai">${escapeHtml(client)}</p>`;
}

/** Element *key* when it has anything for the aside to say: a description, ports or runnables. */
function asideElement(state: LinkingState, key: string): ViewElement | undefined {
  const element = state.elements.get(key);
  const says =
    element !== undefined &&
    (element.description !== "" ||
      (element.ports ?? []).length > 0 ||
      (element.runnables ?? []).length > 0);
  return says ? element : undefined;
}

/** What the page says about *element*: its description and its ports' and runnables' names. */
function about(
  element: ViewElement,
  words: ReadonlySet<string>,
): { heading: string; body: string } {
  const listed = (label: string, names: readonly string[] | undefined) =>
    names === undefined || names.length === 0
      ? ""
      : `<dt>${label}</dt><dd>${escapeHtml(names.join(", "))}</dd>`;
  const description =
    element.description === "" ? "" : `<p>${marked(element.description, words)}</p>`;
  return {
    heading: `About this ${escapeHtml(kindWord(element.kind))}`,
    body: `${description}<dl>${listed("It has the ports", element.ports)}${listed("It has the runnables", element.runnables)}</dl>`,
  };
}

/** The column beside the requirements, shown where the page is wide enough for both. */
function aside(element: ViewElement | undefined, words: ReadonlySet<string>): string {
  if (element === undefined) {
    return "";
  }
  const { heading, body } = about(element, words);
  return `<aside><div><h2>${heading}</h2>${body}</div></aside>`;
}

/**
 * The same as one line that unfolds, shown where the page is narrower: its heading and the
 * description's start; the page keeps whether it is unfolded while the tab is open.
 */
function aboutLine(element: ViewElement | undefined, words: ReadonlySet<string>): string {
  if (element === undefined) {
    return "";
  }
  const { heading, body } = about(element, words);
  const start =
    element.description === "" ? "" : ` <span>${marked(element.description, words)}</span>`;
  return `<details class="abt"><summary><b>${heading}</b>${start}</summary>${body}</details>`;
}

/**
 * A list's heading: what its rows are linked to, in words (*Link these 6 requirements to*, *6
 * requirements approved for*) above the element's name and its kind, then the line under it. The
 * list of *no element* and the one of no proposal have no such line.
 */
function listHeading(state: LinkingState, list: ListView): string {
  const key = list.key;
  const element = key !== NO_ELEMENT && key !== NOT_STARTED;
  const target = !element
    ? ""
    : list.approved
      ? `<p class="to"><b>${escapeHtml(countWord(list.total, "requirement"))}</b> approved for</p>`
      : `<p class="to">Link <b>${escapeHtml(theseRequirements(list.pendingShown))}</b> to</p>`;
  const heading = key === NOT_STARTED ? NOT_STARTED_ITEM : elementName(state, key);
  const kind = element ? elementKind(state, key) : "";
  const small = kind === "" ? "" : `<small>${breakable(kind)}</small>`;
  const name = key === NOT_STARTED ? escapeHtml(heading) : breakable(heading);
  const topic =
    list.topic === null ? "" : `<bdi class="tpc">${escapeHtml(topicName(list.topic.topic))}</bdi>`;
  return `<div>${target}<h1>${name}${small}</h1>${topic}</div>`;
}

/** *Approve N*'s data: its action, the read, the view and the ids of the rows it approves, as rendered. */
function approveData(state: LinkingState): string {
  const shown = shownApproval(state);
  return `${attribute("data-a", "approve")}${attribute("data-g", String(shown.generation))}${attribute("data-v", shown.view)}${attribute("data-ids", JSON.stringify(shown.ids))}`;
}

function listPage(state: LinkingState, doc: LinkDocument): string {
  const list = listView(state);
  if (list === null) {
    return endView(doc);
  }
  const key = list.key;
  const element = state.elements.get(key);
  const texts = list.rows.map((row) => shownText(mainText(row.requirement).text));
  const words =
    element === undefined ? new Set<string>() : markedWords(element, texts, state.common);
  const asks = key === NOT_STARTED && state.agents.length > 0 && state.docIndex !== null;
  const main = asks
    ? proposeButton(state.docIndex ?? 0, "main")
    : list.approved || key === NOT_STARTED
      ? ""
      : `<button class="main"${approveData(state)}${list.pendingShown > 0 ? "" : " disabled"}>${escapeHtml(approveLabel(key, list.pendingShown, list.pendingTotal))}</button>`;
  const left = list.total - list.rows.length;
  const more =
    left > 0
      ? `<div class="more"><button data-a="more">Show the next ${formatCount(Math.min(left, SHOWN_STEP))}</button></div>`
      : "";
  const rows = list.rows
    .map(
      (row, index) =>
        topicHeading(list, row, list.rows[index - 1]) + rowHtml(state, doc, list, row, words),
    )
    .join("");
  const toggle = allExpanded(list) && list.rows.length > 0 ? "Collapse all" : "Expand all";
  const line =
    key === NOT_STARTED
      ? notStartedLine(state)
      : list.topic !== null
        ? topicLine(list.topic)
        : sourceLine(key, list.approved, linkedOnly(list), sharedReason(list.rows));
  // The agent is described where its proposals are read.
  const byAi = !list.approved && key !== NOT_STARTED;
  const told = asideElement(state, key);
  // The sticky head holds what is linked and the button; why, and who proposed, scroll away.
  const why = `<div class="why"><p>${escapeHtml(line)}</p>${byAi ? agentHtml(state, doc) : ""}</div>`;
  return `<div class="top">${listHeading(state, list)}${main}</div>${why}${aboutLine(told, words)}<div class="two${told === undefined ? " wide" : ""}">${aside(told, words)}<div><div class="hd"><button class="link" data-a="expand">${toggle}</button></div>${rows}${more}</div></div>`;
}

/** The line under a topic's heading: *Topic 1 of 6.* and why its requirements stand together. */
export function topicLine(topic: NonNullable<ListView["topic"]>): string {
  const why =
    topic.topic === null
      ? "These fit none of the topics."
      : "The AI put these together because they are about the same thing.";
  return `Topic ${formatCount(topic.position)} of ${formatCount(topic.count)}. ${why}`;
}

/**
 * The heading over *row* in the approved list of a split group: its topic, where the topic changes
 * from the row *before*; none over a row the AI did not propose for the element, which stand first.
 */
function topicHeading(list: ListView, row: LinkRow, before: LinkRow | undefined): string {
  if (!list.approved || list.topics === null || row.aiGroup !== list.key) {
    return "";
  }
  const same = before !== undefined && before.aiGroup === list.key && before.topic === row.topic;
  return same ? "" : `<h3 class="g"><bdi>${escapeHtml(topicName(row.topic))}</bdi></h3>`;
}

function oneView(
  state: LinkingState,
  doc: LinkDocument,
  row: LinkRow,
  position: number,
  count: number,
): string {
  const id = row.key;
  const { title, text } = mainText(row.requirement);
  const reason = row.reason === null ? "" : reasonLine(row.reason);
  // A candidate's reason is the AI's text, isolated so its direction never reorders the page's words.
  const candidates = row.candidates.map(
    (candidate, index) =>
      `<li>${putButton(state, id, candidate.label, "", `<kbd>${index + 1}</kbd><span><b>${escapeHtml(elementName(state, candidate.label))}</b><bdi>${escapeHtml(candidate.reason)}</bdi></span>`)}</li>`,
  );
  // The agent is described over the AI's own candidates only, not over a row the model's links or
  // an approval sent back with none of the AI's.
  const byAi = row.model === null && row.hasProposal;
  return [
    `<div class="one">${byAi ? agentHtml(state, doc) : ""}<span class="dim">${breakable(unclearLabel(position, count, row.requirement.id))}</span>`,
    title === null ? "" : `<small class="ti">${titleText(title)}</small>`,
    reason === "" ? "" : `<p class="why">${escapeHtml(reason)}</p>`,
    `<blockquote>${requirementText(text, new Set())}</blockquote>${fields(row, true)}`,
    candidates.length === 0 ? "" : `<ol>${candidates.join("")}</ol>`,
    `<div class="pick">${onePick(state, doc, row)}<button data-a="later">Decide later</button></div></div>`,
  ].join("");
}

/**
 * The one-at-a-time view's own choices: *Another element…* and *No element* (or *Remove link*), or
 * the model's line.
 */
function onePick(state: LinkingState, doc: LinkDocument, row: LinkRow): string {
  const held = modelLinkLine(state, row);
  if (held !== "") {
    return `<span class="dim held">${escapeHtml(held)}</span>`;
  }
  return `${anotherElement(state, row.key, notOffered(doc, row))}${noElementButton(state, doc, row)}`;
}

function endView(doc: LinkDocument): string {
  const counts = doc.counts;
  const paragraph = counts.pending > 0 ? END_PARAGRAPH : END_WRITTEN_PARAGRAPH;
  const write = `<button class="main" data-a="write"${counts.pending > 0 ? "" : " disabled"}>Write to the model…</button>`;
  return `<div class="end"><h1>All ${formatCount(counts.all)} requirements are approved</h1><p>${escapeHtml(paragraph)}</p><div class="acts">${write}<button data-a="documents">All documents</button></div></div>`;
}

function footer(state: LinkingState): string {
  const pending = pendingLinks(state);
  return `<span id="msg" role="status">${afterUnderscores(state.message)}</span><button data-a="undo"${state.undo.length > 0 ? "" : " disabled"}>Undo</button><button data-a="write"${pending > 0 ? "" : " disabled"}>${escapeHtml(writeLabel(pending))}</button>`;
}

/**
 * The parts of the page for *state*: what the script puts in place, keeping scroll when asked;
 * *now* dates the AI's last saved part.
 */
export function linkingRender(state: LinkingState, now = new Date()): LinkingRender {
  const doc = openDocument(state);
  return {
    type: "render",
    head: doc === null ? `<b>${LINKING_TAB_TITLE}</b>` : documentHead(doc),
    page: doc === null ? allView(state, now) : documentView(state, doc),
    all: doc === null,
    foot: footer(state),
    stay: state.stay,
  };
}

/** The whole page for *state*, under the review tab's CSP with *nonce*. */
export function linkingPage(state: LinkingState, nonce: string, now = new Date()): string {
  const parts = linkingRender(state, now);
  return reviewTabPage({
    nonce,
    title: LINKING_TAB_TITLE,
    body: [
      `<header id="head">${parts.head}</header>`,
      `<div id="page"${parts.all ? ' class="all"' : ""}>${parts.page}</div>`,
      `<footer id="foot">${parts.foot}</footer>`,
    ],
    style: LINKING_STYLE,
    script: LINKING_SCRIPT,
  });
}

// --- The style and the script -------------------------------------------------------

/**
 * The mock-up's style over VS Code's theme variables, appended to the review tab's style. The
 * mock-up's palette is the Default Light Modern and Dark Modern themes', so each of its colours is
 * the variable that holds it there; sizes are the mock-up's.
 */
export const LINKING_STYLE = `:root{--bg:var(--vscode-editor-background);--side:var(--vscode-sideBar-background);
--ink:var(--vscode-foreground);--strong:var(--vscode-settings-headerForeground);--dim:var(--vscode-tab-inactiveForeground);
--line:var(--vscode-panel-border);--field:var(--vscode-input-background);--edge:var(--vscode-input-border,var(--vscode-panel-border));
--hover:var(--vscode-list-hoverBackground);--sel:var(--vscode-list-activeSelectionBackground);
--btn:var(--vscode-button-background);--btn-ink:var(--vscode-button-foreground);--btn-hover:var(--vscode-button-hoverBackground);
--focus:var(--vscode-focusBorder);--link:var(--vscode-textLink-foreground);--ok:var(--vscode-charts-green);
--y:var(--vscode-charts-yellow);--mark:var(--vscode-peekViewResult-matchHighlightBackground)}
*{box-sizing:border-box;min-width:0}
html,body{height:100%}
body{margin:0;padding:0;gap:0;background:var(--bg);color:var(--ink);font-family:var(--vscode-font-family);font-size:13px;line-height:1.5;display:grid;grid-template-rows:auto minmax(0,1fr) auto;overflow:hidden}
button{font:inherit;color:inherit;cursor:pointer;border:1px solid var(--edge);background:var(--field);border-radius:4px;padding:4px 11px;min-height:28px}
button:hover:not(:disabled){background:var(--hover)}button:disabled{opacity:.45;cursor:default}
button.main{background:var(--btn);border-color:var(--btn);color:var(--btn-ink);font-weight:600;min-height:34px;padding-inline:16px}button.main:hover:not(:disabled){background:var(--btn-hover)}
button.link{border:0;background:none;color:var(--link);padding:0 4px;min-height:30px}
:focus{outline:none}:focus-visible{outline:2px solid var(--focus);outline-offset:1px}
header,footer{background:var(--side);display:flex;flex-wrap:wrap;gap:6px 14px;align-items:center;padding:8px 14px}
header{border-bottom:1px solid var(--line);flex-wrap:nowrap}footer{border-top:1px solid var(--line);justify-content:flex-end}
header b{color:var(--strong);overflow:hidden;text-overflow:ellipsis;white-space:nowrap}header .dim,header>button{flex:none;white-space:nowrap}#msg{flex:1 1 140px;color:var(--dim);overflow-wrap:anywhere}
.bar{display:flex;height:8px;border-radius:4px;overflow:hidden;background:var(--edge)}.bar i{display:block}
.ok{background:var(--ok)}.go{background:var(--btn)}.ask{background:var(--y)}
header .bar{flex:0 1 220px}
#page{display:grid;grid-template-columns:clamp(168px,25vw,250px) minmax(0,1fr);min-height:0}#page.all{display:block;overflow:auto;padding:26px clamp(16px,4vw,48px) 40px}
nav{background:var(--side);border-right:1px solid var(--line);overflow:auto;padding:4px 0 16px}
nav h2{font-size:12px;font-weight:600;color:var(--dim);margin:12px 12px 4px}
nav button{display:flex;gap:8px;justify-content:space-between;width:100%;border:0;border-radius:0;background:none;text-align:left;padding:5px 12px;font-size:13px}
nav button[aria-current=true]{background:var(--sel);color:var(--strong)}nav button span:first-child{overflow-wrap:anywhere}nav button span:last-child{flex:none}
nav .q{color:var(--y)}nav .d{color:var(--ok)}
main{overflow:auto;padding:0 clamp(14px,2.4vw,28px) 40px}
h1{font-size:20px;line-height:1.2;font-weight:600;color:var(--strong);margin:0;overflow-wrap:anywhere}
.top{position:sticky;top:0;z-index:2;background:var(--bg);display:flex;flex-wrap:wrap;gap:12px;align-items:center;justify-content:space-between;padding:12px 0 10px;border-bottom:1px solid var(--line)}
.top p{margin:4px 0 0;color:var(--dim)}
.two{display:block}.two.wide{display:block}.two>aside{display:none}
aside{padding-top:18px;font-size:14px}aside>div{position:sticky;top:calc(var(--top,84px) + 8px)}aside p{margin:0 0 14px;font-size:13px;color:var(--ink);overflow-wrap:anywhere}
dl{margin:0;font-size:13px}dt{color:var(--dim)}dd{margin:0 0 10px;overflow-wrap:anywhere}
mark{background:var(--mark);color:inherit;border-radius:3px;padding:1px 2px}
.r{display:grid;grid-template-columns:minmax(0,1fr) auto;gap:2px 10px;padding:10px 0;border-bottom:1px solid var(--line);align-items:center}.r>div:not(.pick){display:contents}
.r p{margin:0;font-size:14px;color:var(--strong);max-width:78ch;overflow-wrap:anywhere}.r small,.dim{font-size:13px;color:var(--dim)}
button.t{border:0;background:none;padding:0 8px 0 18px;margin-left:-2px;min-height:26px;font-size:13px;color:var(--dim);position:relative}
button.t::before{content:"";position:absolute;left:3px;top:9px;width:7px;height:7px;border:solid var(--dim);border-width:0 2px 2px 0;transform:rotate(-45deg)}button.t[aria-expanded=true]::before{transform:rotate(45deg);top:7px}
.r p[data-a]{cursor:pointer}.full{padding:8px 0 4px}.full dl{display:flex;flex-wrap:wrap;gap:2px 16px}.full dl>div{display:flex;flex-wrap:wrap;gap:0 6px;max-width:100%}.full dd{margin:0;max-width:100%}.hd{text-align:right;padding-top:4px}.one .full{margin:-10px 0 22px}
.r.off p{color:var(--dim)}.pick{grid-column:1/-1;display:flex;flex-wrap:wrap;gap:8px;align-items:center;padding-top:8px}
.find{position:relative;display:inline-block;max-width:100%}.find::after{content:"";position:absolute;right:10px;top:13px;width:6px;height:6px;border:solid var(--ink);border-width:0 2px 2px 0;transform:rotate(45deg);pointer-events:none}
.find input{font:inherit;color:inherit;background:var(--field);border:1px solid var(--edge);border-radius:4px;padding:6px 30px 6px 10px;min-height:36px;width:12.25em;max-width:100%}.find input::placeholder{color:var(--ink);opacity:1}
.find ul{position:absolute;z-index:3;left:0;top:calc(100% + 2px);width:max-content;min-width:100%;max-width:100%;max-height:320px;overflow:auto;margin:0;padding:4px 0;list-style:none;background:var(--field);border:1px solid var(--edge);border-radius:4px;box-shadow:0 4px 12px var(--vscode-widget-shadow)}
.find li:not([hidden]){display:flex}.find li{justify-content:space-between;gap:18px;padding:4px 10px;cursor:pointer}.find li:hover{background:var(--hover)}.find li.on{background:var(--vscode-quickInputList-focusBackground);color:var(--vscode-quickInputList-focusForeground)}.find li.on .k{color:inherit}.find .k{flex:none;font-size:13px;color:var(--dim)}.find li>span:first-child{overflow-wrap:anywhere}
.more{padding-top:14px}.line{display:block}.r .held{padding-top:6px}.one .ti{display:block;font-size:13px;color:var(--dim)}.one .why{margin:6px 0 0}
.one{max-width:860px;padding-top:18px}.one blockquote{margin:10px 0 22px;padding:0;border:0;background:none;font-size:18px;line-height:1.4;color:var(--strong);overflow-wrap:anywhere}
.one ol{list-style:none;margin:0 0 18px;padding:0;display:grid;gap:10px}
.one li button[data-a=put]{display:grid;grid-template-columns:34px minmax(0,1fr);width:100%;text-align:left;padding:12px 16px}
.one li b{color:var(--strong);display:block}.one kbd{font:inherit;color:var(--dim);background:none;border:0;box-shadow:none;padding:0;vertical-align:baseline}
table{border-collapse:collapse;width:100%;max-width:1080px;margin-top:26px}th{font-weight:400;font-size:13px;color:var(--dim);text-align:left}
th,td{padding:8px 12px 8px 0;border-bottom:1px solid var(--line)}td:first-child{color:var(--strong);overflow-wrap:break-word}td:nth-child(2),th:nth-child(2){text-align:right}td:nth-child(3){width:26%}td:last-child,th:last-child{padding-right:0;text-align:right}td:last-child button{white-space:nowrap}
.key{display:flex;flex-wrap:wrap;gap:4px 22px;margin-top:16px;color:var(--dim)}.key i{display:inline-block;width:10px;height:10px;border-radius:50%;margin-right:7px}.key b{color:var(--strong)}.key i.none{background:var(--edge)}
.big{height:16px;border-radius:8px;max-width:1080px;margin-top:18px}
.end{padding-top:40px;max-width:620px}.end p{margin:8px 0 20px}
.dn{font-weight:500;font-size:16px;display:block}.dp{font-size:12px;color:var(--dim);overflow-wrap:anywhere}
nav small{display:block;font-size:11px;color:var(--dim)}
.top>div{flex:1 1 12em}.top>div p{max-width:78ch}.top>button{flex:none}.top p.to{margin:0 0 2px;font-size:13px;color:var(--ink)}.top p.to b{color:var(--strong)}
.top h1 small{font-size:15px;font-weight:400;color:var(--dim);margin-left:8px;white-space:nowrap}
aside h2{font-size:13px;font-weight:600;color:var(--dim);margin:0 0 6px}
.one p.ai{margin:0 0 6px;font-size:13px;color:var(--dim)}
td .acts{justify-content:flex-end}
.finddoc{display:flex;flex-wrap:wrap;gap:6px 14px;align-items:center;margin-top:18px}.finddoc input{font:inherit;color:inherit;background:var(--field);border:1px solid var(--edge);border-radius:4px;padding:5px 10px;min-height:30px;width:min(100%,460px)}
code{font-family:var(--vscode-editor-font-family);font-size:.92em;background:var(--vscode-textCodeBlock-background);border-radius:3px;padding:0 3px;overflow-wrap:anywhere}
.why p{margin:10px 0 0;color:var(--dim);max-width:80ch}.why p.ai{margin-top:4px;font-size:12px}
.abt{margin:8px 0 0}.abt summary{cursor:pointer;color:var(--dim);white-space:nowrap;overflow:hidden;text-overflow:ellipsis}.abt summary b{font-weight:600}.abt[open] summary span{display:none}.abt>p{margin:6px 0 8px;overflow-wrap:anywhere}.abt dl{font-size:13px}
.r button.t{grid-area:1/1;justify-self:start;max-width:100%;text-align:left;overflow-wrap:anywhere;font-size:12px}
.r>button{grid-area:1/2;align-self:center;font-size:12px;min-height:24px;padding:2px 9px}
.r .h,.r p,.r .full,.r .pick,.r .line{grid-column:1/-1}.r .full p{font-size:13px}.r .h{font-size:12px}
nav button.sub{padding-left:22px}nav button.grp{color:var(--strong)}nav button.grp.on{font-weight:600}nav button.sub[aria-current=true]{border-left:3px solid var(--btn);padding-left:19px}
.tpc{display:block;margin:2px 0 0;font-size:15px;font-weight:600;color:var(--strong);overflow-wrap:anywhere}h3.g{margin:24px 0 0;font-size:14px;font-weight:600;color:var(--dim);overflow-wrap:anywhere}
.one li span{overflow-wrap:anywhere}.acts{display:flex;flex-wrap:wrap;gap:8px;align-items:center}.end .acts>button{min-height:34px}
.pick>button{min-height:36px;max-width:100%;overflow-wrap:anywhere;text-align:left}.r .pick>span.dim{flex-basis:100%;overflow-wrap:anywhere}
@media(max-width:700px){h1{font-size:18px}h1 small{display:none}th:nth-child(3),td:nth-child(3),header .bar{display:none}}
@media(min-width:1000px){.two{display:grid;grid-template-columns:230px minmax(0,1fr);gap:0 28px}.two>aside{display:block}.abt{display:none}}`;

/**
 * *Find a document* in the page: the rows narrow as the person types, by {@link documentMatches}'s
 * own source, the line beside the field by {@link documentFilterLine}'s; the text is posted, so the
 * core keeps it, and nothing is rendered for it. Escape in the field clears it.
 */
const FIND_DOCUMENT_SCRIPT = `
  const documentMatches = ${String(documentMatches)};
  const documentFilterLine = ${String(documentFilterLine)};
  const findDocuments = (input) => {
    let shown = 0;
    for (const row of document.querySelectorAll("tr[data-n]")) {
      row.hidden = !documentMatches(input.value, row.dataset.n, row.dataset.p);
      if (!row.hidden) shown += 1;
    }
    const found = document.getElementById("found");
    if (found) found.textContent = documentFilterLine(input.value, shown, Number(input.dataset.all));
    post({ type: "filter", text: input.value });
  };
  document.addEventListener("input", (event) => {
    if (event.target.id === "${FIND_DOCUMENT}") findDocuments(event.target);
  });
  const findKey = (event) => {
    if (event.target.id !== "${FIND_DOCUMENT}" || event.key !== "Escape") return false;
    event.preventDefault();
    event.target.value = "";
    findDocuments(event.target);
    return true;
  };
`;

/**
 * *Another element…* in the page: the list opens on a click, a typed text or an arrow key and shows
 * the elements {@link elementMatches} finds for the typed text (it runs that function's own source);
 * the first one found is marked, the arrows move the mark, Enter or a click chooses, Escape closes
 * the list. A function of the script's `post`.
 */
const ELEMENT_LIST_SCRIPT = `
  const matches = ${String(elementMatches)};
  const listOf = (input) => input.parentElement.querySelector("ul");
  const found = (input) => [...listOf(input).children].filter((item) => !item.hidden);
  // The open list stays in its column (its row's, which a row's pick spans; the one-at-a-time
  // view's pick's), so MAIN never grows wider than the tab: as wide as its names, at
  // most 560 px and the column (a longer name breaks at its word parts); its right edge at the
  // field's, moved only as far as keeps it in the column. MAIN then scrolls down as far as shows it
  // whole (the last row's list too), never moving the field under the sticky head; a list taller
  // than the room under the head scrolls within itself.
  const place = (input) => {
    const list = listOf(input);
    const column = (
      input.closest(".r") ||
      input.closest(".pick") ||
      input.parentElement
    ).getBoundingClientRect();
    const box = input.parentElement.getBoundingClientRect();
    if (column.width <= 0) return;
    const main = input.closest("main");
    const view = main ? main.getBoundingClientRect() : null;
    const head = main && main.querySelector(".top");
    const top = head ? head.getBoundingClientRect().bottom : view ? view.top : 0;
    if (main) {
      const room = view.top + main.clientHeight - top - box.height - 18;
      list.style.maxHeight = Math.max(96, Math.min(320, room)) + "px";
    }
    list.style.maxWidth = Math.min(560, column.width) + "px";
    list.style.left = column.left - box.left + "px";
    const width = list.getBoundingClientRect().width;
    const left = Math.max(column.left, Math.min(box.right - width, column.right - width));
    list.style.left = left - box.left + "px";
    if (!main) return;
    const below = list.getBoundingClientRect().bottom + 8 - (view.top + main.clientHeight);
    if (below > 0) main.scrollTop += Math.max(0, Math.min(below, box.top - top - 8));
  };
  const showList = (input, open) => {
    listOf(input).hidden = !open;
    input.setAttribute("aria-expanded", String(open));
    if (open) place(input);
  };
  window.addEventListener("resize", () => {
    for (const input of document.querySelectorAll(".find input")) {
      if (!listOf(input).hidden) place(input);
    }
  });
  const mark = (input, item) => {
    const was = listOf(input).querySelector("li.on");
    if (was) {
      was.classList.remove("on");
      was.removeAttribute("id");
      was.removeAttribute("aria-selected");
    }
    if (!item) return input.removeAttribute("aria-activedescendant");
    item.classList.add("on");
    item.id = "element-on";
    item.setAttribute("aria-selected", "true");
    input.setAttribute("aria-activedescendant", item.id);
    item.scrollIntoView({ block: "nearest" });
  };
  const filter = (input) => {
    let first = null;
    for (const item of listOf(input).children) {
      item.hidden = !matches(input.value, item.firstChild.textContent);
      if (!item.hidden && first === null) first = item;
    }
    showList(input, first !== null);
    mark(input, input.value.trim() === "" ? null : first);
  };
  const chooseElement = (input, item) => {
    if (item)
      post({
        type: "put",
        generation: Number(input.dataset.g),
        id: input.dataset.id,
        to: item.dataset.to,
      });
  };
  const elementKey = (event) => {
    const input = event.target;
    const list = listOf(input);
    const current = list.querySelector("li.on");
    if (event.key === "ArrowDown" || event.key === "ArrowUp") {
      event.preventDefault();
      if (list.hidden) {
        filter(input);
        if (!list.querySelector("li.on")) mark(input, found(input)[0]);
        return false;
      }
      const items = found(input);
      const at = items.indexOf(current);
      const step = event.key === "ArrowDown" ? 1 : -1;
      const next = at < 0 ? (step > 0 ? 0 : items.length - 1) : at + step;
      if (next >= 0 && next < items.length) mark(input, items[next]);
    } else if (event.key === "Enter") {
      event.preventDefault();
      if (!list.hidden) chooseElement(input, current);
    } else if (event.key === "Escape" && !list.hidden) {
      showList(input, false);
      return true;
    }
    return false;
  };
  document.addEventListener("input", (event) => {
    if (event.target.matches(".find input")) filter(event.target);
  });
  document.addEventListener("mousedown", (event) => {
    if (event.target.closest(".find ul")) event.preventDefault();
  });
  document.addEventListener("focusout", (event) => {
    if (event.target.matches(".find input")) showList(event.target, false);
  });
  const elementClick = (event) => {
    const item = event.target.closest(".find li");
    const input = event.target.closest(".find")?.querySelector("input");
    if (!input) return false;
    if (item) chooseElement(input, item);
    else if (listOf(input).hidden) filter(input);
    else showList(input, false);
    return true;
  };
`;

/**
 * The page's one script: it posts each action by name (`data-a`) with what it names, puts each
 * render the tab answers with in place (keeping the scroll when the render says so), sets the bars'
 * widths, and keeps the focus where the mock-up keeps it. Keys: 1 to 9 choose an unclear
 * requirement's candidate unless the focus is in a field (a digit typed into *Another element…* is
 * text), Escape closes the open list of *Another element…*, else an open *Where does it belong?*.
 */
export const LINKING_SCRIPT = `(() => {
  const vscode = acquireVsCodeApi();
  const head = document.getElementById("head");
  const page = document.getElementById("page");
  const foot = document.getElementById("foot");
  let focus = null;
  const post = (message, then) => {
    focus = then === undefined ? null : then;
    vscode.postMessage(message);
  };
  // Whether *About this …* is unfolded, kept by the page across renders while the tab is open.
  let aboutOpen = false;
  document.addEventListener(
    "toggle",
    (event) => {
      if (event.target.matches && event.target.matches("details.abt")) aboutOpen = event.target.open;
    },
    true,
  );
  // The column beside the requirements sticks below the sticky head, whatever its height.
  const measureTop = () => {
    const top = document.querySelector(".top");
    document.documentElement.style.setProperty("--top", ((top && top.offsetHeight) || 0) + "px");
  };
  window.addEventListener("resize", measureTop);
  const settle = () => {
    const about = document.querySelector("details.abt");
    if (about) about.open = aboutOpen;
    measureTop();
    for (const cell of document.querySelectorAll("[data-w]")) cell.style.width = cell.dataset.w + "%";
    const current = document.querySelector("nav [aria-current=true]");
    if (current) current.scrollIntoView({ block: "nearest", inline: "nearest" });
    const target = focus === null ? null : document.querySelector(focus);
    if (target) target.focus({ preventScroll: true });
    focus = null;
  };
  const scroller = () => document.querySelector("main") || page;
  window.addEventListener("message", (event) => {
    const render = event.data;
    if (!render || render.type !== "render") return;
    const y = render.stay ? scroller().scrollTop : 0;
    const typing = document.activeElement && document.activeElement.id === "${FIND_DOCUMENT}";
    const caret = typing ? document.activeElement.selectionStart : null;
    head.innerHTML = render.head;
    page.className = render.all ? "all" : "";
    page.innerHTML = render.page;
    foot.innerHTML = render.foot;
    if (render.stay) scroller().scrollTop = y;
    settle();
    const find = typing ? document.getElementById("${FIND_DOCUMENT}") : null;
    if (find) {
      find.focus({ preventScroll: true });
      find.setSelectionRange(caret, caret);
    }
  });
${ELEMENT_LIST_SCRIPT}
${FIND_DOCUMENT_SCRIPT}
  document.addEventListener("click", (event) => {
    if (elementClick(event)) return;
    const target = event.target.closest("[data-a]");
    if (!target || target.disabled) return;
    const type = target.dataset.a;
    const id = target.dataset.id;
    if (type === "toggle") {
      if (target.tagName === "P" && String(getSelection())) return;
      post({ type, id }, 'button[data-a="toggle"][data-id="' + CSS.escape(id) + '"]');
    } else if (type === "expand") post({ type }, '[data-a="expand"]');
    else if (type === "choose") post({ type, id }, ".r .pick input");
    else if (type === "back" || type === "fields") post({ type, id });
    else if (type === "put")
      post({ type, generation: Number(target.dataset.g), id, to: target.dataset.to });
    else if (type === "approve")
      post({
        type,
        generation: Number(target.dataset.g),
        view: target.dataset.v,
        ids: JSON.parse(target.dataset.ids),
      });
    else if (type === "open" || type === "propose") post({ type, doc: Number(target.dataset.v) });
    else if (type === "select") post({ type, view: target.dataset.v });
    else post({ type });
  });
  document.addEventListener("keydown", (event) => {
    if (event.target.matches(".find input") && elementKey(event)) return;
    if (findKey(event)) return;
    const typing = event.target.tagName === "INPUT";
    const bare = !event.metaKey && !event.ctrlKey && !event.altKey;
    if (/^[1-9]$/.test(event.key) && !typing && bare) {
      const choice = document.querySelectorAll('.one li button[data-a="put"]')[Number(event.key) - 1];
      if (choice) choice.click();
    }
    if (event.key === "Escape" && document.querySelector(".r .pick")) post({ type: "cancel" });
  });
  settle();
})();`;
