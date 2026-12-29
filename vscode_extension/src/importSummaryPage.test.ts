// The requirements import's last pages (importSummaryPage.ts): the summary page, the changes page,
// the report behind Show changes and the done page, rendered from the committed summary vectors
// (src/fixtures/requirements-import/summary/, held to fresh CLI runs by
// packages/tools/tests/test_requirements_import_panel_fixtures.py), the messages the pages may
// post, the escaping of the file's values, and the delivery field in the form's script. The flow
// that runs the summary and the import is importTabCore.test.ts'.

import assert from "node:assert/strict";
import * as fs from "node:fs";
import * as os from "node:os";
import * as path from "node:path";
import { test } from "node:test";

import { parseRequirementsSummary, type RequirementsSummary } from "./commandCore";
import {
  NOTHING_WRITTEN_YET,
  requirementsFormPage,
  requirementsFormScript,
} from "./importQuestionsPage";
import {
  ALSO_KEPT,
  ANSWERS_CHANGE,
  acceptDoneMessage,
  acceptSummaryMessage,
  changesBody,
  deliveredText,
  doneBody,
  emptyFieldsLine,
  emptyKeysLine,
  IMPORTING,
  importOffered,
  LINK_REQUIREMENTS,
  leftOutText,
  NOT_KEPT,
  NOTHING_CHANGES,
  newSummaryForm,
  nothingChanges,
  OTHER_CHANGES,
  PLAN_MOVED_LINE,
  PREPARING_SUMMARY,
  reportBody,
  SUMMARY_HEADING,
  SUMMARY_STYLE,
  type SummaryForm,
  summaryBody,
  summaryFormBody,
  VERSION_QUESTION,
  workingBody,
} from "./importSummaryPage";
import { PageDocument, PageElement } from "./linkingTestSupport";
import { escapeHtml } from "./reviewCore";
import { PROJECT_ROOT, readSource, withoutCommentLines } from "./testSupport";

const FIXTURES = path.join(PROJECT_ROOT, "src", "fixtures", "requirements-import", "summary");
const FILE = path.resolve(os.tmpdir(), "needs.json");
const TOKEN = "0123456789abcdef0123456789abcdef"; // gitleaks:allow -- a made-up hex test vector, not a secret

/** The committed summary *name* (`first-import`, `re-import`), parsed. */
function summary(name: string): RequirementsSummary {
  return parseRequirementsSummary(
    fs.readFileSync(path.join(FIXTURES, `${name}.json`), { encoding: "utf8" }),
  );
}

/** A copy of *base* that *change* edits: a summary of a case no committed vector draws. */
function variant(base: RequirementsSummary, change: (copy: RequirementsSummary) => void) {
  const copy = structuredClone(base);
  change(copy);
  return copy;
}

/** The text of *html* with its tags dropped and its entities read, for the sentences a page shows. */
function text(html: string): string {
  return html
    .replace(/<[^>]*>/g, "")
    .replace(/&quot;/g, '"')
    .replace(/&#39;/g, "'")
    .replace(/&lt;/g, "<")
    .replace(/&gt;/g, ">")
    .replace(/&amp;/g, "&");
}

test("the summary page renders every count, level, amber line, the other answers and the source of the first-import vector", () => {
  const first = summary("first-import");
  const form = newSummaryForm(FILE, first);
  assert.equal(form.page, "summary", "a source with no requirement yet");
  const page = summaryBody(form);
  const shown = text(page);
  assert.ok(page.includes(`<h1>${SUMMARY_HEADING}</h1><p class="dim">${NOTHING_WRITTEN_YET}</p>`));
  // How many are imported, per type, and what is left out, per reason.
  assert.ok(shown.includes("4 requirements will be imported"));
  assert.ok(page.includes("<span>Software Requirement (swreq)</span><div>3</div>"));
  assert.ok(page.includes("<span>System Requirement (sysreq)</span><div>1</div>"));
  assert.ok(page.includes("<span>Left out</span><div>1 Test Case, 1 obsolete</div>"));
  // The levels, the highest first, with their counts and spellings.
  const levels = ["ASIL B(C)", "ASIL C", "QM"].map((label) =>
    page.indexOf(`<span>${label}</span>`),
  );
  assert.ok(
    levels.every((at) => at > 0),
    String(levels),
  );
  assert.deepEqual(
    [...levels].sort((a, b) => a - b),
    levels,
    "in the mock-up's order",
  );
  assert.ok(page.includes('<div>1 <span class="dim">from B(C)</span></div>'));
  // The amber No value lines, per answer and per type.
  assert.ok(
    page.includes(
      '<span class="warn">No value</span></span><div><span class="warn">1 Software Requirement has nothing in safety</span>',
    ) || shown.includes("1 Software Requirement has nothing in safety"),
  );
  assert.equal(page.match(/class="warn">No value</g)?.length, 2, "ASIL and parents");
  assert.ok(shown.includes("1 System Requirement has nothing in parent"));
  // The other answers.
  assert.ok(page.includes("<span>Source</span><div><b>Brake system requirements</b></div>"));
  assert.ok(page.includes("<span>Parents</span><div>from <b>parent</b></div>"));
  assert.ok(page.includes("<span>Document</span><div>from <b>docname</b></div>"));
  assert.ok(
    page.includes("<span>Status</span><div>from <b>status</b>, left out: <b>obsolete</b></div>"),
  );
  // The delivery, from the file, and the two buttons.
  assert.ok(page.includes("Delivery: <b>SYS-2.1</b>, from the file"));
  assert.match(page, /id="import"[^>]*>Import 4 requirements<\/button>/);
  assert.doesNotMatch(page, /id="import"[^>]* disabled/);
  assert.ok(page.includes(">Change answers</button>"));
  assert.ok(!page.includes(PLAN_MOVED_LINE));
});

test("the summary page: Also kept, and given to the AI, and Not kept with six names, then and N more", () => {
  const first = summary("first-import");
  const page = summaryBody(newSummaryForm(FILE, first));
  assert.ok(
    page.includes(`<span>${ALSO_KEPT}</span><div><b>type</b>, <b>rev</b>, <b>reviewer</b></div>`),
  );
  assert.equal(first.notKept.count, 1);
  assert.equal(first.emptyKeys.count, 10);
  assert.ok(
    page.includes(
      `<span>${NOT_KEPT}</span><div>tags<div class="dim">10 fields empty in every need</div></div>`,
    ),
  );
  const many = variant(first, (copy) => {
    copy.notKept = { names: ["a", "b", "c", "d", "e", "f", "g"], count: 7 };
    copy.emptyKeys = { names: [], count: 0 };
  });
  assert.ok(
    summaryBody(newSummaryForm(FILE, many)).includes(
      `<span>${NOT_KEPT}</span><div>a, b, c, d, e, f and 1 more</div>`,
    ),
  );
  const few = variant(first, (copy) => {
    copy.notKept = { names: ["a", "b"], count: 2 };
    copy.emptyKeys = { names: ["x"], count: 1 };
  });
  assert.ok(
    summaryBody(newSummaryForm(FILE, few)).includes(
      `<span>${NOT_KEPT}</span><div>a, b<div class="dim">1 field empty in every need</div></div>`,
    ),
  );
  const onlyEmpty = variant(first, (copy) => {
    copy.notKept = { names: [], count: 0 };
  });
  assert.ok(
    summaryBody(newSummaryForm(FILE, onlyEmpty)).includes(
      `<span>${NOT_KEPT}</span><div><div class="dim">${emptyFieldsLine(10)}</div></div>`,
    ),
  );
  const none = variant(first, (copy) => {
    copy.notKept = { names: [], count: 0 };
    copy.emptyKeys = { names: [], count: 0 };
  });
  assert.ok(
    summaryBody(newSummaryForm(FILE, none)).includes(`<span>${NOT_KEPT}</span><div>nothing</div>`),
  );
});

test("the summary page: the example's two sides, the delivered: section as the file will hold it", () => {
  const first = summary("first-import");
  const page = summaryBody(newSummaryForm(FILE, first));
  const example = first.example;
  assert.ok(example !== null);
  assert.ok(page.includes("<h2>One requirement as an example</h2>"));
  const [inFile, inSwcraft] = [...page.matchAll(/<pre>([^<]*)<\/pre>/g)].map((match) =>
    text(match[1]),
  );
  assert.ok(inFile.startsWith("id: SW_001\ntype: swreq\ntitle: Brake request latency\n"));
  assert.ok(inFile.includes("\nsafety: B(C)\n") && inFile.includes('\nparent: ["SYS_001.p1"]\n'));
  assert.ok(text(page).includes("and 28 keys Sphinx-Needs wrote itself"));
  // The keys every read need leaves empty are counted under the side, not shown; one filled in
  // another need stays, empty here.
  assert.equal(example.leftOutEmpty, 10);
  assert.ok(page.includes(`<p class="dim">${emptyKeysLine(10)}</p>`));
  assert.equal(emptyKeysLine(1), "and 1 key empty in every need");
  assert.ok(!/\n(layout|constraints|style|template): /.test(`\n${inFile}`));
  assert.ok(inFile.includes("\ntags: []"));
  const noneEmpty = variant(first, (copy) => {
    if (copy.example !== null) {
      copy.example.leftOutEmpty = 0;
    }
  });
  assert.ok(!summaryBody(newSummaryForm(FILE, noneEmpty)).includes("empty in every need</p>"));
  assert.equal(inSwcraft, example.stored.replace(/\n$/, ""));
  assert.ok(inSwcraft.includes("delivered:\n  rev: '2'\n  status: approved\n  type: swreq\n"));
  // id, type and title first, then the need's keys as delivered.
  assert.equal(
    deliveredText({ b: 1, title: "T", id: "X", a: null }),
    "id: X\ntitle: T\nb: 1\na: null",
  );
  // Nothing imported: no example.
  const nothing = variant(first, (copy) => {
    copy.example = null;
  });
  assert.ok(!summaryBody(newSummaryForm(FILE, nothing)).includes("One requirement as an example"));
});

test("the summary page: an answer of none shows the CLI's sentence; a long left-out list names three kinds", () => {
  const none = variant(summary("first-import"), (copy) => {
    copy.answers.asil = {};
    copy.answers.parent = [];
    copy.consequences = [
      { answer: "asil", sentence: "No ASIL: the requirements take no part in the safety checks" },
      {
        answer: "parent",
        sentence: "No parent: there is no chain to the requirements they derive from",
      },
    ];
    copy.emptyFields = [];
    copy.leftOut.types = ["A", "B", "C", "D", "E"].map((code, at) => ({
      code,
      typeNames: at === 0 ? [] : [`Kind ${code}`],
      count: at + 1,
    }));
  });
  const page = summaryBody(newSummaryForm(FILE, none));
  assert.ok(
    page.includes(
      "<h2>ASIL</h2><p>No ASIL: the requirements take no part in the safety checks.</p>",
    ),
  );
  assert.ok(
    page.includes(
      "<span>Parents</span><div>No parent: there is no chain to the requirements they derive from.</div>",
    ),
  );
  assert.equal(leftOutText(none), "1 A, 2 Kind B, 3 Kind C, 2 more kinds, 1 obsolete");
  assert.equal(
    leftOutText(
      variant(none, (copy) => {
        copy.leftOut = { types: [], statuses: [] };
      }),
    ),
    "nothing",
  );
});

test("the summary page: more than six imported kinds list six rows and one for the rest", () => {
  const many = variant(summary("first-import"), (copy) => {
    copy.imported = Array.from({ length: 8 }, (_, at) => ({
      code: `t${at}`,
      typeNames: [`Kind ${at}`],
      count: 10 - at,
    }));
  });
  const page = summaryBody(newSummaryForm(FILE, many));
  assert.ok(text(page).includes("52 requirements will be imported"));
  assert.ok(page.includes("<span>Kind 5 (t5)</span><div>5</div>"));
  assert.ok(!page.includes("Kind 6 (t6)"));
  assert.ok(page.includes("<span>2 more kinds</span><div>7</div>"));
  assert.ok(page.includes(">Import 52 requirements</button>"));
});

test("the delivery: a line when the file names its version, else one required field that disables Import until filled", () => {
  const first = summary("first-import");
  const versionless = variant(first, (copy) => {
    copy.delivery = { version: null, origin: null };
    copy.plan.digest = null;
  });
  const form = newSummaryForm(FILE, versionless);
  const page = summaryBody(form);
  assert.ok(page.includes(`<h2>${VERSION_QUESTION}</h2><input type="text" id="version" value=""`));
  assert.ok(!page.includes("from the file"));
  assert.match(page, /id="import"[^>]* data-needs="version" disabled>/);
  // The page takes a non-blank version alone, and only with the field.
  assert.equal(
    acceptSummaryMessage({ type: "import", version: "  ", token: TOKEN, generation: 0 }, form),
    undefined,
  );
  assert.equal(
    acceptSummaryMessage({ type: "import", version: null, token: TOKEN, generation: 0 }, form),
    undefined,
  );
  assert.deepEqual(
    acceptSummaryMessage({ type: "import", version: "1.1", token: TOKEN, generation: 0 }, form),
    {
      type: "import",
      version: "1.1",
      token: TOKEN,
      generation: 0,
    },
  );
  // A summary run with --baseline keeps the field, filled, and Import offered.
  const typed = newSummaryForm(
    FILE,
    variant(first, (copy) => {
      copy.delivery = { version: "1.1", origin: "baseline" };
    }),
    { baseline: "1.1" },
  );
  assert.match(summaryBody(typed), /id="version" value="1\.1"/);
  assert.match(summaryBody(typed), /id="import"[^>]* data-needs="version">/);
  // While a run is on, everything is disabled and the line says why.
  typed.busy = PREPARING_SUMMARY;
  const busy = summaryBody(typed);
  assert.match(busy, /id="version"[^>]* disabled>/);
  assert.match(busy, /id="import"[^>]* disabled>/);
  assert.ok(busy.includes(`role="status">${PREPARING_SUMMARY}</span>`));
  assert.equal(
    acceptSummaryMessage({ type: "answers", token: TOKEN, generation: 0 }, typed),
    undefined,
  );
});

test("the changes page: the counts, Nothing changes with no Import, the answers' line, and the report with Import and Back", () => {
  const again = summary("re-import");
  const form = newSummaryForm(FILE, again);
  assert.equal(form.page, "changes", "a source that holds requirements");
  assert.equal(nothingChanges(again), true);
  assert.equal(importOffered(form), false);
  const page = changesBody(form);
  assert.ok(page.includes("<h1>New version of needs.json</h1>"));
  assert.ok(page.includes(`<p class="line">${NOTHING_CHANGES}</p>`));
  assert.ok(!page.includes('id="import"'));
  assert.ok(page.includes(">Show changes</button>") && page.includes(">Change answers</button>"));
  assert.equal(
    acceptSummaryMessage({ type: "import", version: null, token: TOKEN, generation: 0 }, form),
    undefined,
  );
  const counted = newSummaryForm(
    FILE,
    variant(again, (copy) => {
      copy.plan.counts = { added: 4, changed: 3, removed: 1, stubsCreated: 0, sourceUpdates: 0 };
      copy.plan.changesNothing = false;
    }),
  );
  const changes = changesBody(counted);
  assert.ok(
    changes.includes('<p class="line"><b>4</b> new, <b>3</b> changed, <b>1</b> removed</p>'),
  );
  assert.match(changes, /id="import"[^>]*>Import<\/button>/);
  const answers = newSummaryForm(
    FILE,
    variant(again, (copy) => {
      copy.answersChange = true;
      copy.plan.changesNothing = false;
    }),
  );
  assert.ok(changesBody(answers).includes(ANSWERS_CHANGE), "zero counts, the answers change");
  assert.match(changesBody(answers), /id="import"/);
  // Show changes: the report as rendered, Import and Back; the plain fallback escapes it.
  counted.page = "report";
  counted.report = { kind: "markdown", html: "<h1>Requirements import</h1>" };
  const report = reportBody(counted);
  assert.ok(
    report.includes('<div id="report" class="markdown">\n<h1>Requirements import</h1>\n</div>'),
  );
  assert.ok(report.includes(">Back</button>") && report.includes(">Import</button>"));
  assert.ok(!report.includes("Show changes"));
  counted.report = { kind: "plain", text: "<b>x</b>" };
  assert.ok(reportBody(counted).includes('<pre id="report">&lt;b&gt;x&lt;/b&gt;</pre>'));
  assert.equal(summaryFormBody(counted), reportBody(counted));
  // The heading names the file the source records when it is another.
  const renamed = newSummaryForm(
    path.join(os.tmpdir(), "needs-v2.json"),
    variant(again, (copy) => {
      copy.source.recordedFile = "needs-v1.json";
    }),
  );
  assert.ok(changesBody(renamed).includes("<h1>New version of needs-v1.json</h1>"));
});

test("a rename with zero counts still changes something: Import offered, the rename and its line on the changes page", () => {
  const rename = summary("rename");
  assert.deepEqual(rename.source.rename, {
    from: "Brake system requirements",
    to: "Brake system requirements 2",
  });
  assert.equal(rename.answersChange, false);
  assert.equal(nothingChanges(rename), false, "the CLI's own verdict: the manifest is rewritten");
  const form = newSummaryForm(FILE, rename);
  assert.equal(form.page, "changes");
  assert.equal(importOffered(form), true);
  const page = changesBody(form);
  assert.ok(!page.includes(NOTHING_CHANGES));
  assert.ok(page.includes(`<p class="dim">${OTHER_CHANGES}</p>`));
  assert.ok(
    text(page).includes(
      "Brake system requirements is recognised by the project Brake system requirements 2 from now on (it was Brake system requirements).",
    ),
  );
  assert.match(page, /id="import"[^>]*>Import<\/button>/);
  assert.ok(
    acceptSummaryMessage({ type: "import", version: null, token: TOKEN, generation: 0 }, form),
  );
  const unrecorded = variant(rename, (copy) => {
    copy.source.rename = { from: null, to: "P" };
  });
  assert.ok(text(changesBody(newSummaryForm(FILE, unrecorded))).includes("(it recorded none)"));
  // The counts alone never decide it: a summary whose plan writes nothing shows Nothing changes.
  const nothing = variant(rename, (copy) => {
    copy.plan.changesNothing = true;
  });
  assert.equal(importOffered(newSummaryForm(FILE, nothing)), false);
});

test("while a run is on, the summary's pages accept no message", () => {
  const frame = { token: TOKEN, generation: 0 };
  for (const busy of [PREPARING_SUMMARY, IMPORTING]) {
    for (const page of ["summary", "changes", "report"] as const) {
      const form = newSummaryForm(FILE, summary("rename"));
      form.page = page;
      form.busy = busy;
      for (const message of [
        { type: "import", version: null },
        { type: "answers" },
        { type: "showChanges" },
        { type: "back" },
      ]) {
        assert.equal(
          acceptSummaryMessage({ ...message, ...frame }, form),
          undefined,
          `${busy} ${page} ${message.type}`,
        );
      }
      form.busy = undefined;
      assert.ok(
        [
          { type: "import", version: null },
          { type: "answers" },
          { type: "showChanges" },
          { type: "back" },
        ].some((message) => acceptSummaryMessage({ ...message, ...frame }, form) !== undefined),
        `${page} accepts a message once the run ends`,
      );
    }
  }
});

test("the summary messages: closed keys, a button the page shows, a plain object", () => {
  const changes = newSummaryForm(FILE, summary("re-import"));
  const accept = (message: unknown, form: SummaryForm = changes) =>
    acceptSummaryMessage(message, form);
  const frame = { token: TOKEN, generation: 2 };
  assert.ok(accept({ type: "showChanges", ...frame }));
  assert.ok(accept({ type: "answers", ...frame }));
  assert.equal(accept({ type: "back", ...frame }), undefined, "Back is the report's");
  assert.equal(accept({ type: "showChanges", extra: 1, ...frame }), undefined);
  assert.equal(accept({ type: "showChanges" }), undefined, "the frame is part of the keys");
  assert.equal(
    accept(Object.assign(Object.create(null), { type: "answers", ...frame })),
    undefined,
  );
  assert.equal(accept(["answers"]), undefined);
  assert.equal(accept({ type: "nope", ...frame }), undefined);
  const first = newSummaryForm(FILE, summary("first-import"));
  assert.equal(
    accept({ type: "showChanges", ...frame }, first),
    undefined,
    "the summary page has none",
  );
  assert.ok(accept({ type: "import", version: null, ...frame }, first));
  assert.equal(
    accept({ type: "import", version: "1", ...frame }, first),
    undefined,
    "no field: null",
  );
  changes.page = "report";
  assert.ok(accept({ type: "back", ...frame }));
  assert.equal(accept({ type: "answers", ...frame }), undefined);
});

test("the done page: drawn from the approved summary — the count, what was left out, the consequences, Link Requirements and Check Model", () => {
  const first = summary("first-import");
  const page = doneBody(first);
  assert.ok(page.includes("<h1>4 requirements imported</h1>"));
  assert.ok(page.includes('<p class="dim">Left out: 1 Test Case, 1 obsolete.</p>'));
  assert.match(page, /class="pri" id="link"[^>]*>Link Requirements<\/button>/);
  assert.match(page, /<button type="button" id="check"[^>]*>Check Model<\/button>/);
  assert.ok(!page.includes(" disabled"));
  assert.match(doneBody(first, true), /id="link"[^>]* disabled>/);
  const none = variant(first, (copy) => {
    copy.consequences = [
      { answer: "document", sentence: "No document: every requirement is in one group" },
    ];
  });
  assert.ok(
    doneBody(none).includes('<p class="line">No document: every requirement is in one group.</p>'),
  );
  const later = variant(summary("re-import"), (copy) => {
    copy.plan.counts.added = 2;
    copy.plan.changesNothing = false;
  });
  assert.ok(doneBody(later).includes("<b>2</b> new, <b>0</b> changed, <b>0</b> removed"));
  const frame = { token: TOKEN, generation: 0 };
  assert.deepEqual(acceptDoneMessage({ type: "link", ...frame }), { type: "link", ...frame });
  assert.ok(acceptDoneMessage({ type: "checkModel", ...frame }));
  assert.equal(acceptDoneMessage({ type: "link", x: 1, ...frame }), undefined);
  assert.equal(acceptDoneMessage({ type: "import", ...frame }), undefined);
  assert.equal(LINK_REQUIREMENTS, "Link Requirements");
});

test("the source's lines: stubs kept, needs left alone, requirements of no file and orphan keys", () => {
  const busy = variant(summary("first-import"), (copy) => {
    copy.source.keptAsStub = 2;
    copy.source.leftOutShared = 1;
    copy.source.takenOver = 3;
    copy.source.withoutSource = 1;
    copy.source.orphanKeys = [{ key: "gone", count: 2 }];
    copy.source.rename = { from: "Old", to: "Brake system requirements" };
  });
  const shown = text(summaryBody(newSummaryForm(FILE, busy)));
  for (const line of [
    "2 requirements the file removes stay as a stub, because a requirement names them.",
    "1 need left out shares an id with a requirement of another file and is left alone.",
    "3 requirements that came from no file become this file's.",
    "1 requirement that came from no file is not in this file and stays as it is.",
    "2 requirements name the source gone, which the project does not hold.",
    "Brake system requirements, its project renamed from Old to Brake system requirements",
  ]) {
    assert.ok(shown.includes(line), line);
  }
  assert.ok(
    text(
      changesBody(
        newSummaryForm(
          FILE,
          variant(busy, (copy) => {
            copy.source.heldRequirements = 4;
          }),
        ),
      ),
    ).includes("3 requirements that came from no file become this file's."),
  );
});

// --- The file's values are untrusted ---------------------------------------------------

const HOSTILE = '</script><img src=x onerror="alert(1)">';

test("a hostile type, field, value, spelling and example are escaped wherever the pages place them", () => {
  const hostile = variant(summary("first-import"), (copy) => {
    copy.imported.push({ code: HOSTILE, typeNames: [HOSTILE], count: 1 });
    copy.leftOut.statuses.push({ value: HOSTILE, count: 1 });
    copy.asil.levels.push({
      level: "D",
      count: 1,
      spellings: [{ field: HOSTILE, value: HOSTILE, count: 1 }],
    });
    copy.emptyFields.push({ answer: "document", code: HOSTILE, count: 1 });
    copy.answers.document = [HOSTILE];
    copy.answers.status = { [HOSTILE]: { [HOSTILE]: "removes" } };
    copy.kept.push(HOSTILE);
    copy.notKept = { names: [HOSTILE], count: 1 };
    copy.source.key = HOSTILE;
    copy.source.recordedFile = HOSTILE;
    copy.source.rename = { from: HOSTILE, to: HOSTILE };
    copy.delivery = { version: HOSTILE, origin: "file" };
    copy.consequences = [{ answer: "parent", sentence: HOSTILE }];
    if (copy.example !== null) {
      copy.example.delivered[HOSTILE] = HOSTILE;
      copy.example.stored = HOSTILE;
    }
  });
  const form = newSummaryForm(path.join(os.tmpdir(), `${HOSTILE}.json`), hostile);
  form.refusal = HOSTILE;
  const pages = [
    summaryBody(form),
    changesBody(form),
    doneBody(hostile),
    workingBody(form.file, HOSTILE),
  ];
  form.version = HOSTILE;
  form.summary = variant(hostile, (copy) => {
    copy.delivery = { version: null, origin: null };
  });
  pages.push(summaryBody(form));
  pages.push(
    requirementsFormPage({
      nonce: "abc123",
      title: HOSTILE,
      body: pages[0],
      generation: 0,
      token: TOKEN,
      style: SUMMARY_STYLE,
    }),
  );
  for (const page of pages) {
    assert.ok(!page.includes("<img"), "no tag of the file's");
    assert.ok(!page.includes('onerror="'), "no attribute of the file's");
    assert.ok(page.includes(escapeHtml(HOSTILE)), "the value is shown, escaped");
  }
  assert.equal(pages[5].split("</script>").length - 1, 1, "the page's one script is its own");
});

test("the page module imports no file system module and no vscode", () => {
  const source = withoutCommentLines(readSource("src/importSummaryPage.ts"));
  assert.ok(source.includes('from "./reviewCore"'), "the import declarations are read");
  assert.doesNotMatch(source, /from "(node:)?fs(\/[^"]*)?"/);
  assert.doesNotMatch(source, /from "vscode"/);
});

// --- The delivery field in the form's script --------------------------------------------

/** The form's script run in the stand-in page over *body*: its posts and its renders. */
function runFormScript(body: string) {
  const document = new PageDocument();
  const root = new PageElement(document, "div");
  root.id = "root";
  root.parentElement = document.body;
  document.body.childNodes.push(root);
  root.innerHTML = body;
  const posted: Record<string, unknown>[] = [];
  const listeners: ((event: { data: unknown }) => void)[] = [];
  const window = {
    addEventListener: (type: string, listener: (event: { data: unknown }) => void) => {
      if (type === "message") listeners.push(listener);
    },
  };
  const acquireVsCodeApi = () => ({
    postMessage: (message: Record<string, unknown>) => posted.push(message),
  });
  new Function("acquireVsCodeApi", "document", "window", requirementsFormScript(TOKEN, 0))(
    acquireVsCodeApi,
    document,
    window,
  );
  const byId = (id: string) => {
    const found = document.getElementById(id);
    assert.ok(found !== null, `#${id}`);
    return found;
  };
  return {
    document,
    posted,
    byId,
    render: (next: string, generation: number) => {
      for (const listener of listeners)
        listener({ data: { type: "render", generation, body: next } });
    },
    type: (element: PageElement, typed: string) => {
      element.value = typed;
      document.fire("input", element);
    },
  };
}

test("the script: Import posts the delivery field's text, enabled only while it is filled, the text kept across a render", () => {
  const versionless = variant(summary("first-import"), (copy) => {
    copy.delivery = { version: null, origin: null };
    copy.plan.digest = null;
  });
  const form = newSummaryForm(FILE, versionless);
  const page = runFormScript(summaryBody(form));
  assert.equal(page.byId("import").disabled, true);
  page.byId("import").click();
  assert.deepEqual(page.posted, [], "a disabled Import posts nothing");
  page.type(page.byId("version"), "  ");
  assert.equal(page.byId("import").disabled, true, "blank is no version");
  page.type(page.byId("version"), "1.1");
  assert.equal(page.byId("import").disabled, false);
  // A render keeps what was typed, and the button follows it.
  page.render(summaryBody(form), 1);
  assert.equal(page.byId("version").value, "1.1");
  assert.equal(page.byId("import").disabled, false);
  page.byId("import").click();
  assert.deepEqual(page.posted, [{ type: "import", version: "1.1", token: TOKEN, generation: 1 }]);
  // Without the field, Import posts null; Change answers posts its type alone.
  const plain = runFormScript(summaryBody(newSummaryForm(FILE, summary("first-import"))));
  plain.byId("import").click();
  plain.byId("answers").click();
  assert.deepEqual(plain.posted, [
    { type: "import", version: null, token: TOKEN, generation: 0 },
    { type: "answers", token: TOKEN, generation: 0 },
  ]);
});
