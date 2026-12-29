// The Link Requirements tab's page, through the HTML it renders from the core's state: every fixed
// text of the accepted mock-up in the view that holds it (taken once from the frozen mock-up), Approve
// N over the rendered rows alone, no literal colour, every value escaped, no file location, the
// *Not in the mock-up* items as the plan lists them, and the messages the page posts. The page's
// script runs against linkingTestSupport.ts' stand-in for the page: what each click and key posts,
// the element list of *Another element…*, the render put in place with its scroll, focus and bars.
// The input is the committed fixture `src/fixtures/linking/`, and the mock-up's fixed texts
// `src/fixtures/linking-mockup/texts.json`.
//
// What no test here reaches: the script in a browser (its layout, real scrolling and focus rules),
// how the page looks, and the webview tab around it.

import assert from "node:assert/strict";
import * as fs from "node:fs";
import * as path from "node:path";
import { test } from "node:test";

import { temporaryDirectories } from "./hostFakes";
import {
  APPROVALS_KIND,
  allDocuments,
  approvedElements,
  documentMatches,
  END,
  elementMatches,
  type KeptField,
  LINK_VIEW_KIND,
  LINK_VIEW_SCHEMA_VERSION,
  type LinkAddress,
  type LinkingState,
  type LinkView,
  linkingState,
  type ModelLink,
  NO_ELEMENT,
  NOT_STARTED,
  NOT_STARTED_AGENT_LINE,
  NOT_STARTED_HEADING,
  NOT_STARTED_ITEM,
  NOT_STARTED_LINE,
  type Proposal,
  parseLinkView,
  reasonLine,
  STORE_FORMAT_VERSION,
  UNCLEAR,
  unclearView,
} from "./linkingCore";
import {
  acceptLinkingMessage,
  applyLinkingMessage,
  approveMessage,
  CHANGED_SINCE_PROPOSED,
  LINKING_SCRIPT,
  LINKING_STYLE,
  type LinkingMessage,
  type LinkingRender,
  linkingPage,
  linkingRender,
  PROPOSED_ELEMENT_GONE,
  putMessage,
} from "./linkingPage";
import { readStoredDocument } from "./linkingStore";
import {
  AGENT_FINGERPRINT,
  agentLinkingState,
  agentStored,
  aiGroup,
  aiNoElement,
  aiUnclear,
  component,
  copyLinkingFixtureStore,
  decodeEntities,
  handedPart,
  LINKING_FIXTURE,
  largeLinkingState,
  linkingFixtureStores,
  linkingFixtureView,
  type PageElement,
  type PageRect,
  PLANT,
  PLATFORM,
  personApproval,
  type RunningPage,
  readLinkingFixture,
  runLinkingScript,
  SERVICE,
  sameElement,
  topicLinkingState,
} from "./linkingTestSupport";
import { topicKey } from "./linkingTopics";

// tsc emits src/**/*.ts -> out/, so the committed fixtures are reached from src/.
const ROOT = path.join(__dirname, "..");
const MOCKUP_TEXTS = path.join(ROOT, "src", "fixtures", "linking-mockup", "texts.json");

const NONCE = "bm9uY2U=";

const temporaryDirectory = temporaryDirectories("swcraft-linking-page-");

function fixtureState(view = linkingFixtureView()): LinkingState {
  return linkingState(view, linkingFixtureStores(view));
}

/** The fixture's state with each proposal of its stores replaced by *edit*'s. */
function editedState(
  edit: (proposal: Proposal) => Proposal,
  view = linkingFixtureView(),
): LinkingState {
  const stores = linkingFixtureStores(view);
  for (const stored of stores.values()) {
    if (stored.proposals !== null) {
      stored.proposals = { ...stored.proposals, proposals: stored.proposals.proposals.map(edit) };
    }
  }
  return linkingState(view, stores);
}

/** *edit* for {@link editedState}: the group of each requirement *reasons* names gets that reason. */
function withReasons(reasons: Record<string, string>): (proposal: Proposal) => Proposal {
  return (proposal) =>
    proposal.group === undefined || reasons[proposal.requirement] === undefined
      ? proposal
      : { ...proposal, group: { ...proposal.group, reason: reasons[proposal.requirement] } };
}

/** *Approve N* as the page posts it: over the state the page was rendered from (`approveMessage`). */
const APPROVE = "approve";

/** *state* after each of *messages*, in order. */
function after(
  state: LinkingState,
  ...messages: (LinkingMessage | typeof APPROVE)[]
): LinkingState {
  for (const message of messages) {
    applyLinkingMessage(state, message === APPROVE ? approveMessage(state) : message);
  }
  return state;
}

/** *state* after a put of requirement *id* on *to* from the page as rendered. */
function putOn(state: LinkingState, id: string, to: string): LinkingState {
  return after(state, putMessage(state, id, to));
}

function page(state: LinkingState): string {
  return linkingPage(state, NONCE);
}

/**
 * *html*, a whole page, without its script: a constant of the module, the same for every state, it
 * carries no location of a project (its matcher writes a regular expression's escapes).
 */
function withoutScript(html: string): string {
  assert.ok(html.includes(LINKING_SCRIPT), "the page holds its script");
  return html.replace(LINKING_SCRIPT, "");
}

/**
 * What a person reads of *html*: its text, its aria-labels and placeholders, entities decoded, no
 * script or style.
 */
function readable(html: string): string {
  const body = html
    .replace(/<script[\s\S]*?<\/script>/g, "")
    .replace(/<style[\s\S]*?<\/style>/g, "");
  const labels = [...body.matchAll(/(?:aria-label|placeholder)="([^"]*)"/g)].map(
    (match) => match[1],
  );
  const text = [body.replace(/<\/?mark>/g, "").replace(/<[^>]*>/g, " "), ...labels].join(" ");
  return decodeEntities(text);
}

/** The count of rows a list renders. */
function renderedRows(html: string): number {
  return (html.match(/<div class="r[ "]/g) ?? []).length;
}

// --- The views the tests read -------------------------------------------------------

const BIG = "swc:Big";
const SMALL = "swc:Small";

/** A document whose group for Big is split, Faults 30 and Tester 21, opened; two for Small, no topic. */
function splitState(): LinkingState {
  return after(
    topicLinkingState(
      [
        ["Faults", 30],
        ["Tester", 21],
      ],
      [[null, 2]],
    ),
    { type: "open", doc: 0 },
  );
}

/** The fixture with one of Pump's group of another reason than the others'. */
function mixedReasons(): LinkingState {
  return editedState(withReasons({ "PL-6": "it holds the pump's limits" }));
}

function readyList(): LinkingState {
  return after(fixtureState(), { type: "open", doc: PLANT }, { type: "select", view: "swc:Pump" });
}

function endState(): LinkingState {
  const state = after(fixtureState(), { type: "open", doc: PLANT });
  for (let step = 0; step < 10 && state.view !== END; step += 1) {
    const shown = unclearView(state);
    if (state.view === UNCLEAR && shown !== null) {
      const to = shown.row.candidates[0].label;
      after(state, putMessage(state, shown.row.requirement.id, to));
    } else {
      after(state, APPROVE);
    }
  }
  assert.equal(state.view, END);
  return state;
}

/** The pages of each view of the mock-up, rendered from the fixture. */
function views(): Record<string, string[]> {
  const listViews = [
    page(readyList()),
    page(putOn(readyList(), "PL-5", "swc:Valve")),
    page(after(fixtureState(), { type: "open", doc: PLANT }, { type: "select", view: NO_ELEMENT })),
    page(after(readyList(), APPROVE, { type: "select", view: "=swc:Pump" })),
    page(after(readyList(), { type: "expand" })),
    page(after(mixedReasons(), { type: "open", doc: PLANT }, { type: "select", view: "swc:Pump" })),
  ];
  const unclear = page(
    after(fixtureState(), { type: "open", doc: PLANT }, { type: "select", view: UNCLEAR }),
  );
  const pick = page(after(readyList(), { type: "choose", id: "PL-5" }));
  const status = [
    page(after(readyList(), APPROVE)),
    page(
      after(
        fixtureState(),
        { type: "open", doc: PLANT },
        { type: "select", view: NO_ELEMENT },
        APPROVE,
      ),
    ),
    page(after(readyList(), APPROVE, { type: "undo" })),
  ];
  const all = page(fixtureState());
  const topics = [
    page(splitState()),
    page(after(splitState(), APPROVE)),
    page(after(splitState(), APPROVE, APPROVE, { type: "select", view: `=${BIG}` })),
  ];
  const end = page(endState());
  const approvedDocument = page(after(endState(), { type: "documents" }));
  return {
    all: [all, approvedDocument],
    bar: [all],
    draw: [all, ...listViews, unclear, end],
    doc: listViews,
    list: listViews,
    $: listViews,
    full: [unclear, ...listViews],
    pick: [pick],
    NONE: [pick, unclear],
    one: [unclear],
    end: [end],
    click: [...status, ...listViews],
    topics,
  };
}

// --- The mock-up's fixed texts ------------------------------------------------------

/**
 * Every fixed text of the accepted mock-up, with the statement of its script that holds it: the
 * committed `src/fixtures/linking-mockup/texts.json`, taken once from the frozen mock-up file (its
 * markup and script; its sample data, its own notes and its code words left out). The mock-up file
 * itself carries sample data and is not in the open copy, where CI runs this test. One text
 * differs from the frozen file, corrected after it was frozen: a document's button in the list of
 * documents reads *Review*, not the mock-up's *Approve*, since it only opens the document.
 */
function mockupTexts(): [string, string][] {
  const pairs: { owner: string; text: string }[] = JSON.parse(
    fs.readFileSync(MOCKUP_TEXTS, { encoding: "utf8" }),
  );
  return pairs.map(({ owner, text }) => [owner, text]);
}

test("every fixed text of the mock-up appears in the page's view that holds it", () => {
  const texts = mockupTexts();
  assert.equal(texts.length, 75, "the mock-up's texts are read, every one");
  const pages = views();
  const missing: string[] = [];
  for (const [owner, text] of texts) {
    const held = pages[owner];
    assert.ok(
      held !== undefined,
      `the mock-up's '${owner}' holds '${text}' and no view is named for it`,
    );
    if (!held.some((html) => readable(html).includes(text))) {
      missing.push(`${owner}: ${text}`);
    }
  }
  assert.deepEqual(missing, []);
});

// --- What the page counts and holds -------------------------------------------------

test("Approve N counts the rendered rows alone, and a larger group says how many of all", () => {
  const state = after(largeLinkingState(812), { type: "open", doc: 0 });
  const first = page(state);
  assert.equal(renderedRows(first), 500);
  assert.ok(readable(first).includes("Approve these 500 of 812 links"));
  assert.ok(readable(first).includes("Show the next 312"));
  const all = page(after(state, { type: "more" }));
  assert.equal(renderedRows(all), 812);
  assert.ok(readable(all).includes("Approve 812 links"));
  assert.ok(!readable(all).includes("Show the next"));
  const approved = after(largeLinkingState(812), { type: "open", doc: 0 }, APPROVE);
  assert.equal(approved.docs[0].counts.approved, 500);
  assert.ok(readable(page(approved)).includes("Approve 312 links"));
});

test("a list of exactly one step shows no Show the next; one row more shows the next one", () => {
  const exact = page(after(largeLinkingState(500), { type: "open", doc: 0 }));
  assert.equal(renderedRows(exact), 500);
  assert.ok(readable(exact).includes("Approve 500 links"));
  assert.ok(!readable(exact).includes("Show the next"));
  const over = page(after(largeLinkingState(501), { type: "open", doc: 0 }));
  assert.equal(renderedRows(over), 500);
  assert.ok(readable(over).includes("Approve these 500 of 501 links"));
  assert.ok(readable(over).includes("Show the next 1"));
});

test("an empty link view and a document of no requirement render, every bar of width 0", () => {
  const empty: LinkView = {
    kind: LINK_VIEW_KIND,
    schemaVersion: LINK_VIEW_SCHEMA_VERSION,
    documents: [],
    requirements: [],
    elements: [],
    problems: [],
  };
  const none = linkingState(empty, new Map());
  const all = page(none);
  assert.ok(readable(all).includes("0 requirements in 0 documents"), readable(all));
  assert.doesNotMatch(all, /NaN|Infinity/);
  assert.deepEqual(none.choices, []);
  // A document the view names without a requirement: its row, its bar at 0, nothing to divide by.
  const hollow = linkingState(
    { ...empty, documents: [{ stem: "hollow-1", document: "Hollow", counts: {} }] },
    new Map(),
  );
  const row = page(hollow);
  assert.ok(readable(row).includes("Hollow"));
  assert.doesNotMatch(row, /NaN|Infinity/);
  assert.deepEqual(
    [...row.matchAll(/data-w="([^"]*)"/g)].map((match) => match[1]),
    ["0", "0", "0", "0", "0", "0"],
  );
  const running = runLinkingScript(LINKING_SCRIPT, linkingRender(hollow));
  for (const cell of running.document.querySelectorAll("[data-w]")) {
    assert.equal(cell.style.width, "0%");
  }
});

/** Every page the tests render, of each view. */
function everyPage(): string[] {
  return [...new Set(Object.values(views()).flat())];
}

const COLOUR_PROPERTY =
  /(?:^|[{;\s])(--[\w-]+|(?:background|color|border|outline|fill|stroke|box-shadow|text-decoration|caret-color|accent-color|column-rule|scrollbar-color)[\w-]*)\s*:\s*([^;}]*)/g;

/** Each value of *style* that may hold a colour and holds a word other than a theme variable's, as `property: value`. */
function literalColours(style: string): string[] {
  const found: string[] = [];
  for (const [, property, value] of style.matchAll(COLOUR_PROPERTY)) {
    if (property === "border-collapse") {
      continue;
    }
    // A theme variable goes, its fallback stays: a fallback is a colour too.
    const variable = /var\(\s*--[\w-]+\s*(?:,([^()]*))?\)/;
    let rest = value;
    while (variable.test(rest)) {
      rest = rest.replace(variable, (_, fallback: string | undefined) => fallback ?? "");
    }
    const words = rest.match(/[a-z][a-z-]*/gi) ?? [];
    const allowed = new Set(["none", "solid", "inherit", "px"]);
    if (words.some((word) => !allowed.has(word))) {
      found.push(`${property}: ${value}`);
    }
  }
  return found;
}

test("the stylesheet gives a row's pick a box of its own, one height to its buttons, and each group of buttons one block", () => {
  // Measured in headless Chrome: `.r>div{display:contents}` outranked `.pick{display:flex}`, so a
  // row's pick put its buttons in the row's two columns.
  assert.ok(LINKING_STYLE.includes(".r>div:not(.pick){display:contents}"));
  assert.ok(!LINKING_STYLE.includes(".r>div{"));
  assert.ok(
    LINKING_STYLE.includes(".pick>button{min-height:36px;max-width:100%;overflow-wrap:anywhere"),
  );
  assert.ok(LINKING_STYLE.includes(".r .pick>span.dim{flex-basis:100%;overflow-wrap:anywhere}"));
  // A numbered candidate's look is its put button's alone.
  assert.ok(LINKING_STYLE.includes(".one li button[data-a=put]{display:grid;"));
  assert.ok(!/\.one li button\{/.test(LINKING_STYLE));
  // Measured in headless Chrome at 393 to 1062 px: a group of buttons is one flex block, 8 px apart
  // both ways, the documents table's right-aligned; the footer's right-aligned when it wraps; a
  // heading's button goes under it when the column is narrow.
  assert.ok(
    LINKING_STYLE.includes(".acts{display:flex;flex-wrap:wrap;gap:8px;align-items:center}"),
  );
  assert.ok(LINKING_STYLE.includes("td .acts{justify-content:flex-end}"));
  assert.ok(!LINKING_STYLE.includes("button+button{margin-left"));
  assert.ok(LINKING_STYLE.includes(".end .acts>button{min-height:34px}"));
  assert.ok(
    LINKING_STYLE.includes("footer{border-top:1px solid var(--line);justify-content:flex-end}"),
  );
  assert.ok(/\.top\{[^}]*flex-wrap:wrap/.test(LINKING_STYLE));
  assert.ok(LINKING_STYLE.includes(".top>div{flex:1 1 12em}"));
  assert.ok(LINKING_STYLE.includes("td:first-child{color:var(--strong);overflow-wrap:break-word}"));
  // Each group of buttons is rendered in its block: the end page's and a document row's.
  assert.match(
    linkingRender(endState()).page,
    /<div class="acts"><button class="main" data-a="write"[^>]*>Write to the model…<\/button><button data-a="documents">All documents<\/button><\/div>/,
  );
  assert.match(
    linkingRender(fixtureState()).page,
    /<td><div class="acts"><button data-a="open" data-v="0">Review 5, decide 2<\/button><\/div><\/td>/,
  );
  // A requirement id in the status line breaks at its parts, never inside a word.
  const named = readyList();
  named.message = "comp_req__drop: Pump.";
  assert.ok(
    linkingRender(named).foot.includes(
      '<span id="msg" role="status">comp_<wbr>req_<wbr>_<wbr>drop: Pump.</span>',
    ),
  );
});

test("an unclear candidate's long reason is shown whole: wrapped anywhere, never clamped", () => {
  const token = "x".repeat(120);
  const reason = `${"It reads the sensor and sets the lamp; ".repeat(12)}${token} ${"and so on. ".repeat(3)}`;
  assert.ok(reason.length > 590, "about 600 characters");
  const unclear: Proposal = {
    ...aiUnclear("R-01", "A", "B"),
    unclear: [
      { target: component("A"), reason },
      { target: component("B"), reason: "it is the second" },
    ],
  };
  const state = after(
    agentLinkingState(3, agentStored({ proposals: [unclear] })),
    { type: "open", doc: 0 },
    { type: "select", view: UNCLEAR },
  );
  const shown = runLinkingScript(LINKING_SCRIPT, linkingRender(state));
  const [first] = shown.document.querySelectorAll(".one li bdi");
  assert.equal(first?.textContent, reason);
  assert.ok(declarationsOf(".one li span").includes("overflow-wrap:anywhere"), "a long word wraps");
  for (const [, selectors, declarations] of LINKING_STYLE.matchAll(/([^{}]+)\{([^{}]*)\}/g)) {
    if (selectors.includes(".one li")) {
      assert.doesNotMatch(declarations, /line-clamp|text-overflow|max-height/, selectors);
    }
  }
  assert.doesNotMatch(LINKING_STYLE, /line-clamp/, "no text of the page is clamped");
});

test("no literal colour: every colour of the style is a theme variable, and no element has a style", () => {
  assert.ok([...LINKING_STYLE.matchAll(COLOUR_PROPERTY)].length > 20);
  assert.deepEqual(literalColours(LINKING_STYLE), []);
  // The check reaches a named colour in a custom property and the colour properties of a caret or a control.
  for (const sample of [
    ":root{--x: white}",
    "input{caret-color:red}",
    "input{accent-color:blue}",
    "a{color:var(--a, black)}",
  ]) {
    assert.equal(literalColours(sample).length, 1, sample);
  }
  assert.doesNotMatch(LINKING_STYLE, /#[0-9a-f]{3,8}\b/i);
  assert.doesNotMatch(
    LINKING_STYLE + LINKING_SCRIPT,
    /\b(?:rgba?|hsla?|hwb|lab|lch|oklab|oklch)\(/,
  );
  for (const html of everyPage()) {
    const body = html.slice(html.indexOf("<body>"));
    assert.doesNotMatch(body, /\sstyle=/);
  }
});

function hostileView(): LinkView {
  const view = linkingFixtureView();
  const hostile = "<script>alert(1)</script> & \"quoted\" 'single'";
  return {
    ...view,
    requirements: view.requirements.map((requirement) =>
      requirement.id === "PL-5" || requirement.id === "PL-2"
        ? { ...requirement, title: `<b>${requirement.title}</b>`, description: hostile }
        : requirement,
    ),
    elements: view.elements.map((element) =>
      element.label === "swc:Pump"
        ? { ...element, description: "<img src=x onerror=alert(1)> delivers the flow" }
        : element,
    ),
    problems: ["<i>a problem</i> naming no document"],
  };
}

test("every value is escaped: a requirement text holding <script> shows as text", () => {
  const view = hostileView();
  const pages = [
    page(fixtureState(view)),
    page(
      after(
        fixtureState(view),
        { type: "open", doc: PLANT },
        { type: "select", view: "swc:Pump" },
        { type: "choose", id: "PL-5" },
      ),
    ),
    page(
      after(fixtureState(view), { type: "open", doc: PLANT }, { type: "select", view: UNCLEAR }),
    ),
  ];
  for (const html of pages) {
    assert.equal((html.match(/<script/g) ?? []).length, 1, "the page's own script alone");
    assert.doesNotMatch(html, /<img|<i>a problem|<b>Pump reset|<b>Flow signal|<script>alert/);
  }
  assert.ok(
    pages[2].includes(
      "&lt;script&gt;alert(1)&lt;/script&gt; &amp; &quot;quoted&quot; &#39;single&#39;",
    ),
  );
  assert.ok(readable(pages[1]).includes("<script>alert(1)</script> & \"quoted\" 'single'"));
  assert.ok(readable(pages[1]).includes("<img src=x onerror=alert(1)>"));
  assert.ok(readable(pages[0]).includes("<i>a problem</i> naming no document"));
});

test("no file location: the page of a project names only the store's own file names", () => {
  const dir = temporaryDirectory();
  const store = path.join(dir, "requirement-links");
  fs.mkdirSync(store);
  copyLinkingFixtureStore(store);
  const view = linkingFixtureView();
  fs.writeFileSync(path.join(store, `${view.documents[PLANT].stem}.approvals.json`), "{");
  const stores = new Map(
    view.documents.map((document) => [document.stem, readStoredDocument(dir, document).stored]),
  );
  const state = linkingState(view, stores);
  const pages = [
    page(state),
    page(after(state, { type: "open", doc: PLANT }, { type: "choose", id: "PL-3" })),
  ];
  assert.ok(
    readable(pages[0]).includes(
      `requirement-links/${view.documents[PLANT].stem}.approvals.json: not JSON`,
    ),
  );
  for (const html of pages.map(withoutScript)) {
    for (const location of [dir, fs.realpathSync(dir), LINKING_FIXTURE, ROOT, "file:", "\\"]) {
      assert.ok(!html.includes(location), location);
    }
  }
});

// --- The kept fields in an unfolded row's details ----------------------------------

/** *count* kept fields: the team's type, then `field1`… */
function keptFieldsOf(count: number): KeptField[] {
  return Array.from({ length: count }, (_, index) =>
    index === 0 ? { name: "type", value: "sysreq" } : { name: `field${index}`, value: `v${index}` },
  );
}

/** The fixture's view with *delivered* as each named requirement's kept fields; `[]` leaves none. */
function keptView(delivered: Record<string, KeptField[]>): LinkView {
  const view = linkingFixtureView();
  return {
    ...view,
    requirements: view.requirements.map((requirement) => {
      const kept = delivered[requirement.id];
      if (kept === undefined) {
        return requirement;
      }
      const { delivered: _old, ...rest } = requirement;
      return kept.length === 0 ? rest : { ...rest, delivered: kept };
    }),
  };
}

/** The Pump list of *view* with PL-5 and PL-6 unfolded. */
function unfolded(view: LinkView): LinkingState {
  return after(
    fixtureState(view),
    { type: "open", doc: PLANT },
    { type: "select", view: "swc:Pump" },
    { type: "toggle", id: "PL-5" },
    { type: "toggle", id: "PL-6" },
  );
}

/** The labels of requirement *id*'s details in *html*, and its *Show N more fields* button's text. */
function details(html: string, id: string): { labels: string[]; more: string | null } {
  const start = html.indexOf(`data-a="toggle" data-id="${id}"`);
  assert.ok(start >= 0, id);
  const from = html.indexOf('<div class="full"', start);
  const block = html.slice(from, html.indexOf("</div>", html.indexOf("</dl>", from)));
  const more = /<button class="link" data-a="fields" data-id="[^"]*">([^<]*)<\/button>/.exec(block);
  return {
    labels: [...block.matchAll(/<dt>([^<]*)<\/dt>/g)].map((match) => decodeEntities(match[1])),
    more: more === null ? null : more[1],
  };
}

test("an unfolded row shows its kept fields after SWCraft's, under the team's names, in the link view's order", () => {
  const three: KeptField[] = [
    { name: "type", value: "sysreq" },
    { name: "reviewer", value: "A. Lang" },
    { name: "state", value: "approved" },
  ];
  const html = page(unfolded(keptView({ "PL-5": three, "PL-6": [] })));
  const own = details(html, "PL-6").labels;
  assert.ok(own.length > 0 && !own.includes("type"), "no kept field, no line of one");
  assert.equal(details(html, "PL-6").more, null);
  assert.deepEqual(details(html, "PL-5"), {
    labels: [...details(html, "PL-6").labels, "type", "reviewer", "state"],
    more: null,
  });
  assert.ok(
    html.includes(
      "<div><dt>reviewer</dt><dd>A. Lang</dd></div><div><dt>state</dt><dd>approved</dd></div>",
    ),
  );
});

test("twelve kept fields: the first five, then Show 7 more fields, which shows the rest of that row alone", () => {
  const twelve = keptFieldsOf(12);
  const state = unfolded(keptView({ "PL-5": twelve, "PL-6": twelve }));
  const first = details(page(state), "PL-6");
  assert.deepEqual(first.labels.slice(-5), ["type", "field1", "field2", "field3", "field4"]);
  assert.equal(first.more, "Show 7 more fields");
  const running = scriptOver(state);
  const [message] = clicked(running, 'button[data-a="fields"][data-id="PL-6"]');
  assert.deepEqual(message, { type: "fields", id: "PL-6" });
  assert.equal(applyLinkingMessage(state, message as LinkingMessage), "view");
  assert.equal(linkingRender(state).stay, true);
  const all = details(page(state), "PL-6");
  assert.deepEqual(
    all.labels.slice(-12),
    twelve.map((field) => field.name),
  );
  assert.equal(all.more, null);
  assert.equal(
    details(page(state), "PL-5").more,
    "Show 7 more fields",
    "the other row keeps its five",
  );
  // Six fields hide one: the control's word is singular.
  assert.equal(
    details(page(unfolded(keptView({ "PL-6": keptFieldsOf(6) }))), "PL-6").more,
    "Show 1 more field",
  );
});

test("a kept field's name and value are escaped, and an empty one is hidden", () => {
  const hostile: KeptField[] = [
    { name: "type", value: "<script>alert(1)</script>" },
    { name: '<img src=x onerror="1">', value: ["a & b", 2, true] },
    { name: "note", value: "" },
  ];
  const html = page(unfolded(keptView({ "PL-5": hostile })));
  assert.doesNotMatch(html, /<img|<script>alert/);
  assert.ok(html.includes("<dd>&lt;script&gt;alert(1)&lt;/script&gt;</dd>"));
  assert.ok(
    html.includes("<dt>&lt;img src=x onerror=&quot;1&quot;&gt;</dt><dd>a &amp; b, 2, true</dd>"),
  );
  assert.ok(!details(html, "PL-5").labels.includes("note"));
});

test("an unfolded row inside its document has no Document line; Derived from breaks at its word parts, a kept value does not", () => {
  // A Sphinx document's name is its path. The document is named above the rows and its path stands
  // in the list of documents, so inside its view no row repeats it.
  const path = "docs/feo/component_requirements.rst";
  const view = keptView({ "PL-5": [{ name: "source", value: "a/b" }] });
  const plant = view.documents[PLANT].document;
  const html = page(
    unfolded({
      ...view,
      documents: view.documents.map((document, index) =>
        index === PLANT ? { ...document, document: path } : document,
      ),
      requirements: view.requirements.map((requirement) =>
        requirement.document !== plant
          ? requirement
          : requirement.id === "PL-5"
            ? { ...requirement, document: path, derived_from: ["SYS_FEO_1", "SYS_FEO_2"] }
            : { ...requirement, document: path },
      ),
    }),
  );
  for (const id of ["PL-5", "PL-6"]) {
    assert.ok(!details(html, id).labels.includes("Document"), id);
    assert.ok(details(html, id).labels.includes("Version"), id);
  }
  assert.ok(!html.includes("<dt>Document</dt>"));
  // The one-at-a-time view of the unclear requirements is inside its document too.
  const unclear = page(
    after(fixtureState(), { type: "open", doc: PLANT }, { type: "select", view: UNCLEAR }),
  );
  assert.ok(unclear.includes("<dt>Version</dt>") && !unclear.includes("<dt>Document</dt>"));
  assert.ok(
    html.includes("<dt>Derived from</dt><dd>SYS_<wbr>FEO_<wbr>1, SYS_<wbr>FEO_<wbr>2</dd>"),
  );
  assert.ok(html.includes("<dt>source</dt><dd>a/b</dd>"));
});

// --- The Not in the mock-up items ---------------------------------------------------

/** The declarations of the style's rules whose selector list names *selector*, media rules included. */
function declarationsOf(selector: string): string[] {
  const rules = [...LINKING_STYLE.replace(/@media[^{]*\{/g, "").matchAll(/([^{}]+)\{([^{}]*)\}/g)];
  return rules
    .filter(([, selectors]) => selectors.split(",").some((one) => one.trim() === selector))
    .flatMap(([, , body]) => body.split(";").map((declaration) => declaration.trim()));
}

test("an open document's header keeps its counts and All documents whole, the name alone shortened, its value on hover", () => {
  // In a 393 px tab a long name shrank the counts too and cut them ("500 of 608 approved"); measured
  // in headless Chrome, never in VS Code's webview.
  for (const selector of ["header .dim", "header>button"]) {
    assert.ok(declarationsOf(selector).includes("flex:none"), selector);
    assert.ok(declarationsOf(selector).includes("white-space:nowrap"), selector);
  }
  assert.ok(declarationsOf("header b").includes("text-overflow:ellipsis"));
  const html = linkingRender(after(fixtureState(), { type: "open", doc: PLANT })).head;
  assert.match(html, /<b title="Plant Spec">Plant Spec<\/b>/);
  assert.match(html, /<span class="dim">[0-9,]+ of [0-9,]+ approved<\/span>$/);
});

test("a document of a path value shows its name over the value, which wraps in its cell", () => {
  // A Sphinx document name is a path, one word with no space to break at: unwrapped, it squeezes the
  // bar to nothing and pushes the next step past the edge of a narrow tab. Its last segment,
  // index.rst, tells nothing, so the row shows the name the value derives, the value small under it.
  const name = "baselibs/score/bitmanipulation/docs/requirements/index.rst";
  const raw = JSON.parse(readLinkingFixture("link-view.json"));
  const first = raw.documents[0].document;
  raw.documents[0].document = name;
  for (const requirement of raw.requirements) {
    if (requirement.document === first) {
      requirement.document = name;
    }
  }
  const renamed = parseLinkView(JSON.stringify(raw));
  const state = linkingState(renamed, linkingFixtureStores(renamed));
  const html = page(state);
  // A break is offered after each slash and dot, so the path breaks between its parts.
  const value = name.replace(/[.]/g, "\\.");
  const broken = name.replace(/[/.]/g, "$&<wbr>").replace(/[.]/g, "\\.");
  assert.match(
    html,
    new RegExp(
      `<tr[^>]*><td><b class="dn">bitmanipulation</b><small class="dp">${broken}</small>(?:<span class="dim line">[^<]*</span>)*</td>`,
    ),
  );
  assert.match(html, /<tr[^>]*><td><b class="dn">Platform Spec<\/b><(?!small)/);
  assert.ok(declarationsOf(".dp").includes("overflow-wrap:anywhere"));
  const opened = page(after(state, { type: "open", doc: PLANT }));
  assert.match(opened, new RegExp(`<b title="${value}">bitmanipulation</b>`));
  assert.match(
    page(after(fixtureState(), { type: "open", doc: PLANT })),
    /<b title="Plant Spec">Plant Spec<\/b>/,
  );
});

/** What a person reads of *html*, its white space as one space. */
function words(html: string): string {
  return readable(html).replace(/\s+/g, " ");
}

/** The fixture with PL-5 on Pump's port pService and PL-3 on its runnable. */
function retargeted(): LinkingState {
  const targets: Record<string, LinkAddress> = {
    "PL-5": { kind: "port", owner: "Pump", name: "pService" },
    "PL-3": { kind: "runnable", owner: "Pump", name: "Run_Pump" },
  };
  return editedState((proposal) =>
    proposal.group === undefined || targets[proposal.requirement] === undefined
      ? proposal
      : { ...proposal, group: { ...proposal.group, target: targets[proposal.requirement] } },
  );
}

test("a group's heading says in words what its requirements are linked to, and the element's kind", () => {
  const ready = page(readyList());
  assert.ok(words(ready).includes("Link these 2 requirements to Pump component"));
  assert.match(
    ready,
    /<p class="to">Link <b>these 2 requirements<\/b> to<\/p><h1>Pump<small>component<\/small><\/h1>/,
  );
  assert.ok(words(ready).includes("Approve 2 links"));
  const approved = page(after(readyList(), APPROVE, { type: "select", view: "=swc:Pump" }));
  assert.match(
    approved,
    /<p class="to"><b>3 requirements<\/b> approved for<\/p><h1>Pump<small>component<\/small><\/h1>/,
  );
  const cases: [string, string, string, string][] = [
    ["swc:Pump", "Pump", "component", "Pump"],
    // A long name may break at its word parts: after an underscore or a dot, and where a capital follows a
    // small letter.
    ["port:Pump.pService", "Pump.<wbr>p<wbr>Service", "port of Pump", "port"],
    ["runnable:Pump.Run_Pump", "Pump.<wbr>Run_<wbr>Pump", "runnable of Pump", "runnable"],
  ];
  for (const [label, name, kind, about] of cases) {
    const html = page(
      after(retargeted(), { type: "open", doc: PLANT }, { type: "select", view: label }),
    );
    assert.ok(
      html.includes(
        `<p class="to">Link <b>this requirement</b> to</p><h1>${name}<small>${kind}</small></h1>`,
      ),
      label,
    );
    assert.ok(words(html).includes("Approve 1 link"), label);
    assert.ok(!words(html).includes("Approve 1 links"), label);
    const aside = /<aside>(.*?)<\/aside>/.exec(html)?.[1] ?? "";
    assert.ok(
      aside.startsWith(`<div><h2>About this ${about === "Pump" ? "component" : about}</h2>`),
      label,
    );
    assert.equal(aside.includes("It has the ports"), label === "swc:Pump", label);
    assert.equal(aside.includes("It has the runnables"), label === "swc:Pump", label);
    assert.ok(!aside.includes(">Ports<") && !aside.includes(">Runnables<"), label);
  }
  const none = page(
    after(fixtureState(), { type: "open", doc: PLANT }, { type: "select", view: NO_ELEMENT }),
  );
  assert.doesNotMatch(none, /class="to"/);
  assert.match(none, /<h1>No element<\/h1>/);
  assert.ok(words(none).includes("Confirm: no element for 1"));
  const started = page(after(fixtureState(), { type: "propose", doc: SERVICE }));
  assert.doesNotMatch(started, /class="to"/);
});

test("a component with no ports, runnables or description has no aside", () => {
  const view = linkingFixtureView();
  const bare = {
    ...view,
    elements: view.elements.map((element) =>
      element.label === "swc:Pump"
        ? { ...element, description: "", ports: [], runnables: [] }
        : element,
    ),
  };
  const html = page(
    after(fixtureState(bare), { type: "open", doc: PLANT }, { type: "select", view: "swc:Pump" }),
  );
  assert.doesNotMatch(html, /<aside>/);
  assert.match(html, /class="two wide"/);
});

test("the left list names each element's kind under its name, the same words as its heading", () => {
  const ready = page(after(retargeted(), { type: "open", doc: PLANT }));
  const nav = /<nav[^>]*>(.*?)<\/nav>/.exec(ready)?.[1] ?? "";
  assert.ok(nav.includes("<span>Pump.<wbr>p<wbr>Service<small>port of Pump</small></span>"));
  assert.ok(nav.includes("<span>Pump.<wbr>Run_<wbr>Pump<small>runnable of Pump</small></span>"));
  assert.ok(nav.includes("<span>Pump<small>component</small></span>"));
  assert.ok(nav.includes("<span>Unclear requirements</span>"));
  assert.ok(page(readyList()).includes("<span>No element</span>"));
  const approved = page(after(readyList(), APPROVE));
  assert.match(approved, /data-v="=swc:Pump"[^>]*><span>Pump<small>component<\/small><\/span>/);
});

test("a group's line is the AI's reason its rows share, else the general line; a reason is escaped", () => {
  const general =
    "Proposed by the AI. Read the texts, take out what does not belong, approve the rest.";
  const same = words(page(readyList()));
  assert.ok(same.includes("Why the AI proposes it: \u2068it carries this behaviour\u2069"));
  assert.ok(!same.includes(general));
  const mixed = words(
    page(after(mixedReasons(), { type: "open", doc: PLANT }, { type: "select", view: "swc:Pump" })),
  );
  assert.ok(mixed.includes(general));
  assert.ok(!mixed.includes("Why the AI proposes it"));
  const hostile = "<script>alert(1)</script> & 'quoted'";
  const html = page(
    after(
      editedState(withReasons({ "PL-1": hostile, "PL-5": hostile, "PL-6": hostile })),
      { type: "open", doc: PLANT },
      { type: "select", view: "swc:Pump" },
    ),
  );
  assert.equal((html.match(/<script/g) ?? []).length, 1, "the page's own script alone");
  assert.ok(
    html.includes(
      "Why the AI proposes it: \u2068&lt;script&gt;alert(1)&lt;/script&gt; &amp; &#39;quoted&#39;\u2069",
    ),
  );
  // Valve's group, PL-3 and PL-8, of two reasons: the general line, until both give one.
  const valve = { type: "select", view: "swc:Valve" } as const;
  const two = words(page(after(fixtureState(), { type: "open", doc: PLANT }, valve)));
  assert.ok(two.includes(general));
  const one = words(
    page(
      after(
        editedState(withReasons({ "PL-8": "it carries this behaviour" })),
        { type: "open", doc: PLANT },
        valve,
      ),
    ),
  );
  assert.ok(one.includes("Why the AI proposes it: \u2068it carries this behaviour\u2069"));
});

test("the marked element of Another element… takes one theme pair of its own, never the hover's colour", () => {
  // In VS Code's default dark theme the list selection is white at 13 % and the hover white at 8 %:
  // a marked item in that colour cannot be told from the one under the mouse.
  const value = (selector: string, property: string) =>
    declarationsOf(selector)
      .find((declaration) => declaration.startsWith(`${property}:`))
      ?.slice(property.length + 1);
  const background = value(".find li.on", "background");
  const colour = value(".find li.on", "color");
  const pair = background?.match(/^var\(--vscode-([\w-]+)-focusBackground\)$/);
  assert.ok(pair, `background: ${background}`);
  assert.equal(colour, `var(--vscode-${pair[1]}-focusForeground)`);
  assert.notEqual(background, value(".find li:hover", "background"));
  assert.equal(value(".find li.on .k", "color"), "inherit");
});

test("Not started: Propose links opens the requirements nothing proposes, each chosen by hand", () => {
  const state = after(fixtureState(), { type: "propose", doc: SERVICE });
  const html = page(state);
  const text = readable(html);
  assert.ok(text.includes("Not started"));
  assert.ok(text.includes("Without a proposal"));
  assert.ok(text.includes(NOT_STARTED_LINE));
  assert.equal((html.match(/>Choose element</g) ?? []).length, 2);
  assert.doesNotMatch(html, /data-a="approve"/);
  const chosen = page(after(state, { type: "choose", id: "SV-1" }));
  assert.ok(readable(chosen).includes("Where does it belong?"));
  assert.doesNotMatch(
    chosen,
    /class="pick"><span class="dim">Where does it belong\?<\/span><button/,
  );
});

/** *Another element…*'s list in *html*: each option's label, full name and kind, in order. */
function elementOptions(html: string): { label: string; name: string; kind: string }[] {
  const list = /<ul id="elements" role="listbox" aria-label="Elements" hidden>(.*?)<\/ul>/.exec(
    html,
  );
  assert.ok(list !== null, "the pick holds the element list");
  const item =
    /<li role="option" data-to="([^"]*)"><span>((?:[^<]|<wbr>)*)<\/span><span class="k">([^<]*)<\/span><\/li>/g;
  const options = [...list[1].matchAll(item)].map(([, label, name, kind]) => ({
    label,
    name: name.replaceAll("<wbr>", ""),
    kind,
  }));
  assert.equal(options.length, (list[1].match(/<li/g) ?? []).length, "every option is read");
  return options;
}

test("Another element… is one input over every element of the link view, each with its kind", () => {
  const view = linkingFixtureView();
  const state = after(readyList(), { type: "choose", id: "PL-5" });
  const html = page(state);
  assert.match(
    html,
    /<input type="text" role="combobox"[^>]* aria-controls="elements" data-g="0" data-id="PL-5" aria-label="Another element" placeholder="Another element…"/,
  );
  assert.doesNotMatch(html, /<select/);
  const options = elementOptions(html);
  assert.deepEqual(
    options.map((option) => option.label).sort(),
    view.elements.map((element) => element.label).sort(),
  );
  assert.deepEqual(
    options,
    state.choices.map(({ label, name, kind }) => ({ label, name, kind })),
  );
  const shown = new Map(options.map((option) => [option.name, option.kind]));
  assert.equal(shown.get("Pump"), "component");
  assert.equal(shown.get("Pump.pFlow"), "port");
  assert.equal(shown.get("Pump.Run_Pump"), "runnable");
  assert.equal(shown.get("Task10ms"), "task");
  // The fixture's model holds the external stubs Outside and IOutside.
  assert.ok(!options.some((option) => /Outside/.test(option.label)));
  const unclear = page(
    after(fixtureState(), { type: "open", doc: PLANT }, { type: "select", view: UNCLEAR }),
  );
  assert.deepEqual(elementOptions(unclear), options);
});

test("Another element…'s names break at their word parts, and nothing of its list is sized by the tab", () => {
  // The list once reached 86 % of the tab from its field, wider than the column beside the
  // navigation: the requirements' column scrolled sideways under it, its left edge cut.
  const html = page(after(readyList(), { type: "choose", id: "PL-5" }));
  assert.match(html, /<span>Pump\.<wbr>p<wbr>Flow<\/span><span class="k">port<\/span>/);
  assert.match(html, /<span>Pump\.<wbr>Run_<wbr>Pump<\/span><span class="k">runnable<\/span>/);
  assert.ok(declarationsOf(".find li>span:first-child").includes("overflow-wrap:anywhere"));
  assert.ok(declarationsOf(".find .k").includes("flex:none"), "a kind's word never breaks");
  const list = declarationsOf(".find ul");
  assert.ok(list.includes("max-width:100%"), "unplaced, the list is no wider than its field");
  assert.deepEqual(
    list.filter((declaration) => /v[wh]\b|\d+vw/.test(declaration)),
    [],
    "no width of the list is the tab's",
  );
});

test("a put the tab accepts is the page's own shape; an element the link view does not list changes nothing", () => {
  const state = after(readyList(), { type: "choose", id: "PL-5" });
  const message = putMessage(state, "PL-5", "runnable:Pump.Run_Pump");
  assert.deepEqual(acceptLinkingMessage(message), message);
  for (const malformed of [
    { ...message, query: "Pump.Run" },
    { ...message, to: ["runnable:Pump.Run_Pump"] },
    { type: "put", generation: 0, to: "runnable:Pump.Run_Pump" },
  ]) {
    assert.equal(acceptLinkingMessage(malformed), undefined, JSON.stringify(malformed));
  }
  const before = page(state);
  assert.equal(applyLinkingMessage(state, putMessage(state, "PL-5", "swc:Outside")), "view");
  assert.equal(page(state), before, "an element the link view does not list changes nothing");
  applyLinkingMessage(state, message);
  assert.equal(state.message, "PL-5: Pump.Run_Pump.");
});

// --- The page's script, run against a stand-in for the page -------------------------

/** The page's script over *state*'s render. */
function scriptOver(state: LinkingState) {
  return runLinkingScript(LINKING_SCRIPT, linkingRender(state));
}

/** What *click* posts, after the messages posted before it; each one is a message the tab accepts. */
function clicked(running: ReturnType<typeof scriptOver>, selector: string): unknown[] {
  const before = running.posted.length;
  running.one(selector).click();
  const posted = running.posted.slice(before);
  for (const message of posted) {
    assert.deepEqual(acceptLinkingMessage(message), message, JSON.stringify(message));
  }
  return posted;
}

test("the script: a click posts the action it names, with the document, view or requirement", () => {
  const all = scriptOver(fixtureState());
  assert.deepEqual(clicked(all, 'button[data-a="open"][data-v="0"]'), [
    { type: "open", doc: PLANT },
  ]);
  assert.deepEqual(clicked(all, `button[data-a="propose"][data-v="${SERVICE}"]`), [
    { type: "propose", doc: SERVICE },
  ]);

  const state = readyList();
  const list = scriptOver(state);
  assert.deepEqual(clicked(list, 'nav button[data-v="none"]'), [{ type: "select", view: "none" }]);
  // A click on a part of a button is the button's.
  list.one('nav button[data-v="none"]').children[1].click();
  assert.deepEqual(list.posted.slice(-1), [{ type: "select", view: "none" }]);
  assert.deepEqual(clicked(list, 'button[data-a="approve"]'), [approveMessage(state)]);
  assert.deepEqual(clicked(list, 'button[data-a="toggle"][data-id="PL-5"]'), [
    { type: "toggle", id: "PL-5" },
  ]);
  assert.deepEqual(clicked(list, 'p[data-a="toggle"][data-id="PL-5"]'), [
    { type: "toggle", id: "PL-5" },
  ]);
  assert.deepEqual(clicked(list, 'button[data-a="choose"][data-id="PL-5"]'), [
    { type: "choose", id: "PL-5" },
  ]);
  assert.deepEqual(clicked(list, 'button[data-a="expand"]'), [{ type: "expand" }]);
  assert.deepEqual(clicked(list, 'header button[data-a="documents"]'), [{ type: "documents" }]);
  assert.deepEqual(clicked(list, 'footer button[data-a="write"]'), [{ type: "write" }]);
  // A disabled button posts nothing: Undo with nothing to undo.
  assert.deepEqual(clicked(list, 'footer button[data-a="undo"]'), []);
  // A click on the text that ends a selection unfolds nothing.
  list.selection.text = "coolant";
  assert.deepEqual(clicked(list, 'p[data-a="toggle"][data-id="PL-5"]'), []);

  const pick = scriptOver(after(readyList(), { type: "choose", id: "PL-5" }));
  assert.deepEqual(clicked(pick, '.pick button[data-a="put"][data-to="none"]'), [
    { type: "put", generation: 0, id: "PL-5", to: NO_ELEMENT },
  ]);
  assert.deepEqual(clicked(pick, '.pick button[data-a="cancel"]'), [{ type: "cancel" }]);
});

test("the script: the next render takes the place of the three parts, and the focus goes where the action said", () => {
  const state = readyList();
  const running = scriptOver(state);
  for (const [selector, focused] of [
    ['button[data-a="toggle"][data-id="PL-5"]', 'button[data-a="toggle"][data-id="PL-5"]'],
    ['button[data-a="choose"][data-id="PL-6"]', ".r .pick input"],
    ['button[data-a="expand"]', '[data-a="expand"]'],
  ]) {
    const [message] = clicked(running, selector);
    applyLinkingMessage(state, message as LinkingMessage);
    running.show(linkingRender(state));
    sameElement(running.document.activeElement, running.one(focused), selector);
  }
  // An action with nothing to focus leaves the focus alone.
  running.document.activeElement = null;
  const [message] = clicked(running, '.pick button[data-a="cancel"]');
  applyLinkingMessage(state, message as LinkingMessage);
  running.show(linkingRender(state));
  sameElement(running.document.activeElement, null, "no focus");
  assert.equal(running.one("#head").textContent.includes("Plant Spec"), true);
  // The list of all documents scrolls as one.
  allDocuments(state);
  running.show(linkingRender(state));
  assert.equal(running.one("#page").className, "all");
  sameElement(running.document.querySelector("nav"), null, "no nav");
});

test("the script: a render that says stay keeps the list's scroll, another starts at the top; every bar takes its width", () => {
  const state = readyList();
  const running = scriptOver(state);
  const widths = () =>
    running.document
      .querySelectorAll("[data-w]")
      .map((cell) => [cell.style.width, `${cell.getAttribute("data-w")}%`]);
  assert.ok(widths().length > 0);
  for (const [width, expected] of widths()) {
    assert.equal(width, expected);
  }
  running.one("main").scrollTop = 240;
  running.show({ ...linkingRender(state), stay: true });
  assert.equal(running.one("main").scrollTop, 240);
  running.show({ ...linkingRender(state), stay: false });
  assert.equal(running.one("main").scrollTop, 0);
  // The list of all documents keeps the page's own scroll.
  allDocuments(state);
  running.show(linkingRender(state));
  running.one("#page").scrollTop = 90;
  running.show({ ...linkingRender(state), stay: true });
  assert.equal(running.one("#page").scrollTop, 90);
  for (const [width, expected] of widths()) {
    assert.equal(width, expected);
  }
  // Anything but a render is ignored.
  running.show({ type: "other" } as unknown as LinkingRender);
  assert.equal(running.one("#page").className, "all");
});

test("the script: keys 1 to 9 choose an unclear requirement's candidate; a digit typed into a field, or with a modifier, is not one", () => {
  const state = after(
    fixtureState(),
    { type: "open", doc: PLANT },
    { type: "select", view: UNCLEAR },
  );
  const shown = unclearView(state);
  assert.ok(shown !== null && shown.row.candidates.length >= 2);
  const id = shown.row.requirement.id;
  const running = scriptOver(state);
  running.press("2");
  running.press("1");
  assert.deepEqual(running.posted, [
    putMessage(state, id, shown.row.candidates[1].label),
    putMessage(state, id, shown.row.candidates[0].label),
  ]);
  running.posted.length = 0;
  running.press(String(shown.row.candidates.length + 1));
  running.press("0");
  running.press("1", undefined, { metaKey: true });
  running.press("1", undefined, { ctrlKey: true });
  running.press("1", undefined, { altKey: true });
  running.press("1", running.one(".find input"));
  // No pick of a list is open in the one-at-a-time view: Escape posts nothing there.
  running.press("Escape");
  assert.deepEqual(running.posted, []);
});

/** A box at *left*, *top*, *width* wide and *height* high, as `getBoundingClientRect` answers it. */
function box(left: number, top: number, width: number, height: number): PageRect {
  return { left, top, right: left + width, bottom: top + height, width, height };
}

/**
 * The page laid out for the open list of *running*'s one field: its column (the row, or the
 * one-at-a-time view's pick), the field, the list as the browser sizes it, MAIN (its box, and as
 * high as it shows) and the sticky head's box.
 */
function layOut(
  running: RunningPage,
  at: { column: PageRect; field: PageRect; list: PageRect; main: PageRect; head: PageRect | null },
): { input: PageElement; list: PageElement; main: PageElement } {
  const input = running.one(".find input");
  const list = running.one("#elements");
  const main = running.one("main");
  (input.closest(".r") ?? running.one(".pick")).rect = at.column;
  running.one(".find").rect = at.field;
  input.rect = at.field;
  list.rect = at.list;
  main.rect = at.main;
  main.clientHeight = at.main.height;
  const head = running.document.querySelector(".top");
  if (head !== null && at.head !== null) {
    head.rect = at.head;
  }
  return { input, list, main };
}

test("the script: the open list stays in its column, its right edge at the field's, and MAIN scrolls down to show it whole", () => {
  const pick = () => scriptOver(after(readyList(), { type: "choose", id: "PL-5" }));
  const main = box(180, 40, 640, 500);
  const head = box(180, 40, 640, 80);
  // The field at the right of a wide row: the list ends where the field ends, MAIN moves down by
  // what of it was below the fold, and 8 px more.
  {
    const running = pick();
    const laid = layOut(running, {
      column: box(200, 0, 600, 400),
      field: box(620, 300, 180, 36),
      list: box(620, 338, 300, 320),
      main,
      head,
    });
    assert.equal(laid.list.style.left, undefined, "a closed list is not placed");
    laid.input.click();
    assert.equal(laid.list.hidden, false);
    assert.equal(laid.list.style.maxWidth, "560px");
    assert.equal(laid.list.style.left, "-120px");
    assert.equal(laid.list.style.maxHeight, "320px");
    assert.equal(laid.main.scrollTop, 338 + 320 + 8 - 540);
  }
  // A column narrower than the list: the list is the column's width and starts at its left edge.
  {
    const running = pick();
    const laid = layOut(running, {
      column: box(200, 0, 300, 400),
      field: box(260, 100, 160, 36),
      list: box(260, 138, 300, 320),
      main,
      head,
    });
    running.type(laid.input, "pump");
    assert.equal(laid.list.style.maxWidth, "300px");
    assert.equal(laid.list.style.left, "-60px");
    assert.equal(laid.main.scrollTop, 0, "a list that shows whole moves nothing");
  }
  // The last row in a low tab: the list no higher than the room under the head, and MAIN moves no
  // further than takes the field to just under the sticky head.
  {
    const running = pick();
    const low = box(180, 40, 640, 300);
    const laid = layOut(running, {
      column: box(200, 0, 600, 400),
      field: box(200, 280, 160, 36),
      list: box(200, 318, 300, 166),
      main: low,
      head,
    });
    running.press("ArrowDown", laid.input);
    assert.equal(laid.list.hidden, false);
    assert.equal(laid.list.style.maxHeight, `${40 + 300 - 120 - 36 - 18}px`);
    assert.equal(laid.list.style.left, "0px");
    assert.equal(laid.main.scrollTop, 280 - 120 - 8);
  }
  // The one-at-a-time view: the column is its pick's, and there is no sticky head.
  {
    const state = after(
      fixtureState(),
      { type: "open", doc: PLANT },
      { type: "select", view: UNCLEAR },
    );
    const running = scriptOver(state);
    const laid = layOut(running, {
      column: box(200, 0, 500, 400),
      field: box(200, 200, 160, 36),
      list: box(200, 238, 420, 320),
      main,
      head: null,
    });
    laid.input.click();
    assert.equal(laid.list.style.maxWidth, "500px");
    assert.equal(laid.list.style.left, "0px");
    assert.equal(laid.main.scrollTop, 238 + 320 + 8 - 540);
  }
});

test("the script: Escape closes the open list of Another element… first, then the open pick", () => {
  const running = scriptOver(after(readyList(), { type: "choose", id: "PL-5" }));
  const input = running.one(".r .pick .find input");
  const list = running.one("#elements");
  running.one(".r .pick .find input").click();
  assert.equal(list.hidden, false);
  assert.equal(input.getAttribute("aria-expanded"), "true");
  running.press("Escape", input);
  assert.equal(list.hidden, true);
  assert.equal(input.getAttribute("aria-expanded"), "false");
  assert.deepEqual(running.posted, []);
  running.press("Escape", input);
  assert.deepEqual(running.posted, [{ type: "cancel" }]);
});

test("the script: the element list opens on a click, typed text or an arrow, never on focus alone, and finds by the core's rule", () => {
  const state = after(readyList(), { type: "choose", id: "PL-5" });
  const running = scriptOver(state);
  const input = running.one(".find input");
  const list = running.one("#elements");
  const shown = () => list.children.filter((item) => !item.hidden);
  const marked = () => list.querySelector("li.on");
  // Focus alone, or leaving the field, opens nothing.
  input.focus();
  running.document.fire("focusin", input);
  running.document.fire("focusout", input);
  assert.equal(list.hidden, true);

  // Typed text: the elements elementMatches finds for it, in the list's order, the first marked.
  running.type(input, "pump");
  const expected = state.choices
    .filter((choice) => elementMatches("pump", choice.name))
    .map((choice) => choice.label);
  assert.ok(expected.length >= 3);
  assert.deepEqual(
    shown().map((item) => item.getAttribute("data-to")),
    expected,
  );
  assert.equal(list.hidden, false);
  assert.equal(marked(), shown()[0]);
  assert.equal(marked()?.getAttribute("aria-selected"), "true");
  assert.equal(input.getAttribute("aria-activedescendant"), marked()?.id);
  assert.ok(shown()[0].scrolledIntoView.length > 0, "the marked element is scrolled into view");

  // The arrows move the mark within what is found, and go no further than its ends.
  assert.equal(running.press("ArrowDown", input).defaultPrevented, true);
  assert.equal(marked(), shown()[1]);
  assert.equal(shown()[0].hasAttribute("aria-selected"), false);
  running.press("ArrowUp", input);
  running.press("ArrowUp", input);
  assert.equal(marked(), shown()[0]);
  // Enter chooses the marked element.
  running.press("ArrowDown", input);
  assert.equal(running.press("Enter", input).defaultPrevented, true);
  assert.deepEqual(running.posted, [putMessage(state, "PL-5", expected[1])]);
  running.posted.length = 0;

  // Nothing found closes the list; no text shows every element, none marked.
  running.type(input, "no such element");
  assert.equal(list.hidden, true);
  assert.equal(marked(), null);
  assert.equal(input.hasAttribute("aria-activedescendant"), false);
  running.type(input, " ");
  assert.equal(shown().length, state.choices.length);
  assert.equal(marked(), null);
  // Leaving the field closes the list; Enter on a closed list chooses nothing.
  running.document.fire("focusout", input);
  assert.equal(list.hidden, true);
  running.press("Enter", input);
  assert.deepEqual(running.posted, []);
  // An arrow on a closed list opens it and marks the first element found.
  running.type(input, "valve");
  running.document.fire("focusout", input);
  running.press("ArrowDown", input);
  assert.equal(list.hidden, false);
  assert.equal(marked()?.getAttribute("data-to"), shown()[0].getAttribute("data-to"));

  // A press on the list keeps the focus in the field; a click on an element chooses it.
  const item = shown()[shown().length - 1];
  assert.equal(running.document.fire("mousedown", item).defaultPrevented, true);
  assert.equal(running.document.fire("mousedown", input).defaultPrevented, false);
  item.click();
  assert.deepEqual(running.posted, [putMessage(state, "PL-5", item.getAttribute("data-to") ?? "")]);
  // A click on the open field closes the list, on the closed one opens it.
  input.click();
  assert.equal(list.hidden, true);
  input.click();
  assert.equal(list.hidden, false);
});

test("an element name holding < and quotes is escaped in the list", () => {
  const view = linkingFixtureView();
  const hostile = {
    ...view,
    elements: view.elements.map((element) =>
      element.label === "swc:Valve" ? { ...element, fullName: '<img src=x>"Valve"&' } : element,
    ),
  };
  const html = page(
    after(fixtureState(hostile), { type: "open", doc: PLANT }, { type: "select", view: UNCLEAR }),
  );
  assert.doesNotMatch(html, /<img/);
  assert.ok(html.includes("<span>&lt;img src=x&gt;&quot;Valve&quot;&amp;</span>"));
  assert.ok(readable(html).includes('<img src=x>"Valve"&'));
});

test("the footer counts links only: an approved no element writes nothing", () => {
  const state = after(
    fixtureState(),
    { type: "open", doc: PLANT },
    { type: "select", view: NO_ELEMENT },
  );
  const before = readable(page(state));
  assert.ok(before.includes("Write 2 approved to the model…"));
  const confirmed = readable(page(after(state, APPROVE)));
  assert.ok(confirmed.includes("1 requirement confirmed without an element."));
  assert.ok(confirmed.includes("Write 2 approved to the model…"));
});

test("an approval that went stale or changed returns to Needs your decision with its reason", () => {
  const state = after(fixtureState(), { type: "open", doc: PLATFORM });
  const shown = [readable(page(state))];
  assert.ok(shown[0].includes("Needs your decision"));
  for (let step = 1; step < 4; step += 1) {
    shown.push(readable(page(after(state, { type: "later" }))));
  }
  const all = shown.join("\n");
  assert.ok(all.includes(reasonLine("Memory 'Ram' is declared twice")));
  assert.ok(all.includes("Changed since you approved it."));
  assert.ok(all.includes("Changed since it was linked to Valve.pFlowIn."));
});

// --- A requirement the model already links --------------------------------------------

/** The fixture's view with SV-1 linked to Valve and SV-2 to Valve's port in the model, no approval. */
function serviceLinked(view = linkingFixtureView()): LinkView {
  const links: Record<string, ModelLink[]> = {
    "SV-1": [{ element: "swc:Valve", version: 1 }],
    "SV-2": [{ element: "port:Valve.pFlowIn", version: 1 }],
  };
  return {
    ...view,
    requirements: view.requirements.map((requirement) =>
      requirement.id in links ? { ...requirement, links: links[requirement.id] } : requirement,
    ),
  };
}

test("a document linked in the model reads approved, with nothing to write", () => {
  const state = fixtureState(serviceLinked());
  const all = page(state);
  assert.ok(all.includes('aria-label="2 approved, 0 ready to approve, 0 to decide, of 2"'));
  assert.match(readable(all), /Service Spec\s+2\s+Approved/);
  assert.ok(readable(all).includes("Write 2 approved to the model…"));
  const html = page(
    after(state, { type: "open", doc: SERVICE }, { type: "select", view: "=swc:Valve" }),
  );
  const text = readable(html);
  assert.ok(text.includes("Approved"));
  assert.ok(text.includes("Linked in the model."));
  assert.ok(!text.includes("Approved by you."));
});

test("a linked list reads Linked in the model over an approval of no element, Approved by you over one of its element", () => {
  const view = serviceLinked();
  const sv1 = view.requirements.find((requirement) => requirement.id === "SV-1");
  const valve = view.elements.find((element) => element.label === "swc:Valve");
  assert.ok(sv1 !== undefined && valve !== undefined);
  const listed = (target: LinkAddress | null) => {
    const stores = linkingFixtureStores(view);
    stores.set(view.documents[SERVICE].stem, {
      proposals: null,
      approvals: {
        kind: APPROVALS_KIND,
        formatVersion: STORE_FORMAT_VERSION,
        document: "Service Spec",
        approvals: [
          {
            requirement: "SV-1",
            version: sv1.version,
            fingerprint: sv1.fingerprint,
            target,
            proposedBy: "person",
          },
        ],
      },
      lines: [],
      writable: true,
    });
    const state = linkingState(view, stores);
    return readable(
      page(after(state, { type: "open", doc: SERVICE }, { type: "select", view: "=swc:Valve" })),
    );
  };
  const none = listed(null);
  assert.ok(none.includes("Linked in the model."), "an approval of no element is not the link's");
  assert.ok(!none.includes("Approved by you."));
  const own = listed(valve.address);
  assert.ok(own.includes("Approved by you."));
  assert.ok(!own.includes("Linked in the model."));
});

test("a row the model links shows where its link is changed, in place of Change", () => {
  const state = after(
    fixtureState(serviceLinked()),
    { type: "open", doc: SERVICE },
    { type: "select", view: "=port:Valve.pFlowIn" },
    { type: "choose", id: "SV-2" },
  );
  const html = page(state);
  const text = readable(html);
  assert.ok(
    text.includes("The link is in the model; to change it, edit Valve.pFlowIn in Valve's file."),
  );
  assert.doesNotMatch(html, /data-a="choose"/);
  assert.doesNotMatch(html, /class="pick"/);
  assert.ok(!text.includes("Change"));
});

test("the model's line escapes the element's name and names no path", () => {
  const view = linkingFixtureView();
  const hostile = serviceLinked({
    ...view,
    elements: view.elements.map((element) =>
      element.label === "swc:Valve" ? { ...element, fullName: '<img src=x>"Valve"&' } : element,
    ),
  });
  const html = page(
    after(
      fixtureState(hostile),
      { type: "open", doc: SERVICE },
      { type: "select", view: "=swc:Valve" },
    ),
  );
  assert.doesNotMatch(html, /<img/);
  assert.ok(html.includes("edit &lt;img src=x&gt;&quot;Valve&quot;&amp;&#39;s file."));
  for (const location of [ROOT, LINKING_FIXTURE, "file:", "\\", ".yaml", "model/"]) {
    assert.ok(!withoutScript(html).includes(location), location);
  }
});

test("a link at an older version offers its element again and Decide later, nothing else", () => {
  const state = after(fixtureState(), { type: "open", doc: PLATFORM });
  const html = page(state);
  const text = readable(html);
  assert.ok(text.includes("Changed since it was linked to Valve.pFlowIn."));
  assert.ok(text.includes("Linked at version 1; approving it again moves the link to version 2."));
  assert.ok(
    text.includes("The link is in the model; to change it, edit Valve.pFlowIn in Valve's file."),
  );
  assert.ok(text.includes("Decide later"));
  assert.doesNotMatch(html, /placeholder="Another element…"/);
  assert.doesNotMatch(html, /data-to="none"/);
  assert.deepEqual(
    [...html.matchAll(/data-a="put"[^>]*data-to="([^"]*)"/g)].map((match) => match[1]),
    ["port:Valve.pFlowIn"],
  );
  // After PF-2, linked likewise, comes a returned approval with no model link: every choice stays.
  const next = page(after(state, { type: "later" }, { type: "later" }));
  assert.match(next, /placeholder="Another element…"/);
});

test("an approval of another element than the model's link offers the model's element and Decide later", () => {
  const view = linkingFixtureView();
  const linked = view.requirements.find((requirement) => requirement.id === "PL-1");
  assert.ok(linked !== undefined);
  linked.links = [{ element: "swc:Valve", version: linked.version }];
  const state = after(
    fixtureState(view),
    { type: "open", doc: PLANT },
    { type: "select", view: UNCLEAR },
  );
  for (let turn = 0; unclearView(state)?.row.requirement.id !== "PL-1" && turn < 5; turn += 1) {
    applyLinkingMessage(state, { type: "later" });
  }
  const html = page(state);
  const text = readable(html);
  assert.ok(text.includes("Linked in the model to Valve; your approval of Pump is not written."));
  assert.ok(text.includes("The model's own link: nothing to write."));
  assert.ok(text.includes("The link is in the model; to change it, edit Valve's file."));
  assert.ok(text.includes("Decide later"));
  assert.doesNotMatch(html, /placeholder="Another element…"/);
  assert.deepEqual(
    [...html.matchAll(/data-a="put"[^>]*data-to="([^"]*)"/g)].map((match) => match[1]),
    ["swc:Valve"],
  );
});

test("a link held by an element the link view does not list is offered nothing: the keys are 1 to n without a gap", () => {
  const view = linkingFixtureView();
  const pf1 = view.requirements.find((requirement) => requirement.id === "PF-1");
  assert.ok(pf1 !== undefined);
  // The fixture model's external component Outside, which the link view never lists.
  pf1.links = [
    { element: "swc:Outside", version: 1 },
    { element: "port:Valve.pFlowIn", version: 1 },
  ];
  const html = page(after(fixtureState(view), { type: "open", doc: PLATFORM }));
  assert.ok(
    unclearView(after(fixtureState(view), { type: "open", doc: PLATFORM }))?.row.requirement.id ===
      "PF-1",
  );
  assert.deepEqual(
    [...html.matchAll(/data-a="put"[^>]*data-to="([^"]*)"><kbd>(\d)<\/kbd>/g)].map((match) => [
      match[1],
      match[2],
    ]),
    [["port:Valve.pFlowIn", "1"]],
  );
  assert.ok(readable(html).includes("Decide later"));
});

test("Proposed by SWCraft without AI is never shown", () => {
  for (const html of everyPage()) {
    assert.ok(!readable(html).includes("Proposed by SWCraft without AI"));
  }
});

test("the table names a store file that could not be read, never an entry that no longer holds", () => {
  const view = linkingFixtureView();
  const file = `requirement-links/${view.documents[PLANT].stem}.proposals.json`;
  const state = fixtureState({
    ...view,
    problems: [...view.problems, `${file}: (top level): no JSON`],
  });
  const text = readable(page(state));
  assert.ok(text.includes(`${file}: (top level): no JSON`));
  assert.ok(!text.includes("'PF-5' changed since you approved it"));
});

// --- The page and its messages ------------------------------------------------------

test("the page is the review tab's, with its CSP and nonce, titled Link Requirements", () => {
  const html = page(fixtureState());
  assert.ok(html.includes(`script-src 'nonce-${NONCE}'`));
  assert.ok(html.includes(`<script nonce="${NONCE}">`));
  assert.ok(html.includes("<title>Link Requirements</title>"));
  const render = linkingRender(fixtureState());
  assert.equal(render.all, true);
  assert.equal(render.stay, false);
  assert.ok(html.includes(render.page));
});

test("each action the page names is a message the tab accepts", () => {
  const actions = new Set<string>();
  for (const html of everyPage()) {
    for (const match of html.matchAll(/data-a="(\w+)"/g)) {
      actions.add(match[1]);
    }
  }
  const examples: Record<string, unknown> = {
    open: { type: "open", doc: 0 },
    propose: { type: "propose", doc: 2 },
    select: { type: "select", view: "swc:Pump" },
    choose: { type: "choose", id: "PL-5" },
    back: { type: "back", id: "PL-5" },
    toggle: { type: "toggle", id: "PL-5" },
    fields: { type: "fields", id: "PL-6" },
    put: { type: "put", generation: 0, id: "PL-5", to: "none" },
    approve: { type: "approve", generation: 0, view: "swc:Pump", ids: ["PL-5", "PL-6"] },
  };
  for (const action of actions) {
    const message = examples[action] ?? { type: action };
    assert.deepEqual(acceptLinkingMessage(message), message, action);
  }
  for (const action of [
    "approve",
    "back",
    "choose",
    "documents",
    "expand",
    "put",
    "select",
    "toggle",
    "undo",
    "write",
  ]) {
    assert.ok(actions.has(action), action);
  }
});

test("a message outside the page's shapes is refused", () => {
  for (const message of [
    null,
    [],
    "approve",
    { type: "approve", extra: 1 },
    { type: "approve" },
    { type: "approve", view: "swc:Pump" },
    { type: "approve", view: "swc:Pump", ids: ["PL-5"] },
    { type: "approve", generation: 0, view: "swc:Pump", ids: "PL-5" },
    { type: "approve", generation: 0, view: "swc:Pump", ids: [1] },
    { type: "approve", generation: "0", view: "swc:Pump", ids: ["PL-5"] },
    { type: "approve", generation: -1, view: "swc:Pump", ids: ["PL-5"] },
    { type: "approve", generation: 1.5, view: "swc:Pump", ids: ["PL-5"] },
    { type: "approve", generation: null, view: "swc:Pump", ids: ["PL-5"] },
    { type: "open" },
    { type: "open", doc: -1 },
    { type: "open", doc: 1.5 },
    { type: "put", id: "PL-5" },
    { type: "put", id: "PL-5", to: "none" },
    { type: "put", generation: 0, id: "PL-5", to: 3 },
    { type: "put", generation: "0", id: "PL-5", to: "none" },
    { type: "put", generation: -1, id: "PL-5", to: "none" },
    { type: "put", generation: 1.5, id: "PL-5", to: "none" },
    { type: "put", generation: null, id: "PL-5", to: "none" },
    { type: "toggle", id: 7 },
    { type: "fields" },
    { type: "fields", id: "PL-6", all: true },
    { type: "remove" },
    // The checks' messages are no messages of the page.
    { type: "take", generation: 0, id: "PL-8" },
    { type: "keep", id: "PL-8" },
    { type: "skip", id: "PL-8" },
    { type: "next" },
    Object.assign(Object.create({ inherited: true }), { type: "undo" }),
  ]) {
    assert.equal(acceptLinkingMessage(message), undefined, JSON.stringify(message));
  }
});

test("a message changes the state by the core's transitions and says what it changed", () => {
  const state = fixtureState();
  assert.equal(applyLinkingMessage(state, { type: "open", doc: PLANT }), "view");
  assert.equal(state.docIndex, PLANT);
  assert.equal(applyLinkingMessage(state, { type: "select", view: "swc:Pump" }), "view");
  assert.equal(applyLinkingMessage(state, approveMessage(state)), "approvals");
  assert.ok(approvedElements(state.docs[PLANT]).some(([label]) => label === "swc:Pump"));
  assert.equal(applyLinkingMessage(state, { type: "undo" }), "approvals");
  assert.equal(state.message, "Undone.");
  assert.equal(applyLinkingMessage(state, { type: "write" }), "write");
  assert.equal(applyLinkingMessage(state, { type: "documents" }), "view");
  assert.equal(state.docIndex, null);
});

test("an action that keeps the place renders with stay; opening a view does not", () => {
  const state = readyList();
  assert.equal(linkingRender(state).stay, false);
  assert.equal(linkingRender(after(state, { type: "toggle", id: "PL-5" })).stay, true);
  assert.equal(linkingRender(after(state, { type: "choose", id: "PL-5" })).stay, true);
  assert.equal(linkingRender(after(state, { type: "select", view: UNCLEAR })).stay, false);
});

// --- The AI agent ---------------------------------------------------------------------

/**
 * The agent fixture of eight requirements: the AI proposes R-01 for A, R-02 and R-03 for B and R-04
 * for C, and the person approved R-01 for B.
 */
function agentState(): LinkingState {
  const stored = agentStored(
    {
      parts: [handedPart(["R-01", "R-02", "R-03"], "Model Q")],
      proposals: [
        aiGroup("R-01", "A"),
        aiGroup("R-02", "B"),
        aiGroup("R-03", "B"),
        aiGroup("R-04", "C"),
      ],
    },
    [personApproval("R-01", "B")],
    new Date(2026, 11, 24, 14, 2).getTime(),
  );
  return agentLinkingState(8, stored);
}

test("a list of the AI's proposals says which client proposed and the model it names", () => {
  const state = after(agentState(), { type: "open", doc: 0 }, { type: "select", view: "swc:B" });
  const html = page(state);
  assert.match(
    html,
    /<div class="why"><p>[^<]*<\/p><p class="ai">Proposed by \u2068Visual Studio Code\u2069; the agent says it runs \u2068Model Q\u2069\.<\/p><\/div>/,
  );
  // A list of the person's approvals says nothing of the agent.
  const approved = page(
    after(agentState(), { type: "open", doc: 0 }, { type: "select", view: "=swc:B" }),
  );
  assert.ok(readable(approved).includes("R-01"), "the premise: the approved list shows R-01");
  assert.ok(!readable(approved).includes("the agent says"));
});

test("one at a time, the agent is described over the AI's own candidates only; a proposal of a gone element says so", () => {
  const unclear: Proposal = {
    requirement: "R-05",
    version: 1,
    fingerprint: AGENT_FINGERPRINT,
    by: "ai",
    unclear: [
      { target: component("A"), reason: "it is the first" },
      { target: component("B"), reason: "it is the second" },
    ],
  };
  const stored = agentStored(
    {
      parts: [handedPart(["R-05", "R-06"], "Model Q")],
      proposals: [unclear, aiGroup("R-06", "Gone")],
    },
    // R-07: approved at another text, with no proposal of the AI's.
    [personApproval("R-07", "A", { fingerprint: `sha256:${"d".repeat(64)}` })],
  );
  const state = after(
    agentLinkingState(8, stored),
    { type: "open", doc: 0 },
    {
      type: "select",
      view: UNCLEAR,
    },
  );
  const first = readable(page(state));
  assert.ok(first.includes("R-05"));
  assert.ok(first.includes("the agent says it runs"), "over the AI's own candidates");
  const second = readable(page(after(state, { type: "later" })));
  assert.ok(second.includes("R-07"), second);
  assert.ok(!second.includes("the agent says"), "an approval sent back is no proposal of the AI's");
  const notStarted = page(after(state, { type: "select", view: NOT_STARTED }));
  assert.equal(readable(notStarted).split(PROPOSED_ELEMENT_GONE).length - 1, 1, "R-06 alone");
});

test("the documents table shows the AI's progress and its last saved part, and Propose links while requirements wait", () => {
  const state = agentState();
  const plain = linkingRender(state, new Date(2026, 11, 24, 15, 0)).page;
  // R-01, approved by the person for another element, is the AI's proposal too, as propose_links counts it.
  assert.ok(readable(plain).includes("The AI has proposed 4 of 8."));
  assert.ok(readable(plain).includes("The AI's last part was saved at 14:02."));
  assert.ok(!plain.includes('data-a="propose"'), "no agent set up: the next step alone");
  state.agents = ["Claude Code"];
  const withAgent = linkingRender(state, new Date(2026, 11, 24, 15, 0)).page;
  assert.match(
    withAgent,
    /<div class="acts"><button data-a="open" data-v="0">Review 3<\/button><button data-a="propose" data-v="0">Propose links<\/button><\/div>/,
  );
});

test("Propose links is offered again while a shown proposal was made for other team fields", () => {
  const proposals = [aiGroup("R-01", "A"), aiGroup("R-02", "B"), aiGroup("R-03", "B")];
  const table = (changed: boolean) => {
    const made = changed
      ? [proposals[0], { ...proposals[1], context: `sha256:${"e".repeat(64)}` }, proposals[2]]
      : proposals;
    const state = agentLinkingState(
      3,
      agentStored({ parts: [handedPart(["R-01", "R-02", "R-03"])], proposals: made }),
    );
    state.agents = ["Claude Code"];
    return linkingRender(state, new Date(2026, 11, 24, 15, 0)).page;
  };
  const current = table(false);
  assert.ok(readable(current).includes("The AI has proposed 3 of 3."));
  assert.ok(!current.includes('data-a="propose"'));
  const other = table(true);
  assert.ok(readable(other).includes("The AI has proposed 2 of 3."));
  assert.match(
    other,
    /<div class="acts"><button data-a="open" data-v="0">Review 3<\/button><button data-a="propose" data-v="0">Propose links<\/button><\/div>/,
  );
});

test("Not started: the line asks for an agent while none is set up, else offers Propose links", () => {
  const none = after(agentState(), { type: "open", doc: 0 }, { type: "select", view: NOT_STARTED });
  const html = page(none);
  assert.ok(readable(html).includes(NOT_STARTED_LINE));
  assert.ok(!html.includes('data-a="propose"'));
  none.agents = ["Codex"];
  const set = page(none);
  assert.ok(readable(set).includes(NOT_STARTED_AGENT_LINE));
  assert.match(set, /<button class="main" data-a="propose" data-v="0">Propose links<\/button>/);
  assert.equal(applyLinkingMessage(none, { type: "propose", doc: 0 }), "propose");
  none.agents = [];
  assert.equal(applyLinkingMessage(none, { type: "propose", doc: 0 }), "view");
});

test("Not here on an AI group offers the elements the AI proposes most besides its own", () => {
  const state = after(
    agentState(),
    { type: "open", doc: 0 },
    { type: "select", view: "swc:B" },
    { type: "choose", id: "R-02" },
  );
  const pick = page(state);
  const offered = [
    ...pick.matchAll(/data-a="put" data-g="0" data-id="R-02" data-to="([^"]*)"/g),
  ].map((match) => match[1]);
  // R-01, approved for B, still shows as the AI's proposal of A; R-04 is its proposal of C.
  assert.deepEqual(offered, ["swc:A", "swc:C", NO_ELEMENT]);
});

test("a requirement whose text changed since the AI proposed is in Not started with its line", () => {
  const stored = agentStored({
    parts: [handedPart(["R-01"])],
    proposals: [{ ...aiGroup("R-01", "A"), fingerprint: `sha256:${"e".repeat(64)}` }],
  });
  const state = after(agentLinkingState(2, stored), { type: "open", doc: 0 });
  assert.equal(state.view, NOT_STARTED);
  const html = page(state);
  assert.ok(readable(html).includes(CHANGED_SINCE_PROPOSED));
  assert.equal((html.match(/Changed since proposed\./g) ?? []).length, 1, "R-01 alone");
});

// --- Find a document ------------------------------------------------------------------

test("Find a document: the rows its text matches stay, the others are hidden, and the line says how many", () => {
  const state = fixtureState(linkingFixtureView());
  assert.equal(applyLinkingMessage(state, { type: "filter", text: "PLA" }), "shown");
  assert.equal(state.filter, "PLA");
  const html = page(state);
  assert.ok(html.includes('id="find-document"') && html.includes('value="PLA"'));
  const rows = [...html.matchAll(/<tr data-n="([^"]*)"[^>]*?( hidden)?>/g)].map((row) => [
    row[1],
    row[2] === undefined,
  ]);
  assert.deepEqual(rows, [
    ["Plant Spec", true],
    ["Platform Spec", true],
    ["Service Spec", false],
  ]);
  assert.ok(readable(html).includes("2 of 3"));
  filterOf(state, "no such");
  assert.ok(readable(page(state)).includes('No document matches "no such".'));
  filterOf(state, "");
  assert.ok(!page(state).includes(" hidden><td>"));
  // Only the text is taken: a message with another key, or no text, is refused.
  assert.equal(acceptLinkingMessage({ type: "filter", text: 1 }), undefined);
  assert.equal(acceptLinkingMessage({ type: "filter", text: "a", doc: 0 }), undefined);
});

test("Find a document's rule: a part of the name or the path, any case; with * or ? a mask over the whole path", () => {
  const path = "baselibs/score/persistency/docs/requirements/index.rst";
  for (const [query, found] of [
    ["", true],
    ["  ", true],
    ["PERSIST", true],
    ["kvs", true],
    ["persistency/*", false],
    ["*/persistency/*", true],
    ["baselibs/*/index.rst", true],
    ["*index.rs?", true],
    ["*index.r?", false],
    ["*.yaml", false],
    ["a.b", false],
  ] as const) {
    assert.equal(documentMatches(query, "kvs", path), found, query);
  }
  // A mask's characters other than * and ? are plain: a dot is a dot, and so is every character a
  // regular expression would read as its own.
  assert.equal(documentMatches("a.?", "x", "a.b"), true);
  assert.equal(documentMatches("a.?", "x", "axb"), false);
  const odd = "a+b(c)[d]^{2}$|e\\f.rst";
  assert.equal(documentMatches("a+b(c)[d]^{2}$|e\\f.*", "x", odd), true);
  assert.equal(documentMatches("*[d]^{?}*", "x", odd), true);
  assert.equal(documentMatches("a+*", "x", "aab"), false);
  // `?` is one character, an astral one too.
  assert.equal(documentMatches("x?y", "n", "x\u{1D538}y"), true);
});

test("the script: Find a document hides the rows as the person types, by the core's rule, posts the text, and Escape clears it", () => {
  const running = scriptOver(fixtureState(linkingFixtureView()));
  const input = running.one("#find-document");
  const shown = () =>
    running.document
      .querySelectorAll("tr[data-n]")
      .filter((row) => !row.hidden)
      .map((row) => row.getAttribute("data-n"));
  running.type(input, "service");
  assert.deepEqual(shown(), ["Service Spec"]);
  assert.equal(running.one("#found").textContent, "1 of 3");
  assert.deepEqual(running.posted.at(-1), { type: "filter", text: "service" });
  running.type(input, "*spec");
  assert.deepEqual(shown(), ["Plant Spec", "Platform Spec", "Service Spec"]);
  assert.equal(running.press("Escape", input).defaultPrevented, true);
  assert.equal(input.value, "");
  assert.equal(running.one("#found").textContent, "");
  assert.deepEqual(running.posted.at(-1), { type: "filter", text: "" });
  for (const message of running.posted) {
    assert.ok(acceptLinkingMessage(message) !== undefined, JSON.stringify(message));
  }
});

test("Find a document's placeholder is one short line, the field wide enough to hold it", () => {
  const html = page(fixtureState());
  assert.match(
    html,
    /<input id="find-document"[^>]* placeholder="Find a document, e\.g\. persistency\/\*"/,
  );
  assert.ok(declarationsOf(".finddoc input").includes("width:min(100%,460px)"));
});

/** *state* with *Find a document*'s text set to *text*, as the page posts it. */
function filterOf(state: LinkingState, text: string): void {
  applyLinkingMessage(state, { type: "filter", text });
}

// --- A requirement's inline markup ----------------------------------------------------

test("a requirement's inline markup is shown as formatting, its text escaped inside the element", () => {
  const view = linkingFixtureView();
  const hostile = {
    ...view,
    requirements: view.requirements.map((requirement) =>
      requirement.document === "Plant Spec"
        ? {
            ...requirement,
            description:
              "Call ``<img src=x onerror=alert(1)>`` with *<b>care</b>* and **all** of ``a*b*c``, 2 * 3 * 4.",
          }
        : requirement,
    ),
  };
  const html = page(after(fixtureState(hostile), { type: "open", doc: PLANT }));
  assert.doesNotMatch(html, /<img|<b>care/);
  assert.ok(html.includes("<code>&lt;img src=x onerror=alert(1)&gt;</code>"), "code, escaped");
  assert.ok(html.includes("<em>&lt;b&gt;care&lt;/b&gt;</em>"), "emphasis, escaped");
  assert.ok(html.includes("<strong>all</strong>"));
  assert.ok(html.includes("<code>a*b*c</code>"), "nothing inside code is markup");
  assert.ok(html.includes("2 * 3 * 4."), "a star between spaces is a star");
  assert.ok(!html.includes("``"), "no marker is shown");
});

test("a requirement's line breaks are elements of their own and its references characters, never the page's markup", () => {
  const view = linkingFixtureView();
  const marked = {
    ...view,
    requirements: view.requirements.map((requirement) =>
      requirement.document === "Plant Spec"
        ? {
            ...requirement,
            title: "Flow &amp; pressure<br>limits",
            description:
              "Stop &lt;img src=x onerror=alert(1)&gt;<br/>then <img src=x> &copy; &#60;b&#62;",
          }
        : requirement,
    ),
  };
  const html = page(
    after(fixtureState(marked), { type: "open", doc: PLANT }, { type: "select", view: UNCLEAR }),
  );
  assert.doesNotMatch(html, /<img|&amp;copy; <b>/);
  assert.ok(
    html.includes(
      "Stop &lt;img src=x onerror=alert(1)&gt;<br>then &lt;img src=x&gt; &amp;copy; &lt;b&gt;",
    ),
    "a decoded character escaped, an unknown tag and reference as they stand",
  );
  assert.ok(html.includes("Flow &amp; pressure<br>limits"), "the title read alike");
});

test("a role is shown as its text or its title, interpreted text as code, and the marks read the shown text", () => {
  const view = linkingFixtureView();
  const texts: Record<string, string> = {
    "PL-5": "The flow signal shall carry the :term:`coolant flow <Coolant_Flow>` in l/h.",
    "PL-6":
      "The :term:`Pump` shall stop when the :term:`coolant flow` is lost: `init` first, :term:`<img src=x onerror=alert(1)>`, `see <x>`_ and :term:`open.",
  };
  const edited = {
    ...view,
    requirements: view.requirements.map((requirement) =>
      requirement.document === "Plant Spec" && texts[requirement.id] !== undefined
        ? { ...requirement, description: texts[requirement.id] }
        : requirement,
    ),
  };
  // No word of the small fixture is common, so the Pump's words are marked where they stand.
  const state = Object.assign(fixtureState(edited), { common: new Set<string>() });
  const html = page(
    after(state, { type: "open", doc: PLANT }, { type: "select", view: "swc:Pump" }),
  );
  assert.ok(
    html.includes("<mark>The</mark> Pump shall stop when <mark>the coolant flow</mark> is lost: "),
    "a role's text is marked as plain text is, across its edge",
  );
  assert.ok(html.includes("carry <mark>the coolant flow</mark> in l/h."), "the title alone");
  assert.ok(html.includes("<code>init</code> first"), "interpreted text without a role is code");
  assert.ok(html.includes(", &lt;img src=x onerror=alert(1)&gt;, "), "a role's text escaped");
  assert.ok(
    html.includes("`see &lt;x&gt;`_ and :term:`open."),
    "a reference and an open role as they stand",
  );
  assert.doesNotMatch(html, /<img|Coolant_Flow|:term:`Pump|:term:`coolant/);
});

test("an admonition directive reads as its label in strong, never marked or counted, and the marks read the rest", () => {
  const view = linkingFixtureView();
  const texts: Record<string, string> = {
    "PL-5":
      "The coolant flow note is kept. .. note:: <img src=x onerror=alert(1)> .. warning:: hot",
    "PL-6": "Stop the pump; the note again, a warning too. .. foo:: stays",
  };
  const edited = {
    ...view,
    elements: view.elements.map((element) =>
      element.label === "swc:Pump"
        ? { ...element, description: "Keeps a note and a warning of the coolant flow." }
        : element,
    ),
    requirements: view.requirements.map((requirement) =>
      requirement.document === "Plant Spec" && texts[requirement.id] !== undefined
        ? { ...requirement, description: texts[requirement.id] }
        : requirement,
    ),
  };
  const state = Object.assign(fixtureState(edited), { common: new Set<string>() });
  const html = page(
    after(state, { type: "open", doc: PLANT }, { type: "select", view: "swc:Pump" }),
  );
  assert.ok(html.includes("<strong>Note:</strong> &lt;img src=x onerror=alert(1)&gt; "));
  assert.ok(html.includes("<strong>Warning:</strong> hot"));
  assert.doesNotMatch(html, /<img|\.\. note::|\.\. warning::/);
  assert.ok(html.includes(".. foo:: stays"), "an unknown directive as it stands");
  // "note" stands in both texts' own words and is marked there; the label is never marked.
  assert.match(html, /<mark>(?:the )?note<\/mark> again/);
  assert.doesNotMatch(html, /<strong><mark>|<mark>Note|<mark>Warning/);
  // "warning" is the requirements' own word once only: the label does not count as a second.
  assert.ok(html.includes("a warning too"));
});

test("a marked word's background stays inside its text's column: padding, never a negative margin", () => {
  const mark = declarationsOf("mark");
  assert.ok(mark.includes("padding:1px 2px"));
  assert.deepEqual(
    mark.filter((declaration) => declaration.startsWith("margin")),
    [],
  );
});

// --- Topics -------------------------------------------------------------------------

/** The left list's items of *state*'s page as the stand-in reads them. */
function leftList(state: LinkingState) {
  return scriptOver(state)
    .document.querySelectorAll("nav button")
    .map((button) => {
      const [name, count] = button.children;
      return {
        cls: button.className,
        name: name.childNodes[0].textContent,
        line: name.querySelector("small")?.textContent ?? "",
        count: count.textContent,
        current: button.getAttribute("aria-current") === "true",
      };
    });
}

/** A left item: its class, name, line under it and count; current or not. */
function item(cls: string, name: string, line: string, count: string, current = false) {
  return { cls, name, line, count, current };
}

test("the left list: ready groups with no element last, then Not started, Needs your decision, Approved; the document opens on its first group", () => {
  const stored = agentStored(
    {
      parts: [handedPart(["R-01"])],
      proposals: [
        aiGroup("R-01", "A"),
        aiGroup("R-02", "A"),
        aiNoElement("R-03"),
        aiUnclear("R-04", "B", "C"),
      ],
    },
    [personApproval("R-05", "B")],
  );
  const state = after(agentLinkingState(8, stored), { type: "open", doc: 0 });
  const html = page(state);
  const headings = [...html.matchAll(/<nav[^>]*>.*<\/nav>/gs)]
    .flatMap(([nav]) => [...nav.matchAll(/<h2>([^<]*)<\/h2>/g)])
    .map((match) => match[1]);
  assert.deepEqual(headings, [
    "Ready to approve",
    NOT_STARTED_HEADING,
    "Needs your decision",
    "Approved",
  ]);
  assert.deepEqual(leftList(state), [
    item("", "A", "component", "2", true),
    item("", "No element", "", "1"),
    item("", NOT_STARTED_ITEM, "", "3"),
    item("", "Unclear requirements", "", "1"),
    item("", "B", "component", "✓ 1"),
  ]);
});

/** The ids of the rows *state*'s page renders, in its order. */
function renderedIds(state: LinkingState): string[] {
  return scriptOver(state)
    .document.querySelectorAll('.r button[data-a="toggle"]')
    .map((button) => button.dataset.id ?? "");
}

test("a split group is one item of the left list with its topics' count; only the element shown unfolds its topics still to approve", () => {
  const state = after(
    topicLinkingState(
      [
        ["Faults", 30],
        ["Tester", 21],
      ],
      [
        ["Lamps", 40],
        [null, 20],
      ],
    ),
    { type: "open", doc: 0 },
  );
  assert.deepEqual(leftList(state), [
    item("grp on", "Big", "2 topics", "51"),
    item("sub", "Faults", "", "30", true),
    item("sub", "Tester", "", "21"),
    item("grp", "Small", "2 topics", "60"),
  ]);
  // The element's item shows its first topic still to approve.
  const running = scriptOver(state);
  running.document.querySelectorAll("nav button.grp")[1].click();
  const [message] = running.posted;
  assert.deepEqual(message, { type: "select", view: topicKey(SMALL, "Lamps") });
  assert.deepEqual(acceptLinkingMessage(message), message);
  applyLinkingMessage(state, message as LinkingMessage);
  assert.deepEqual(leftList(state), [
    item("grp", "Big", "2 topics", "51"),
    item("grp on", "Small", "2 topics", "60"),
    item("sub", "Lamps", "", "40", true),
    item("sub", "Other", "", "20"),
  ]);
  // An approved topic leaves the list, and the element's head counts the topics the list still shows
  // (it once read "7 topics" over six); "Topic K of M" still counts them all.
  after(state, { type: "select", view: topicKey(BIG, "Faults") }, APPROVE);
  assert.deepEqual(leftList(state).slice(0, 2), [
    item("grp on", "Big", "1 topic", "21"),
    item("sub", "Tester", "", "21", true),
  ]);
  assert.ok(
    readable(page(state)).includes("Topic 2 of 2."),
    "the topic's place counts every topic",
  );
  // A group of 50 shows no topic, even where the AI gave them.
  const fifty = after(
    topicLinkingState([
      ["Faults", 30],
      ["Tester", 20],
    ]),
    { type: "open", doc: 0 },
  );
  assert.deepEqual(leftList(fifty), [item("", "Big", "component", "50", true)]);
  assert.ok(!readable(page(fifty)).includes("Topic 1"));
});

test("a topic's view: its own Approve N links, the topic under the element, and the line of its place", () => {
  const html = readable(page(splitState())).replace(/\s+/g, " ");
  for (const text of [
    "Link these 30 requirements to",
    "Approve 30 links",
    "Topic 1 of 2. The AI put these together because they are about the same thing.",
  ]) {
    assert.ok(html.includes(text), text);
  }
  // The topic stands under the element's name in the sticky head, isolated as the AI's text.
  const running = scriptOver(splitState());
  assert.equal(running.one(".top .tpc").textContent, "Faults");
  assert.equal(running.one(".top .tpc").tagName.toLowerCase(), "bdi");
  assert.equal(renderedIds(splitState()).length, 30);
  const other = after(
    topicLinkingState([
      ["Faults", 45],
      [null, 6],
    ]),
    { type: "open", doc: 0 },
    { type: "select", view: topicKey(BIG, null) },
  );
  const otherHtml = readable(page(other));
  assert.ok(otherHtml.includes("Topic 2 of 2. These fit none of the topics."));
  assert.ok(otherHtml.includes("Approve 6 links"));
  assert.ok(
    readable(page(after(other, APPROVE))).includes(
      "6 requirements approved for Big, topic \u201cOther\u201d.",
    ),
  );
});

test("Approve on a topic approves exactly the requirements the page renders under it, then shows the next topic", () => {
  const state = after(splitState(), { type: "select", view: topicKey(BIG, "Tester") });
  const rendered = renderedIds(state);
  assert.equal(rendered.length, 21);
  const running = scriptOver(state);
  const [message] = clicked(running, 'button[data-a="approve"]');
  assert.equal(applyLinkingMessage(state, message as LinkingMessage), "approvals");
  const approved = state.docs[0].rows
    .filter((each) => each.to !== null)
    .map((each) => each.requirement.id);
  assert.deepEqual(approved, rendered);
  const html = readable(page(state));
  assert.ok(
    html.includes("21 requirements approved for Big, topic \u201c\u2068Tester\u2069\u201d."),
  );
  assert.ok(html.includes("Topic 1 of 2."));
  assert.deepEqual(renderedIds(state).length, 30);
});

test("Not here inside a topic moves one requirement out and stays on the topic; Undo puts it back into it", () => {
  const state = after(splitState(), { type: "choose", id: "T-0002" });
  putOn(state, "T-0002", SMALL);
  const moved = readable(page(state));
  assert.ok(moved.includes("Moved to Small. Put back"));
  assert.ok(moved.includes("Approve 29 links"));
  assert.equal(state.view, topicKey(BIG, "Faults"));
  assert.deepEqual(leftList(state)[1], item("sub", "Faults", "", "29", true));
  after(state, { type: "undo" });
  const back = readable(page(state));
  assert.ok(!back.includes("Moved to Small"));
  assert.ok(back.includes("Approve 30 links"));
  assert.deepEqual(leftList(state)[1], item("sub", "Faults", "", "30", true));
  assert.deepEqual(renderedIds(state)[1], "T-0002");
});

test("the approved list of a split group has a heading per topic in the topics' order, the requirements put there first", () => {
  const state = after(
    topicLinkingState(
      [
        ["Tester", 21],
        ["Faults", 30],
      ],
      [[null, 2]],
    ),
    { type: "open", doc: 0 },
    APPROVE,
    APPROVE,
  );
  assert.equal(state.view, SMALL);
  after(state, { type: "choose", id: "T-0052" });
  putOn(state, "T-0052", BIG);
  after(state, { type: "select", view: `=${BIG}` });
  const html = page(state);
  const headings = [...html.matchAll(/<h3 class="g"><bdi>([^<]*)<\/bdi><\/h3>/g)].map(
    (match) => match[1],
  );
  assert.deepEqual(headings, ["Faults", "Tester"]);
  const at = (text: string) => html.indexOf(text);
  assert.ok(at('data-id="T-0052"') < at('<h3 class="g"><bdi>Faults'));
  assert.ok(at('<h3 class="g"><bdi>Faults') < at('data-id="T-0022"'));
  assert.ok(at('data-id="T-0051"') < at('<h3 class="g"><bdi>Tester'));
  assert.ok(at('<h3 class="g"><bdi>Tester') < at('data-id="T-0001"'));
});

test("a topic is the AI's text: escaped in the left list, the heading, the line, the approved list and the status line", () => {
  const hostile = `<img src=x onerror="alert(1)"> & 'q'`;
  const state = after(
    topicLinkingState([
      [hostile, 30],
      [null, 21],
    ]),
    { type: "open", doc: 0 },
  );
  const pages = [
    page(state),
    page(after(state, APPROVE)),
    page(after(state, { type: "select", view: `=${BIG}` })),
  ];
  for (const html of pages) {
    assert.doesNotMatch(html, /<img/);
    assert.ok(readable(html).includes(hostile));
  }
  assert.ok(
    readable(pages[1]).includes(
      `30 requirements approved for Big, topic \u201c\u2068${hostile}\u2069\u201d.`,
    ),
  );
  assert.ok(
    pages[2].includes(
      `<h3 class="g"><bdi>&lt;img src=x onerror=&quot;alert(1)&quot;&gt; &amp; &#39;q&#39;</bdi></h3>`,
    ),
  );
});

test("a stored topic holding a direction override is shown isolated wherever it stands", () => {
  const override = "Door\u202elock";
  const state = after(
    topicLinkingState([
      [override, 30],
      [null, 21],
    ]),
    { type: "open", doc: 0 },
  );
  const list = page(state);
  assert.ok(list.includes(`<bdi class="tpc">${override}</bdi>`), "under the element");
  assert.ok(list.includes(`<bdi>${override}</bdi>`), "in the left list");
  const approved = page(after(state, APPROVE));
  assert.ok(readable(approved).includes(`topic \u201c\u2068${override}\u2069\u201d`));
  const grouped = page(after(state, APPROVE, { type: "select", view: `=${BIG}` }));
  assert.ok(grouped.includes(`<h3 class="g"><bdi>${override}</bdi></h3>`));
});

test("a topic of 60 characters breaks inside the left list and under the heading", () => {
  const long = "x".repeat(60);
  const state = after(
    topicLinkingState([
      [long, 30],
      [null, 21],
    ]),
    { type: "open", doc: 0 },
  );
  const running = scriptOver(state);
  assert.equal(running.one("nav button.sub[aria-current=true]").children[0].textContent, long);
  assert.equal(running.one(".top .tpc").textContent, long);
  for (const selector of ["nav button span:first-child", ".tpc", "h3.g"]) {
    assert.ok(declarationsOf(selector).includes("overflow-wrap:anywhere"), selector);
  }
});

test("an unfolded row keeps each label with its value: one box a pair, and only a value longer than the line wraps", () => {
  const state = unfolded(keptView({ "PL-5": keptFieldsOf(3) }));
  const running = scriptOver(state);
  const lists = running.document.querySelectorAll(".full dl");
  assert.ok(lists.length >= 2);
  for (const list of lists) {
    assert.ok(list.children.length > 0);
    for (const pair of list.children) {
      assert.equal(pair.localName, "div");
      assert.deepEqual(
        pair.children.map((child) => child.localName),
        ["dt", "dd"],
      );
    }
  }
  // The pairs wrap as wholes; inside one, the value goes below its label only when it must.
  for (const [selector, wanted] of [
    [".full dl", ["display:flex", "flex-wrap:wrap"]],
    [".full dl>div", ["display:flex", "flex-wrap:wrap", "max-width:100%"]],
    [".full dd", ["max-width:100%"]],
    ["dd", ["overflow-wrap:anywhere"]],
  ] as const) {
    for (const declaration of wanted) {
      assert.ok(declarationsOf(selector).includes(declaration), `${selector} ${declaration}`);
    }
  }
});
