// The requirements import's form, its first two pages: the source page (*`<file>` is new to
// SWCraft*, *What is this file?*) and the questions page (the six questions, *Show summary*), as
// the accepted mock-up lays them out. Pure: no `vscode` import, no file system, no process; the
// form's host (importTabCore.ts' `askRequirementsQuestions`) runs the survey and owns this state.
//
// The page holds no rule. What it shows is the survey's (`swcraft import requirements
// --questions`): the types, the one field list, the values, the levels, the answers in effect, the
// open questions, the clashes and the consequence sentences. What it sends is the draft
// (`deriveDraft`), every answer it holds complete, because the CLI replaces an answer whole; the
// CLI's next survey says what is still open.
//
// The needs file is another team's, so every value it gives is untrusted: each is HTML-escaped
// where it is placed, and a message names a row by its index in the survey the page was rendered
// from (checked against that survey here and against the page's token and generation by
// `ImportTabs`), never by a name. Values keyed by a name the file gives are kept in `Map`s and read
// from parsed JSON only as own properties, so a field called `constructor` or `__proto__` is one
// more field.
//
// The page's script keeps what is the page's alone: which list is open, its search text, the
// scroll and the focus. Every render the host posts replaces the page's body, and the script puts
// those four back.

import * as path from "node:path";

import {
  FIELD_QUESTIONS,
  type FieldQuestion,
  KEPT,
  type KnownSource,
  NOT_IMPORTED,
  NOT_SET,
  REMOVES,
  REQUIREMENT,
  type RequirementsSourceAnswer,
  type RequirementsSurvey,
} from "./commandCore";
import { attribute, escapeHtml, exactKeys, plural, reviewTabPage } from "./reviewCore";

// --- The words ------------------------------------------------------------------------

/** A question of the questions page: the types, the four field questions and `context`. */
export type QuestionTopic = "types" | FieldQuestion | "context";

/** The six questions, in the page's order. */
export const QUESTION_TOPICS: readonly QuestionTopic[] = ["types", ...FIELD_QUESTIONS, "context"];

/** Each question's heading, the mock-up's words. */
export const QUESTION_TEXTS: Readonly<Record<QuestionTopic, string>> = {
  types: "Which values of type are requirements?",
  asil: "Which field holds the ASIL?",
  parent: "Which field holds the parent requirements?",
  document: "Which field holds the document?",
  status: "Which field holds the status?",
  context: "Which other fields should be kept?",
};

/** The sixth question's dim line. */
export const CONTEXT_NOTE =
  "Optional. They are stored with the requirement and given to the AI with the text when it proposes links. Fields you do not choose are not stored.";
/** The last row of a field question's list, which excludes the other rows. */
export const NO_SUCH_FIELD = "There is no such field";
/** The dim note beside a closed list whose answer the CLI settled by the field's exact name. */
export const SETTLED_NOTE = "same name as in SWCraft";
/** The detail of a chosen field's row that no need of the file holds, so it can be unticked. */
export const IN_NO_NEED = "in no need of this file";
/** A closed list with nothing chosen. */
export const CHOOSE = "Choose…";
/** The search box of a list of more than {@link SEARCH_ABOVE} rows. */
export const SEARCH_PLACEHOLDER = "Search by name or value";
/** A list holds a search box above this many rows. */
export const SEARCH_ABOVE = 12;
/** The line of a search that matched no row. */
export const NOTHING_FOUND = "Nothing found";
/** The ASIL question's sub-question. */
export const ASIL_VALUES_TEXT = "What do these values mean?";
/** The status question's sub-question. */
export const LEAVE_OUT_TEXT = "Which of its values mean: leave out?";
/** The questions page's button. */
export const SHOW_SUMMARY = "Show summary";
/** The line beside **Show summary** once no question is left. */
export const NOTHING_WRITTEN_YET = "Nothing is written yet.";
/** The line beside **Show summary** while the newest answers wait for the survey's answer. */
export const CHECKING_ANSWERS = "Checking the answers…";
/** The source page's line while its answer waits for the survey's. */
export const CHECKING_FILE = "Checking the file…";
/** The source page's question. */
export const SOURCE_QUESTION = "What is this file?";
/** The source page's first choice. */
export const ANOTHER_FILE = "Another file with other requirements";
/** The source page's name field, under {@link ANOTHER_FILE}. */
export const SOURCE_NAME_LABEL = "Its name in SWCraft";
/** What a *new version of* choice says it does. */
export const NEW_VERSION_LINE =
  "What is no longer in it is removed. You see the changes before the import.";

// --- The form's state ------------------------------------------------------------------

/**
 * One source's answers as the form sends them on stdin: the block's own shape, an answer the form
 * does not hold absent. A field question the person left with nothing ticked is `null`, the answer
 * not given, so a stored answer cannot come back under it.
 */
export interface RequirementsDraft {
  types?: Record<string, string>;
  asil?: Record<string, Record<string, string>> | null;
  parent?: string[] | null;
  document?: string[] | null;
  status?: Record<string, Record<string, string>> | null;
  context?: string[];
}

/** A field question's choice: *There is no such field*, or the fields ticked (none: unanswered). */
export interface FieldChoice {
  none: boolean;
  fields: string[];
}

/** What the person changed, each question's choice once touched; the rest is the survey's. */
export interface FormEdits {
  /** The types ticked, once a type was ticked. */
  types?: string[];
  fields: Map<FieldQuestion, FieldChoice>;
  /** Per ASIL field, per value, the level chosen (`""`: *Choose…* again). */
  levels: Map<string, Map<string, string>>;
  /** Per status field, the values ticked to leave out. */
  leaveOut: Map<string, Set<string>>;
  /** The sixth answer's fields, in the order chosen. */
  context?: string[];
}

/** Which questions the questions page shows: all six at a first import or on request, else the open ones. */
export type QuestionsScope = "first" | "open" | "all";

/** One question the open-only page shows, and whether it shows only its new values. */
export interface ShownQuestion {
  topic: QuestionTopic;
  values: boolean;
}

/** The form of one needs file: its page, the survey it shows, the draft and what was changed. */
export interface QuestionsForm {
  file: string;
  page: "source" | "questions";
  scope: QuestionsScope;
  /** The newest survey that answered: for the draft of revision *answered*. */
  survey: RequirementsSurvey;
  /** The newest draft's revision, one more for each draft the host accepts. */
  revision: number;
  /** The revision the survey answers; below *revision* while a run is pending. */
  answered: number;
  draft: RequirementsDraft;
  edits: FormEdits;
  /** Per field question, the fields the CLI settled by their exact name, as first seen. */
  settled: Map<FieldQuestion, string[]>;
  /** The open-only page's questions, in the page's order once placed. */
  shown: ShownQuestion[];
  /** Per ASIL and status field, the new values the open-only page asks about, as first seen. */
  asked: { asil: Map<string, string[]>; status: Map<string, string[]> };
  /** The newest survey run's refusal, shown on the page; **Show summary** waits while it stands. */
  refusal?: string;
  /** The source question's answer, once the CLI took it. */
  source?: RequirementsSourceAnswer;
  /** The source page's name field, as last sent. */
  sourceName: string;
  /** Whether the source page's answer waits for its survey. */
  sourceBusy: boolean;
  /** The source answer's refusal, the CLI's own line. */
  sourceRefusal?: string;
}

/**
 * *record*'s own member *key*: a name the file gives (`constructor`) never reaches the prototype.
 * The parser checked the member's shape.
 */
function own<T>(
  record: Readonly<Record<string, T>> | null | undefined,
  key: string,
): T | undefined {
  return record != null && Object.hasOwn(record, key) ? record[key] : undefined;
}

/** The keys of *record* whose member is *word*. */
function keysOf(record: Readonly<Record<string, string>>, word: string): string[] {
  return Object.keys(record).filter((key) => record[key] === word);
}

/** A field answer of the survey as the form's choice: `null` unanswered, `[]`/`{}` none. */
function choiceOfAnswer(
  answer: readonly string[] | Readonly<Record<string, unknown>> | null,
): FieldChoice {
  if (answer === null) {
    return { none: false, fields: [] };
  }
  const fields = Array.isArray(answer) ? [...answer] : Object.keys(answer);
  return fields.length === 0 ? { none: true, fields: [] } : { none: false, fields };
}

/** The field question *topic*'s choice in effect: the person's, else the survey's answer. */
export function chosenFields(form: QuestionsForm, topic: FieldQuestion): FieldChoice {
  return form.edits.fields.get(topic) ?? choiceOfAnswer(form.survey.answers[topic].answer);
}

/** The types ticked: the person's, else those the answer in effect imports. */
export function checkedTypes(form: QuestionsForm): string[] {
  if (form.edits.types !== undefined) {
    return form.edits.types;
  }
  return keysOf(form.survey.answers.types.answer, REQUIREMENT);
}

/** The sixth answer's fields: the person's, else the answer in effect. */
export function contextFields(form: QuestionsForm): string[] {
  return form.edits.context ?? form.survey.answers.context.answer;
}

/**
 * The fields *topic*'s choice names that its list does not hold (a field no need of the file holds
 * any more, a renamed one): each gets a row of its own after the list, so it can be unticked.
 */
export function fieldsBeyondList(form: QuestionsForm, topic: FieldQuestion | "context"): string[] {
  if (topic === "context") {
    const listed = new Set(form.survey.contextQuestion.choices);
    return contextFields(form).filter((name) => !listed.has(name));
  }
  const choice = chosenFields(form, topic);
  const listed = new Set(form.survey.fields.map((field) => field.key));
  return choice.none ? [] : choice.fields.filter((name) => !listed.has(name));
}

/**
 * The field each row of *topic*'s list names, by row number: the list's rows, then
 * {@link fieldsBeyondList}'s. A message names a row by its number here, accepted and applied alike.
 */
function rowNames(form: QuestionsForm, topic: FieldQuestion | "context"): string[] {
  const listed =
    topic === "context"
      ? form.survey.contextQuestion.choices
      : form.survey.fields.map((field) => field.key);
  return [...listed, ...fieldsBeyondList(form, topic)];
}

/**
 * The field questions the person emptied that the survey does not count as open: the CLI settles
 * such a question again by a key of its exact name, so the form counts it as left until a field or
 * *There is no such field* is chosen, rather than show *Choose…* over an answer the import would use.
 */
export function emptiedQuestions(form: QuestionsForm): FieldQuestion[] {
  const open = new Set<string>(form.survey.openQuestions.map((question) => question.topic));
  return FIELD_QUESTIONS.filter((topic) => {
    const edit = form.edits.fields.get(topic);
    return edit !== undefined && !edit.none && edit.fields.length === 0 && !open.has(topic);
  });
}

/** One value of an ASIL or status field, with how many read needs hold it when the survey says. */
export interface ValueRow {
  value: string;
  count: number | undefined;
}

/**
 * The values of *field* that *topic* (`asil` or `status`) is about, in an order that does not move
 * while the person answers: the string values the survey lists for the key (the most frequent
 * first, a value spelled as a level left out of the ASIL's), then the open question's values past
 * that list's cap, then any value the answer in effect gives beyond both.
 */
export function valueRows(
  form: QuestionsForm,
  topic: "asil" | "status",
  field: string,
): ValueRow[] {
  const { survey } = form;
  const rows: ValueRow[] = [];
  const seen = new Set<string>();
  const add = (value: unknown, count: number | undefined) => {
    if (typeof value !== "string" || value === "" || seen.has(value)) {
      return;
    }
    if (topic === "asil" && survey.levels.includes(value)) {
      return;
    }
    seen.add(value);
    rows.push({ value, count });
  };
  for (const entry of survey.keys.find((key) => key.key === field)?.values ?? []) {
    add(entry.value, entry.count);
  }
  for (const question of survey.openQuestions) {
    if (question.topic === topic && question.field === field) {
      for (const entry of question.values) {
        add(entry.value, entry.count);
      }
    }
  }
  for (const value of Object.keys(own(survey.answers[topic].answer, field) ?? {})) {
    add(value, undefined);
  }
  return rows;
}

/** The level *value* of the ASIL field *field* means: the person's choice, else the answer in effect. */
export function levelOf(form: QuestionsForm, field: string, value: string): string | undefined {
  const edited = form.edits.levels.get(field)?.get(value);
  if (edited !== undefined) {
    return edited === "" ? undefined : edited;
  }
  return own(own(form.survey.answers.asil.answer, field), value);
}

/** Whether *value* of the status field *field* leaves a requirement out: ticked, else the answer in effect. */
export function leftOut(form: QuestionsForm, field: string, value: string): boolean {
  const edited = form.edits.leaveOut.get(field);
  if (edited !== undefined) {
    return edited.has(value);
  }
  return own(own(form.survey.answers.status.answer, field), value) === REMOVES;
}

/** *fields* in the survey's field order, any field beyond the list after it. */
function inSurveyOrder(survey: RequirementsSurvey, fields: readonly string[]): string[] {
  const wanted = new Set(fields);
  const listed = survey.fields.map((field) => field.key).filter((key) => wanted.has(key));
  const beyond = fields.filter((name) => !listed.includes(name));
  return [...listed, ...beyond];
}

/**
 * The draft *form* sends: each answer the person touched, complete, in the block's order. Types:
 * every type the survey lists, ticked `requirement` and the rest `not imported`. Parents and
 * document: the fields ticked in the survey's order. ASIL: per field ticked, the level of each value
 * given one. Status: per field ticked, every value, `removes` when ticked to leave out, else
 * `kept`. *There is no such field* is `[]` or `{}`; nothing ticked is `null`. Context: the fields in
 * the order chosen.
 */
export function deriveDraft(form: QuestionsForm): RequirementsDraft {
  // Object.fromEntries defines own properties, so a name like `__proto__` is one more key.
  const { survey, edits } = form;
  const draft: RequirementsDraft = {};
  if (edits.types !== undefined) {
    const ticked = new Set(edits.types);
    draft.types = Object.fromEntries(
      survey.types.map((type) => [type.name, ticked.has(type.name) ? REQUIREMENT : NOT_IMPORTED]),
    );
  }
  for (const topic of FIELD_QUESTIONS) {
    const touched =
      edits.fields.has(topic) ||
      (topic === "asil" && edits.levels.size > 0) ||
      (topic === "status" && edits.leaveOut.size > 0);
    if (!touched) {
      continue;
    }
    const choice = chosenFields(form, topic);
    const fields = inSurveyOrder(survey, choice.fields);
    if (topic === "parent" || topic === "document") {
      draft[topic] = choice.none ? [] : fields.length === 0 ? null : fields;
    } else if (choice.none || fields.length === 0) {
      draft[topic] = choice.none ? {} : null;
    } else if (topic === "asil") {
      draft.asil = Object.fromEntries(
        fields.map((field) => [
          field,
          Object.fromEntries(
            valueRows(form, "asil", field).flatMap((row): [string, string][] => {
              const level = levelOf(form, field, row.value);
              return level === undefined ? [] : [[row.value, level]];
            }),
          ),
        ]),
      );
    } else {
      draft.status = Object.fromEntries(
        fields.map((field) => [
          field,
          Object.fromEntries(
            valueRows(form, "status", field).map((row): [string, string] => [
              row.value,
              leftOut(form, field, row.value) ? REMOVES : KEPT,
            ]),
          ),
        ]),
      );
    }
  }
  if (edits.context !== undefined) {
    draft.context = [...edits.context];
  }
  return draft;
}

/** The draft as the text the runs write to stdin; `undefined` for a draft holding no answer. */
export function draftInput(draft: RequirementsDraft): string | undefined {
  return Object.keys(draft).length === 0 ? undefined : JSON.stringify(draft);
}

/** Whether the newest draft still waits for the survey's answer. */
export function isPending(form: QuestionsForm): boolean {
  return form.answered < form.revision;
}

/** The questions the survey leaves open, the source question aside, and its clashes. */
export function questionsLeft(form: QuestionsForm): number {
  const open = form.survey.openQuestions.filter((question) => question.topic !== "source");
  return open.length + form.survey.clashes.length + emptiedQuestions(form).length;
}

/** Whether **Show summary** may run: the newest draft answered, nothing left, no refusal. */
export function canShowSummary(form: QuestionsForm): boolean {
  return (
    form.page === "questions" &&
    !isPending(form) &&
    form.refusal === undefined &&
    questionsLeft(form) === 0
  );
}

/** Whether the survey needs the questions page at all: something is open, or all six were asked for. */
export function questionsNeeded(form: QuestionsForm): boolean {
  return form.scope === "all" || questionsLeft(form) > 0;
}

/** Whether the survey asks the source question. */
export function sourceOpen(survey: RequirementsSurvey): boolean {
  return survey.openQuestions.some((question) => question.topic === "source");
}

function scopeOf(survey: RequirementsSurvey, all: boolean): QuestionsScope {
  if (all) {
    return "all";
  }
  const stored = Object.values(survey.answers).some((answer) => answer.origin === "stored");
  return stored ? "open" : "first";
}

/**
 * Take *survey* as the form's newest answer: record what the CLI settled by name, the open-only
 * page's questions and new values, and complete what the mock-up already counts as answered. A
 * type list or a status field in effect is an answer whose unticked rows mean *not imported* and
 * *kept*, so a new type or status value the answer in effect leaves open is taken as the person's
 * choice as shown (unticked), and the draft then sends it.
 */
export function adoptSurvey(form: QuestionsForm, survey: RequirementsSurvey): void {
  form.survey = survey;
  for (const topic of FIELD_QUESTIONS) {
    const answer = survey.answers[topic];
    if (answer.origin === "settled by name" && !form.settled.has(topic)) {
      form.settled.set(topic, choiceOfAnswer(answer.answer).fields);
    }
  }
  for (const question of survey.openQuestions) {
    if (
      question.reason === "new value" &&
      (question.topic === "asil" || question.topic === "status")
    ) {
      const asked = form.asked[question.topic];
      const field = question.field ?? "";
      const values = asked.get(field) ?? [];
      for (const entry of question.values) {
        if (typeof entry.value === "string" && !values.includes(entry.value)) {
          values.push(entry.value);
        }
      }
      asked.set(field, values);
    }
  }
  const openTopics = [
    ...survey.openQuestions.map((question) => question.topic),
    ...survey.clashes.map((clash) => clash.answer),
  ];
  for (const topic of QUESTION_TOPICS) {
    if (
      !(openTopics as string[]).includes(topic) ||
      form.shown.some((each) => each.topic === topic)
    ) {
      continue;
    }
    const values =
      survey.clashes.every((clash) => clash.answer !== topic) &&
      survey.openQuestions
        .filter((question) => question.topic === topic)
        .every((question) => question.reason === "new value");
    form.shown.push({ topic, values });
  }
  form.shown.sort((a, b) => QUESTION_TOPICS.indexOf(a.topic) - QUESTION_TOPICS.indexOf(b.topic));
  if (
    form.edits.types === undefined &&
    Object.keys(survey.answers.types.answer).length > 0 &&
    survey.openQuestions.some((question) => question.topic === "types")
  ) {
    form.edits.types = checkedTypes(form);
  }
  const status = choiceOfAnswer(survey.answers.status.answer);
  if (
    !form.edits.fields.has("status") &&
    status.fields.length > 0 &&
    survey.openQuestions.some(
      (question) => question.topic === "status" && status.fields.includes(question.field ?? ""),
    )
  ) {
    form.edits.fields.set("status", status);
  }
}

/** The person's choices that the draft *draft* holds, read back from *survey*'s answers in effect. */
function editsFromDraft(draft: RequirementsDraft, survey: RequirementsSurvey): FormEdits {
  const edits: FormEdits = { fields: new Map(), levels: new Map(), leaveOut: new Map() };
  if (draft.types !== undefined) {
    edits.types = keysOf(survey.answers.types.answer, REQUIREMENT);
  }
  for (const topic of FIELD_QUESTIONS) {
    if (!Object.hasOwn(draft, topic)) {
      continue;
    }
    edits.fields.set(topic, choiceOfAnswer(survey.answers[topic].answer));
  }
  if (Object.hasOwn(draft, "asil")) {
    for (const [field, meanings] of Object.entries(survey.answers.asil.answer ?? {})) {
      edits.levels.set(field, new Map(Object.entries(meanings)));
    }
  }
  if (Object.hasOwn(draft, "status")) {
    for (const [field, meanings] of Object.entries(survey.answers.status.answer ?? {})) {
      edits.leaveOut.set(field, new Set(keysOf(meanings, REMOVES)));
    }
  }
  if (draft.context !== undefined) {
    edits.context = [...survey.answers.context.answer];
  }
  return edits;
}

/**
 * A new form over the survey of *file*: the source page while the source question is open, else
 * the questions page. *all* shows all six questions; a *draft* the form held before (and the survey
 * answered for) is taken back as the person's choices.
 */
export function newQuestionsForm(
  file: string,
  survey: RequirementsSurvey,
  options: { all?: boolean; draft?: RequirementsDraft; source?: RequirementsSourceAnswer } = {},
): QuestionsForm {
  const draft = options.draft ?? {};
  const form: QuestionsForm = {
    file,
    page: sourceOpen(survey) ? "source" : "questions",
    scope: scopeOf(survey, options.all === true),
    survey,
    revision: 0,
    answered: 0,
    draft,
    edits: editsFromDraft(draft, survey),
    settled: new Map(),
    shown: [],
    asked: { asil: new Map(), status: new Map() },
    source: options.source,
    sourceName: survey.source.proposedName,
    sourceBusy: false,
  };
  adoptSurvey(form, survey);
  return form;
}

/**
 * Turn *form* to the questions page over *survey*, the source question answered by *source*. The
 * survey before the answer read the file under no source's answers, so what was taken from it (the
 * choices completed, the fields settled by name, the open-only page's questions and new values) is
 * dropped and taken again from *survey*: a new version of a known source is read through that
 * source's answers.
 */
export function sourceAnswered(
  form: QuestionsForm,
  survey: RequirementsSurvey,
  source: RequirementsSourceAnswer,
  all: boolean,
): void {
  form.source = source;
  form.page = "questions";
  form.scope = scopeOf(survey, all);
  form.sourceBusy = false;
  form.sourceRefusal = undefined;
  form.answered = form.revision;
  form.edits = editsFromDraft(form.draft, survey);
  form.settled = new Map();
  form.shown = [];
  form.asked = { asil: new Map(), status: new Map() };
  adoptSurvey(form, survey);
}

// --- The messages -----------------------------------------------------------------------

/** What the page's script posts, beside the page's token and generation (`ImportTabs` checks those). */
export type QuestionsMessage =
  | { type: "pick"; question: QuestionTopic; row: number; on: boolean }
  | { type: "leaveOut"; field: number; row: number; on: boolean }
  | { type: "level"; field: number; row: number; level: number }
  | { type: "summary" }
  | { type: "asSource"; known: number }
  | { type: "newSource"; name: string | null };

/** The keys the import tab adds to every message of its pages. */
const FRAME = ["token", "generation"];

/** Whether *message* holds exactly *keys* and the frame's, the token and the generation. */
export function keysAre(message: Record<string, unknown>, keys: readonly string[]): boolean {
  return exactKeys(message, [...keys, ...FRAME]);
}

function index(value: unknown, below: number, from = 0): value is number {
  return Number.isSafeInteger(value) && (value as number) >= from && (value as number) < below;
}

/** The questions the questions page shows now, in its order. */
export function shownTopics(form: QuestionsForm): QuestionTopic[] {
  return form.scope === "open" ? form.shown.map((each) => each.topic) : [...QUESTION_TOPICS];
}

/** The field question *topic*'s fields ticked that the survey lists, with their index there. */
function listedChoice(form: QuestionsForm, topic: "asil" | "status"): [string, number][] {
  const choice = chosenFields(form, topic);
  return choice.fields.flatMap((name): [string, number][] => {
    const at = form.survey.fields.findIndex((field) => field.key === name);
    return at < 0 ? [] : [[name, at]];
  });
}

/**
 * The message *message* is over *form* as rendered, or `undefined`. Fails closed: a plain object
 * of exactly its keys and the frame's, on the page that offers it, each index inside the survey's
 * list it names: a row of a question the page shows (`-1`, *There is no such field*, for a field
 * question), a value of a field the answer ticks, a level of the survey's or `-1` for *Choose…*, a
 * known source; a name only where the page shows the name field. Nothing on the source page while
 * its answer is checked.
 */
export function acceptQuestionsMessage(
  message: unknown,
  form: QuestionsForm,
): QuestionsMessage | undefined {
  if (typeof message !== "object" || message === null || Array.isArray(message)) {
    return undefined;
  }
  if (Object.getPrototypeOf(message) !== Object.prototype) {
    return undefined;
  }
  const m = message as Record<string, unknown>;
  const { survey } = form;
  if (form.page === "source") {
    if (form.sourceBusy) {
      return undefined;
    }
    if (m.type === "asSource" && keysAre(m, ["type", "known"])) {
      return index(m.known, survey.source.known.length) ? (m as QuestionsMessage) : undefined;
    }
    if (m.type === "newSource" && keysAre(m, ["type", "name"])) {
      const named = nameFieldShown(survey);
      return (named && typeof m.name === "string") || (!named && m.name === null)
        ? (m as QuestionsMessage)
        : undefined;
    }
    return undefined;
  }
  const shown = shownTopics(form);
  switch (m.type) {
    case "pick": {
      if (!keysAre(m, ["type", "question", "row", "on"]) || typeof m.on !== "boolean") {
        return undefined;
      }
      const question = m.question as QuestionTopic;
      if (
        !(QUESTION_TOPICS as readonly unknown[]).includes(question) ||
        !shown.includes(question)
      ) {
        return undefined;
      }
      const full =
        form.scope !== "open" || !form.shown.find((each) => each.topic === question)?.values;
      if (!full) {
        return undefined;
      }
      const ok =
        question === "types"
          ? index(m.row, survey.types.length)
          : index(m.row, rowNames(form, question).length, question === "context" ? 0 : -1);
      return ok ? (m as QuestionsMessage) : undefined;
    }
    case "leaveOut":
    case "level": {
      const topic = m.type === "level" ? "asil" : "status";
      const keys =
        m.type === "level" ? ["type", "field", "row", "level"] : ["type", "field", "row", "on"];
      if (!keysAre(m, keys) || !shown.includes(topic)) {
        return undefined;
      }
      const field = listedChoice(form, topic).find(([, at]) => at === m.field);
      if (field === undefined || !index(m.row, valueRows(form, topic, field[0]).length)) {
        return undefined;
      }
      const ok =
        m.type === "level" ? index(m.level, survey.levels.length, -1) : typeof m.on === "boolean";
      return ok ? (m as QuestionsMessage) : undefined;
    }
    case "summary":
      return keysAre(m, ["type"]) ? (m as QuestionsMessage) : undefined;
    default:
      return undefined;
  }
}

/** What a message did: changed the draft, or asks for the summary (only when it may run). */
export type QuestionsEffect = "draft" | "summary" | "none";

/** Apply the accepted *message* to *form*'s choices; the source answers are the host's to run. */
export function applyQuestionsMessage(
  form: QuestionsForm,
  message: QuestionsMessage,
): QuestionsEffect {
  const { survey, edits } = form;
  switch (message.type) {
    case "pick": {
      const { question, row, on } = message;
      if (question === "types") {
        const name = survey.types[row].name;
        const ticked = checkedTypes(form).filter((each) => each !== name);
        edits.types = on ? [...ticked, name] : ticked;
      } else if (question === "context") {
        const name = rowNames(form, question)[row];
        const chosen = contextFields(form).filter((each) => each !== name);
        edits.context = on ? [...chosen, name] : chosen;
      } else if (row === -1) {
        edits.fields.set(question, { none: on, fields: [] });
      } else {
        const name = rowNames(form, question)[row];
        const fields = chosenFields(form, question).fields.filter((each) => each !== name);
        edits.fields.set(question, { none: false, fields: on ? [...fields, name] : fields });
      }
      return "draft";
    }
    case "leaveOut": {
      const field = survey.fields[message.field].key;
      const rows = valueRows(form, "status", field);
      const ticked =
        edits.leaveOut.get(field) ??
        new Set(rows.filter((row) => leftOut(form, field, row.value)).map((row) => row.value));
      const value = rows[message.row].value;
      if (message.on) {
        ticked.add(value);
      } else {
        ticked.delete(value);
      }
      edits.leaveOut.set(field, ticked);
      return "draft";
    }
    case "level": {
      const field = survey.fields[message.field].key;
      const value = valueRows(form, "asil", field)[message.row].value;
      const levels = edits.levels.get(field) ?? new Map<string, string>();
      levels.set(value, message.level === -1 ? "" : survey.levels[message.level]);
      edits.levels.set(field, levels);
      return "draft";
    }
    case "summary":
      return canShowSummary(form) ? "summary" : "none";
    default:
      return "none";
  }
}

// --- The pages ---------------------------------------------------------------------------

/** The longest example a row shows; a longer one is cut with an ellipsis. */
export const EXAMPLE_LENGTH = 80;

/** A value of the file as a row shows it: text as written, a list's items joined, cut to {@link EXAMPLE_LENGTH}. */
export function shownValue(value: unknown): string {
  const text =
    typeof value === "string"
      ? value
      : Array.isArray(value)
        ? value.map((item) => (typeof item === "string" ? item : JSON.stringify(item))).join(", ")
        : value === null || value === undefined
          ? ""
          : JSON.stringify(value);
  return text.length > EXAMPLE_LENGTH ? `${text.slice(0, EXAMPLE_LENGTH - 1)}…` : text;
}

/** A level as its select shows it: *ASIL B*, *QM*, *QM(B)*, *ASIL B(C)*, *No level*. */
export function levelLabel(level: string): string {
  if (level === NOT_SET) {
    return "No level";
  }
  return level.startsWith("QM") ? level : `ASIL ${level}`;
}

interface ListRow {
  index: number;
  name: string;
  detail: string;
  checked: boolean;
  post: Record<string, unknown>;
}

/**
 * The one control: a closed list showing what is chosen, and its drop-down with a checkbox per
 * row, a search box above {@link SEARCH_ABOVE} rows, and *There is no such field* as its last row
 * when *none* is given. The drop-down is rendered hidden; the script opens it.
 */
function dropdown(
  list: string,
  label: string,
  rows: readonly ListRow[],
  closed: string,
  none?: { checked: boolean; post: Record<string, unknown> },
): string {
  const chosen = closed !== CHOOSE;
  const search =
    rows.length > SEARCH_ABOVE
      ? `<input type="text" id="f-${list}" data-find="${list}" placeholder="${SEARCH_PLACEHOLDER}" aria-label="${SEARCH_PLACEHOLDER}" autocomplete="off" spellcheck="false">`
      : "";
  const items = rows
    .map(
      (row) =>
        `<label class="it"><input type="checkbox" id="r-${list}-${row.index}"${attribute("data-post", JSON.stringify(row.post))}${row.checked ? " checked" : ""}><b>${escapeHtml(row.name)}</b><span>${escapeHtml(row.detail)}</span></label>`,
    )
    .join("");
  const last =
    none === undefined
      ? ""
      : `<label class="it no"><input type="checkbox" id="r-${list}-none"${attribute("data-post", JSON.stringify(none.post))}${none.checked ? " checked" : ""}><b>${NO_SUCH_FIELD}</b></label>`;
  return `<button type="button" class="sel${chosen ? " on" : ""}" id="b-${list}" data-open="${list}" aria-expanded="false"${attribute("aria-label", label)}>${escapeHtml(closed)}</button><div class="pop" id="p-${list}" hidden>${search}<div class="lst">${items}<p class="cnt" data-nothing hidden>${NOTHING_FOUND}</p></div>${last}</div>`;
}

function fieldDetail(survey: RequirementsSurvey, name: string): string {
  const field = survey.fields.find((each) => each.key === name);
  return field === undefined ? "" : `for example: ${shownValue(field.example)}`;
}

function typeDetail(type: RequirementsSurvey["types"][number]): string {
  return [
    type.typeNames.join(" / "),
    String(type.count),
    type.example === null ? "" : `for example: ${type.example}`,
  ]
    .filter((part) => part !== "")
    .join(", ");
}

function typesQuestion(form: QuestionsForm): string {
  const { survey } = form;
  const ticked = new Set(checkedTypes(form));
  const rows = survey.types.map((type, at) => ({
    index: at,
    name: type.name,
    detail: typeDetail(type),
    checked: ticked.has(type.name),
    post: { type: "pick", question: "types", row: at },
  }));
  const closed = survey.types
    .filter((type) => ticked.has(type.name))
    .map((type) => (type.typeNames.length > 0 ? `${type.name} (${type.typeNames[0]})` : type.name))
    .join(", ");
  return `<div class="q"><h2>${QUESTION_TEXTS.types}</h2>${dropdown("types", QUESTION_TEXTS.types, rows, closed || CHOOSE)}</div>`;
}

function consequence(survey: RequirementsSurvey, topic: FieldQuestion): string {
  const sentence = survey.consequences.find((each) => each.answer === topic)?.sentence;
  if (sentence === undefined) {
    return "";
  }
  return `<p class="eg">${escapeHtml(/[.!?]$/.test(sentence) ? sentence : `${sentence}.`)}</p>`;
}

const CLASH_NOUNS: Readonly<Record<string, string>> = {
  asil: "ASIL values",
  document: "documents",
  status: "status values",
};

/** A clash's red line: how many requirements disagree, the first one's values and fields. */
export function clashLine(clash: RequirementsSurvey["clashes"][number]): string {
  const values = clash.first.fields.map((each) => `${each.value} (${each.field})`).join(" and ");
  const different = clash.first.fields.length === 2 ? "Two different" : "Different";
  return `${different} ${CLASH_NOUNS[clash.answer] ?? "values"} in ${plural(clash.count, "requirement")}, for example ${clash.first.need}: ${values}. Keep one of the fields.`;
}

/** The line of an answered field no read need holds. */
export function fieldInNoNeedLine(field: string): string {
  return `No requirement of this file fills ${field}.`;
}

function questionNotes(form: QuestionsForm, topic: FieldQuestion): string {
  const { survey } = form;
  const parts: string[] = [];
  for (const question of survey.openQuestions) {
    if (
      question.topic === topic &&
      question.reason === "field in no need" &&
      question.field !== null
    ) {
      parts.push(`<p class="bad">${escapeHtml(fieldInNoNeedLine(question.field))}</p>`);
    }
  }
  for (const clash of survey.clashes) {
    if (clash.answer === topic) {
      parts.push(`<p class="bad">${escapeHtml(clashLine(clash))}</p>`);
    }
  }
  return parts.join("");
}

function settledNote(form: QuestionsForm, topic: FieldQuestion, choice: FieldChoice): string {
  const settled = form.settled.get(topic);
  if (settled === undefined || settled.length === 0 || choice.none) {
    return "";
  }
  const same =
    settled.length === choice.fields.length &&
    settled.every((name) => choice.fields.includes(name));
  return same ? `<p class="eg">${SETTLED_NOTE}</p>` : "";
}

function levelSelect(
  form: QuestionsForm,
  field: [string, number],
  row: ValueRow,
  at: number,
  several: boolean,
): string {
  const [name, fieldAt] = field;
  const chosen = levelOf(form, name, row.value);
  const options = [
    `<option value="-1"${chosen === undefined ? " selected" : ""}>${CHOOSE}</option>`,
    ...form.survey.levels.map(
      (level, levelAt) =>
        `<option value="${levelAt}"${chosen === level ? " selected" : ""}>${escapeHtml(levelLabel(level))}</option>`,
    ),
  ].join("");
  const count = row.count === undefined ? "" : row.count === 1 ? "1 time" : `${row.count} times`;
  const where = several ? `${count === "" ? "" : `${count} `}in ${name}` : count;
  return `<div class="v${several ? " wide" : ""}"><code>${escapeHtml(row.value)}</code><span class="n">${escapeHtml(where)}</span><select id="s-${fieldAt}-${at}"${attribute("data-post", JSON.stringify({ type: "level", field: fieldAt, row: at }))}${attribute("aria-label", row.value)}>${options}</select></div>`;
}

/** The ASIL values' selects of the fields ticked; *only* keeps the open-only page's new values. */
function asilValues(form: QuestionsForm, only?: Map<string, string[]>): string {
  const fields = listedChoice(form, "asil");
  const several = fields.length > 1;
  return fields
    .flatMap((field) =>
      valueRows(form, "asil", field[0]).flatMap((row, at) =>
        only === undefined || (only.get(field[0]) ?? []).includes(row.value)
          ? [levelSelect(form, field, row, at, several)]
          : [],
      ),
    )
    .join("");
}

/** The status values' leave-out lists of the fields ticked; *only* keeps the new values. */
function leaveOutLists(
  form: QuestionsForm,
  heading: (field: string, several: boolean) => string,
  only?: Map<string, string[]>,
): string {
  const fields = listedChoice(form, "status");
  const several = fields.length > 1;
  return fields
    .flatMap(([name, fieldAt]) => {
      const rows = valueRows(form, "status", name).flatMap((row, at): ListRow[] =>
        only === undefined || (only.get(name) ?? []).includes(row.value)
          ? [
              {
                index: at,
                name: row.value,
                detail: row.count === undefined ? "" : plural(row.count, "requirement"),
                checked: leftOut(form, name, row.value),
                post: { type: "leaveOut", field: fieldAt, row: at },
              },
            ]
          : [],
      );
      if (rows.length === 0) {
        return [];
      }
      const closed = rows
        .filter((row) => row.checked)
        .map((row) => row.name)
        .join(", ");
      const text = heading(name, several);
      return [
        `<div class="sub"><p>${escapeHtml(text)}</p>${dropdown(`leave-${fieldAt}`, text, rows, closed || CHOOSE)}</div>`,
      ];
    })
    .join("");
}

/** The ticked rows of {@link fieldsBeyondList}, numbered on from *after*, the list's length. */
function beyondRows(
  form: QuestionsForm,
  topic: FieldQuestion | "context",
  after: number,
): ListRow[] {
  return fieldsBeyondList(form, topic).map((name, at) => ({
    index: after + at,
    name,
    detail: IN_NO_NEED,
    checked: true,
    post: { type: "pick", question: topic, row: after + at },
  }));
}

function fieldQuestion(form: QuestionsForm, topic: FieldQuestion): string {
  const { survey } = form;
  const choice = chosenFields(form, topic);
  const ticked = new Set(choice.fields);
  const rows: ListRow[] = survey.fields.map((field, at) => ({
    index: at,
    name: field.key,
    detail: `for example: ${shownValue(field.example)}`,
    checked: !choice.none && ticked.has(field.key),
    post: { type: "pick", question: topic, row: at },
  }));
  rows.push(...beyondRows(form, topic, survey.fields.length));
  const closed = choice.none ? NO_SUCH_FIELD : choice.fields.join(", ");
  const parts = [
    `<div class="q"><h2>${QUESTION_TEXTS[topic]}</h2>`,
    dropdown(topic, QUESTION_TEXTS[topic], rows, closed || CHOOSE, {
      checked: choice.none,
      post: { type: "pick", question: topic, row: -1 },
    }),
    settledNote(form, topic, choice),
    choice.none ? consequence(survey, topic) : "",
    questionNotes(form, topic),
  ];
  if (topic === "asil" && !choice.none) {
    const selects = asilValues(form);
    if (selects !== "") {
      parts.push(`<div class="sub"><p>${ASIL_VALUES_TEXT}</p>${selects}</div>`);
    }
  }
  if (topic === "status" && !choice.none) {
    parts.push(
      leaveOutLists(form, (field, several) =>
        several ? `Which values of ${field} mean: leave out?` : LEAVE_OUT_TEXT,
      ),
    );
  }
  parts.push("</div>");
  return parts.join("");
}

/** The open-only page's question of new values alone, for an ASIL or a status field. */
function newValuesQuestion(form: QuestionsForm, topic: "asil" | "status"): string {
  if (topic === "asil") {
    const count = [...form.asked.asil.values()].reduce((all, values) => all + values.length, 0);
    const heading =
      count === 1 ? "What does this ASIL value mean?" : "What do these ASIL values mean?";
    return `<div class="q"><h2>${heading}</h2>${asilValues(form, form.asked.asil)}</div>`;
  }
  const lists = leaveOutLists(form, (field) => field, form.asked.status);
  return `<div class="q"><h2>Which of the new status values mean: leave out?</h2>${lists}</div>`;
}

function contextQuestion(form: QuestionsForm): string {
  const { survey } = form;
  const chosen = contextFields(form);
  const ticked = new Set(chosen);
  const rows: ListRow[] = survey.contextQuestion.choices.map((name, at) => ({
    index: at,
    name,
    detail: fieldDetail(survey, name),
    checked: ticked.has(name),
    post: { type: "pick", question: "context", row: at },
  }));
  rows.push(...beyondRows(form, "context", survey.contextQuestion.choices.length));
  return `<div class="q"><h2>${QUESTION_TEXTS.context}</h2>${dropdown("context", QUESTION_TEXTS.context, rows, chosen.join(", ") || CHOOSE)}<p class="eg">${CONTEXT_NOTE}</p></div>`;
}

function heading(form: QuestionsForm): [string, string] {
  const name = path.basename(form.file);
  if (form.scope === "first") {
    return [
      `First import of ${name}`,
      "SWCraft asks this once. The next files are read the same way.",
    ];
  }
  if (form.scope === "all") {
    return [`Answers for ${name}`, "Change any answer. Nothing is written until you import."];
  }
  const values = [...form.asked.asil.values(), ...form.asked.status.values()].reduce(
    (all, each) => all + each.length,
    0,
  );
  const one = form.shown.length === 1 && form.shown[0].values && values === 1;
  // The file this one is a new version of: the source's last file, as the changes page names it.
  const { source } = form.survey;
  const recorded = source.known.find((known) => known.key === source.key)?.file ?? name;
  return [
    `New version of ${recorded}`,
    one
      ? "One value is new. Everything else is read as before."
      : "Only what is new is asked. Everything else is read as before.",
  ];
}

/** The line beside **Show summary**: waiting, *N questions left*, or *Nothing is written yet.* */
export function summaryLine(form: QuestionsForm): string {
  if (isPending(form)) {
    return CHECKING_ANSWERS;
  }
  const left = questionsLeft(form);
  return left === 0 ? NOTHING_WRITTEN_YET : `${plural(left, "question")} left`;
}

/** The questions page's body: the heading, the questions it shows, **Show summary** and its line. */
export function questionsBody(form: QuestionsForm): string {
  const [title, dim] = heading(form);
  const parts = [`<div class="wrap"><h1>${escapeHtml(title)}</h1><p class="dim">${dim}</p>`];
  for (const topic of shownTopics(form)) {
    const values = form.scope === "open" && form.shown.find((each) => each.topic === topic)?.values;
    if (topic === "types") {
      parts.push(typesQuestion(form));
    } else if (topic === "context") {
      parts.push(contextQuestion(form));
    } else if (values && (topic === "asil" || topic === "status")) {
      parts.push(newValuesQuestion(form, topic));
    } else {
      parts.push(fieldQuestion(form, topic));
    }
  }
  if (form.refusal !== undefined) {
    parts.push(`<p class="bad" role="alert">${escapeHtml(form.refusal)}</p>`);
  }
  const disabled = canShowSummary(form) ? "" : " disabled";
  parts.push(
    `<div class="go"><button type="button" class="pri" id="go"${attribute("data-post", JSON.stringify({ type: "summary" }))}${disabled}>${SHOW_SUMMARY}</button><span class="dim" role="status">${escapeHtml(summaryLine(form))}</span></div></div>`,
  );
  return parts.join("");
}

/**
 * Whether the source page shows the name field under *Another file with other requirements*: the
 * file names no `project`, a known source already records it, or the name offered is not it.
 */
export function nameFieldShown(survey: RequirementsSurvey): boolean {
  const { project, known, proposedName } = survey.source;
  return (
    project === null ||
    known.some((source) => source.project === project) ||
    proposedName !== project
  );
}

function joined(names: readonly string[]): string {
  return names.length <= 1
    ? (names[0] ?? "")
    : `${names.slice(0, -1).join(", ")} and ${names[names.length - 1]}`;
}

/** Each known source's label: its last file, else its key; a label two sources share adds the key. */
function knownLabels(known: readonly KnownSource[]): string[] {
  const plain = known.map((source) => source.file ?? source.key);
  return plain.map((label, at) =>
    plain.filter((each) => each === label).length > 1 && label !== known[at].key
      ? `${label} (${known[at].key})`
      : label,
  );
}

/** The source page's body: the file is new, *What is this file?*, the choices and the name field. */
export function sourceBody(form: QuestionsForm): string {
  const { survey } = form;
  const known = survey.source.known;
  const labels = knownLabels(known);
  const held = known.reduce((all, source) => all + source.heldRequirements, 0);
  const from = joined([...new Set(labels.filter((_, at) => known[at].heldRequirements > 0))]);
  const disabled = form.sourceBusy ? " disabled" : "";
  const parts = [
    `<div class="wrap"><h1>${escapeHtml(`${path.basename(form.file)} is new to SWCraft`)}</h1>`,
  ];
  if (held > 0) {
    parts.push(
      `<p class="dim">${escapeHtml(`This project already has ${plural(held, "requirement")} from ${from}.`)}</p>`,
    );
  }
  const stay =
    held === 0 ? "" : held === 1 ? "The 1 requirement stays. " : `The ${held} requirements stay. `;
  parts.push(
    `<div class="q"><h2>${SOURCE_QUESTION}</h2>`,
    `<button type="button" class="pick" id="k-new"${attribute("data-post", JSON.stringify({ type: "newSource" }))}${disabled}><b>${ANOTHER_FILE}</b><span>${stay}SWCraft asks its questions for this file once.</span></button>`,
  );
  if (nameFieldShown(survey)) {
    parts.push(
      `<label class="name"><span>${SOURCE_NAME_LABEL}</span><input type="text" id="name"${attribute("value", form.sourceName)} aria-label="${SOURCE_NAME_LABEL}" autocomplete="off" spellcheck="false"${disabled}></label>`,
    );
  }
  if (form.sourceRefusal !== undefined) {
    parts.push(`<p class="bad" role="alert">${escapeHtml(form.sourceRefusal)}</p>`);
  }
  known.forEach((_, at) => {
    parts.push(
      `<button type="button" class="pick" id="k-${at}"${attribute("data-post", JSON.stringify({ type: "asSource", known: at }))}${disabled}><b>${escapeHtml(`A new version of ${labels[at]}`)}</b><span>${NEW_VERSION_LINE}</span></button>`,
    );
  });
  parts.push("</div>");
  if (form.sourceBusy) {
    parts.push(`<p class="dim" role="status">${CHECKING_FILE}</p>`);
  }
  parts.push("</div>");
  return parts.join("");
}

/** The body of *form*'s page now. */
export function requirementsFormBody(form: QuestionsForm): string {
  return form.page === "source" ? sourceBody(form) : questionsBody(form);
}

// --- The page, its style and its script ---------------------------------------------------

/** A page token: 32 lowercase hex digits, as the imports' tab draws them. */
const TOKEN_PATTERN = /^[0-9a-f]{32}$/;

/**
 * The form's whole page, through the review tab's `reviewTabPage()` (its CSP, *nonce*): *body* in
 * `#root`, and the script bound to *token* and *generation*. Without a token the page is inert: no
 * script, the body marked `inert`, so a page whose form ended offers nothing. *style* is appended to
 * the form's own (the summary pages' rules).
 */
export function requirementsFormPage(options: {
  nonce: string;
  title: string;
  body: string;
  generation: number;
  token?: string;
  style?: string;
}): string {
  const { nonce, title, body, generation, token, style } = options;
  const live = token !== undefined;
  return reviewTabPage({
    nonce,
    title,
    body: [`<div id="root"${live ? "" : " inert"}>${body}</div>`],
    style: style === undefined ? REQUIREMENTS_FORM_STYLE : `${REQUIREMENTS_FORM_STYLE}\n${style}`,
    script: live ? requirementsFormScript(token, generation) : undefined,
  });
}

/**
 * The mock-up's style over VS Code's theme variables, appended to the review tab's style, as the
 * Link Requirements tab maps its own; sizes are the mock-up's.
 */
export const REQUIREMENTS_FORM_STYLE = `:root{--bg:var(--vscode-editor-background);--side:var(--vscode-sideBar-background);
--ink:var(--vscode-foreground);--strong:var(--vscode-settings-headerForeground);--dim:var(--vscode-descriptionForeground);
--line:var(--vscode-panel-border);--field:var(--vscode-input-background);--edge:var(--vscode-input-border,var(--vscode-panel-border));
--hover:var(--vscode-list-hoverBackground);--btn:var(--vscode-button-background);--btn-ink:var(--vscode-button-foreground);
--btn-hover:var(--vscode-button-hoverBackground);--focus:var(--vscode-focusBorder);--bad:var(--vscode-errorForeground)}
*{box-sizing:border-box;min-width:0}[hidden]{display:none!important}
html,body{height:100%}
body{margin:0;padding:0;background:var(--bg);color:var(--ink);font-family:var(--vscode-font-family);font-size:15px;line-height:1.5;overflow:hidden}
#root{height:100%;overflow:auto}#root[inert]{opacity:.6}
.wrap{max-width:760px;margin:0 auto;padding:24px clamp(16px,4vw,48px) 60px}
button,select,input{font:inherit;color:inherit;border:1px solid var(--edge);background:var(--field);border-radius:4px;padding:6px 12px;min-height:36px}
button{cursor:pointer}button:hover:not(:disabled){background:var(--hover)}button:disabled{cursor:default;opacity:.6}
:focus{outline:none}:focus-visible{outline:2px solid var(--focus);outline-offset:1px}
h1{font-size:24px;line-height:1.2;font-weight:600;color:var(--strong);margin:0;overflow-wrap:anywhere}
.dim{font-size:13px;color:var(--dim)}p{margin:6px 0;max-width:74ch}
.q{padding:16px 0;border-bottom:1px solid var(--line)}.q h2{margin:0 0 8px;font-size:17px;font-weight:600;color:var(--strong)}
.sel{display:block;width:100%;min-height:40px;text-align:left;background:var(--field);border:1px solid var(--edge);padding:6px 34px 6px 12px;font-size:15px;color:var(--dim);overflow-wrap:anywhere;background-image:linear-gradient(45deg,transparent 50%,currentColor 50%),linear-gradient(-45deg,transparent 50%,currentColor 50%);background-size:6px 6px;background-position:calc(100% - 18px) 52%,calc(100% - 12px) 52%;background-repeat:no-repeat}.sel.on{color:var(--strong)}
.pop{margin-top:4px;padding:8px;background:var(--side);border:1px solid var(--edge);border-radius:4px}
.pop input[type=text]{width:100%;min-height:36px;font-size:15px;padding:4px 10px;margin-bottom:6px;color:var(--strong)}
.lst{max-height:270px;overflow:auto}.it{display:grid;grid-template-columns:18px 170px minmax(0,1fr);gap:12px;align-items:center;padding:7px 8px;cursor:pointer;border-radius:3px}.it:hover{background:var(--hover)}
.it input{width:17px;height:17px;min-height:0;margin:0;padding:0;accent-color:var(--btn)}.it b{color:var(--strong);font-weight:600;overflow-wrap:anywhere}.it span{color:var(--dim);overflow-wrap:anywhere}
.it.no{grid-template-columns:18px minmax(0,1fr);border-top:1px solid var(--line);margin-top:4px;border-radius:0}.it.no b{font-weight:400}
.cnt{margin:2px 8px 4px;color:var(--dim)}
.sub{margin:14px 0 0}.sub>p{margin:0 0 6px}.v{display:grid;grid-template-columns:minmax(0,220px) 100px minmax(0,1fr);gap:12px;align-items:center;padding:4px 0}.v.wide{grid-template-columns:minmax(0,220px) 180px minmax(0,1fr)}.v code{color:var(--strong);overflow-wrap:anywhere;font-family:var(--vscode-editor-font-family),monospace;background:none;padding:0;border-radius:0}.v .n{color:var(--dim)}.v select{width:190px;min-height:34px;font-size:15px;padding:2px 8px}
.q .bad,.bad{color:var(--bad);margin:10px 0 0}.q .eg{color:var(--dim);margin:8px 0 0}
.pick{display:block;width:100%;text-align:left;padding:14px 16px;margin:0 0 10px;background:var(--side);border:1px solid var(--edge);border-radius:4px}.pick b{display:block;color:var(--strong);font-size:16px;margin-bottom:4px}.pick span{color:var(--dim)}
.name{display:grid;gap:4px;margin:-2px 0 14px 16px;color:var(--dim);font-size:13px}.name input{max-width:420px;font-size:15px;color:var(--strong)}
.go{display:flex;flex-wrap:wrap;gap:16px;align-items:center;padding:22px 0}
.pri{background:var(--btn);border-color:var(--btn);color:var(--btn-ink);font-weight:600;min-height:42px;padding:8px 24px}.pri:hover:not(:disabled){background:var(--btn-hover)}.pri:disabled{background:var(--field);border-color:var(--edge);color:var(--dim);opacity:1}
@media(max-width:760px){.it{grid-template-columns:18px minmax(0,1fr)}.it span{grid-column:2}.v,.v.wide{grid-template-columns:minmax(0,1fr)}}`;

/**
 * The form's script, bound to the page's *token* and first *generation*. It posts each change
 * with the token and the generation of the render it was made on: a checkbox's row (`on`), a
 * level's select (`level`, `-1` for *Choose…*), a button (the name field's text with
 * *Another file*, the delivery field's text, `null` without one, with **Import**). A render the
 * tab posts replaces `#root`'s body and the generation; the open list, its search text, the
 * scroll of the page and of the list, the delivery field's text and the focus are put back. A
 * click on a closed list opens it (one at a time) and focuses its search box, a click outside
 * closes it, Escape closes it and focuses it. A button marked `data-needs` is enabled only while
 * the field it names holds a non-blank text.
 */
export function requirementsFormScript(token: string, generation: number): string {
  if (!TOKEN_PATTERN.test(token)) {
    throw new Error("a form token is 32 lowercase hex digits");
  }
  if (!Number.isSafeInteger(generation) || generation < 0) {
    throw new Error("a form generation is a whole number");
  }
  return `(() => {
  const vscode = acquireVsCodeApi();
  const token = "${token}";
  let generation = ${generation};
  const root = document.getElementById("root");
  const byId = (id) => document.getElementById(id);
  let open = null;
  let find = "";
  const post = (message) => vscode.postMessage(Object.assign(message, { token, generation }));
  const filter = () => {
    const pop = open === null ? null : byId("p-" + open);
    if (!pop) return;
    const query = find.trim().toLowerCase();
    let found = 0;
    for (const row of pop.querySelectorAll(".lst label")) {
      const hit = query === "" || row.textContent.toLowerCase().includes(query);
      row.hidden = !hit;
      if (hit) found += 1;
    }
    const nothing = pop.querySelector("[data-nothing]");
    if (nothing) nothing.hidden = found > 0;
  };
  const setOpen = (list, keep) => {
    if (open !== null) {
      const pop = byId("p-" + open);
      const box = byId("b-" + open);
      if (pop) pop.hidden = true;
      if (box) box.setAttribute("aria-expanded", "false");
    }
    open = null;
    if (!keep) find = "";
    if (list === null) return;
    const pop = byId("p-" + list);
    const box = byId("b-" + list);
    if (!pop || !box) return;
    open = list;
    pop.hidden = false;
    box.setAttribute("aria-expanded", "true");
    const search = byId("f-" + list);
    if (search) search.value = find;
    filter();
  };
  const listOf = (list) => {
    const pop = list === null ? null : byId("p-" + list);
    return pop ? pop.querySelector(".lst") : null;
  };
  const needs = () => {
    for (const button of root.querySelectorAll("button[data-needs]")) {
      const field = byId(button.dataset.needs);
      button.disabled = !field || field.value.trim() === "";
    }
  };
  window.addEventListener("message", (event) => {
    const render = event.data;
    if (!render || render.type !== "render" || typeof render.body !== "string") return;
    const active = document.activeElement;
    const focused = active && active.id ? active.id : null;
    const y = root.scrollTop;
    const was = open;
    const before = listOf(was);
    const listY = before ? before.scrollTop : 0;
    const field = byId("version");
    const typed = field ? field.value : null;
    open = null;
    generation = render.generation;
    root.innerHTML = render.body;
    const kept = byId("version");
    if (kept && typed !== null && !kept.disabled) kept.value = typed;
    needs();
    setOpen(was, true);
    const after = listOf(open);
    if (after) after.scrollTop = listY;
    root.scrollTop = y;
    const target = focused === null ? null : byId(focused);
    if (target) target.focus({ preventScroll: true });
  });
  document.addEventListener("click", (event) => {
    const box = event.target.closest("[data-open]");
    if (box) {
      const list = box.dataset.open;
      setOpen(open === list ? null : list, false);
      const search = open === null ? null : byId("f-" + open);
      (search || box).focus();
      return;
    }
    if (open !== null && !event.target.closest(".pop")) setOpen(null, false);
    const button = event.target.closest("button[data-post]");
    if (!button || button.disabled) return;
    const message = JSON.parse(button.dataset.post);
    if (message.type === "newSource") {
      const name = byId("name");
      message.name = name ? name.value : null;
    }
    if (message.type === "import") {
      const version = byId("version");
      message.version = version ? version.value : null;
    }
    post(message);
  });
  document.addEventListener("change", (event) => {
    const target = event.target;
    const data = target.dataset ? target.dataset.post : undefined;
    if (data === undefined || target.tagName === "BUTTON") return;
    const message = JSON.parse(data);
    if (target.tagName === "SELECT") message.level = Number(target.value);
    else message.on = Boolean(target.checked);
    post(message);
  });
  document.addEventListener("input", (event) => {
    const target = event.target;
    if (target.dataset && target.dataset.find !== undefined) {
      find = target.value;
      filter();
    }
    if (target.id === "version") needs();
  });
  document.addEventListener("keydown", (event) => {
    if (event.key !== "Escape" || open === null) return;
    const box = byId("b-" + open);
    setOpen(null, false);
    if (box) box.focus();
    event.preventDefault();
  });
})();`;
}
