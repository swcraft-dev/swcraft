// The pages *Write links to the model* shows before and after the write (linkingWritePage.ts), built
// from the dry run's and the applied run's documents: Python's own
// (src/fixtures/linking/apply/runs.json), one of 2 000 links and one of 2 038 links into 79 elements
// made here in its shape.
//
// What no test here reaches: how the page looks and that it never slides sideways (measured in
// headless Chrome, never in VS Code's webview).

import assert from "node:assert/strict";
import { test } from "node:test";

import { type ApplyDocument, type ApplyItem, applyDocumentOf } from "./applyCore";
import { importTabHtml } from "./importTabCore";
import { linkingState } from "./linkingCore";
import { linkingFixtureStores, linkingFixtureView, readLinkingFixture } from "./linkingTestSupport";
import {
  alreadyLine,
  linkingWriteNames,
  NO_LINK_WRITTEN,
  NOTHING_TO_WRITE,
  NOTHING_WRITTEN_YET,
  writeHeading,
  writePreviewHtml,
  writePreviewPage,
  writeResultHtml,
  writeResultPage,
  writtenHeading,
  writtenTimeLine,
} from "./linkingWritePage";

/** A write of requirement *id* to component *name*. */
function written(id: string, name: string): ApplyItem {
  return {
    requirement: id,
    version: 1,
    target: { kind: "swc", owner: null, name },
  };
}

/** A dry run's document of *write* and the other sections as given. */
function documentOf(parts: Partial<ApplyDocument>): ApplyDocument {
  const base: ApplyDocument = {
    plan: `sha256:${"0".repeat(64)}`,
    summary: {
      written: 0,
      confirmed: 0,
      rejected: 0,
      alreadyDone: 0,
      stale: 0,
      notWritten: 0,
      undecided: 0,
      files: 0,
      noChange: false,
    },
    write: [],
    confirm: [],
    alreadyDone: [],
    stale: [],
    notWritten: [],
    raisedLevels: [],
  };
  return { ...base, ...parts };
}

/** Names without a link view: the address's words, and *R-n*'s text as its own. */
const NAMES = {
  ...linkingWriteNames(undefined),
  text: (requirement: string) => `The text of ${requirement}.`,
};

test("2 000 links: the counts and the raised levels first, then the links folded by element, what the model holds as one line", () => {
  const write = Array.from({ length: 2000 }, (_, index) =>
    written(`R-${index}`, `C${String(index % 40).padStart(2, "0")}`),
  );
  const already = Array.from({ length: 500 }, (_, index) => written(`A-${index}`, "C00"));
  const html = writePreviewHtml(
    documentOf({
      write,
      alreadyDone: already,
      raisedLevels: [{ component: "C07", before: "QM", after: "ASIL B" }],
    }),
    NAMES,
  );
  const at = (part: string) => html.indexOf(part);
  assert.ok(html.startsWith(`<h2 class="wn">${writeHeading(2000, 40)}</h2>`), html.slice(0, 80));
  assert.equal(writeHeading(2000, 40), "2,000 links for 40 elements");
  assert.ok(at(NOTHING_WRITTEN_YET) > 0);
  assert.ok(at("<td>C07</td><td>QM</td><td><b>ASIL B</b></td>") > at(NOTHING_WRITTEN_YET));
  assert.ok(at('<details class="wd">') > at("<table"), "the levels before the links");
  const summaries = [
    ...html.matchAll(/<summary><b>(C\d\d)<\/b><small>component<\/small><span>(\d+)<\/span>/g),
  ];
  assert.deepEqual(
    summaries.map((match) => [match[1], match[2]]),
    Array.from({ length: 40 }, (_, index) => [`C${String(index).padStart(2, "0")}`, "50"]),
    "one fold per element, in the address order, with its number",
  );
  assert.equal([...html.matchAll(/<p><span>R-\d+<\/span>The text of R-\d+\.<\/p>/g)].length, 2000);
  assert.equal(html.split(alreadyLine(500)).length, 2, "one line");
  assert.ok(at(alreadyLine(500)) > at('<details class="wd">'));
  assert.doesNotMatch(html, /A-\d/, "no entry of what the model holds is listed");
});

test("the stale and the not-written entries are folded by element with their reasons; a plan of none says so", () => {
  const stale = { ...written("S-1", "Pump"), reason: "S-1 changed since you approved it" };
  const byHand = {
    ...written("H-1", "Valve"),
    reason: "its satisfies list is a form Apply does not edit",
  };
  const html = writePreviewHtml(documentOf({ stale: [stale], notWritten: [byHand] }), NAMES);
  assert.ok(html.startsWith(`<h2 class="wn">${NOTHING_TO_WRITE}</h2>`));
  assert.ok(!html.includes(NOTHING_WRITTEN_YET));
  assert.ok(
    html.includes(
      'Stale, skipped: 1</h3>\n<details class="wd"><summary><b>Pump</b><small>component</small><span>1</span></summary><p><span>S-1</span>S-1 changed since you approved it</p></details>',
    ),
    html,
  );
  assert.ok(html.indexOf("Not written, edit by hand: 1") > html.indexOf("Stale, skipped: 1"));
  assert.ok(
    html.includes("<p><span>H-1</span>its satisfies list is a form Apply does not edit</p>"),
  );
});

test("every value is escaped, and an element the link view does not hold is named by its address", () => {
  const hostile = {
    requirement: "<R&1>",
    version: 1,
    target: { kind: "port", owner: "<Pump>", name: "p&in" },
  };
  const html = writePreviewHtml(documentOf({ write: [hostile] }), {
    ...linkingWriteNames(undefined),
    text: () => "<img src=x onerror=alert(1)>",
  });
  assert.doesNotMatch(html, /<img|<R&|<Pump>/);
  assert.ok(html.includes("<b>&lt;Pump&gt;.p&amp;in</b><small>port of &lt;Pump&gt;</small>"));
  assert.ok(html.includes("<span>&lt;R&amp;1&gt;</span>&lt;img src=x onerror=alert(1)&gt;"));
});

test("Python's dry run named by the link view: full names and kinds, a requirement by its text", () => {
  const runs = JSON.parse(readLinkingFixture("apply/runs.json")) as { dryRun: { stdout: string } };
  const document = applyDocumentOf(runs.dryRun.stdout);
  assert.ok(document !== undefined);
  const view = linkingFixtureView();
  const state = linkingState(view, linkingFixtureStores(view));
  const pump = state.docs.flatMap((doc) => doc.rows).find((row) => row.requirement.id === "PL-1");
  assert.ok(pump !== undefined);
  const html = writePreviewHtml(document, linkingWriteNames(state));
  assert.ok(html.includes("<summary><b>Pump</b><small>component</small><span>1</span></summary>"));
  assert.ok(html.includes("<p><span>PL-1</span>"), html);
  assert.ok(html.includes("(the link moves to version 2)"));
});

test("the page sits in the shared page, its buttons after it and kept in view", () => {
  const page = writePreviewPage(documentOf({ write: [written("R-1", "Pump")] }), NAMES);
  const html = importTabHtml(
    {
      title: "Write links to the model",
      report: { cliText: "{}", notes: [] },
      buttons: [
        { action: "apply", label: "Write", primary: true },
        { action: "cancel", label: "Cancel", primary: false },
      ],
    },
    { nonce: "bm9uY2U=", rendering: { kind: "page", ...page }, token: "0".repeat(32) },
  );
  assert.ok(html.includes(`<div id="report" class="page">\n${page.html}\n</div>`));
  assert.ok(html.indexOf('<div class="actions">') > html.indexOf('<div id="report"'));
  assert.ok(html.includes(page.style), "the page's own style");
  assert.match(html, /\.actions \{ position: sticky; bottom: 0;/, "the buttons stay in view");
});

/** When the result pages here were written: a local time, so its line reads the same anywhere. */
const WRITTEN_AT = new Date(2026, 11, 27, 20, 5);

test("2 038 links into 79 elements written: the counts, what the model held as one line, the links folded by element, then the time", () => {
  const write = Array.from({ length: 2038 }, (_, index) =>
    written(`R-${index}`, `C${String(index % 79).padStart(2, "0")}`),
  );
  const already = Array.from({ length: 1939 }, (_, index) => written(`A-${index}`, "C00"));
  const html = writeResultHtml(documentOf({ write, alreadyDone: already }), NAMES, WRITTEN_AT);
  const at = (part: string) => html.indexOf(part);
  assert.equal(writtenHeading(2038, 79), "2,038 links written for 79 elements");
  assert.equal(alreadyLine(1939), "Already in the model: 1,939");
  assert.ok(
    html.startsWith(
      `<h2 class="wn">2,038 links written for 79 elements</h2>\n<p class="wl">Already in the model: 1,939</p>\n<h3 class="wh">Links by element</h3>`,
    ),
    html.slice(0, 200),
  );
  assert.equal(html.split("Already in the model").length, 2, "one line");
  const summaries = [
    ...html.matchAll(/<summary><b>(C\d\d)<\/b><small>component<\/small><span>(\d+)<\/span>/g),
  ];
  assert.deepEqual(
    summaries.map((match) => [match[1], match[2]]),
    Array.from({ length: 79 }, (_, index) => [
      `C${String(index).padStart(2, "0")}`,
      index < 2038 % 79 ? "26" : "25",
    ]),
    "one fold per element, in the address order, with its number",
  );
  assert.equal([...html.matchAll(/<p><span>R-\d+<\/span>/g)].length, 2038);
  assert.doesNotMatch(html, /A-\d|Nothing is written|<table/, "what the model held is counted");
  assert.ok(
    html.endsWith(`<p class="dim wtime">${writtenTimeLine(WRITTEN_AT)}</p>`),
    html.slice(-120),
  );
  assert.ok(at(writtenTimeLine(WRITTEN_AT)) > at("</details>"), "the time last");
});

test("the time line: this machine's local time and its offset, in the Markdown report's form", () => {
  const line = writtenTimeLine(WRITTEN_AT);
  const offset = -WRITTEN_AT.getTimezoneOffset();
  const hours = String(Math.floor(Math.abs(offset) / 60)).padStart(2, "0");
  const minutes = String(Math.abs(offset) % 60).padStart(2, "0");
  assert.equal(line, `Written 2026-12-27 20:05 (UTC${offset < 0 ? "-" : "+"}${hours}:${minutes}).`);
  assert.match(
    writtenTimeLine(new Date(2027, 0, 3, 7, 9)),
    /^Written 2027-01-03 07:09 \(UTC[+-]\d\d:\d\d\)\.$/,
  );
});

test("after the write: the raised levels before the links, a confirm moved, the left-out entries folded; no link written says so", () => {
  const stale = { ...written("S-1", "Pump"), reason: "S-1 changed since you approved it" };
  const confirm = { ...written("K-1", "Valve"), version: 3 };
  const html = writeResultHtml(
    documentOf({
      write: [written("R-1", "Pump")],
      confirm: [confirm],
      stale: [stale],
      raisedLevels: [{ component: "Pump", before: "QM", after: "ASIL B" }],
    }),
    NAMES,
    WRITTEN_AT,
  );
  const order = [
    '<h2 class="wn">2 links written for 2 elements</h2>',
    "<th>Component</th><th>Before</th><th>After</th>",
    "<td>Pump</td><td>QM</td><td><b>ASIL B</b></td>",
    "Links by element",
    "The text of K-1. (the link moved to version 3)",
    "Stale, skipped: 1",
    "S-1 changed since you approved it",
    writtenTimeLine(WRITTEN_AT),
  ].map((part) => html.indexOf(part));
  assert.ok(
    order.every((at, index) => at > (index === 0 ? -1 : order[index - 1])),
    `${order}`,
  );
  assert.doesNotMatch(html, /moves to version|After writing/);
  const marks = writeResultHtml(documentOf({ stale: [stale] }), NAMES, WRITTEN_AT);
  assert.ok(marks.startsWith(`<h2 class="wn">${NO_LINK_WRITTEN}</h2>`), marks.slice(0, 80));
});

test("Python's applied run named by the link view, every value escaped", () => {
  const runs = JSON.parse(readLinkingFixture("apply/runs.json")) as { applied: { stdout: string } };
  const document = applyDocumentOf(runs.applied.stdout, { dryRun: false });
  assert.ok(document !== undefined);
  const view = linkingFixtureView();
  const html = writeResultHtml(
    document,
    linkingWriteNames(linkingState(view, linkingFixtureStores(view))),
    WRITTEN_AT,
  );
  assert.ok(html.startsWith('<h2 class="wn">2 links written for 2 elements</h2>'), html);
  assert.ok(html.includes('<p class="wl">Already in the model: 2</p>'));
  assert.ok(html.includes("(the link moved to version 2)"));
  const hostile = {
    requirement: "<R&1>",
    version: 1,
    target: { kind: "port", owner: "<Pump>", name: "p&in" },
  };
  const escaped = writeResultHtml(documentOf({ write: [hostile] }), NAMES, WRITTEN_AT);
  assert.doesNotMatch(escaped, /<R&|<Pump>/);
  assert.ok(escaped.includes("<b>&lt;Pump&gt;.p&amp;in</b><small>port of &lt;Pump&gt;</small>"));
});

test("neither links page carries the run/file line; the imports' pages keep their header as it was", () => {
  const document = documentOf({ write: [written("R-1", "Pump")] });
  const links = { title: "Write links to the model", report: { cliText: "{}", notes: [] } };
  const pages = [
    importTabHtml(
      { ...links, buttons: [{ action: "apply", label: "Write", primary: true }] },
      {
        nonce: "bm9uY2U=",
        rendering: { kind: "page", ...writePreviewPage(document, NAMES) },
        token: "0".repeat(32),
      },
    ),
    importTabHtml(
      { ...links, buttons: [] },
      {
        nonce: "bm9uY2U=",
        rendering: { kind: "page", ...writeResultPage(document, NAMES, WRITTEN_AT) },
      },
    ),
  ];
  for (const html of pages) {
    assert.ok(html.includes("<header>\n<h1>Write links to the model</h1>\n</header>"), html);
    assert.doesNotMatch(html, /class="meta"|Run <b>|File <b>/);
  }
  const imports = importTabHtml(
    {
      title: "Component Import Report",
      run: "Dry run",
      file: "/work/SpeedSensor.arxml",
      report: { cliText: "report", notes: [] },
      buttons: [],
    },
    { nonce: "bm9uY2U=", rendering: { kind: "plain" } },
  );
  assert.ok(
    imports.includes(
      '<header>\n<h1>Component Import Report</h1>\n<div class="meta"><span>Run <b>Dry run</b></span><span>File <b>SpeedSensor.arxml</b></span></div>\n</header>',
    ),
    imports,
  );
});
