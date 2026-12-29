// The requirements import's form pages (importQuestionsPage.ts): the questions page and the
// source page rendered from the committed survey vectors (src/fixtures/requirements-import/,
// held to fresh CLI runs by packages/tools/tests/test_requirements_import_panel_fixtures.py), the
// draft each control sends, the messages the page may post, the escaping of the file's values,
// and the page's script in the Link Requirements tab's stand-in page. The host that runs the
// survey is importTabCore.test.ts'.

import assert from "node:assert/strict";
import * as fs from "node:fs";
import * as os from "node:os";
import * as path from "node:path";
import { test } from "node:test";

import { parseRequirementsSurvey, type RequirementsSurvey } from "./commandCore";
import {
  ANOTHER_FILE,
  acceptQuestionsMessage,
  applyQuestionsMessage,
  CHECKING_ANSWERS,
  CONTEXT_NOTE,
  canShowSummary,
  clashLine,
  deriveDraft,
  draftInput,
  fieldInNoNeedLine,
  IN_NO_NEED,
  levelLabel,
  NO_SUCH_FIELD,
  NOTHING_FOUND,
  NOTHING_WRITTEN_YET,
  newQuestionsForm,
  QUESTION_TEXTS,
  type QuestionsForm,
  type QuestionsMessage,
  questionsBody,
  REQUIREMENTS_FORM_STYLE,
  requirementsFormBody,
  requirementsFormPage,
  requirementsFormScript,
  SETTLED_NOTE,
  SOURCE_NAME_LABEL,
  shownValue,
  sourceAnswered,
  sourceBody,
  summaryLine,
  valueRows,
} from "./importQuestionsPage";
import { PageDocument, PageElement, sameElement } from "./linkingTestSupport";
import { escapeHtml } from "./reviewCore";
import { PROJECT_ROOT, readSource, withoutCommentLines } from "./testSupport";

const FIXTURES = path.join(PROJECT_ROOT, "src", "fixtures", "requirements-import", "questions");
const FILE = path.resolve(os.tmpdir(), "needs.json");
const TOKEN = "0123456789abcdef0123456789abcdef"; // gitleaks:allow -- a made-up hex test vector, not a secret

/** The committed survey *name* (`first-import`, `drafted`, `new-value`, `second-file`), parsed. */
function survey(name: string): RequirementsSurvey {
  return parseRequirementsSurvey(
    fs.readFileSync(path.join(FIXTURES, `${name}.json`), { encoding: "utf8" }),
  );
}

/** A copy of *base* that *change* edits: a survey of a case no committed vector draws. */
function variant(base: RequirementsSurvey, change: (copy: RequirementsSurvey) => void) {
  const copy = structuredClone(base);
  change(copy);
  return copy;
}

/** The first-import survey once the ASIL field `safety` is drafted and two of its values are open. */
function asilSurvey(): RequirementsSurvey {
  return variant(survey("first-import"), (copy) => {
    copy.answers.asil = { answer: { safety: {} }, origin: "draft" };
    copy.openQuestions = copy.openQuestions.filter((question) => question.topic !== "asil");
    copy.openQuestions.push({
      topic: "asil",
      reason: "new value",
      field: "safety",
      values: [
        { value: "SAFETY_ASIL_B", count: 2 },
        { value: "SAFETY_NONE", count: 1 },
      ],
    });
  });
}

/** *body* with the escaped spelling of *text*, as the page writes a value of the file. */
function shows(body: string, text: string, what = text): void {
  assert.ok(body.includes(escapeHtml(text)), `the page shows ${what}`);
}

/** The pick of *row* of *question*, as the page posts it (the frame `ImportTabs` checks included). */
function pick(question: string, row: number, on = true): Record<string, unknown> {
  return { type: "pick", question, row, on, token: TOKEN, generation: 0 };
}

/** Apply *message* to *form* as the host does: accepted first, else the test fails. */
function apply(form: QuestionsForm, message: Record<string, unknown>): void {
  const accepted = acceptQuestionsMessage(message, form);
  assert.ok(accepted !== undefined, `accepted: ${JSON.stringify(message)}`);
  applyQuestionsMessage(form, accepted);
}

function fieldRow(form: QuestionsForm, name: string): number {
  const at = form.survey.fields.findIndex((field) => field.key === name);
  assert.ok(at >= 0, `the survey lists ${name}`);
  return at;
}

// --- The questions page ----------------------------------------------------------------

test("the first-import survey renders every type, field, status value and choice, with the settled note", () => {
  const first = survey("first-import");
  const form = newQuestionsForm(FILE, first);
  assert.equal(form.page, "questions");
  assert.equal(form.scope, "first");
  const body = questionsBody(form);
  assert.ok(body.includes("<h1>First import of needs.json</h1>"));
  assert.ok(body.includes("SWCraft asks this once. The next files are read the same way."));
  for (const text of Object.values(QUESTION_TEXTS)) {
    assert.ok(body.includes(`<h2>${text}</h2>`), text);
  }
  for (const type of first.types) {
    shows(body, type.name);
    shows(body, `${type.typeNames.join(" / ")}, ${type.count}, for example: ${type.example}`);
  }
  for (const field of first.fields) {
    shows(body, field.key);
    shows(body, `for example: ${shownValue(field.example)}`);
  }
  // The status field is settled by name: ticked, its note beside it, its values asked.
  assert.ok(body.includes(`<p class="eg">${SETTLED_NOTE}</p>`));
  const statusValues = first.openQuestions.find((question) => question.topic === "status");
  for (const entry of statusValues?.values ?? []) {
    assert.ok(body.includes(`<b>${escapeHtml(String(entry.value))}</b>`), String(entry.value));
  }
  assert.ok(body.includes("Which of its values mean: leave out?"));
  for (const choice of first.contextQuestion.choices) {
    assert.ok(body.includes(`id="r-context-${first.contextQuestion.choices.indexOf(choice)}"`));
  }
  assert.ok(body.includes(CONTEXT_NOTE));
  // Five open questions; Show summary waits.
  assert.equal(summaryLine(form), "5 questions left");
  assert.match(
    body,
    /<button type="button" class="pri" id="go"[^>]* disabled>Show summary<\/button>/,
  );
  // The four field questions show the one list, in the same order.
  const order = (list: string) =>
    [...body.matchAll(new RegExp(`id="r-${list}-(\\d+)"`, "g"))].map((match) => match[1]);
  assert.deepEqual(order("asil"), order("parent"));
  assert.deepEqual(order("parent"), order("document"));
  assert.deepEqual(order("document"), order("status"));
  assert.equal(order("asil").length, first.fields.length);
});

test("each field question's There is no such field shows the survey's consequence sentence", () => {
  const first = survey("first-import");
  for (const topic of ["asil", "parent", "document", "status"] as const) {
    const form = newQuestionsForm(FILE, first);
    apply(form, pick(topic, -1));
    const body = questionsBody(form);
    const sentence = first.consequences.find((each) => each.answer === topic)?.sentence;
    assert.ok(sentence !== undefined);
    assert.ok(body.includes(`<p class="eg">${escapeHtml(sentence)}.</p>`), topic);
    assert.ok(body.includes(`id="b-${topic}"`));
    assert.match(body, new RegExp(`id="b-${topic}"[^>]*>${NO_SUCH_FIELD}</button>`));
  }
});

test("an ASIL field's values each get a select of the survey's levels; a clash and a field in no need get their lines", () => {
  const form = newQuestionsForm(FILE, asilSurvey());
  const body = questionsBody(form);
  assert.ok(body.includes("What do these values mean?"));
  assert.ok(body.includes('<code>SAFETY_ASIL_B</code><span class="n">2 times</span>'));
  assert.ok(body.includes('<code>SAFETY_NONE</code><span class="n">1 time</span>'));
  for (const level of form.survey.levels) {
    assert.ok(body.includes(`>${escapeHtml(levelLabel(level))}</option>`), level);
  }
  assert.equal(levelLabel("B"), "ASIL B");
  assert.equal(levelLabel("QM(B)"), "QM(B)");
  assert.equal(levelLabel("B(C)"), "ASIL B(C)");
  assert.equal(levelLabel("not set"), "No level");
  // A value spelled as a level (the file's B(C)) is settled and asks nothing.
  assert.ok(!body.includes("<code>B(C)</code>"));

  const clash = {
    answer: "document" as const,
    count: 2,
    firstIds: ["SW_001", "SW_002"],
    first: {
      need: "SW_001",
      fields: [
        { field: "docname", value: "index" },
        { field: "rev", value: "2" },
      ],
    },
  };
  const clashed = variant(survey("first-import"), (copy) => {
    copy.clashes = [clash];
    copy.openQuestions.push({
      topic: "parent",
      reason: "field in no need",
      field: "parents",
      values: [],
    });
  });
  const lines = questionsBody(newQuestionsForm(FILE, clashed));
  assert.equal(
    clashLine(clash),
    "Two different documents in 2 requirements, for example SW_001: index (docname) and 2 (rev). Keep one of the fields.",
  );
  assert.ok(lines.includes(`<p class="bad">${escapeHtml(clashLine(clash))}</p>`));
  assert.ok(lines.includes(`<p class="bad">${escapeHtml(fieldInNoNeedLine("parents"))}</p>`));
  assert.equal(summaryLine(newQuestionsForm(FILE, clashed)), "7 questions left");
});

test("the open-only page of a later delivery asks the one new value and nothing else", () => {
  const form = newQuestionsForm(FILE, survey("new-value"));
  assert.equal(form.scope, "open");
  assert.deepEqual(form.shown, [{ topic: "status", values: true }]);
  const body = questionsBody(form);
  assert.ok(body.includes("<h1>New version of needs.json</h1>"));
  assert.ok(body.includes("One value is new. Everything else is read as before."));
  assert.ok(body.includes("<h2>Which of the new status values mean: leave out?</h2>"));
  assert.ok(!body.includes(QUESTION_TEXTS.types));
  assert.ok(!body.includes(QUESTION_TEXTS.context));
  // The heading names the file the source last read, as the changes page does, not the file picked.
  const recorded = variant(survey("new-value"), (copy) => {
    copy.source.known[0].file = "brake-needs.json";
  });
  assert.ok(
    questionsBody(newQuestionsForm(FILE, recorded)).includes(
      "<h1>New version of brake-needs.json</h1>",
    ),
  );
  // Only the new value is a row; the stored ones are not asked again.
  const rows = [...body.matchAll(/<label class="it"><input[^>]*><b>([^<]*)<\/b>/g)].map(
    (match) => match[1],
  );
  assert.deepEqual(rows, ["open"]);
  // The status answer in effect is taken whole, the new value kept unless ticked.
  assert.deepEqual(deriveDraft(form).status, {
    status: { approved: "kept", obsolete: "removes", open: "kept" },
  });
  // A question the page does not show takes no message.
  assert.equal(acceptQuestionsMessage(pick("types", 0), form), undefined);
  assert.equal(acceptQuestionsMessage(pick("status", 0), form), undefined);
});

test("Show summary waits for the newest draft's survey, a refusal and an open question", () => {
  const form = newQuestionsForm(FILE, survey("drafted"));
  assert.equal(summaryLine(form), NOTHING_WRITTEN_YET);
  assert.ok(canShowSummary(form));
  form.revision = 1;
  assert.equal(summaryLine(form), CHECKING_ANSWERS);
  assert.ok(!canShowSummary(form));
  form.answered = 1;
  form.refusal = "Error: the draft cannot be used";
  assert.ok(!canShowSummary(form));
  assert.ok(
    questionsBody(form).includes('<p class="bad" role="alert">Error: the draft cannot be used</p>'),
  );
  assert.equal(applyQuestionsMessage(form, { type: "summary" }), "none");
  form.refusal = undefined;
  assert.equal(applyQuestionsMessage(form, { type: "summary" }), "summary");
});

test("a chosen field no need holds any more gets a ticked row of its own after the list, and unticking it drops it", () => {
  const renamed = variant(survey("drafted"), (copy) => {
    copy.answers.parent = { answer: ["derives"], origin: "stored" };
    copy.answers.context = { answer: ["rev", "gone"], origin: "stored" };
    copy.openQuestions.push({
      topic: "parent",
      reason: "field in no need",
      field: "derives",
      values: [],
    });
  });
  const listed = renamed.fields.length;
  // All six, as Change answers shows them: the open-only page shows the parent question alone.
  const form = newQuestionsForm(FILE, renamed, { all: true });
  const body = questionsBody(form);
  assert.ok(body.includes(`id="r-parent-${listed}"`), "the field beyond the list has a row");
  assert.ok(body.includes(IN_NO_NEED));
  assert.ok(body.includes(`id="r-context-${renamed.contextQuestion.choices.length}"`));
  // Ticking the renamed field keeps the old one; unticking the old one's row drops it.
  apply(form, pick("parent", fieldRow(form, "parent")));
  assert.deepEqual(deriveDraft(form).parent, ["parent", "derives"]);
  apply(form, pick("parent", listed, false));
  assert.deepEqual(deriveDraft(form).parent, ["parent"]);
  assert.ok(!questionsBody(form).includes(`id="r-parent-${listed}"`), "the row goes with it");
  assert.equal(
    acceptQuestionsMessage(pick("parent", listed), form),
    undefined,
    "no row past the list once nothing is beyond it",
  );
  // The sixth question likewise.
  apply(form, pick("context", renamed.contextQuestion.choices.length, false));
  assert.deepEqual(deriveDraft(form).context, ["rev"]);
});

test("unticking a field settled by name leaves its question open on the page, though the CLI would settle it again", () => {
  const settled = variant(survey("drafted"), (copy) => {
    copy.answers.asil = { answer: { safety: {} }, origin: "settled by name" };
  });
  const form = newQuestionsForm(FILE, settled);
  assert.ok(canShowSummary(form));
  apply(form, pick("asil", fieldRow(form, "safety"), false));
  assert.equal(deriveDraft(form).asil, null, "the draft holds no answer");
  // The survey of that draft settles asil by name again and asks nothing, yet the page shows
  // Choose…: the form counts the question as left.
  form.answered = form.revision;
  assert.equal(summaryLine(form), "1 question left");
  assert.ok(!canShowSummary(form));
  assert.equal(applyQuestionsMessage(form, { type: "summary" }), "none");
  apply(form, pick("asil", -1));
  assert.equal(summaryLine(form), NOTHING_WRITTEN_YET);
  assert.ok(canShowSummary(form));
  apply(form, pick("asil", -1, false));
  apply(form, pick("asil", fieldRow(form, "safety")));
  assert.ok(canShowSummary(form), "the field chosen again");
});

// --- The draft --------------------------------------------------------------------------

test("the draft of each control: types whole, fields in the survey's order, none as [] or {}, nothing as null", () => {
  const form = newQuestionsForm(FILE, survey("first-import"));
  // Nothing touched: the settled status field is taken as answered, every value kept.
  assert.deepEqual(deriveDraft(form), {
    status: { status: { approved: "kept", open: "kept", obsolete: "kept", passed: "kept" } },
  });
  apply(form, pick("types", 1));
  assert.deepEqual(deriveDraft(form).types, {
    swreq: "not imported",
    sysreq: "requirement",
    test: "not imported",
  });
  apply(form, pick("types", 1, false));
  assert.deepEqual(deriveDraft(form).types, {
    swreq: "not imported",
    sysreq: "not imported",
    test: "not imported",
  });
  apply(form, pick("parent", fieldRow(form, "rev")));
  apply(form, pick("parent", fieldRow(form, "parent")));
  assert.deepEqual(deriveDraft(form).parent, ["parent", "rev"], "the survey's order");
  apply(form, pick("parent", fieldRow(form, "rev"), false));
  apply(form, pick("parent", fieldRow(form, "parent"), false));
  assert.equal(deriveDraft(form).parent, null, "nothing ticked is the answer not given");
  apply(form, pick("document", -1));
  assert.deepEqual(deriveDraft(form).document, []);
  // There is no such field excludes the other rows; a field ticked then takes it back.
  apply(form, pick("document", fieldRow(form, "docname")));
  assert.deepEqual(deriveDraft(form).document, ["docname"]);
  apply(form, pick("asil", -1));
  assert.deepEqual(deriveDraft(form).asil, {});
  apply(form, pick("status", -1));
  assert.deepEqual(deriveDraft(form).status, {});
  apply(form, pick("status", -1, false));
  assert.equal(deriveDraft(form).status, null);
  apply(form, pick("status", fieldRow(form, "status")));
  const status = fieldRow(form, "status");
  const obsolete = valueRows(form, "status", "status").findIndex((row) => row.value === "obsolete");
  apply(form, {
    type: "leaveOut",
    field: status,
    row: obsolete,
    on: true,
    token: TOKEN,
    generation: 0,
  });
  assert.deepEqual(deriveDraft(form).status, {
    status: { approved: "kept", open: "kept", obsolete: "removes", passed: "kept" },
  });
  // The context: the order chosen; none chosen is [].
  const choices = form.survey.contextQuestion.choices;
  apply(form, pick("context", choices.indexOf("reviewer")));
  apply(form, pick("context", choices.indexOf("rev")));
  assert.deepEqual(deriveDraft(form).context, ["reviewer", "rev"]);
  apply(form, pick("context", choices.indexOf("reviewer"), false));
  apply(form, pick("context", choices.indexOf("rev"), false));
  assert.deepEqual(deriveDraft(form).context, []);
  // The keys come in the block's order, whatever order they were touched in.
  assert.deepEqual(Object.keys(deriveDraft(form)), [
    "types",
    "asil",
    "parent",
    "document",
    "status",
    "context",
  ]);
  assert.equal(draftInput({}), undefined);
  assert.equal(draftInput({ parent: [] }), '{"parent":[]}');
});

test("the ASIL draft: each value's level, No level as not set, Choose… again taking it back", () => {
  const form = newQuestionsForm(FILE, asilSurvey());
  const safety = fieldRow(form, "safety");
  const level = (row: number, at: number) =>
    apply(form, { type: "level", field: safety, row, level: at, token: TOKEN, generation: 0 });
  const rows = valueRows(form, "asil", "safety").map((row) => row.value);
  assert.deepEqual(rows, ["SAFETY_ASIL_B", "SAFETY_NONE"]);
  level(0, form.survey.levels.indexOf("B"));
  level(1, form.survey.levels.indexOf("not set"));
  assert.deepEqual(deriveDraft(form).asil, {
    safety: { SAFETY_ASIL_B: "B", SAFETY_NONE: "not set" },
  });
  level(1, -1);
  assert.deepEqual(deriveDraft(form).asil, { safety: { SAFETY_ASIL_B: "B" } });
  // The select shows the level chosen.
  assert.match(questionsBody(form), /<option value="\d+" selected>ASIL B<\/option>/);
});

test("a draft kept from before is taken back as the person's choices, and derives to itself", () => {
  const drafted = survey("drafted");
  const draft = {
    types: { swreq: "requirement", sysreq: "requirement", test: "not imported" },
    asil: { safety: {} },
    parent: ["parent"],
    document: [],
    status: { status: { approved: "kept", open: "kept", obsolete: "removes" } },
    context: ["rev", "reviewer"],
  };
  const form = newQuestionsForm(FILE, drafted, { draft });
  assert.deepEqual(deriveDraft(form), draft);
  assert.equal(form.scope, "first");
  const all = newQuestionsForm(FILE, drafted, { all: true, draft });
  assert.ok(questionsBody(all).includes("<h1>Answers for needs.json</h1>"));
});

// --- The messages ---------------------------------------------------------------------

test("acceptQuestionsMessage: closed keys, a row inside the survey, the page that offers it", () => {
  const form = newQuestionsForm(FILE, survey("first-import"));
  const ok: Record<string, unknown>[] = [
    pick("types", 0),
    pick("types", form.survey.types.length - 1, false),
    pick("asil", -1),
    pick("status", form.survey.fields.length - 1),
    pick("context", form.survey.contextQuestion.choices.length - 1),
    {
      type: "leaveOut",
      field: fieldRow(form, "status"),
      row: 0,
      on: true,
      token: TOKEN,
      generation: 0,
    },
    { type: "summary", token: TOKEN, generation: 0 },
  ];
  for (const message of ok) {
    assert.ok(acceptQuestionsMessage(message, form) !== undefined, JSON.stringify(message));
  }
  const refused: unknown[] = [
    undefined,
    null,
    "summary",
    [pick("types", 0)],
    Object.assign(Object.create(null), pick("types", 0)),
    { type: "pick", question: "types", row: 0, on: true, token: TOKEN },
    { ...pick("types", 0), extra: 1 },
    pick("types", form.survey.types.length),
    pick("types", -1),
    pick("types", 0.5),
    { ...pick("types", 0), row: "0" },
    { ...pick("types", 0), on: "yes" },
    pick("context", form.survey.contextQuestion.choices.length),
    pick("context", -1),
    pick("parent", -2),
    pick("parent", form.survey.fields.length),
    pick("source", 0),
    pick("toString", 0),
    {
      type: "leaveOut",
      field: fieldRow(form, "rev"),
      row: 0,
      on: true,
      token: TOKEN,
      generation: 0,
    },
    {
      type: "leaveOut",
      field: fieldRow(form, "status"),
      row: 99,
      on: true,
      token: TOKEN,
      generation: 0,
    },
    {
      type: "level",
      field: fieldRow(form, "safety"),
      row: 0,
      level: 0,
      token: TOKEN,
      generation: 0,
    },
    { type: "summary", token: TOKEN, generation: 0, on: true },
    { type: "asSource", known: 0, token: TOKEN, generation: 0 },
    { type: "newSource", name: "X", token: TOKEN, generation: 0 },
    { type: "constructor", token: TOKEN, generation: 0 },
  ];
  for (const message of refused) {
    assert.equal(acceptQuestionsMessage(message, form), undefined, JSON.stringify(message));
  }
  const asil = newQuestionsForm(FILE, asilSurvey());
  const safety = fieldRow(asil, "safety");
  const level = (row: number, at: number) => ({
    type: "level",
    field: safety,
    row,
    level: at,
    token: TOKEN,
    generation: 0,
  });
  assert.ok(acceptQuestionsMessage(level(1, -1), asil) !== undefined);
  assert.ok(acceptQuestionsMessage(level(0, asil.survey.levels.length - 1), asil) !== undefined);
  assert.equal(acceptQuestionsMessage(level(0, asil.survey.levels.length), asil), undefined);
  assert.equal(acceptQuestionsMessage(level(0, -2), asil), undefined);
  assert.equal(acceptQuestionsMessage(level(2, 0), asil), undefined);
});

// --- The source page -------------------------------------------------------------------

test("the source page: the file is new, the known source's requirements, both choices; the name field only where needed", () => {
  const second = survey("second-file");
  const form = newQuestionsForm(FILE, second);
  assert.equal(form.page, "source");
  const body = sourceBody(form);
  assert.equal(requirementsFormBody(form), body);
  assert.ok(body.includes("<h1>needs.json is new to SWCraft</h1>"));
  assert.ok(body.includes("This project already has 2 requirements from steering.json."));
  assert.ok(
    body.includes(
      `<b>${ANOTHER_FILE}</b><span>The 2 requirements stay. SWCraft asks its questions for this file once.</span>`,
    ),
  );
  assert.ok(body.includes("<b>A new version of steering.json</b>"));
  assert.ok(
    body.includes("What is no longer in it is removed. You see the changes before the import."),
  );
  // The file's project is free and is the name offered: no name field.
  assert.ok(!body.includes(SOURCE_NAME_LABEL));
  const frame = { token: TOKEN, generation: 0 };
  assert.ok(
    acceptQuestionsMessage({ type: "newSource", name: null, ...frame }, form) !== undefined,
  );
  assert.equal(acceptQuestionsMessage({ type: "newSource", name: "X", ...frame }, form), undefined);
  assert.ok(acceptQuestionsMessage({ type: "asSource", known: 0, ...frame }, form) !== undefined);
  assert.equal(acceptQuestionsMessage({ type: "asSource", known: 1, ...frame }, form), undefined);
  assert.equal(acceptQuestionsMessage(pick("types", 0), form), undefined);
  form.sourceBusy = true;
  assert.equal(acceptQuestionsMessage({ type: "asSource", known: 0, ...frame }, form), undefined);
  assert.match(sourceBody(form), /id="k-0"[^>]* disabled>/);

  for (const change of [
    (copy: RequirementsSurvey) => {
      copy.source.project = null;
      copy.source.proposedName = "needs";
    },
    (copy: RequirementsSurvey) => {
      copy.source.known[0].project = copy.source.project;
    },
    (copy: RequirementsSurvey) => {
      copy.source.proposedName = "Brake system requirements-2";
    },
  ]) {
    const named = newQuestionsForm(FILE, variant(second, change));
    const page = sourceBody(named);
    assert.ok(page.includes(SOURCE_NAME_LABEL));
    assert.ok(page.includes(`id="name" value="${escapeHtml(named.survey.source.proposedName)}"`));
    assert.ok(
      acceptQuestionsMessage({ type: "newSource", name: "B", ...frame }, named) !== undefined,
    );
    assert.equal(
      acceptQuestionsMessage({ type: "newSource", name: null, ...frame }, named),
      undefined,
    );
  }
});

test("answering the source page drops what the survey before it gave: a new version is read through its source's answers", () => {
  // Before the answer the file's own `status` field is settled by name and its values are new.
  const form = newQuestionsForm(FILE, survey("second-file"));
  assert.equal(form.page, "source");
  assert.ok(form.edits.fields.has("status"));
  // As a new version of the known source, the source's stored `state` field is in no need of it.
  const known = form.survey.source.known[0].key;
  const after = variant(survey("second-file"), (copy) => {
    copy.answers.status = { answer: { state: { approved: "kept" } }, origin: "stored" };
    copy.openQuestions = [
      ...copy.openQuestions.filter((q) => q.topic !== "source" && q.topic !== "status"),
      { topic: "status", reason: "field in no need", field: "state", values: [] },
    ];
  });
  sourceAnswered(form, after, { kind: "new version", key: known }, false);
  // The stored answer is not replaced by the file's own field the earlier survey settled.
  assert.ok(!Object.keys(deriveDraft(form).status ?? {}).includes("status"));
  const body = questionsBody(form);
  assert.ok(body.includes(`<h2>${QUESTION_TEXTS.status}</h2>`));
  assert.ok(body.includes(fieldInNoNeedLine("state")));
  assert.ok(!body.includes("Which of the new status values mean: leave out?"));
});

// --- The file's values are untrusted ---------------------------------------------------

const HOSTILE = '</script><img src=x onerror="alert(1)">';

test("a hostile field name, type, value and project are escaped wherever the pages place them", () => {
  const hostile = variant(survey("first-import"), (copy) => {
    copy.types.push({ name: HOSTILE, count: 1, example: HOSTILE, typeNames: [HOSTILE] });
    copy.fields.push({ key: HOSTILE, filled: 1, example: HOSTILE });
    copy.fields.push({ key: "constructor", filled: 1, example: "x" });
    copy.contextQuestion.choices.push(HOSTILE);
    copy.keys.push({
      key: HOSTILE,
      held: 1,
      filled: 1,
      example: HOSTILE,
      linkField: false,
      fate: "not kept",
      distinctValues: 1,
      values: [{ value: HOSTILE, count: 1 }],
    });
    copy.answers.status = { answer: { [HOSTILE]: {}, constructor: {} }, origin: "draft" };
    copy.answers.asil = { answer: { [HOSTILE]: {} }, origin: "draft" };
    copy.openQuestions.push({
      topic: "asil",
      reason: "new value",
      field: HOSTILE,
      values: [{ value: HOSTILE, count: 1 }],
    });
    copy.clashes.push({
      answer: "document",
      count: 1,
      firstIds: [HOSTILE],
      first: {
        need: HOSTILE,
        fields: [
          { field: HOSTILE, value: HOSTILE },
          { field: "x", value: HOSTILE },
        ],
      },
    });
    copy.consequences = copy.consequences.map((each) => ({ ...each, sentence: HOSTILE }));
    copy.source.project = HOSTILE;
    copy.source.proposedName = HOSTILE;
    copy.source.known.push({
      key: HOSTILE,
      project: HOSTILE,
      file: HOSTILE,
      heldRequirements: 1,
      sharedIds: 0,
    });
  });
  const form = newQuestionsForm(path.join(os.tmpdir(), `${HOSTILE}.json`), hostile);
  form.edits.fields.set("parent", { none: true, fields: [] });
  form.edits.fields.set("status", { none: false, fields: [HOSTILE, "constructor"] });
  const pages = [questionsBody(form)];
  form.page = "source";
  pages.push(sourceBody(form));
  pages.push(
    requirementsFormPage({
      nonce: "abc123",
      title: HOSTILE,
      body: pages[0],
      generation: 0,
      token: TOKEN,
    }),
  );
  for (const page of pages) {
    assert.ok(!page.includes("<img"), "no tag of the file's");
    assert.ok(!page.includes('onerror="'), "no attribute of the file's");
    assert.ok(page.includes(escapeHtml(HOSTILE)), "the value is shown, escaped");
  }
  // The page's one script is its own: the file's `</script>` never closes it.
  assert.equal(pages[2].split("</script>").length - 1, 1);
  // A field called `constructor` is one more field of the draft.
  form.page = "questions";
  const status = deriveDraft(form).status ?? {};
  assert.ok(Object.hasOwn(status, "constructor"));
});

test("a value row's code is the mock-up's plain monospace, not the webview's code box, and its count column fits a field's name", () => {
  // VS Code's webview gives every `code` a background, padding and a font variable it leaves unset.
  const rule = /\.v code\{([^}]*)\}/.exec(REQUIREMENTS_FORM_STYLE)?.[1] ?? "";
  assert.match(rule, /font-family:var\(--vscode-editor-font-family\),monospace/);
  assert.match(rule, /background:none/);
  assert.match(rule, /padding:0/);
  // The mock-up's 100 px count column; with several fields the count names its field, so every row
  // of the question takes the wider column and the selects stay in one line.
  assert.match(
    REQUIREMENTS_FORM_STYLE,
    /\.v\{display:grid;grid-template-columns:minmax\(0,220px\) 100px minmax\(0,1fr\)/,
  );
  assert.match(
    REQUIREMENTS_FORM_STYLE,
    /\.v\.wide\{grid-template-columns:minmax\(0,220px\) 180px minmax\(0,1fr\)\}/,
  );
  // A narrow tab stacks every row, the wide ones too.
  assert.match(
    REQUIREMENTS_FORM_STYLE,
    /@media\(max-width:760px\)\{[^@]*\.v,\.v\.wide\{grid-template-columns:minmax\(0,1fr\)\}/,
  );
  const one = questionsBody(newQuestionsForm(FILE, asilSurvey()));
  assert.ok(one.includes('<div class="v"><code>'));
  assert.ok(!one.includes('class="v wide"'));
  const two = variant(asilSurvey(), (copy) => {
    copy.answers.asil = { answer: { safety: {}, rev: {} }, origin: "draft" };
  });
  const both = questionsBody(newQuestionsForm(FILE, two));
  assert.ok(both.includes('<div class="v wide"><code>'));
  assert.ok(!both.includes('<div class="v"><code>'));
});

test("the page module imports no file system module and no vscode", () => {
  const source = withoutCommentLines(readSource("src/importQuestionsPage.ts"));
  assert.ok(source.includes('from "./reviewCore"'), "the import declarations are read");
  assert.doesNotMatch(source, /from "(node:)?fs(\/[^"]*)?"/);
  assert.doesNotMatch(source, /from "vscode"/);
});

// --- The page's script in a stand-in page ----------------------------------------------

/** The form's script run in the stand-in page over *body*: its posts, its renders, its keys. */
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
    change: (element: PageElement, value: { checked?: boolean; value?: string }) => {
      Object.assign(element, value.checked === undefined ? {} : { checked: value.checked });
      if (value.value !== undefined) element.value = value.value;
      document.fire("change", element);
    },
    type: (element: PageElement, text: string) => {
      element.value = text;
      document.fire("input", element);
    },
  };
}

test("the script: a closed list opens on a click, a tick posts its row with the token and the render's generation", () => {
  const form = newQuestionsForm(FILE, survey("first-import"));
  const page = runFormScript(questionsBody(form));
  assert.ok(page.byId("p-types").hidden);
  page.byId("b-types").click();
  assert.equal(page.byId("p-types").hidden, false);
  assert.equal(page.byId("b-types").getAttribute("aria-expanded"), "true");
  page.change(page.byId("r-types-1"), { checked: true });
  assert.deepEqual(page.posted, [
    { type: "pick", question: "types", row: 1, on: true, token: TOKEN, generation: 0 },
  ]);
  const accepted = acceptQuestionsMessage(page.posted[0], form) as QuestionsMessage;
  applyQuestionsMessage(form, accepted);
  // The next render keeps the list open and names its own generation.
  page.render(questionsBody(form), 1);
  assert.equal(page.byId("p-types").hidden, false);
  assert.match(page.byId("b-types").textContent, /^sysreq \(System Requirement\)$/);
  page.change(page.byId("r-types-0"), { checked: true });
  assert.equal(page.posted[1].generation, 1);
  // Opening another list closes the first; Escape closes it and focuses its box.
  page.byId("b-parent").click();
  assert.ok(page.byId("p-types").hidden);
  assert.equal(page.byId("p-parent").hidden, false);
  page.document.fire("keydown", page.byId("p-parent"), { key: "Escape" });
  assert.ok(page.byId("p-parent").hidden);
  sameElement(page.document.activeElement, page.byId("b-parent"), "the focus");
  // A click outside an open list closes it; a disabled Show summary posts nothing.
  page.byId("b-asil").click();
  page.byId("go").click();
  assert.ok(page.byId("p-asil").hidden);
  assert.equal(page.posted.length, 2);
  // A level's select posts its index; Choose… is -1.
  const asil = newQuestionsForm(FILE, asilSurvey());
  const selects = runFormScript(questionsBody(asil));
  const select = selects.document.querySelector("select");
  assert.ok(select !== null);
  selects.change(select, { value: "-1" });
  assert.deepEqual(selects.posted[0], {
    type: "level",
    field: fieldRow(asil, "safety"),
    row: 0,
    level: -1,
    token: TOKEN,
    generation: 0,
  });
});

test("the script: a list of more than twelve rows has a search over the rows' texts, kept across a render", () => {
  const many = variant(survey("first-import"), (copy) => {
    for (let at = 0; at < 12; at += 1) {
      copy.fields.push({ key: `field_${at}`, filled: 1, example: `value ${at}` });
    }
  });
  const form = newQuestionsForm(FILE, many);
  const body = questionsBody(form);
  assert.ok(body.includes('id="f-parent"'), "the field list has a search box");
  assert.ok(!body.includes('id="f-types"'), "three types have none");
  const page = runFormScript(body);
  page.byId("b-parent").click();
  sameElement(page.document.activeElement, page.byId("f-parent"), "the focus");
  page.type(page.byId("f-parent"), "VALUE 1");
  const visible = () =>
    page
      .byId("p-parent")
      .querySelectorAll(".lst label")
      .filter((row) => !row.hidden)
      .map((row) => row.querySelector("b")?.textContent);
  assert.deepEqual(visible(), ["field_1", "field_10", "field_11"]);
  page.render(body, 1);
  assert.equal(page.byId("f-parent").value, "VALUE 1");
  assert.deepEqual(visible(), ["field_1", "field_10", "field_11"]);
  page.type(page.byId("f-parent"), "nothing like it");
  assert.deepEqual(visible(), []);
  const nothing = page.byId("p-parent").querySelector("[data-nothing]");
  assert.equal(nothing?.hidden, false);
  assert.equal(nothing?.textContent, NOTHING_FOUND);
  // There is no such field stands outside the search.
  assert.equal(page.byId("r-parent-none").closest("label")?.hidden, false);
});

test("the script: Another file posts the name field's text, or null where there is none", () => {
  const second = survey("second-file");
  const plain = runFormScript(sourceBody(newQuestionsForm(FILE, second)));
  plain.byId("k-new").click();
  plain.byId("k-0").click();
  assert.deepEqual(plain.posted, [
    { type: "newSource", name: null, token: TOKEN, generation: 0 },
    { type: "asSource", known: 0, token: TOKEN, generation: 0 },
  ]);
  const unnamed = variant(second, (copy) => {
    copy.source.project = null;
  });
  const named = runFormScript(sourceBody(newQuestionsForm(FILE, unnamed)));
  named.byId("name").value = "Brake system requirements-2";
  named.byId("k-new").click();
  assert.deepEqual(named.posted, [
    { type: "newSource", name: "Brake system requirements-2", token: TOKEN, generation: 0 },
  ]);
});

test("requirementsFormPage: live under its token with the script, inert without one", () => {
  const live = requirementsFormPage({
    nonce: "abc123",
    title: "Import Requirements",
    body: "<p>x</p>",
    generation: 3,
    token: TOKEN,
  });
  assert.ok(live.includes('<div id="root"><p>x</p></div>'));
  assert.ok(live.includes(`const token = "${TOKEN}";`));
  assert.ok(live.includes("let generation = 3;"));
  const inert = requirementsFormPage({
    nonce: "abc123",
    title: "Import Requirements",
    body: "<p>x</p>",
    generation: 3,
  });
  assert.ok(inert.includes('<div id="root" inert><p>x</p></div>'));
  assert.ok(!inert.includes("<script"));
  assert.throws(() => requirementsFormScript("nope", 0));
  assert.throws(() => requirementsFormScript(TOKEN, -1));
});
