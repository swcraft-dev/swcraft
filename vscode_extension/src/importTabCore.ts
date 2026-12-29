// Pure logic of the imports' tab: the page an import's report and its buttons are shown in, the
// buttons each step offers, the tab's script and the check of what it posts, the tab controller
// (`ImportTabs`, its one-click pages and its form pages) and the flows (`importRequirementsFlow()`
// with its questions `askRequirementsQuestions()` and its summary, `importComponentFlow()`,
// `applyFlow()`, which runs `swcraft links apply`). No `vscode` import: it runs
// under plain `node --test` with scripted fakes; exchangeFlows.ts hands in the dialogs and the
// runs, and commands.ts the webview.
//
// The page is the review tab's form, built by its own helper `reviewTabPage()` (its CSP with a
// fresh nonce, its style and document), never a copy: the report rendered as Markdown, the
// buttons in the review tab's `approve` and `reject` styles, the line beside them in its `wait`
// style, a warning in its `warn` yellow. A tab, not a non-modal question, so the choice cannot
// slide into the notification bell while the report is read.
//
// The boundary: this is **not the review channel**. Nothing here reads or writes a pending or a
// decision record, files anything under `reviews/`, computes a digest or writes an audit record.
// Of `reviewCore.ts` it imports the page helper and the HTML escape only, and it imports no file
// system module. An import's decision is one click in a tab its own command opened, and it runs
// that command's next CLI run, nothing else.
//
// The report is Markdown (`importReportMarkdown()`), rendered by VS Code's built-in
// `markdown.api.render`, handed in as a function (escaped text when it is absent or throws). The
// renderer's HTML is placed as it is: the page's CSP (`default-src 'none'`, script and style by
// nonce alone) keeps a script or event handler in it from running, and the tab's script binds the
// buttons of `.actions` alone.

import { randomBytes } from "node:crypto";
import * as path from "node:path";
import {
  type ApplyDocument,
  type ApplyRunOptions,
  type ApplySummary,
  applyDocumentOf,
  applyPreview,
} from "./applyCore";
import { BUSY_REFUSAL } from "./busyRefusal";
import {
  type AppliedRunWording,
  type CapturedRun,
  COMPONENT_IMPORT_REPORT_TITLE,
  COMPONENT_MARKDOWN_HEADING,
  codeFence,
  componentDryRunOutcome,
  errorText,
  escapeMarkdown,
  formStepOf,
  IMPORT_APPLY_BUTTON,
  IMPORT_CANCEL_BUTTON,
  IMPORT_CHECK_MODEL_BUTTON,
  IMPORT_RUN_WORDING,
  IMPORT_UPDATE_BUTTON,
  type ImportReport,
  importAppliedOutcome,
  importDoneMessage,
  importDryRunOutcome,
  LINKS_APPLY_MARKDOWN_HEADING,
  NOTHING_WRITTEN_LINE,
  parseRequirementsSummary,
  parseRequirementsSurvey,
  QUESTIONS_OPEN_EXIT,
  REQUIREMENTS_IMPORT_TITLE,
  type RequirementsSourceAnswer,
  type RequirementsSummary,
  type RequirementsSurvey,
  SHOW_UPDATE_BUTTON,
} from "./commandCore";
import {
  acceptQuestionsMessage,
  adoptSurvey,
  applyQuestionsMessage,
  deriveDraft,
  draftInput,
  newQuestionsForm,
  type QuestionsMessage,
  questionsNeeded,
  type RequirementsDraft,
  requirementsFormBody,
  requirementsFormPage,
  sourceAnswered,
  sourceOpen,
} from "./importQuestionsPage";
import {
  acceptDoneMessage,
  acceptSummaryMessage,
  doneBody,
  IMPORTING,
  newSummaryForm,
  PREPARING_SUMMARY,
  SUMMARY_STYLE,
  type SummaryForm,
  summaryFormBody,
  versionAsked,
  workingBody,
} from "./importSummaryPage";
import { escapeHtml, reviewTabPage } from "./reviewCore";

/** The imports' tab's webview view type. */
export const IMPORT_TAB_VIEW_TYPE = "swcraft.import";

/** What one button of the tab asks the host to do. */
export type ImportAction = "apply" | "showUpdate" | "cancel" | "checkModel";

/** One button: its action, its label and whether it is the primary (the review tab's Approve style). */
export interface ImportTabButton {
  action: ImportAction;
  label: string;
  primary: boolean;
}

/** What the tab shows: one report, and the buttons and line of this step. */
export interface ImportTabView {
  /** The tab's title and the page's heading: *Component Import Report*, *Import Requirements*. */
  title: string;
  /**
   * The extension's word for the run: *Dry run*, *Update dry run*, *Import*, *Update*. With *file*,
   * the meta line under the heading; a page with neither has none (the links' write, which imports
   * no file).
   */
  run?: string;
  /** The imported file; the page shows its name only. */
  file?: string;
  report: ImportReport;
  /** No buttons: a refused dry run, a failed applied run, a decided step. */
  buttons: readonly ImportTabButton[];
  /** The line beside the buttons: the done line beside **Check Model**; none beside **Write** or **Show Update**, whose report already says what they do. */
  status?: string;
}

/** The one line a page shows above a report the Markdown renderer could not render. */
export const IMPORT_REPORT_PLAIN_LINE =
  "The Markdown renderer is not available; the report is shown as plain text.";

/**
 * How the page shows its report: the HTML the Markdown renderer returned, the
 * plain-text fallback (the CLI's text escaped in one `<pre>`, the notes in
 * paragraphs, under {@link IMPORT_REPORT_PLAIN_LINE}), or a page a flow builds of its own from the
 * run's document, every value in it escaped by its builder, with the style its classes take.
 */
export type ImportReportRendering =
  | { kind: "markdown"; html: string }
  | { kind: "plain" }
  | { kind: "page"; html: string; style: string };

/** A Markdown renderer: VS Code's `markdown.api.render` in the host, a stub in the tests. */
export type MarkdownRenderer = (markdown: string) => unknown;

/**
 * The CLI's Markdown report as the tab shows it: a component report's heading is the file's name
 * alone, since the tab's title already says the rest; `swcraft links apply`'s heading line is the
 * tab's title, so it is dropped with the blank lines after it; anything else is shown unchanged.
 * The CLI's own file keeps its heading.
 */
export function tabReportMarkdown(markdown: string): string {
  if (markdown.startsWith(COMPONENT_MARKDOWN_HEADING)) {
    return `# ${markdown.slice(COMPONENT_MARKDOWN_HEADING.length)}`;
  }
  if (markdown.startsWith(`${LINKS_APPLY_MARKDOWN_HEADING}\n`)) {
    return markdown.slice(markdown.indexOf("\n") + 1).replace(/^\n+/, "");
  }
  return markdown;
}

/**
 * *report* as the Markdown the tab renders: the CLI's own Markdown report (`report.markdown`, the
 * `--report` file of an exit 0) through {@link tabReportMarkdown}, or else the CLI's text in a
 * fenced code block ({@link codeFence}, no info string, so it renders verbatim). Both trailing-
 * trimmed. Then each extension line as a paragraph, every Markdown metacharacter escaped
 * (`escapeMarkdown()`), so a file name or path renders as written. A run that printed nothing has
 * no code block. The warnings are not part of it: the page shows them above the report.
 */
export function importReportMarkdown(report: ImportReport): string {
  const parts: string[] = [];
  const cliText = report.cliText.replace(/\s+$/, "");
  const cliMarkdown = report.markdown?.replace(/\s+$/, "");
  if (cliMarkdown !== undefined && cliMarkdown !== "") {
    parts.push(tabReportMarkdown(cliMarkdown));
  } else if (cliText !== "") {
    const fence = codeFence(cliText);
    parts.push(`${fence}\n${cliText}\n${fence}`);
  }
  for (const note of report.notes) {
    parts.push(escapeMarkdown(note));
  }
  return parts.length === 0 ? "" : `${parts.join("\n\n")}\n`;
}

/**
 * *report* rendered by *render*, or the plain-text fallback when there is no renderer, it throws
 * or rejects, or it returns anything but a string.
 */
export async function renderImportReport(
  report: ImportReport,
  render: MarkdownRenderer | undefined,
): Promise<ImportReportRendering> {
  if (render === undefined) {
    return { kind: "plain" };
  }
  try {
    const html = await render(importReportMarkdown(report));
    return typeof html === "string" ? { kind: "markdown", html } : { kind: "plain" };
  } catch {
    return { kind: "plain" };
  }
}

// The import pages' rules for paragraphs and the rendered Markdown, appended to the review tab's
// style by `reviewTabPage()`. A code block is a `<pre>` and takes the review tab's `pre` rule.
// The buttons stay at the window's bottom while the report scrolls: sticky, so they keep their own
// place after the report and its last line always scrolls clear of them; a sticky item cannot leave
// its grid row, hence the column. Nothing slides sideways: a long word or cell wraps in the width.
const IMPORT_MARKDOWN_STYLE = `p { margin: 0; }
body { display: flex; flex-direction: column; padding-bottom: 0; min-height: 100vh; box-sizing: border-box; }
body > * { min-width: 0; }
header, .meta, #report, .plain-note, #report p { overflow-wrap: anywhere; }
.actions { position: sticky; bottom: 0; margin: auto -24px 0; padding: 12px 24px;
  background: var(--vscode-editor-background); border-top: 1px solid var(--vscode-panel-border); }
.markdown { display: grid; gap: 10px; min-width: 0; }
.markdown > * { margin: 0; }
.markdown h1, .markdown h2, .markdown h3, .markdown h4 { margin: 0; font-size: 14px; font-weight: 600; }
.markdown ul, .markdown ol { margin: 0; padding-left: 22px; }
.markdown code { font-family: var(--vscode-editor-font-family); font-size: var(--vscode-editor-font-size); }
.markdown :not(pre) > code { padding: 1px 4px; border-radius: 3px;
  background: var(--vscode-textCodeBlock-background); }
.markdown pre code { padding: 0; background: none; }
.markdown table { border-collapse: collapse; max-width: 100%; }
.markdown th, .markdown td { padding: 4px 10px; text-align: left; overflow-wrap: anywhere;
  border: 1px solid var(--vscode-panel-border); }
.plain-note { font-size: 12px; color: var(--vscode-descriptionForeground); }`;

/** The line beside the disabled buttons while a run started from the tab is busy. */
export const IMPORT_TAB_BUSY_LINE = "Running…";

/** Under a dry run's report: the apply button (**Write**, or **Update** after Show Update) and **Cancel**. */
export function applyButtons(update: boolean): ImportTabButton[] {
  return [
    {
      action: "apply",
      label: update ? IMPORT_UPDATE_BUTTON : IMPORT_APPLY_BUTTON,
      primary: true,
    },
    { action: "cancel", label: IMPORT_CANCEL_BUTTON, primary: false },
  ];
}

/** Under the refusal `--update` resolves (exit 3): **Show Update** and **Cancel**. */
export function showUpdateButtons(): ImportTabButton[] {
  return [
    { action: "showUpdate", label: SHOW_UPDATE_BUTTON, primary: true },
    { action: "cancel", label: IMPORT_CANCEL_BUTTON, primary: false },
  ];
}

/** Under an applied run that exited 0: **Check Model**, the one button. */
export function checkModelButtons(): ImportTabButton[] {
  return [{ action: "checkModel", label: IMPORT_CHECK_MODEL_BUTTON, primary: true }];
}

/** A page token: 32 lowercase hex digits, drawn afresh for every page that offers buttons. */
const TOKEN_PATTERN = /^[0-9a-f]{32}$/;

/** A fresh token for one page. */
export function newImportToken(): string {
  return randomBytes(16).toString("hex");
}

/**
 * The tab's script, bound to the page's *token*. A click disables every button at once, shows
 * {@link IMPORT_TAB_BUSY_LINE} and posts `{ action, token }` once; a disabled button posts nothing.
 * The host decides what the message runs ({@link acceptImportTabMessage}).
 */
export function importTabScript(token: string): string {
  if (!TOKEN_PATTERN.test(token)) {
    throw new Error("an import tab token is 32 lowercase hex digits");
  }
  return `(() => {
  const vscode = acquireVsCodeApi();
  const token = "${token}";
  const status = document.getElementById("status");
  const buttons = Array.from(document.querySelectorAll(".actions > button[data-action]"));
  for (const button of buttons) {
    button.addEventListener("click", () => {
      if (button.disabled) return;
      for (const each of buttons) each.disabled = true;
      status.textContent = ${JSON.stringify(IMPORT_TAB_BUSY_LINE)};
      vscode.postMessage({ action: button.dataset.action, token });
    });
  }
})();`;
}

/**
 * What the controller posts a page shown in place of another tab's page with another report
 * ({@link ImportTabs}): the page's {@link IMPORT_TAB_TOP_SCRIPT} answers it by scrolling to the top.
 */
export const IMPORT_TAB_TOP_MESSAGE = { type: "top" } as const;

/**
 * The script of a page shown in place of another: on {@link IMPORT_TAB_TOP_MESSAGE} it scrolls the
 * window to the top, and does nothing else (it posts nothing and reads no button). Why a message:
 * VS Code replaces a webview's page in a new frame and, when the new frame has loaded, scrolls it to
 * where the old one stood (its webview host's `pre/index.html`, `setInitialScrollPosition`, the
 * workaround for its issue 12865), so a long preview scrolled down at **Write** left the page of what
 * was written open far below its heading. A message posted after the page is set is held until that
 * restore has run and handed over after it, so the top it asks for is the last word.
 */
export const IMPORT_TAB_TOP_SCRIPT = `window.addEventListener("message", (event) => {
  const message = event.data;
  if (message && message.type === "top") window.scrollTo(0, 0);
});`;

/**
 * *view* as the tab's page, through `reviewTabPage()`: the heading and, for a view with a run and
 * a file, the meta line (the run, the file's name), the warning block when there is one, the report as *rendering* gives it (the
 * renderer's HTML in `<div id="report" class="markdown">`, a flow's own page in `<div id="report"
 * class="page">` with its style, or the fallback: the plain line, the CLI's text escaped in one
 * `<pre>`, the notes as paragraphs), then, only with buttons, the buttons and the line beside them,
 * which stay in view at the bottom. Everything else is escaped; the renderer's HTML and a flow's
 * page, escaped by its builder, are the pieces placed as they are, under the CSP.
 *
 * *busy* renders every button disabled with {@link IMPORT_TAB_BUSY_LINE} and no script, so a page
 * rebuilt during a run offers nothing. *token* is required with live buttons; a page without them
 * carries no script but, with *top*, {@link IMPORT_TAB_TOP_SCRIPT}, which offers nothing either.
 * No button has `autofocus`.
 */
export function importTabHtml(
  view: ImportTabView,
  options: {
    nonce: string;
    rendering: ImportReportRendering;
    token?: string;
    busy?: boolean;
    top?: boolean;
  },
): string {
  const { nonce, rendering, token, busy = false, top = false } = options;
  const body = ["<header>", `<h1>${escapeHtml(view.title)}</h1>`];
  if (view.run !== undefined && view.file !== undefined) {
    body.push(
      `<div class="meta"><span>Run <b>${escapeHtml(view.run)}</b></span><span>File <b>${escapeHtml(
        path.basename(view.file),
      )}</b></span></div>`,
    );
  }
  body.push("</header>");
  const warnings = view.report.warnings ?? [];
  if (warnings.length > 0) {
    body.push(
      `<pre id="warning"><span class="warn">${warnings.map(escapeHtml).join("\n")}</span></pre>`,
    );
  }
  if (rendering.kind === "markdown") {
    body.push(`<div id="report" class="markdown">\n${rendering.html}\n</div>`);
  } else if (rendering.kind === "page") {
    body.push(`<div id="report" class="page">\n${rendering.html}\n</div>`);
  } else {
    body.push(`<p class="plain-note">${escapeHtml(IMPORT_REPORT_PLAIN_LINE)}</p>`);
    const cliText = view.report.cliText.replace(/\s+$/, "");
    if (cliText !== "") {
      body.push(`<pre id="report">\n${escapeHtml(cliText)}</pre>`);
    }
    for (const note of view.report.notes) {
      body.push(`<p>${escapeHtml(note)}</p>`);
    }
  }
  const style =
    rendering.kind === "page"
      ? `${IMPORT_MARKDOWN_STYLE}\n${rendering.style}`
      : IMPORT_MARKDOWN_STYLE;
  const topScript = top ? IMPORT_TAB_TOP_SCRIPT : undefined;
  if (view.buttons.length === 0) {
    return reviewTabPage({ nonce, title: view.title, body, style, script: topScript });
  }
  if (!busy && token === undefined) {
    throw new Error("a page with live buttons carries its token");
  }
  const disabled = busy ? " disabled" : "";
  body.push('<div class="actions">');
  for (const button of view.buttons) {
    const cls = button.primary ? "approve" : "reject";
    body.push(
      `<button type="button" class="${cls}" data-action="${button.action}"${disabled}>${escapeHtml(button.label)}</button>`,
    );
  }
  const line = busy ? IMPORT_TAB_BUSY_LINE : (view.status ?? "");
  body.push(`<span id="status" class="wait" role="status">${escapeHtml(line)}</span>`, "</div>");
  const buttonScript = busy || token === undefined ? undefined : importTabScript(token);
  const scripts = [buttonScript, topScript].filter((each) => each !== undefined);
  const script = scripts.length === 0 ? undefined : scripts.join("\n");
  return reviewTabPage({ nonce, title: view.title, body, style, script });
}

/** The choice a page is waiting for: its token and the actions its buttons offer. */
export interface PendingImportChoice {
  token: string;
  actions: readonly ImportAction[];
}

/**
 * The action *message* asks for, or `undefined` when it runs nothing. Fails closed: a choice must
 * be waiting (*pending*; none while busy, after a click or after the tab moved on), the message an
 * object carrying exactly that page's token, its action one the page offers.
 */
export function acceptImportTabMessage(
  message: unknown,
  pending: PendingImportChoice | undefined,
): ImportAction | undefined {
  if (pending === undefined || typeof message !== "object" || message === null) {
    return undefined;
  }
  const { action, token } = message as Record<string, unknown>;
  if (token !== pending.token || typeof action !== "string") {
    return undefined;
  }
  return pending.actions.find((each) => each === action);
}

// --- The tab's controller and the imports' flows ------------------------------------
//
// One tab per report title, reused by the next report of that title; one choice per page, ended by
// a click, the tab's close or a newer flow of the same title; one flow of a title at a time.

/** What the controller needs of one webview tab: `vscode.WebviewPanel` in the host. */
export interface ImportTabPanel {
  setHtml(html: string): void;
  /** Hand *message* to the page's script: a form page's next render, or {@link IMPORT_TAB_TOP_MESSAGE}. */
  postMessage(message: unknown): void;
  /** Show the tab and give it the focus, so its report is read. */
  reveal(): void;
  dispose(): void;
}

/**
 * A form page of an import's tab ({@link ImportTabs.form}): many messages per page, its state
 * the host's. *page* is the whole page at a generation, live under the form's token or inert
 * without one (no script); *body* is what a render puts in place; *message* takes what the page
 * posted once the controller has checked its token and generation.
 */
export interface ImportFormSpec {
  title: string;
  page(options: { nonce: string; token?: string; generation: number }): string;
  body(): string;
  message(message: Record<string, unknown>): void;
}

/** What a form page's script is posted: its next body, under the generation its messages must name. */
export interface ImportFormRender {
  type: "render";
  generation: number;
  body: string;
}

/** The host's hold on a form page. */
export interface ImportForm {
  /** The page's token: each message it posts carries it. */
  readonly token: string;
  /** Whether the form still takes messages: not ended, its tab neither closed nor replaced. */
  readonly live: boolean;
  /** Post the body afresh, one generation on: a message of an earlier render is then dropped. */
  update(): void;
  /** End the form: its messages are dropped from now on and its page turns inert. */
  end(): void;
  /** Settles once the form has ended: by {@link end}, the tab's close or a newer page or flow. */
  readonly ended: Promise<void>;
}

/** The host's half of the tabs: a new tab for a title, and a fresh nonce for each page. */
export interface ImportTabsHost {
  /**
   * A new tab titled *title*, taking the focus. *events.message* gets what its page posts,
   * *events.disposed* its closing.
   */
  openPanel(
    title: string,
    events: { message: (message: unknown) => void; disposed: () => void },
  ): ImportTabPanel;
  nonce(): string;
  /** A fresh page token; {@link newImportToken} unless a test scripts it. */
  token?(): string;
}

/** One flow's hold on its title, from {@link ImportTabs.begin} to {@link ImportTabs.end}. */
export interface ImportFlowTicket {
  readonly title: string;
  /** Whether the flow waits for a choice of its tab, the one time a newer flow may replace it. */
  waiting: boolean;
}

/** A form page in its tab: its spec, its token and generation, and how it ends. */
interface OpenForm {
  spec: ImportFormSpec;
  ticket: ImportFlowTicket;
  token: string;
  generation: number;
  live: boolean;
  settle: () => void;
}

interface OpenImportTab {
  panel: ImportTabPanel;
  view: ImportTabView;
  rendering: ImportReportRendering;
  /** The form page the tab shows in place of its report, while there is one. */
  form?: OpenForm;
  /** Whether the next page is another report in this tab's place, to open at its top. */
  top?: boolean;
  disposed?: boolean;
  pending?: PendingImportChoice & { resolve: (action: ImportAction | undefined) => void };
}

/** A form message's frame: a plain object carrying the page's token and the generation shown now. */
function formFrame(message: unknown, form: OpenForm): message is Record<string, unknown> {
  if (typeof message !== "object" || message === null || Array.isArray(message)) {
    return false;
  }
  if (Object.getPrototypeOf(message) !== Object.prototype) {
    return false;
  }
  const { token, generation } = message as Record<string, unknown>;
  return token === form.token && generation === form.generation;
}

/**
 * The imports' tabs and the flows that hold them. A flow of a title begins ({@link begin}) only
 * when no other flow of it is busy (running the CLI or rendering a report); a flow going on to
 * Check Model ends its ticket first. A flow waiting for a choice is replaced instead: its choice
 * ends with no action, so it runs nothing, and the new flow's report takes the tab. So two applied
 * runs of one import never run over the model at once, and a page's buttons always belong to the
 * flow that acts on them.
 *
 * A **form page** ({@link form}) is the other kind of page: it takes many messages, each checked
 * against the page's token and the generation of the render it was made on (a message of an
 * earlier render is dropped), and the host posts each next render to the page's script rather
 * than replacing the page, so an open list, its search text, the scroll and the focus survive. Its
 * flow is waiting while the form is live, so a newer flow replaces it as it replaces a choice.
 *
 * A report page set in place of a page with another report (a preview's after a form or an earlier
 * preview, the page of what was written after its preview) opens at its **top**: it carries
 * {@link IMPORT_TAB_TOP_SCRIPT} and is posted {@link IMPORT_TAB_TOP_MESSAGE}. The same report drawn
 * again — busy after a click, or without its buttons after a refused Write — keeps the place VS Code
 * keeps for it, and so does a form page, whose renders keep their own.
 */
export class ImportTabs {
  private readonly tabs = new Map<string, OpenImportTab>();
  private readonly flows = new Map<string, ImportFlowTicket>();

  constructor(private readonly host: ImportTabsHost) {}

  /** Whether a flow of *title* is busy, so a new one would be refused. */
  isBusy(title: string): boolean {
    const flow = this.flows.get(title);
    return flow !== undefined && !flow.waiting;
  }

  /**
   * Begin a flow of *title*: `undefined` while another is busy (the caller refuses), else its
   * ticket. A flow waiting for a choice is replaced; its page is rendered busy until the new
   * report replaces it.
   */
  begin(title: string): ImportFlowTicket | undefined {
    if (this.isBusy(title)) {
      return undefined;
    }
    const tab = this.tabs.get(title);
    if (tab !== undefined && (tab.pending !== undefined || tab.form?.live === true)) {
      this.endChoice(tab);
      this.endForm(tab);
      this.render(tab);
    }
    const ticket: ImportFlowTicket = { title, waiting: false };
    this.flows.set(title, ticket);
    return ticket;
  }

  /** The end of *ticket*'s flow; a flow already replaced ends nothing of its successor's. */
  end(ticket: ImportFlowTicket): void {
    if (this.flows.get(ticket.title) === ticket) {
      this.flows.delete(ticket.title);
    }
  }

  /** Show *view* in its tab, its report as *rendering*, with no choice to make and no button. */
  show(view: ImportTabView, rendering: ImportReportRendering): void {
    this.render(this.tabFor({ ...view, buttons: [] }, rendering));
  }

  /**
   * Show *view* in its tab and wait for one click: the action, or `undefined` when the tab is closed
   * or a newer flow replaces the page first. *ticket*'s flow is waiting until it answers.
   */
  ask(
    ticket: ImportFlowTicket,
    view: ImportTabView,
    rendering: ImportReportRendering,
  ): Promise<ImportAction | undefined> {
    const tab = this.tabFor(view, rendering);
    ticket.waiting = true;
    return new Promise((resolve) => {
      tab.pending = {
        token: this.host.token?.() ?? newImportToken(),
        actions: view.buttons.map((button) => button.action),
        resolve: (action) => {
          ticket.waiting = false;
          resolve(action);
        },
      };
      this.render(tab);
    });
  }

  /**
   * Show *spec*'s form page in its tab (the open one of its title, revealed, or a new one), live
   * under a fresh token at generation 0; a choice or a form the tab held ends first, running
   * nothing. *ticket*'s flow is waiting while the form is live.
   */
  form(ticket: ImportFlowTicket, spec: ImportFormSpec): ImportForm {
    const placeholder: ImportTabView = {
      title: spec.title,
      run: "",
      file: "",
      report: { cliText: "", notes: [] },
      buttons: [],
    };
    const tab = this.tabFor(placeholder, { kind: "plain" });
    let settle: () => void = () => {};
    const ended = new Promise<void>((resolve) => {
      settle = resolve;
    });
    const form: OpenForm = {
      spec,
      ticket,
      token: this.host.token?.() ?? newImportToken(),
      generation: 0,
      live: true,
      settle,
    };
    tab.form = form;
    ticket.waiting = true;
    this.render(tab);
    return {
      token: form.token,
      get live() {
        return form.live;
      },
      update: () => {
        if (!form.live || tab.disposed) {
          return;
        }
        form.generation += 1;
        const render: ImportFormRender = {
          type: "render",
          generation: form.generation,
          body: spec.body(),
        };
        tab.panel.postMessage(render);
      },
      end: () => {
        if (!form.live) {
          return;
        }
        this.endForm(tab);
        if (!tab.disposed && tab.form === form) {
          this.render(tab);
        }
      },
      ended,
    };
  }

  /**
   * *view*'s tab: the open one of its title, revealed, or a new one. A choice or a form the open
   * tab waited for ends first, running nothing. The tab takes the focus so the report is read; no
   * button has `autofocus`.
   */
  private tabFor(view: ImportTabView, rendering: ImportReportRendering): OpenImportTab {
    const open = this.tabs.get(view.title);
    if (open !== undefined) {
      this.endChoice(open);
      this.endForm(open);
      open.form = undefined;
      open.top = open.view.report !== view.report || open.rendering !== rendering;
      open.view = view;
      open.rendering = rendering;
      open.panel.reveal();
      return open;
    }
    const tab: OpenImportTab = {
      view,
      rendering,
      panel: this.host.openPanel(view.title, {
        message: (message) => this.answer(tab, message),
        disposed: () => {
          tab.disposed = true;
          this.endChoice(tab);
          this.endForm(tab);
          if (this.tabs.get(view.title) === tab) {
            this.tabs.delete(view.title);
          }
        },
      }),
    };
    this.tabs.set(view.title, tab);
    return tab;
  }

  /**
   * Render *tab*'s page from its view, or its form's whole page: live under the form's token while
   * it is, else inert. Buttons are live only while a choice waits, under its token; otherwise
   * disabled with no script, so a page rebuilt while hidden offers nothing. A report page of another
   * report than the tab showed opens at its top (the class comment).
   */
  private render(tab: OpenImportTab): void {
    const form = tab.form;
    const top = tab.top === true;
    tab.top = false;
    if (form !== undefined) {
      tab.panel.setHtml(
        form.spec.page({
          nonce: this.host.nonce(),
          token: form.live ? form.token : undefined,
          generation: form.generation,
        }),
      );
      return;
    }
    tab.panel.setHtml(
      importTabHtml(tab.view, {
        nonce: this.host.nonce(),
        rendering: tab.rendering,
        token: tab.pending?.token,
        busy: tab.pending === undefined,
        top,
      }),
    );
    if (top) {
      tab.panel.postMessage(IMPORT_TAB_TOP_MESSAGE);
    }
  }

  /**
   * A message from *tab*'s page; only what `acceptImportTabMessage()` accepts runs, and the choice
   * then ends, so a second click finds none. **Cancel** closes the tab, as the review tab's
   * **Reject** does; any other action re-renders the page busy until the flow's next report.
   */
  private answer(tab: OpenImportTab, message: unknown): void {
    const form = tab.form;
    if (form !== undefined) {
      if (form.live && formFrame(message, form)) {
        form.spec.message(message);
      }
      return;
    }
    const pending = tab.pending;
    const action = acceptImportTabMessage(message, pending);
    if (action === undefined || pending === undefined) {
      return;
    }
    tab.pending = undefined;
    pending.resolve(action);
    if (action === "cancel") {
      tab.panel.dispose();
      return;
    }
    this.render(tab);
  }

  /** End *tab*'s waiting choice, if any, with no action: its flow returns and runs nothing. */
  private endChoice(tab: OpenImportTab): void {
    const pending = tab.pending;
    tab.pending = undefined;
    pending?.resolve(undefined);
  }

  /** End *tab*'s live form, if any: its messages are dropped and its flow stops waiting. */
  private endForm(tab: OpenImportTab): void {
    const form = tab.form;
    if (form === undefined || !form.live) {
      return;
    }
    form.live = false;
    form.ticket.waiting = false;
    form.settle();
  }
}

/** The notification a second start of *label* gets while a flow of it is busy. */
export function importBusyMessage(label: string): string {
  return `SWCraft: ${label} is already running in this window — wait for it to finish.`;
}

/** What one import's flow needs of its host besides the runs. */
export interface ImportFlowHost {
  tabs: ImportTabs;
  /** The command's label (`SPAWNING_COMMAND_LABELS`), named by a start refused while a run of it is busy. */
  label: string;
  /** The executable the runs spawn, named by a run that could not start it. */
  executable: string;
  /** The file to import, from the open dialog; `undefined` when it is cancelled. */
  pickFile(): Promise<string | undefined>;
  /** *report* rendered for its tab (`renderImportReport()` over VS Code's renderer). */
  render(report: ImportReport): Promise<ImportReportRendering>;
  /** Record *run*'s outcome on the panel's item (`recordCliOutcome()`). */
  record(run: CapturedRun): void;
  /** Run `SWCraft: Check Model`. */
  checkModel(): Promise<void>;
  /** Say *message*, a refusal: a notification, and nothing else. */
  refuse(message: string): void;
}

/**
 * The file of a flow of *title* and its ticket; `undefined` when the dialog is cancelled or another
 * flow of *title* is busy (refused with {@link importBusyMessage}), checked before the dialog and
 * again after, since a flow may have begun meanwhile.
 */
async function beginImport(
  host: ImportFlowHost,
  title: string,
): Promise<{ file: string; ticket: ImportFlowTicket } | undefined> {
  if (host.tabs.isBusy(title)) {
    host.refuse(importBusyMessage(host.label));
    return undefined;
  }
  const file = await host.pickFile();
  if (file === undefined) {
    return undefined;
  }
  const ticket = host.tabs.begin(title);
  if (ticket === undefined) {
    host.refuse(importBusyMessage(host.label));
    return undefined;
  }
  return { file, ticket };
}

/** A refused dry run: its report in the tab with no button, and its outcome recorded. */
async function showRefusedDryRun(
  host: DryRunSequenceHost,
  view: Omit<ImportTabView, "report" | "buttons">,
  report: ImportReport,
  run: CapturedRun,
  rendering?: ImportReportRendering,
): Promise<void> {
  host.tabs.show({ ...view, report, buttons: [] }, rendering ?? (await host.render(report)));
  host.record(run);
}

/** What the dry-run sequence needs of its host: the tabs, the renderer and the outcome recorder. */
export type DryRunSequenceHost = Pick<ImportFlowHost, "tabs" | "render" | "record">;

/**
 * The end of every dry-run sequence flow, after the applied run: its report, read by *wording*,
 * replaces the page in the same tab, without buttons. A failed run's outcome is recorded at once;
 * an exit 0 is handed to *succeeded* with its tab, which shows it and records the outcome, in
 * *page* when the flow built one of the run (nothing is rendered then). Answers whether the run
 * exited 0.
 */
async function finishApplied(
  host: DryRunSequenceHost & Pick<ImportFlowHost, "executable">,
  view: Pick<ImportTabView, "title" | "run" | "file">,
  appliedRun: CapturedRun,
  wording: AppliedRunWording,
  succeeded: (done: ImportTabView, rendering: ImportReportRendering) => Promise<void>,
  page?: ImportReportRendering,
): Promise<boolean> {
  const applied = importAppliedOutcome(appliedRun, host.executable, wording);
  const done: ImportTabView = { ...view, report: applied.report, buttons: [] };
  const rendering =
    applied.kind === "imported" && page !== undefined ? page : await host.render(applied.report);
  if (applied.kind !== "imported") {
    host.tabs.show(done, rendering);
    host.record(appliedRun);
    return false;
  }
  await succeeded(done, rendering);
  return true;
}

/**
 * The end of the component import's flow: on exit 0 the tab offers **Check Model** beside *doneLine*,
 * which runs `SWCraft: Check Model` only on a click, after the flow has ended; the page then keeps
 * the report without a button. The outcome is recorded once, right after the report is shown.
 */
async function finishImport(
  host: ImportFlowHost,
  ticket: ImportFlowTicket,
  view: Pick<ImportTabView, "title" | "run" | "file">,
  appliedRun: CapturedRun,
  doneLine: string,
): Promise<void> {
  await finishApplied(host, view, appliedRun, IMPORT_RUN_WORDING, async (done, rendering) => {
    const next = host.tabs.ask(
      ticket,
      { ...done, buttons: checkModelButtons(), status: doneLine },
      rendering,
    );
    host.record(appliedRun);
    if ((await next) === "checkModel") {
      host.tabs.show(done, rendering);
      host.tabs.end(ticket);
      await host.checkModel();
    }
  });
}

/**
 * One flow's dry-run sequence after its dry run: *preview*'s report in *view*'s tab, and *write*
 * only when *offer* holds and the apply button is clicked.
 */
export interface DryRunSequence<R = void> {
  ticket: ImportFlowTicket;
  /** The preview's tab: its title, its run word and its file. */
  view: Pick<ImportTabView, "title" | "run" | "file">;
  previewRun: CapturedRun;
  /**
   * The dry run's report, and whether its Write is offered: a refused dry run's is not; *rendering*,
   * a page of the flow's own shown in place of the rendered report.
   */
  preview: { report: ImportReport; offer: boolean; rendering?: ImportReportRendering };
  /** The buttons under an offered preview: {@link applyButtons}. */
  buttons: ImportTabButton[];
  /** The applied run, started only on the apply button. */
  write(): Promise<CapturedRun>;
  /**
   * Asked on the apply button, before *write*: a refusal's message when the applied run must not
   * start now (the Link Requirements tab's run in progress), else `undefined`.
   */
  writeRefusal?(): string | undefined;
  /** The applied run's end: its report into the same tab ({@link finishApplied}); what it answers is the sequence's. */
  finish(appliedRun: CapturedRun): Promise<R>;
}

/**
 * What came of a dry-run sequence: written, with what *finish* answered; declined; shown with no
 * button; or refused at the apply button with *message*.
 */
export type DryRunSequenceEnd<R> =
  | { answer: "written"; finished: R }
  | { answer: "declined" }
  | { answer: "shown" }
  | { answer: "refused"; message: string };

/**
 * The dry-run sequence the imports and Apply share. A preview not offered is shown without a
 * button and recorded; an offered one waits for one click (nothing stands beside the buttons: the
 * report already says what Write would do), and only the apply action runs *write* and then
 * *finish*. Cancel or a closed tab runs and records nothing. An offered dry run is **not**
 * recorded: the panel item shows the last outcome that ended a flow, and a waiting preview ends
 * none, so a cancelled Apply leaves the item's earlier outcome in place. An apply click
 * *writeRefusal* refuses runs and records nothing: the preview stays without a button and the
 * caller says the refusal.
 */
export async function dryRunSequence<R>(
  host: DryRunSequenceHost,
  sequence: DryRunSequence<R>,
): Promise<DryRunSequenceEnd<R>> {
  const { ticket, view, previewRun, preview } = sequence;
  if (!preview.offer) {
    await showRefusedDryRun(host, view, preview.report, previewRun, preview.rendering);
    return { answer: "shown" };
  }
  const rendering = preview.rendering ?? (await host.render(preview.report));
  const answer = await host.tabs.ask(
    ticket,
    { ...view, report: preview.report, buttons: sequence.buttons },
    rendering,
  );
  if (answer !== "apply") {
    return { answer: "declined" };
  }
  const refusal = sequence.writeRefusal?.();
  if (refusal !== undefined) {
    host.tabs.show({ ...view, report: preview.report, buttons: [] }, rendering);
    return { answer: "refused", message: refusal };
  }
  return { answer: "written", finished: await sequence.finish(await sequence.write()) };
}

// --- The requirements import's form: the source page and the questions page --------------
//
// The form asks the CLI's survey (`--questions`) again after each change, with the draft on stdin,
// and shows what it answers; the CLI holds every rule. The host keeps the newest draft under a
// revision and drops any survey that answers an older one, so two quick changes are both kept and
// an answer arriving late never replaces a newer draft.

/** What the requirements import's questions need of their host. */
export interface RequirementsQuestionsHost {
  tabs: ImportTabs;
  /** The executable the runs spawn, named by a run that could not start it. */
  executable: string;
  /**
   * The survey of *file* (`--questions`), a quiet run: *draft* on its stdin when given
   * (`--answers-on-stdin`), and the source answer when given.
   */
  survey(
    file: string,
    run: { draft?: string; source?: RequirementsSourceAnswer },
  ): Promise<CapturedRun>;
}

/** A survey run as the form reads it: the survey, or the one line its refusal shows on the page. */
export type SurveyRunOutcome =
  | { kind: "survey"; survey: RequirementsSurvey }
  | { kind: "refused"; line: string };

/**
 * The one line a refused quiet run of *what* (the survey, the summary) shows: the CLI's `Error:`
 * lines (else its whole stderr) for a non-zero exit, the extension's sentence for a run that could
 * not start or printed nothing.
 */
function refusalLine(run: CapturedRun, executable: string, what: string): string {
  if (run.spawnFailed) {
    return `The SWCraft CLI could not be started (${executable}).`;
  }
  const errors = run.stderr.split(/\r?\n/).filter((line) => line.startsWith("Error:"));
  const text = errors.length > 0 ? errors.join("\n") : run.stderr.trim();
  if (text !== "") {
    return text;
  }
  return run.exitCode === null
    ? `The ${what} stopped without a word (stopped by a signal).`
    : `The ${what} ended with exit status ${run.exitCode} and printed nothing.`;
}

/**
 * *run*'s survey, or its refusal's line: the CLI's `Error:` lines (else its whole stderr) for a
 * non-zero exit, the extension's sentence for a run that could not start or printed nothing, and
 * the parser's refusal of a document it cannot read. Decided by the exit status, never the text.
 */
export function surveyRunOutcome(run: CapturedRun, executable: string): SurveyRunOutcome {
  if (run.spawnFailed || run.exitCode !== 0) {
    return { kind: "refused", line: refusalLine(run, executable, "survey") };
  }
  try {
    return { kind: "survey", survey: parseRequirementsSurvey(run.stdout) };
  } catch (error) {
    return { kind: "refused", line: errorText(error) };
  }
}

/** What the questions ended in: the survey of the last draft, the draft, the source answer. */
export interface RequirementsAnswered {
  survey: RequirementsSurvey;
  draft: RequirementsDraft;
  source?: RequirementsSourceAnswer;
}

/** The source page's line when the CLI still asks the source question after an answer. */
export const SOURCE_STILL_OPEN = "SWCraft still cannot place this file. Choose again.";

function sameDraft(a: RequirementsDraft, b: RequirementsDraft): boolean {
  return JSON.stringify(a) === JSON.stringify(b);
}

/**
 * The requirements import's questions over *start.survey*, the first survey of *start.file*, in
 * *start.title*'s tab: the source page while the source question is open, then the questions page
 * while a question is open (all six at a first import or with *start.all*; else the open ones), as
 * one form page ({@link ImportTabs.form}). Each change of an answer is a new draft, a quiet survey
 * run with it on stdin, and the page the survey answers; **Show summary** ends the questions with
 * what they came to. *start.draft* and *start.source* carry a draft and an answer kept from before.
 * Answers at once, opening no tab, when nothing is open and all six were not asked for; `undefined`
 * when the tab is closed or a newer flow replaces it.
 */
export function askRequirementsQuestions(
  host: RequirementsQuestionsHost,
  ticket: ImportFlowTicket,
  start: {
    title: string;
    file: string;
    survey: RequirementsSurvey;
    draft?: RequirementsDraft;
    source?: RequirementsSourceAnswer;
    all?: boolean;
  },
): Promise<RequirementsAnswered | undefined> {
  const { title, file } = start;
  const all = start.all === true;
  const form = newQuestionsForm(file, start.survey, {
    all,
    draft: start.draft,
    source: start.source,
  });
  const answered = (): RequirementsAnswered => ({
    survey: form.survey,
    draft: form.draft,
    source: form.source,
  });
  if (form.page === "questions" && !questionsNeeded(form)) {
    return Promise.resolve(answered());
  }
  const first = deriveDraft(form);
  if (form.page === "questions" && !sameDraft(first, form.draft)) {
    form.draft = first;
    form.revision += 1;
  }
  return new Promise((resolve) => {
    let done = false;
    const finish = (value: RequirementsAnswered | undefined) => {
      if (!done) {
        done = true;
        resolve(value);
      }
    };
    const page = host.tabs.form(ticket, {
      title,
      page: (options) =>
        requirementsFormPage({ ...options, title, body: requirementsFormBody(form) }),
      body: () => requirementsFormBody(form),
      message: (message) => receive(message),
    });
    void page.ended.then(() => finish(undefined));
    const conclude = () => {
      page.end();
      finish(answered());
    };
    const survey = async (source: RequirementsSourceAnswer | undefined) => {
      try {
        const run = await host.survey(file, { draft: draftInput(form.draft), source });
        return surveyRunOutcome(run, host.executable);
      } catch (error) {
        return { kind: "refused", line: errorText(error) } as const;
      }
    };
    const check = async (revision: number): Promise<void> => {
      const read = await survey(form.source);
      if (!page.live || revision !== form.revision) {
        return;
      }
      form.answered = revision;
      if (read.kind === "refused") {
        form.refusal = read.line;
        page.update();
        return;
      }
      form.refusal = undefined;
      adoptSurvey(form, read.survey);
      redraft();
    };
    const redraft = () => {
      const next = deriveDraft(form);
      if (!sameDraft(next, form.draft)) {
        form.draft = next;
        form.revision += 1;
        // The refusal was the older draft's; the newer one waits for its own answer.
        form.refusal = undefined;
        void check(form.revision);
      }
      page.update();
    };
    const answerSource = async (
      message: Extract<QuestionsMessage, { type: "asSource" | "newSource" }>,
    ): Promise<void> => {
      const source: RequirementsSourceAnswer =
        message.type === "asSource"
          ? { kind: "new version", key: form.survey.source.known[message.known].key }
          : { kind: "new source", name: message.name ?? form.survey.source.proposedName };
      if (message.type === "newSource" && message.name !== null) {
        form.sourceName = message.name;
      }
      form.sourceBusy = true;
      form.sourceRefusal = undefined;
      page.update();
      const read = await survey(source);
      if (!page.live) {
        return;
      }
      form.sourceBusy = false;
      if (read.kind === "refused" || sourceOpen(read.survey)) {
        form.sourceRefusal = read.kind === "refused" ? read.line : SOURCE_STILL_OPEN;
        page.update();
        return;
      }
      sourceAnswered(form, read.survey, source, all);
      if (!questionsNeeded(form)) {
        conclude();
        return;
      }
      redraft();
    };
    const receive = (raw: Record<string, unknown>) => {
      const message = acceptQuestionsMessage(raw, form);
      if (message === undefined) {
        return;
      }
      if (message.type === "asSource" || message.type === "newSource") {
        void answerSource(message);
        return;
      }
      const effect = applyQuestionsMessage(form, message);
      if (effect === "summary") {
        conclude();
      } else if (effect === "draft") {
        redraft();
      }
    };
    if (form.revision > form.answered) {
      void check(form.revision);
    }
  });
}

// --- The requirements import's flow: the survey, the questions, the summary, the import -------
//
// The file, then the survey (`--questions`) with nothing written; the source page and the questions
// page while the survey asks something; then the summary (`--dry-run --summary`): the summary page
// for a new source, the changes page for a known one; and only on **Import** the applied run with
// the same draft on stdin, the same source answer and `--baseline`, held to the summary's digest by
// `--expect-plan`. The survey and the summary are quiet runs, each shown as a page that waits; the
// applied run writes to the channel, reveals it only when it fails, and is recorded. Every page is a form page of the one tab, so closing it ends
// the flow with nothing written. Exit `3` (questions open) asks the survey again with the draft
// kept; exit `4` (the plan moved) shows the summary again with its line.

/** The summary run's and the applied run's stdin, source answer and `--baseline`, each absent for none. */
export interface RequirementsSummaryRun {
  draft?: string;
  source?: RequirementsSourceAnswer;
  baseline?: string;
}

/** What the requirements import's flow needs of its host besides {@link ImportFlowHost} and the survey. */
export interface RequirementsImportHost
  extends ImportFlowHost,
    Pick<RequirementsQuestionsHost, "survey"> {
  /** The summary of *file* (`--dry-run --summary`), a quiet run. */
  summary(file: string, run: RequirementsSummaryRun): Promise<CapturedRun>;
  /**
   * The applied run of *file* held to *run.expectPlan* (`--expect-plan`): under the run
   * indicator, with its report file, the draft on its stdin, writing to the channel and revealing
   * it only when it fails.
   */
  apply(file: string, run: RequirementsSummaryRun & { expectPlan: string }): Promise<CapturedRun>;
  /** Run `SWCraft: Link Requirements`. */
  linkRequirements(): Promise<void>;
}

/** A summary run as the flow reads it: the summary, questions open (exit `3`), or a refusal. */
export type SummaryRunOutcome =
  | { kind: "summary"; summary: RequirementsSummary }
  | { kind: "questions" }
  | { kind: "refused"; line: string; report: ImportReport };

/**
 * The report a refused quiet run shows in the tab with no button. A refusal once the answers are
 * in effect prints its report on stdout (the refusal, *Nothing was written.* and every key of the
 * file with its fate): that, as printed, with its `Error:` line after it. Any other non-zero exit:
 * the CLI's stderr (or the extension's sentence) and *Nothing was written.*; an exit 0 the form
 * cannot read: *line* (the parser's refusal) and the same last line.
 */
function quietRefusalReport(run: CapturedRun, executable: string, line: string): ImportReport {
  if (!run.spawnFailed && run.exitCode !== 0 && run.stdout.trim() !== "") {
    return { cliText: `${run.stdout}${run.stderr}`, notes: [] };
  }
  if (run.spawnFailed || run.exitCode !== 0) {
    return importDryRunOutcome(run, executable, IMPORT_RUN_WORDING).report;
  }
  return { cliText: "", notes: [line, NOTHING_WRITTEN_LINE] };
}

/**
 * *run*'s summary, *questions* for {@link QUESTIONS_OPEN_EXIT}, or its refusal: the line a page
 * shows and the report the tab shows. Decided by the exit status, never the text.
 */
export function summaryRunOutcome(run: CapturedRun, executable: string): SummaryRunOutcome {
  if (!run.spawnFailed && run.exitCode === QUESTIONS_OPEN_EXIT) {
    return { kind: "questions" };
  }
  if (run.spawnFailed || run.exitCode !== 0) {
    const line = refusalLine(run, executable, "summary");
    return { kind: "refused", line, report: quietRefusalReport(run, executable, line) };
  }
  try {
    return { kind: "summary", summary: parseRequirementsSummary(run.stdout) };
  } catch (error) {
    const line = errorText(error);
    return { kind: "refused", line, report: quietRefusalReport(run, executable, line) };
  }
}

/** Whether *survey* asks anything: the source question, another question or a clash. */
function surveyAsks(survey: RequirementsSurvey): boolean {
  return survey.openQuestions.length > 0 || survey.clashes.length > 0;
}

/** The waiting page's line while the survey reads *file*. */
export function readingLine(file: string): string {
  return `Reading ${path.basename(file)}…`;
}

/**
 * *run* behind a page that waits (the file's name and *line*), a live form page of *title*'s tab,
 * so the tab's close or a newer flow ends the wait: the run's capture and the waiting page, still
 * live, or `undefined` when the page ended before the run answered.
 */
async function whileWaiting(
  host: Pick<ImportFlowHost, "tabs">,
  ticket: ImportFlowTicket,
  where: { title: string; file: string; line: string },
  run: () => Promise<CapturedRun>,
): Promise<{ run: CapturedRun; page: ImportForm } | undefined> {
  const { title, file, line } = where;
  const body = () => workingBody(file, line);
  const page = host.tabs.form(ticket, {
    title,
    page: (options) =>
      requirementsFormPage({ ...options, title, body: body(), style: SUMMARY_STYLE }),
    body,
    message: () => {},
  });
  const result = await run();
  return page.live ? { run: result, page } : undefined;
}

/**
 * A refused quiet run's report in *view*'s tab, with no button, in place of *waiting*, the page
 * that waited for the run; nothing is recorded. Shown only if *waiting* is still live once the
 * report is rendered: a tab closed or a newer flow begun meanwhile is left as it is.
 */
async function showRefused(
  host: Pick<ImportFlowHost, "tabs" | "render">,
  waiting: ImportForm,
  view: Pick<ImportTabView, "title" | "run" | "file">,
  report: ImportReport,
): Promise<void> {
  const rendering = await host.render(report);
  if (waiting.live) {
    host.tabs.show({ ...view, report, buttons: [] }, rendering);
  }
}

/** What the summary page or the changes page ended in. */
type SummaryChoice =
  | { kind: "import"; summary: RequirementsSummary; baseline?: string; digest: string }
  | { kind: "answers" }
  | { kind: "questions"; run: CapturedRun };

/**
 * The summary page or the changes page over *start.summary*, a form page of *start.title*'s tab:
 * **Import** (with the delivery field's text when the file names no version: a version the summary
 * was not run with runs it again by *start.rerun*, so the digest covers it, and **Import** is then
 * clicked on that summary), **Change answers**, and on the changes page **Show changes** (the
 * summary's Markdown report rendered by the host, with **Import** and **Back**). `undefined` when
 * the tab is closed or a newer flow replaces it. **Import** ends the page, shown busy.
 */
function askSummary(
  host: Pick<ImportFlowHost, "tabs" | "render" | "executable">,
  ticket: ImportFlowTicket,
  start: {
    title: string;
    file: string;
    summary: RequirementsSummary;
    baseline?: string;
    moved: boolean;
    rerun: (baseline: string) => Promise<CapturedRun>;
  },
): Promise<SummaryChoice | undefined> {
  const { title } = start;
  const form: SummaryForm = newSummaryForm(start.file, start.summary, {
    baseline: start.baseline,
    moved: start.moved,
  });
  return new Promise((resolve) => {
    let done = false;
    const finish = (value: SummaryChoice | undefined) => {
      if (!done) {
        done = true;
        resolve(value);
      }
    };
    const page = host.tabs.form(ticket, {
      title,
      page: (options) =>
        requirementsFormPage({
          ...options,
          title,
          body: summaryFormBody(form),
          style: SUMMARY_STYLE,
        }),
      body: () => summaryFormBody(form),
      message: (message) => receive(message),
    });
    void page.ended.then(() => finish(undefined));
    const showChanges = async (): Promise<void> => {
      const { report } = form.summary.plan;
      if (form.report === undefined) {
        const rendering = await host.render({ cliText: report, notes: [], markdown: report });
        if (!page.live || done) {
          return;
        }
        form.report =
          rendering.kind === "markdown"
            ? { kind: "markdown", html: rendering.html }
            : { kind: "plain", text: report };
      }
      form.page = "report";
      page.update();
    };
    const rerun = async (version: string): Promise<void> => {
      form.version = version;
      form.busy = PREPARING_SUMMARY;
      form.refusal = undefined;
      page.update();
      const run = await start.rerun(version);
      if (!page.live || done) {
        return;
      }
      form.busy = undefined;
      const read = summaryRunOutcome(run, host.executable);
      if (read.kind === "questions") {
        finish({ kind: "questions", run });
        return;
      }
      if (read.kind === "refused") {
        form.refusal = read.line;
        page.update();
        return;
      }
      form.summary = read.summary;
      form.baseline = version;
      form.moved = false;
      form.report = undefined;
      if (form.page === "report") {
        form.page = "changes";
      }
      page.update();
    };
    const importClicked = (version: string | null): void => {
      if (versionAsked(form) && version !== null && version !== form.baseline) {
        void rerun(version);
        return;
      }
      const digest = form.summary.plan.digest;
      if (digest === null) {
        return;
      }
      form.busy = IMPORTING;
      finish({ kind: "import", summary: form.summary, baseline: form.baseline, digest });
      page.end();
    };
    const receive = (raw: Record<string, unknown>) => {
      if (done) {
        return;
      }
      const message = acceptSummaryMessage(raw, form);
      if (message === undefined) {
        return;
      }
      if (message.type === "answers") {
        // The questions page that follows takes the tab and ends this one.
        finish({ kind: "answers" });
      } else if (message.type === "showChanges") {
        void showChanges();
      } else if (message.type === "back") {
        form.page = "changes";
        page.update();
      } else {
        importClicked(message.version);
      }
    };
  });
}

/**
 * The done page over the approved *summary*, a form page of *title*'s tab: **Link Requirements**
 * and **Check Model**, either ending the page; `undefined` when the tab is closed or a newer flow
 * replaces it.
 */
function askDone(
  host: Pick<ImportFlowHost, "tabs">,
  ticket: ImportFlowTicket,
  title: string,
  summary: RequirementsSummary,
): Promise<"link" | "checkModel" | undefined> {
  return new Promise((resolve) => {
    let ended = false;
    const page = host.tabs.form(ticket, {
      title,
      page: (options) =>
        requirementsFormPage({
          ...options,
          title,
          body: doneBody(summary, ended),
          style: SUMMARY_STYLE,
        }),
      body: () => doneBody(summary, ended),
      message: (raw) => {
        const message = acceptDoneMessage(raw);
        if (message === undefined || ended) {
          return;
        }
        ended = true;
        resolve(message.type);
        page.end();
      },
    });
    void page.ended.then(() => resolve(undefined));
  });
}

/** Where the summary stage went on to: the flow's end, the questions with all six, or the survey again. */
type SummaryStageEnd =
  | { kind: "ended" }
  | { kind: "answers" }
  | { kind: "questions"; run: CapturedRun };

/**
 * The summary stage over the answered *start.draft* and *start.source*: the summary run behind a
 * waiting page, the summary or changes page ({@link askSummary}), and on **Import** the applied run
 * with the same stdin, the source answer, the `--baseline` the summary was run with and its digest.
 * Exit `4` of the applied run shows the summary again with {@link PLAN_MOVED_LINE}; exit `3` of
 * either run goes back to the questions. A refused summary is shown with no button and nothing
 * recorded; the applied run is recorded, a failed one shown with no button, an exit 0 followed by
 * the done page ({@link askDone}), whose click ends the flow before the command it runs.
 */
async function summaryStage(
  host: RequirementsImportHost,
  ticket: ImportFlowTicket,
  start: {
    title: string;
    file: string;
    draft: RequirementsDraft;
    source?: RequirementsSourceAnswer;
  },
): Promise<SummaryStageEnd> {
  const { title, file, source } = start;
  const draft = draftInput(start.draft);
  let baseline: string | undefined;
  let moved = false;
  for (;;) {
    const waited = await whileWaiting(host, ticket, { title, file, line: PREPARING_SUMMARY }, () =>
      host.summary(file, { draft, source, baseline }),
    );
    if (waited === undefined) {
      return { kind: "ended" };
    }
    const { run } = waited;
    const read = summaryRunOutcome(run, host.executable);
    if (read.kind === "questions") {
      return { kind: "questions", run };
    }
    if (read.kind === "refused") {
      await showRefused(host, waited.page, { title, run: "Summary", file }, read.report);
      return { kind: "ended" };
    }
    const choice = await askSummary(host, ticket, {
      title,
      file,
      summary: read.summary,
      baseline,
      moved,
      rerun: (typed) => host.summary(file, { draft, source, baseline: typed }),
    });
    if (choice === undefined) {
      return { kind: "ended" };
    }
    if (choice.kind !== "import") {
      return choice;
    }
    baseline = choice.baseline;
    const applied = await host.apply(file, { draft, source, baseline, expectPlan: choice.digest });
    const step = formStepOf(applied);
    if (step === "questions") {
      return { kind: "questions", run: applied };
    }
    if (step === "summary") {
      moved = true;
      continue;
    }
    const outcome = importAppliedOutcome(applied, host.executable, IMPORT_RUN_WORDING);
    if (outcome.kind !== "imported") {
      const view: ImportTabView = {
        title,
        run: "Import",
        file,
        report: outcome.report,
        buttons: [],
      };
      host.tabs.show(view, await host.render(outcome.report));
      host.record(applied);
      return { kind: "ended" };
    }
    const next = askDone(host, ticket, title, choice.summary);
    host.record(applied);
    const action = await next;
    if (action !== undefined) {
      host.tabs.end(ticket);
      await (action === "link" ? host.linkRequirements() : host.checkModel());
    }
    return { kind: "ended" };
  }
}

/**
 * `SWCraft: Import Requirements`'s flow, in the *Import Requirements* tab: the file picked, the
 * survey, the questions while it asks any ({@link askRequirementsQuestions}), then the summary
 * stage ({@link summaryStage}). **Change answers** returns to the questions with all six and the
 * draft kept; exit `3` asks the survey again with the draft kept, and shows the CLI's refusal when
 * that survey asks nothing. Closing the tab ends the flow with nothing more run; a start while
 * another flow of it is busy (its applied run) is refused, and one while it waits on a page
 * replaces it.
 */
export async function importRequirementsFlow(host: RequirementsImportHost): Promise<void> {
  const title = REQUIREMENTS_IMPORT_TITLE;
  const begun = await beginImport(host, title);
  if (begun === undefined) {
    return;
  }
  const { file, ticket } = begun;
  try {
    let draft: RequirementsDraft = {};
    let source: RequirementsSourceAnswer | undefined;
    let survey: RequirementsSurvey | undefined;
    let all = false;
    // The run that refused with questions open and sent the flow back to the survey.
    let refusedOpen: CapturedRun | undefined;
    for (;;) {
      if (survey === undefined) {
        const asked = { draft: draftInput(draft), source };
        const waited = await whileWaiting(
          host,
          ticket,
          { title, file, line: readingLine(file) },
          () => host.survey(file, asked),
        );
        if (waited === undefined) {
          return;
        }
        const { run } = waited;
        const read = surveyRunOutcome(run, host.executable);
        if (read.kind === "refused") {
          const report = quietRefusalReport(run, host.executable, read.line);
          await showRefused(host, waited.page, { title, run: "Questions", file }, report);
          return;
        }
        if (refusedOpen !== undefined && !surveyAsks(read.survey)) {
          const report = importDryRunOutcome(
            refusedOpen,
            host.executable,
            IMPORT_RUN_WORDING,
          ).report;
          await showRefused(host, waited.page, { title, run: "Summary", file }, report);
          return;
        }
        refusedOpen = undefined;
        survey = read.survey;
      }
      const answered = await askRequirementsQuestions(host, ticket, {
        title,
        file,
        survey,
        draft,
        source,
        all,
      });
      if (answered === undefined) {
        return;
      }
      survey = answered.survey;
      draft = answered.draft;
      source = answered.source;
      all = false;
      const next = await summaryStage(host, ticket, { title, file, draft, source });
      if (next.kind === "ended") {
        return;
      }
      if (next.kind === "answers") {
        all = true;
      } else {
        refusedOpen = next.run;
        survey = undefined;
      }
    }
  } finally {
    host.tabs.end(ticket);
  }
}

/**
 * `SWCraft: Import Component`'s flow: the file picked, `swcraft import component --dry-run`, its
 * report in the *Component Import Report* tab with **Write** and **Cancel**, and the applied run
 * (the last dry run's argv without `--dry-run`) only on the apply button. A dry run with exit
 * status 3 (`UPDATE_RESOLVES_EXIT`) offers **Show Update** and **Cancel**; Show Update runs the
 * `--dry-run --update` preview into the same tab, then offering **Update** and **Cancel**. The
 * offer is decided by the exit status, never the refusal's text. Every other refused dry run is
 * shown without a button and recorded. Cancel or a closed tab runs and records nothing. A start
 * while another flow of it is busy is refused.
 */
export async function importComponentFlow(
  host: ImportFlowHost,
  run: (file: string, options: { dryRun: boolean; update: boolean }) => Promise<CapturedRun>,
): Promise<void> {
  const title = COMPONENT_IMPORT_REPORT_TITLE;
  const begun = await beginImport(host, title);
  if (begun === undefined) {
    return;
  }
  const { file, ticket } = begun;
  try {
    const tabView = (word: string) => ({ title, run: word, file });
    let update = false;
    let previewRun = await run(file, { dryRun: true, update });
    let preview = componentDryRunOutcome(previewRun, host.executable, update);
    if (preview.kind === "updateResolves") {
      const offer = await host.tabs.ask(
        ticket,
        { ...tabView("Dry run"), report: preview.report, buttons: showUpdateButtons() },
        await host.render(preview.report),
      );
      if (offer !== "showUpdate") {
        return;
      }
      update = true;
      previewRun = await run(file, { dryRun: true, update });
      preview = componentDryRunOutcome(previewRun, host.executable, update);
    }
    // The buttons are offered whatever the report says, `unchanged` included.
    await dryRunSequence(host, {
      ticket,
      view: tabView(update ? "Update dry run" : "Dry run"),
      previewRun,
      preview: { report: preview.report, offer: preview.kind === "report" },
      buttons: applyButtons(update),
      write: () => run(file, { dryRun: false, update }),
      finish: (appliedRun) =>
        finishImport(
          host,
          ticket,
          tabView(update ? "Update" : "Import"),
          appliedRun,
          importDoneMessage(file),
        ),
    });
  } finally {
    host.tabs.end(ticket);
  }
}

// --- Apply in the imports' dry-run sequence ------------------------------------------
//
// An Apply flow opens the preview in its words' tab with **Write** and **Cancel**, the imports'
// tab and buttons, with no meta line; Write runs the applied run bound to the previewed plan by
// `--expect-plan`, and the same tab turns into the page of what was written. No modal and no notification: the done line goes to
// the output channel. The Link Requirements tab's *Write … to the model…* runs it over
// `swcraft links apply`, in its own tab and with linkingTab.ts's words.

/** One Apply flow's words: its tab's title, its runs' lines, its done lines. */
export interface ApplyFlowWords {
  title: string;
  /** The lines of a stopped, failed or applied-before-the-report run. */
  runLines: AppliedRunWording;
  /** The done line of an applied run, from its document's summary. */
  done: (summary: ApplySummary) => string;
  /** The done line of an applied run whose document cannot be read. */
  plainDone: string;
}

/** What an Apply flow needs of its host besides the dry-run sequence's. */
export interface ApplyFlowHost extends DryRunSequenceHost {
  /** The executable the runs spawn, named by a run that could not start it. */
  executable: string;
  /** Reload the files the tab shows after the applied run, whatever it came to. */
  reload(): void;
  /** One plain line in the output channel: the applied run's done line. */
  log(line: string): void;
  /** Say *message*, a refusal: a notification, and nothing else. */
  refuse(message: string): void;
  /**
   * Asked on **Write**, before the applied run: the host's refusal when it can no longer write
   * (its state may have moved while the preview waited), else `undefined`.
   */
  writeRefusal(): string | undefined;
  /** The preview's page of a dry run whose document was read, in place of its rendered Markdown report. */
  previewPage(document: ApplyDocument): { html: string; style: string };
  /**
   * The page of what was written, from the applied run's document, in place of its rendered
   * Markdown report; for a document that cannot be read, the report is rendered.
   */
  resultPage(document: ApplyDocument): { html: string; style: string };
}

/** What the Apply flow ended in: applied (or nothing to apply), or stopped. */
export type ApplyFlowOutcome = "applied" | "stopped";

/**
 * An Apply flow (with linkingTab.ts's `LINKS_APPLY_FLOW_WORDS`, the links' write): the dry run, its
 * preview in the *words*' tab, which carries no meta line ({@link applyPreview}; the host's
 * *previewPage* of the dry run's document when it is read) through {@link dryRunSequence}
 * (**Write** and **Cancel** under a plan that writes something; no button under *No change.* or a
 * refused or unreadable dry run), and on Write the applied run with `--expect-plan`, the host's
 * *reload*, in the same tab the host's *resultPage* of the applied run's document (read as strictly
 * as the dry run's, {@link applyDocumentOf}) or else its report, its outcome recorded and, on exit 0,
 * its done line (the words' *done* of the document's summary, *plainDone* without one) in the
 * channel. A failed applied run shows its report and its line as the imports' does. Write re-asks
 * *writeRefusal* first (the host may have moved meanwhile); a refusal runs and records nothing and
 * is said through *refuse*. The dry run is recorded only when its preview offers no Write. Answers *applied* for an exit-0 applied run or a plan with no
 * change, *stopped* otherwise. A start while another Apply flow holds the tab is refused with
 * `BUSY_REFUSAL`.
 */
export async function applyFlow(
  host: ApplyFlowHost,
  run: (options: ApplyRunOptions) => Promise<CapturedRun>,
  words: ApplyFlowWords,
): Promise<ApplyFlowOutcome> {
  const ticket = host.tabs.begin(words.title);
  if (ticket === undefined) {
    host.refuse(BUSY_REFUSAL);
    return "stopped";
  }
  try {
    const previewRun = await run({ dryRun: true });
    const preview = applyPreview(previewRun, host.executable, words.runLines);
    const expectPlan = preview.kind === "write" ? preview.document.plan : undefined;
    const page = preview.kind === "shown" ? undefined : host.previewPage(preview.document);
    const ended = await dryRunSequence(host, {
      ticket,
      view: { title: words.title },
      previewRun,
      preview: {
        report: preview.report,
        offer: expectPlan !== undefined,
        rendering: page === undefined ? undefined : { kind: "page", ...page },
      },
      buttons: applyButtons(false),
      writeRefusal: () => host.writeRefusal(),
      write: () => {
        if (expectPlan === undefined) {
          // dryRunSequence runs write only for an offered preview, and only a plan offers one.
          throw new Error("applyFlow: Write was offered without a previewed plan");
        }
        return run({ dryRun: false, expectPlan });
      },
      finish: (appliedRun) => {
        host.reload();
        const written =
          appliedRun.exitCode === 0
            ? applyDocumentOf(appliedRun.stdout, { dryRun: false })
            : undefined;
        const result = written === undefined ? undefined : host.resultPage(written);
        return finishApplied(
          host,
          { title: words.title },
          appliedRun,
          words.runLines,
          async (done, rendering) => {
            host.tabs.show(done, rendering);
            host.record(appliedRun);
            host.log(written === undefined ? words.plainDone : words.done(written.summary));
          },
          result === undefined ? undefined : { kind: "page", ...result },
        );
      },
    });
    if (ended.answer === "written") {
      return ended.finished ? "applied" : "stopped";
    }
    if (ended.answer === "refused") {
      host.refuse(ended.message);
      return "stopped";
    }
    return preview.kind === "noChange" ? "applied" : "stopped";
  } finally {
    host.tabs.end(ticket);
  }
}
