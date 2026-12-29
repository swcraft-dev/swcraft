// The imports' tab (importTabCore.ts): the review tab's page and styles holding an import's report
// and its buttons. The host's shape (one tab per title, Cancel closing it as Reject does, the
// boundary to the review channel) is pinned in commandCore.build.test.ts.

import assert from "node:assert/strict";
import * as fs from "node:fs";
import * as os from "node:os";
import * as path from "node:path";
import { test } from "node:test";

import { APPLY_UNREADABLE_LINE, type ApplyRunOptions } from "./applyCore";
import { BUSY_REFUSAL } from "./busyRefusal";
import {
  type CapturedRun,
  COMPONENT_IMPORT_REPORT_TITLE,
  COMPONENT_MARKDOWN_HEADING,
  COMPONENT_UPDATE_OFFER_LINE,
  codeFence,
  componentDryRunOutcome,
  IMPORT_INCOMPLETE_LINE,
  IMPORT_REPORT_FAILED_LINE,
  IMPORT_RUN_WORDING,
  type ImportReport,
  importAppliedOutcome,
  importDryRunOutcome,
  importWarningLines,
  isImportMarkdown,
  LINKS_APPLY_MARKDOWN_HEADING,
  LINKS_APPLY_TITLE,
  NOTHING_WRITTEN_LINE,
  parseRequirementsSummary,
  parseRequirementsSurvey,
  REQUIREMENTS_IMPORT_TITLE,
  type RequirementsSourceAnswer,
  type RequirementsSummary,
  type RequirementsSurvey,
} from "./commandCore";
import { CHECKING_ANSWERS, NOTHING_WRITTEN_YET, QUESTION_TEXTS } from "./importQuestionsPage";
import {
  CHANGE_ANSWERS,
  NOTHING_CHANGES,
  PLAN_MOVED_LINE,
  PREPARING_SUMMARY,
  SUMMARY_HEADING,
} from "./importSummaryPage";
import {
  type ApplyFlowHost,
  acceptImportTabMessage,
  applyButtons,
  applyFlow,
  askRequirementsQuestions,
  checkModelButtons,
  IMPORT_REPORT_PLAIN_LINE,
  IMPORT_TAB_BUSY_LINE,
  IMPORT_TAB_TOP_MESSAGE,
  IMPORT_TAB_TOP_SCRIPT,
  IMPORT_TAB_VIEW_TYPE,
  type ImportAction,
  type ImportFormRender,
  type ImportFormSpec,
  type ImportReportRendering,
  ImportTabs,
  type ImportTabView,
  importBusyMessage,
  importComponentFlow,
  importReportMarkdown,
  importRequirementsFlow,
  importTabHtml,
  importTabScript,
  newImportToken,
  type RequirementsImportHost,
  type RequirementsQuestionsHost,
  readingLine,
  renderImportReport,
  SOURCE_STILL_OPEN,
  showUpdateButtons,
  summaryRunOutcome,
  surveyRunOutcome,
  tabReportMarkdown,
} from "./importTabCore";
import { COMPONENT_REPORT_HEADER } from "./linkCore";
import {
  buildLinksApplyArgv,
  LINKS_APPLY_FLOW_WORDS,
  LINKS_APPLY_WORDING,
  linksDoneMessage,
} from "./linkingTab";
import {
  linkingWriteNames,
  NOTHING_TO_WRITE,
  writePreviewPage,
  writeResultPage,
  writtenHeading,
  writtenTimeLine,
} from "./linkingWritePage";
import { escapeHtml, reviewCsp, reviewTabPage } from "./reviewCore";
import { PROJECT_ROOT } from "./testSupport";

const NONCE = "abc123";
const PLAIN: ImportReportRendering = { kind: "plain" };
const RENDERED = {
  kind: "markdown",
  html: "<pre><code>SWC SpeedSensor: created\n</code></pre>",
} as const;
const TOKEN = "0123456789abcdef0123456789abcdef"; // gitleaks:allow -- a made-up hex test vector, not a secret
const SOURCE = path.resolve(os.tmpdir(), "SpeedSensor.arxml");
const DRY_RUN_REPORT = [
  "Component import report: SpeedSensor.arxml",
  "(DRY RUN -- no files were written)",
  "SWC SpeedSensor: created",
  "CREATED 1 interface(s)",
  "  - ISpeed",
  "",
].join("\n");

function view(overrides: Partial<ImportTabView> = {}): ImportTabView {
  return {
    title: COMPONENT_IMPORT_REPORT_TITLE,
    run: "Dry run",
    file: SOURCE,
    report: { cliText: DRY_RUN_REPORT, notes: [] },
    buttons: applyButtons(false),
    ...overrides,
  };
}

function bodyOf(html: string): string {
  return html.slice(html.indexOf("<body>"), html.indexOf("</body>"));
}

function styleOf(html: string): string {
  return html.slice(html.indexOf("<style"), html.indexOf("</style>"));
}

// --- The page ----------------------------------------------------------------

test("importTabHtml: the heading and meta line, the rendered report, then the buttons and an empty line", () => {
  const html = importTabHtml(view(), { nonce: NONCE, rendering: RENDERED, token: TOKEN });
  const body = bodyOf(html);
  const order = [
    "<h1>Component Import Report</h1>",
    '<div class="meta"><span>Run <b>Dry run</b></span><span>File <b>SpeedSensor.arxml</b></span></div>',
    `<div id="report" class="markdown">\n${RENDERED.html}\n</div>`,
    '<div class="actions">',
    '<button type="button" class="approve" data-action="apply">Write</button>',
    '<button type="button" class="reject" data-action="cancel">Cancel</button>',
    '<span id="status" class="wait" role="status"></span>',
  ];
  let at = -1;
  for (const piece of order) {
    const next = body.indexOf(piece);
    assert.ok(next > at, `'${piece}' follows the piece before it`);
    at = next;
  }
  // The file's name only, never its directory.
  assert.ok(!html.includes(path.dirname(SOURCE)), "the page names no directory");
  // Rendered, the page has no plain-text fallback and no line saying so.
  assert.ok(!html.includes(IMPORT_REPORT_PLAIN_LINE));
  assert.ok(!html.includes('<pre id="report">'));
});

test("importTabHtml: the plain-text fallback — its one line, the CLI's text in the <pre>, the notes as paragraphs", () => {
  const offer = view({
    report: { cliText: DRY_RUN_REPORT, notes: [COMPONENT_UPDATE_OFFER_LINE] },
    buttons: showUpdateButtons(),
  });
  const html = importTabHtml(offer, { nonce: NONCE, rendering: PLAIN, token: TOKEN });
  const body = bodyOf(html);
  const order = [
    "</header>",
    `<p class="plain-note">${IMPORT_REPORT_PLAIN_LINE}</p>`,
    `<pre id="report">\n${DRY_RUN_REPORT.trimEnd()}</pre>`,
    `<p>${COMPONENT_UPDATE_OFFER_LINE}</p>`,
    '<div class="actions">',
  ];
  let at = -1;
  for (const piece of order) {
    const next = body.indexOf(piece);
    assert.ok(next > at, `'${piece}' follows the piece before it`);
    at = next;
  }
  assert.ok(!html.includes('class="markdown"'));
  assert.equal(
    IMPORT_REPORT_PLAIN_LINE,
    "The Markdown renderer is not available; the report is shown as plain text.",
  );
});

test("importTabHtml: the page is the review tab's — one shared helper, its CSP, its style", () => {
  const html = importTabHtml(view(), { nonce: NONCE, rendering: PLAIN, token: TOKEN });
  const shared = reviewTabPage({ nonce: NONCE, title: "x", body: [] });
  // The review tab's style, not a copy of it, and the import tab's Markdown rules after it.
  assert.ok(styleOf(html).startsWith(styleOf(shared)), "the review tab's style comes first");
  assert.match(styleOf(html), /\n\.markdown \{[^}]*\}/);
  assert.ok(!styleOf(shared).includes(".markdown"), "the review tab's own page carries none");
  assert.ok(
    html.includes(`<meta http-equiv="Content-Security-Policy" content="${reviewCsp(NONCE)}">`),
  );
  assert.ok(html.includes(`<style nonce="${NONCE}">`));
  assert.equal(html.match(/<script nonce="abc123">/g)?.length, 1);
  assert.equal(html.match(/<script/g)?.length, 1);
  assert.ok(html.startsWith("<!DOCTYPE html>\n"));
  assert.ok(html.includes("<title>Component Import Report</title>"));
  // The primary and the secondary button take the review tab's Approve and Reject styles.
  const style = styleOf(html);
  assert.match(style, /\.approve \{[^}]*var\(--vscode-button-background\)/);
  assert.match(style, /\.reject \{[^}]*var\(--vscode-button-secondaryBackground\)/);
  assert.match(style, /pre \.warn \{[^}]*var\(--vscode-inputValidation-warningBackground\)/);
  assert.ok(!/autofocus/i.test(html), "no button has autofocus");
  assert.ok(!/\son[a-z]+=/i.test(html), "no inline event handler");
  assert.ok(!/\ssrc=|\shref=/i.test(html), "no resource is loaded");
  assert.equal(IMPORT_TAB_VIEW_TYPE, "swcraft.import");
});

test("importTabHtml: the button sets — Write or Update with Cancel, Show Update with Cancel, Check Model alone", () => {
  const buttons = (html: string) =>
    [
      ...html.matchAll(
        /<button type="button" class="(\w+)" data-action="(\w+)">([^<]*)<\/button>/g,
      ),
    ].map((match) => [match[1], match[2], match[3]]);
  assert.deepEqual(
    buttons(importTabHtml(view(), { nonce: NONCE, rendering: PLAIN, token: TOKEN })),
    [
      ["approve", "apply", "Write"],
      ["reject", "cancel", "Cancel"],
    ],
  );
  assert.deepEqual(
    buttons(
      importTabHtml(view({ run: "Update dry run", buttons: applyButtons(true) }), {
        nonce: NONCE,
        rendering: PLAIN,
        token: TOKEN,
      }),
    ),
    [
      ["approve", "apply", "Update"],
      ["reject", "cancel", "Cancel"],
    ],
  );
  assert.deepEqual(
    buttons(
      importTabHtml(view({ buttons: showUpdateButtons() }), {
        nonce: NONCE,
        rendering: PLAIN,
        token: TOKEN,
      }),
    ),
    [
      ["approve", "showUpdate", "Show Update"],
      ["reject", "cancel", "Cancel"],
    ],
  );
  assert.deepEqual(
    buttons(
      importTabHtml(view({ run: "Import", buttons: checkModelButtons() }), {
        nonce: NONCE,
        rendering: PLAIN,
        token: TOKEN,
      }),
    ),
    [["approve", "checkModel", "Check Model"]],
  );
});

test("importTabHtml: Import Requirements' refusal takes the same form, with no button and no script", () => {
  const html = importTabHtml(
    {
      title: REQUIREMENTS_IMPORT_TITLE,
      run: "Summary",
      file: "/work/req/needs.json",
      report: { cliText: "Error: needs.json: not a needs file\n", notes: [NOTHING_WRITTEN_LINE] },
      buttons: [],
    },
    { nonce: NONCE, rendering: PLAIN },
  );
  assert.ok(html.includes("<h1>Import Requirements</h1>"));
  assert.ok(html.includes("Run <b>Summary</b>"));
  assert.ok(html.includes("File <b>needs.json</b>"));
  assert.ok(html.includes(`<p>${NOTHING_WRITTEN_LINE}</p>`));
  assert.doesNotMatch(html, /<button|<script/);
});

test("importTabHtml: a warning block stands above the report in the review tab's yellow", () => {
  const warnings = ["Warning: the manifest key 'colour' is unknown"];
  const html = importTabHtml(view({ report: { cliText: DRY_RUN_REPORT, notes: [], warnings } }), {
    nonce: NONCE,
    rendering: PLAIN,
    token: TOKEN,
  });
  const block = html.indexOf(
    `<pre id="warning"><span class="warn">Warning: the manifest key &#39;colour&#39; is unknown</span></pre>`,
  );
  assert.ok(block !== -1, html);
  assert.ok(block < html.indexOf('<pre id="report">'), "above the report");
  assert.ok(block > html.indexOf("</header>"), "under the heading");
  // No warning, no block.
  assert.ok(
    !importTabHtml(view(), { nonce: NONCE, rendering: PLAIN, token: TOKEN }).includes(
      'id="warning"',
    ),
  );
});

test("importTabHtml: busy renders every button disabled and the busy line, with no script and no token", () => {
  const html = importTabHtml(view(), { nonce: NONCE, rendering: PLAIN, busy: true });
  assert.equal(html.match(/<button [^>]* disabled>/g)?.length, 2);
  assert.ok(html.includes(`role="status">${IMPORT_TAB_BUSY_LINE}</span>`));
  assert.doesNotMatch(html, /<script/);
  assert.throws(
    () => importTabHtml(view(), { nonce: NONCE, rendering: PLAIN }),
    /live buttons carries its token/,
  );
  const live = importTabHtml(view(), { nonce: NONCE, rendering: PLAIN, token: TOKEN });
  assert.equal(/ disabled>/.test(live), false);
});

// --- Error and edge cases --------------------------------------------------------

test("importTabHtml: a refused dry run ends with Nothing was written. and has no button and no script", () => {
  const outcome = importDryRunOutcome(
    { exitCode: 1, spawnFailed: false, stdout: "", stderr: "Error: SWC 'X' diverges\n" },
    "/opt/swcraft",
    IMPORT_RUN_WORDING,
  );
  const html = importTabHtml(view({ report: outcome.report, buttons: [], status: undefined }), {
    nonce: NONCE,
    rendering: PLAIN,
  });
  assert.ok(html.includes(`<p>${NOTHING_WRITTEN_LINE}</p>\n</body>`), html);
  assert.ok(html.includes("Error: SWC &#39;X&#39; diverges"));
  assert.doesNotMatch(html, /<button|<script|class="actions"/);
});

test("importTabHtml: a failed applied run never says Nothing was written, ends with the did-not-complete line", () => {
  for (const run of [
    { exitCode: 1, spawnFailed: false, stdout: "", stderr: "Error: aborted\n" },
    { exitCode: null, spawnFailed: true, stdout: "", stderr: "" },
    { exitCode: null, spawnFailed: false, stdout: "", stderr: "" },
  ]) {
    const applied = importAppliedOutcome(run, "/opt/swcraft", IMPORT_RUN_WORDING);
    assert.equal(applied.kind, "failed");
    const html = importTabHtml(view({ run: "Import", report: applied.report, buttons: [] }), {
      nonce: NONCE,
      rendering: PLAIN,
    });
    assert.doesNotMatch(html, /Nothing was written/);
    assert.ok(html.includes(`<p>${IMPORT_INCOMPLETE_LINE}</p>\n</body>`), html);
    assert.doesNotMatch(html, /<button/);
  }
});

test("importTabHtml: CLI text, notes, the file name, the run and the line cannot inject HTML", () => {
  const hostile = "<script>alert(1)</script>\n</pre><b>x</b>\n<img src=x onerror=alert(1)>\n";
  const html = importTabHtml(
    view({
      title: "Report <i>",
      run: "<u>run</u>",
      file: path.resolve(os.tmpdir(), "<b>evil</b>.arxml"),
      report: {
        cliText: hostile,
        notes: ["note <script>x</script>"],
        warnings: ["Warning: <b>bold</b>"],
      },
      status: "status </span><button>",
    }),
    { nonce: NONCE, rendering: PLAIN, token: TOKEN },
  );
  assert.equal(html.match(/<script/g)?.length, 1, "the one nonce'd script");
  assert.equal(html.match(/<button/g)?.length, 2, "the two buttons of the view");
  assert.equal(html.match(/<pre/g)?.length, 2, "the warning and the report");
  assert.equal(html.match(/<\/pre>/g)?.length, 2);
  assert.ok(
    !html.includes("<b>x</b>") && !html.includes("<b>evil</b>") && !html.includes("<b>bold</b>"),
  );
  assert.ok(!html.includes("<img") && !html.includes("<u>") && !html.includes("<i>"));
  assert.ok(html.includes("&lt;script&gt;alert(1)&lt;/script&gt;"));
  assert.ok(html.includes("&lt;/pre&gt;&lt;b&gt;x&lt;/b&gt;"));
  assert.ok(html.includes("<title>Report &lt;i&gt;</title>"));
});

test("importTabHtml: a page with buttons needs its token; a bad token or nonce throws", () => {
  assert.throws(() => importTabHtml(view(), { nonce: NONCE, rendering: PLAIN }), /token/);
  assert.throws(() => importTabScript('0123"; alert(1); "'), /token/);
  assert.throws(() => importTabScript("ABCDEF0123456789ABCDEF0123456789"), /token/);
  assert.throws(
    () => importTabHtml(view(), { nonce: 'a"b', rendering: PLAIN, token: TOKEN }),
    /nonce/,
  );
  const token = newImportToken();
  assert.match(token, /^[0-9a-f]{32}$/);
  assert.notEqual(token, newImportToken());
});

// --- The warning lines ----------------------------------------------------------

test("importWarningLines: Warning: and WARNING: at a line's start, stdout's then stderr's, CRLF trimmed", () => {
  assert.deepEqual(
    importWarningLines(
      "SWC A: created\r\nWARNING: one\r\n  Warning: indented, a value\n",
      "Warning: two\nwarning: lower case\nError: x\n",
    ),
    ["WARNING: one", "Warning: two"],
  );
  assert.deepEqual(importWarningLines("", ""), []);
});

test("the outcomes carry the run's warning lines, and only when it printed any", () => {
  const warned = {
    exitCode: 0,
    spawnFailed: false,
    stdout: DRY_RUN_REPORT,
    stderr: "Warning: w\n",
  };
  assert.deepEqual(importDryRunOutcome(warned, "/s", IMPORT_RUN_WORDING).report.warnings, [
    "Warning: w",
  ]);
  assert.deepEqual(importAppliedOutcome(warned, "/s", IMPORT_RUN_WORDING).report.warnings, [
    "Warning: w",
  ]);
  const exit3 = { ...warned, exitCode: 3, stdout: "" };
  assert.deepEqual(componentDryRunOutcome(exit3, "/s", false).report.warnings, ["Warning: w"]);
  const quiet = { ...warned, stderr: "" };
  assert.equal("warnings" in importDryRunOutcome(quiet, "/s", IMPORT_RUN_WORDING).report, false);
});

// --- What a message runs -----------------------------------------------------------

test("acceptImportTabMessage: the page's own token and one of its actions is the one yes", () => {
  const pending = { token: TOKEN, actions: ["apply", "cancel"] as const };
  assert.equal(acceptImportTabMessage({ action: "apply", token: TOKEN }, pending), "apply");
  assert.equal(acceptImportTabMessage({ action: "cancel", token: TOKEN }, pending), "cancel");
});

test("acceptImportTabMessage: no choice waiting, an earlier page's token, an unknown or unoffered action, anything else runs nothing", () => {
  const pending = { token: TOKEN, actions: ["apply", "cancel"] as const };
  // A late message or a second click: the choice has ended (busy, or decided).
  assert.equal(acceptImportTabMessage({ action: "apply", token: TOKEN }, undefined), undefined);
  // A message of an earlier page.
  assert.equal(
    acceptImportTabMessage({ action: "apply", token: newImportToken() }, pending),
    undefined,
  );
  assert.equal(acceptImportTabMessage({ action: "apply" }, pending), undefined);
  // An action the page does not offer, or none of the tab's.
  for (const action of ["checkModel", "showUpdate", "approve", "reject", "Write", "", 1, null]) {
    assert.equal(
      acceptImportTabMessage({ action, token: TOKEN }, pending),
      undefined,
      String(action),
    );
  }
  for (const message of [undefined, null, "apply", 7, [], ["apply", TOKEN]]) {
    assert.equal(acceptImportTabMessage(message, pending), undefined, String(message));
  }
});

// --- The tab's script, run against a stand-in for the page --------------------------

function runScript(actions: readonly string[]) {
  const posted: unknown[] = [];
  const buttons = actions.map((action) => {
    const handlers: (() => void)[] = [];
    return {
      dataset: { action },
      disabled: false,
      addEventListener: (_: string, handler: () => void) => handlers.push(handler),
      click: () => {
        for (const handler of handlers) handler();
      },
    };
  });
  const status = { textContent: "" };
  const document = {
    getElementById: () => status,
    querySelectorAll: () => buttons,
  };
  const acquireVsCodeApi = () => ({ postMessage: (message: unknown) => posted.push(message) });
  new Function("acquireVsCodeApi", "document", importTabScript(TOKEN))(acquireVsCodeApi, document);
  return { posted, buttons, status };
}

test("the tab's script: one click posts its action and the page's token once, and disables every button", () => {
  const page = runScript(["apply", "cancel"]);
  page.buttons[0].click();
  assert.deepEqual(page.posted, [{ action: "apply", token: TOKEN }]);
  assert.ok(page.buttons.every((button) => button.disabled));
  assert.equal(page.status.textContent, IMPORT_TAB_BUSY_LINE);
  // A second click, on either button, posts nothing.
  page.buttons[0].click();
  page.buttons[1].click();
  assert.equal(page.posted.length, 1);
  // The one message the host takes runs the apply once; the same message again finds no choice.
  const pending = { token: TOKEN, actions: ["apply", "cancel"] as const };
  assert.equal(acceptImportTabMessage(page.posted[0], pending), "apply");
  assert.equal(acceptImportTabMessage(page.posted[0], undefined), undefined);
});

test("the tab's script: Cancel posts cancel, nothing else", () => {
  const page = runScript(["apply", "cancel"]);
  page.buttons[1].click();
  assert.deepEqual(page.posted, [{ action: "cancel", token: TOKEN }]);
});

/** The text of each nonce'd script *page* carries, in order. */
function scriptsOf(page: string): string[] {
  return [...page.matchAll(/<script nonce="[^"]*">([\s\S]*?)<\/script>/g)].map((match) => match[1]);
}

/** A stand-in window for a page's scripts: its listeners and its scroll. */
function standInWindow(scrollY = 0) {
  const listeners: ((event: { data: unknown }) => void)[] = [];
  const window = {
    scrollY,
    addEventListener: (type: string, listener: (event: { data: unknown }) => void) => {
      if (type === "message") listeners.push(listener);
    },
    scrollTo: (x: number, y: number) => {
      assert.equal(x, 0, "the page never scrolls sideways");
      window.scrollY = y;
    },
  };
  /** *data* as a message from the host reaches the page. */
  const deliver = (data: unknown) => {
    for (const listener of listeners) listener({ data });
  };
  return { window, deliver };
}

/** Each script of *page* run against *window*, with the stand-ins the button script reads. */
function runPageScripts(page: string, window: unknown): void {
  const document = { getElementById: () => ({ textContent: "" }), querySelectorAll: () => [] };
  const acquireVsCodeApi = () => ({ postMessage: () => undefined });
  for (const script of scriptsOf(page)) {
    new Function("window", "document", "acquireVsCodeApi", script)(
      window,
      document,
      acquireVsCodeApi,
    );
  }
}

test("importTabHtml: *top* adds the script that opens the page at its top, with buttons or without; it posts nothing", () => {
  const rendering = { kind: "plain" } as const;
  const plain = view({ buttons: [], status: undefined });
  assert.deepEqual(scriptsOf(importTabHtml(plain, { nonce: NONCE, rendering })), []);
  assert.deepEqual(scriptsOf(importTabHtml(plain, { nonce: NONCE, rendering, top: true })), [
    IMPORT_TAB_TOP_SCRIPT,
  ]);
  const live = importTabHtml(view(), { nonce: NONCE, rendering, token: TOKEN, top: true });
  assert.deepEqual(scriptsOf(live), [`${importTabScript(TOKEN)}\n${IMPORT_TAB_TOP_SCRIPT}`]);
  assert.deepEqual(scriptsOf(importTabHtml(view(), { nonce: NONCE, rendering, token: TOKEN })), [
    importTabScript(TOKEN),
  ]);
  // It reads no button and posts nothing: a page without buttons still offers nothing.
  assert.doesNotMatch(IMPORT_TAB_TOP_SCRIPT, /acquireVsCodeApi|postMessage|button|document/);
});

test("the top script: the host's top message scrolls the page to its top; any other message scrolls nothing", () => {
  const { window, deliver } = standInWindow(900);
  new Function("window", IMPORT_TAB_TOP_SCRIPT)(window);
  for (const other of [null, "top", { type: "render", generation: 1, body: "" }]) {
    deliver(other);
    assert.equal(window.scrollY, 900, JSON.stringify(other));
  }
  deliver(IMPORT_TAB_TOP_MESSAGE);
  assert.equal(window.scrollY, 0);
});

// --- The report as Markdown --------------------------------------------------------

const run = (exitCode: number | null, stdout: string, stderr: string, spawnFailed = false) => ({
  exitCode,
  spawnFailed,
  stdout,
  stderr,
});
const DIVERGES = "Error: SWC 'SpeedSensor' already exists in the target project and diverges\n";

test("importReportMarkdown: a created dry run is its stdout fenced, with no line of the extension's under it", () => {
  const outcome = componentDryRunOutcome(run(0, DRY_RUN_REPORT, ""), "/s", false);
  assert.equal(
    importReportMarkdown(outcome.report),
    [
      "```",
      "Component import report: SpeedSensor.arxml",
      "(DRY RUN -- no files were written)",
      "SWC SpeedSensor: created",
      "CREATED 1 interface(s)",
      "  - ISpeed",
      "```",
      "",
    ].join("\n"),
  );
});

test("importReportMarkdown: exit 3, the update dry run, a refusal, an applied and a failed applied run, Requirements", () => {
  const fenced = (text: string) => `\`\`\`\n${text.trimEnd()}\n\`\`\``;
  const md = (...parts: string[]) => `${parts.join("\n\n")}\n`;
  // Exit 3: the stderr fenced, then the offer.
  assert.equal(
    importReportMarkdown(componentDryRunOutcome(run(3, "", DIVERGES), "/s", false).report),
    md(fenced(DIVERGES), escapeMarkdownLine(COMPONENT_UPDATE_OFFER_LINE)),
  );
  // The update dry run: its stdout fenced, nothing under it.
  const updateReport = DRY_RUN_REPORT.replace("created", "updated");
  assert.equal(
    importReportMarkdown(componentDryRunOutcome(run(0, updateReport, ""), "/s", true).report),
    md(fenced(updateReport)),
  );
  // A refusal: the stderr fenced, `Error: ` kept, then Nothing was written.
  assert.equal(
    importReportMarkdown(
      importDryRunOutcome(run(1, "", DIVERGES), "/s", IMPORT_RUN_WORDING).report,
    ),
    md(fenced(DIVERGES), "Nothing was written\\."),
  );
  // A spawn failure: no code block, the extension's two lines, the path escaped.
  assert.equal(
    importReportMarkdown(
      importDryRunOutcome(run(null, "", "", true), "/opt/my_swcraft", IMPORT_RUN_WORDING).report,
    ),
    md("The SWCraft CLI could not be started \\(/opt/my\\_swcraft\\)\\.", "Nothing was written\\."),
  );
  // An applied run that exited 0: its stdout alone.
  const applied = "SWC SpeedSensor: created\n";
  assert.equal(
    importReportMarkdown(
      importAppliedOutcome(run(0, applied, ""), "/s", IMPORT_RUN_WORDING).report,
    ),
    md(fenced(applied)),
  );
  // A failed applied run: the did-not-complete line, never Nothing was written.
  const failed = importReportMarkdown(
    importAppliedOutcome(run(1, "", "Error: aborted\n"), "/s", IMPORT_RUN_WORDING).report,
  );
  assert.equal(failed, md(fenced("Error: aborted"), escapeMarkdownLine(IMPORT_INCOMPLETE_LINE)));
  assert.doesNotMatch(failed, /Nothing was written/);
  // Import Requirements: the same shape, nothing under it either.
  const summary = "Summary: 1 added, 0 changed\n";
  assert.equal(
    importReportMarkdown(importDryRunOutcome(run(0, summary, ""), "/s", IMPORT_RUN_WORDING).report),
    md(fenced(summary)),
  );
  // Nothing at all: no Markdown.
  assert.equal(importReportMarkdown({ cliText: " \n", notes: [] }), "");
});

/** A note as the Markdown carries it: every metacharacter backslash-escaped. */
function escapeMarkdownLine(text: string): string {
  return text.replace(/[\\`*_{}[\]()#+\-.!<>|~&]/g, "\\$&");
}

test("codeFence: one backtick longer than the longest run of the text, never shorter than three", () => {
  assert.equal(codeFence("no backticks"), "```");
  assert.equal(codeFence("a `b` c ``d``"), "```");
  assert.equal(codeFence("```\nfenced\n```"), "````");
  assert.equal(codeFence("x ````` y ``"), "``````");
  // The CLI's text cannot close its own fence: no line of it is the fence or longer.
  const hostile = "line\n```\n<script>alert(1)</script>\n````\n# heading\n";
  const markdown = importReportMarkdown({ cliText: hostile, notes: ["Nothing was written."] });
  const fence = codeFence(hostile.trimEnd());
  assert.equal(fence, "`````");
  assert.ok(markdown.startsWith(`${fence}\n${hostile.trimEnd()}\n${fence}\n\n`), markdown);
  const fenceLines = markdown.split("\n").filter((line) => /^`{3,}/.test(line));
  assert.deepEqual(
    fenceLines.filter((line) => line.startsWith(fence)),
    [fence, fence],
    "only the opening and the closing fence are that long",
  );
});

test("renderImportReport: the renderer's HTML is placed in the page, the Markdown handed to it", async () => {
  const seen: string[] = [];
  const rendering = await renderImportReport(view().report, async (markdown) => {
    seen.push(markdown);
    return "<p>rendered</p>";
  });
  assert.deepEqual(rendering, { kind: "markdown", html: "<p>rendered</p>" });
  assert.deepEqual(seen, [importReportMarkdown(view().report)]);
  // A synchronous renderer is taken too.
  assert.deepEqual(await renderImportReport(view().report, () => "<p>sync</p>"), {
    kind: "markdown",
    html: "<p>sync</p>",
  });
  const html = importTabHtml(view(), { nonce: NONCE, rendering, token: TOKEN });
  assert.ok(html.includes('<div id="report" class="markdown">\n<p>rendered</p>\n</div>'), html);
});

// --- Error and edge cases of the rendering -----------------------------------------

test("renderImportReport: no renderer, a throwing or rejecting one, or a non-string answer falls back to plain text", async () => {
  const fallbacks = [
    await renderImportReport(view().report, undefined),
    await renderImportReport(view().report, () => {
      throw new Error("command 'markdown.api.render' not found");
    }),
    await renderImportReport(view().report, () => Promise.reject(new Error("rejected"))),
    await renderImportReport(view().report, () => undefined),
    await renderImportReport(view().report, async () => ({ html: "<p>x</p>" })),
  ];
  for (const rendering of fallbacks) {
    assert.deepEqual(rendering, { kind: "plain" });
    const html = importTabHtml(view(), { nonce: NONCE, rendering, token: TOKEN });
    assert.ok(html.includes(`<p class="plain-note">${IMPORT_REPORT_PLAIN_LINE}</p>`));
    assert.ok(html.includes(`<pre id="report">\n${escapeHtml(DRY_RUN_REPORT.trimEnd())}</pre>`));
    assert.ok(!html.includes("To apply this import later"));
  }
});

test("importTabHtml: a script in the rendered report never runs — the CSP admits the nonce'd script alone", async () => {
  // A stub renderer that returns the report's HTML unsanitised.
  const hostile =
    '<script>alert(1)</script><img src=x onerror="alert(2)"><button data-action="apply">Cancel</button>';
  const rendering = await renderImportReport(
    { cliText: "<script>alert(1)</script>", notes: [] },
    () => hostile,
  );
  assert.equal(rendering.kind, "markdown");
  for (const token of [TOKEN, undefined]) {
    const page = importTabHtml(
      view(token === undefined ? { buttons: [], status: undefined } : {}),
      { nonce: NONCE, rendering, token },
    );
    // The CSP: nothing by default, style and script by the nonce alone — no
    // 'unsafe-inline', so neither an unnonced <script> nor an onerror runs.
    assert.ok(
      page.includes(
        `<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'nonce-${NONCE}'; script-src 'nonce-${NONCE}'">`,
      ),
    );
    assert.doesNotMatch(page, /unsafe-inline|unsafe-eval|unsafe-hashes/);
    // The core adds no unnonced script: every <script the page holds beyond the
    // renderer's own is the nonce'd one, and only a page with buttons has it.
    const scripts = page.match(/<script[^>]*>/g) ?? [];
    const own = scripts.filter((tag) => tag !== "<script>");
    assert.deepEqual(own, token === undefined ? [] : [`<script nonce="${NONCE}">`]);
    assert.equal(scripts.length - own.length, 1, "only the renderer's, which the CSP blocks");
  }
  // The tab's script binds the buttons of its own actions row only, never one the report holds.
  assert.match(importTabScript(TOKEN), /querySelectorAll\("\.actions > button\[data-action\]"\)/);
});

// --- The CLI's own Markdown report (`--report <file>.md`) ---------------------

const CLI_MARKDOWN =
  "# Component import report\\: SpeedSensor\\.arxml\n\n(DRY RUN -- no files were written)\n\n**SWC SpeedSensor\\: created**\n\n## CREATED 1 interface(s)\n\n- ISpeed\n";

// The tab's heading of the same report: the file's name alone, under the tab's own title.
const TAB_MARKDOWN = CLI_MARKDOWN.replace("# Component import report\\: ", "# ");

test("importReportMarkdown: the CLI's Markdown report headed by the file's name, then the extension's lines; no fence", () => {
  const markdown = importReportMarkdown({
    cliText: DRY_RUN_REPORT,
    markdown: `${CLI_MARKDOWN}\n\n`,
    notes: [COMPONENT_UPDATE_OFFER_LINE],
  });
  assert.equal(markdown, `${TAB_MARKDOWN}\n${escapeMarkdownLine(COMPONENT_UPDATE_OFFER_LINE)}\n`);
  assert.ok(markdown.startsWith("# SpeedSensor\\.arxml\n"));
  assert.ok(!markdown.includes("```"), "the CLI's text is not fenced when its Markdown is there");
});

test("importReportMarkdown: an empty Markdown file falls back to the fenced text", () => {
  const markdown = importReportMarkdown({
    cliText: "SWC S: created\n",
    markdown: " \n",
    notes: [],
  });
  assert.equal(markdown, "```\nSWC S: created\n```\n");
});

test("renderImportReport: the renderer is handed the CLI's Markdown; the plain fallback still shows the text", async () => {
  const report = { cliText: DRY_RUN_REPORT, markdown: CLI_MARKDOWN, notes: [] };
  const seen: string[] = [];
  const rendering = await renderImportReport(report, (markdown) => {
    seen.push(markdown);
    return "<h1>Component import report: SpeedSensor.arxml</h1>";
  });
  assert.deepEqual(seen, [TAB_MARKDOWN]);
  const html = importTabHtml(view({ report }), { nonce: NONCE, rendering, token: TOKEN });
  assert.ok(
    html.includes(
      '<div id="report" class="markdown">\n<h1>Component import report: SpeedSensor.arxml</h1>\n</div>',
    ),
  );
  const plain = importTabHtml(view({ report }), {
    nonce: NONCE,
    rendering: await renderImportReport(report, undefined),
    token: TOKEN,
  });
  assert.ok(
    plain.includes(`<pre id="report">\n${escapeHtml(DRY_RUN_REPORT.replace(/\s+$/, ""))}</pre>`),
  );
});

test("tabReportMarkdown: the component report's heading is the file's name; anything else is unchanged", () => {
  // The heading the CLI writes (report.py's render_markdown, pinned there by
  // test_import_report_markdown.py): the title, its colon escaped, then the name.
  assert.equal(COMPONENT_MARKDOWN_HEADING, "# Component import report\\: ");
  assert.ok(COMPONENT_MARKDOWN_HEADING.startsWith(`# ${COMPONENT_REPORT_HEADER.slice(0, -2)}`));
  assert.equal(
    tabReportMarkdown(
      "# Component import report\\: a\\_\\[b\\](c)\\.arxml\\#\n\nSource: /x/a.arxml\n",
    ),
    "# a\\_\\[b\\](c)\\.arxml\\#\n\nSource: /x/a.arxml\n",
  );
  // The requirements report, an unescaped or an older heading, and the text form stay as written.
  for (const other of [
    "# Requirements import\\: baseline v1\n",
    "# Component import report: S.arxml\n",
    "Component import report: S.arxml\n",
    "## Component import report\\: S.arxml\n",
  ]) {
    assert.equal(tabReportMarkdown(other), other);
  }
});

test("the Write step's page carries no question and no re-run line", () => {
  for (const [title, outcome] of [
    [
      COMPONENT_IMPORT_REPORT_TITLE,
      componentDryRunOutcome(run(0, DRY_RUN_REPORT, ""), "/s", false),
    ],
    [
      COMPONENT_IMPORT_REPORT_TITLE,
      importDryRunOutcome(run(0, "Summary: 1 added\n", ""), "/s", IMPORT_RUN_WORDING),
    ],
  ] as const) {
    assert.equal(outcome.kind, "report");
    assert.deepEqual(outcome.report.notes, []);
    const html = importTabHtml(
      { title, run: "Dry run", file: SOURCE, report: outcome.report, buttons: applyButtons(false) },
      { nonce: NONCE, rendering: PLAIN, token: TOKEN },
    );
    assert.ok(html.includes('<span id="status" class="wait" role="status"></span>'));
    assert.doesNotMatch(html, /To apply this import later|SpeedSensor\.arxml:|\?<\/span>/);
  }
});

// --- The tab's controller and the two flows, driven by scripted fakes ------------
//
// What the host in commands.ts hands in is faked: the webview (a panel that
// keeps its pages and posts what a click would post), the dialog, the runs,
// the renderer, the outcome record and Check Model. The flows themselves are
// the code the commands run.

/** A fake webview tab: its pages, in order, and the page's own click. */
class FakePanel {
  pages: string[] = [];
  /** What the controller posted to the page's script: a form page's renders. */
  posts: unknown[] = [];
  /** How many times the controller asked the page to open at its top (`IMPORT_TAB_TOP_MESSAGE`). */
  tops = 0;
  /** What the tab shows now: the page last set, or a form page's render posted since. */
  shown = "";
  /** The generation of what the tab shows now: 0 for a page just set, else the last render's. */
  generation = 0;
  reveals = 0;
  disposed = false;
  constructor(
    readonly title: string,
    private readonly events: { message: (message: unknown) => void; disposed: () => void },
  ) {}
  setHtml(html: string): void {
    assert.equal(this.disposed, false, "no page is set on a closed tab");
    this.pages.push(html);
    this.shown = html;
    this.generation = 0;
  }
  postMessage(message: unknown): void {
    assert.equal(this.disposed, false, "nothing is posted to a closed tab");
    if (message === IMPORT_TAB_TOP_MESSAGE) {
      this.tops += 1;
      return;
    }
    this.posts.push(message);
    const render = message as ImportFormRender;
    this.shown = render.body;
    this.generation = render.generation;
  }
  reveal(): void {
    this.reveals += 1;
  }
  dispose(): void {
    if (!this.disposed) {
      this.disposed = true;
      this.events.disposed();
    }
  }
  get page(): string {
    return this.pages[this.pages.length - 1] ?? "";
  }
  /** The live buttons' actions on the page now; none on a busy page. */
  get live(): string[] {
    return [...this.page.matchAll(/<button [^>]*data-action="(\w+)">/g)].map((match) => match[1]);
  }
  /** The page's token, from its script; `undefined` on a page with no script. */
  get token(): string | undefined {
    return /const token = "([0-9a-f]{32})"/.exec(this.page)?.[1];
  }
  /** What a click on *action* posts: the page's own token. */
  click(action: ImportAction, token = this.token): void {
    this.events.message({ action, token });
  }
  /** *message* as the page's script posts it. */
  post(message: unknown): void {
    this.events.message(message);
  }
}

/** One frame of {@link FramePanel}: its window, and what the host holds for it until it has loaded. */
interface Frame {
  window: ReturnType<typeof standInWindow>["window"];
  deliver: (data: unknown) => void;
  /** Where the frame it replaced stood; `undefined` for the tab's first page. */
  kept: number | undefined;
  /** The messages posted before it loaded, handed over after the restore. */
  held: unknown[];
  /** Each position the frame took, in order, from 0. */
  positions: number[];
}

/**
 * A {@link FakePanel} that places pages as VS Code's webview host does (1.150, its
 * `out/vs/workbench/contrib/webview/browser/pre/index.html`): each page is a new frame at 0 whose
 * scripts run as it is written; when it has loaded, it is scrolled to where the frame shown before it
 * stood if it is still at 0 (`setInitialScrollPosition`, not for the first page), it takes the old
 * frame's place, and only then are the messages posted to it meanwhile handed over
 * (`pendingMessages`). A model of that code, read from it; VS Code itself is not run.
 */
class FramePanel extends FakePanel {
  shownFrame: Frame | undefined;
  pendingFrame: Frame | undefined;
  setHtml(html: string): void {
    super.setHtml(html);
    const { window, deliver } = standInWindow();
    const frame: Frame = {
      window,
      deliver,
      kept: this.shownFrame?.window.scrollY,
      held: [],
      positions: [0],
    };
    const scrollTo = window.scrollTo;
    window.scrollTo = (x, y) => {
      scrollTo(x, y);
      frame.positions.push(y);
    };
    this.pendingFrame = frame;
    runPageScripts(html, window);
    setImmediate(() => {
      if (this.pendingFrame !== frame) {
        return;
      }
      if (frame.kept !== undefined && window.scrollY === 0) {
        window.scrollTo(0, frame.kept);
      }
      this.shownFrame = frame;
      this.pendingFrame = undefined;
      for (const data of frame.held) {
        deliver(data);
      }
    });
  }
  postMessage(message: unknown): void {
    super.postMessage(message);
    if (this.pendingFrame !== undefined) {
      this.pendingFrame.held.push(message);
    } else {
      this.shownFrame?.deliver(message);
    }
  }
  /** Whether the last page set has loaded. */
  get loaded(): boolean {
    return this.pendingFrame === undefined && this.shownFrame !== undefined;
  }
  /** The person scrolls the page shown to *y*. */
  scroll(y: number): void {
    assert.ok(this.shownFrame !== undefined, "a page is shown");
    this.shownFrame.window.scrollTo(0, y);
  }
}

/**
 * A page that offers nothing: no button, and no script but the one that opens it at its top
 * (`IMPORT_TAB_TOP_SCRIPT`, which reads no button and posts nothing).
 */
function assertOffersNothing(page: string, message?: string): void {
  assert.doesNotMatch(page, /<button/, message);
  const scripts = scriptsOf(page);
  assert.equal(page.match(/<script/g)?.length ?? 0, scripts.length, message);
  assert.ok(
    scripts.every((script) => script === IMPORT_TAB_TOP_SCRIPT),
    message,
  );
}

const tick = (): Promise<void> => new Promise((resolve) => setImmediate(resolve));

/** Wait until *ready* holds, turn by turn; fails rather than hangs. */
async function until(ready: () => boolean, what: string): Promise<void> {
  for (let turn = 0; turn < 100; turn += 1) {
    if (ready()) {
      return;
    }
    await tick();
  }
  assert.fail(`never: ${what}`);
}

/** A run that settles when the test says so. */
function pending<T>(): { promise: Promise<T>; settle: (value: T) => void } {
  let settle: (value: T) => void = () => {};
  const promise = new Promise<T>((resolve) => {
    settle = resolve;
  });
  return { promise, settle };
}

const REQUIREMENTS_FILE = path.resolve(os.tmpdir(), "needs.json");
const SUMMARY = "Summary: 1 added, 0 changed, 0 removed, 0 stubs created, 0 source updates";

/**
 * One controller with fake panels, and a flow host whose every call is logged
 * in *log*. The requirements import's runs refuse unless a test scripts them.
 */
function harness(options: { files?: (string | undefined)[]; frames?: boolean } = {}) {
  const panels: FakePanel[] = [];
  let tokens = 0;
  const tabs = new ImportTabs({
    openPanel: (title, events) => {
      const panel =
        options.frames === true ? new FramePanel(title, events) : new FakePanel(title, events);
      panels.push(panel);
      return panel;
    },
    nonce: () => NONCE,
    token: () => {
      tokens += 1;
      return tokens.toString(16).padStart(32, "0");
    },
  });
  const log: string[] = [];
  const files = options.files ?? [SOURCE];
  const host = (overrides: Partial<RequirementsImportHost> = {}): RequirementsImportHost => ({
    tabs,
    label: "Import Requirements",
    executable: "/opt/swcraft",
    pickFile: async () => {
      log.push("pick");
      return files.length > 1 ? files.shift() : files[0];
    },
    render: async () => PLAIN,
    record: (ran: CapturedRun) => {
      log.push(`record ${ran.exitCode}`);
    },
    checkModel: async () => {
      log.push("checkModel");
    },
    refuse: (message) => {
      log.push(`refuse ${message}`);
    },
    survey: async () => {
      log.push("survey");
      return { exitCode: 1, spawnFailed: false, stdout: "", stderr: "Error: not scripted\n" };
    },
    summary: async () => {
      log.push("summary");
      return { exitCode: 1, spawnFailed: false, stdout: "", stderr: "Error: not scripted\n" };
    },
    apply: async () => {
      log.push("apply");
      return { exitCode: 1, spawnFailed: false, stdout: "", stderr: "Error: not scripted\n" };
    },
    linkRequirements: async () => {
      log.push("linkRequirements");
    },
    ...overrides,
  });
  /** The open (not disposed) panel of *title*. */
  const open = (title: string): FakePanel | undefined =>
    panels.filter((panel) => panel.title === title && !panel.disposed).pop();
  return { panels, tabs, log, host, open };
}

test("importComponentFlow: an import applied before its report failed ends on the applied line, not the incomplete one", async () => {
  const applied = "Error: the import was applied, but its report could not be rendered (boom).\n";
  const title = COMPONENT_IMPORT_REPORT_TITLE;
  const { log, host, open } = harness();
  const flow = importComponentFlow(host(), async (_file, options) =>
    options.dryRun ? run(0, DRY_RUN_REPORT, "") : run(1, "", applied),
  );
  await until(() => open(title)?.live.length === 2, `${title}: Write and Cancel`);
  open(title)?.click("apply");
  await flow;
  const page = open(title)?.page ?? "";
  assert.ok(page.includes(`<p>${IMPORT_REPORT_FAILED_LINE}</p>`), page);
  assert.doesNotMatch(page, /did not complete|<button/);
  assert.deepEqual(log, ["pick", "record 1"], title);
});

/**
 * A requirements dry run refused with questions open (exit 3): the CLI's text, its Error: line and
 * its Markdown report, as `swcraft import requirements --dry-run --report` writes them for a file
 * whose type has no answer yet.
 */
const QUESTIONS_OPEN = {
  exitCode: 3,
  spawnFailed: false,
  stdout:
    "Requirements import: questions open\nRefused: questions open, so nothing was imported: the types 'sysreq' (1) have no answer: answer each 'requirement' or 'not imported' under requirements_import.sources.brake.types\nNothing was written.\nAnswer in swcraft.yaml: add the lines below; when it has a requirements_import block, add only the source they hold, under its sources, beside the sources already there and in place of that source's own lines if it has them. Write each answer in place of its comment (an answer under a value shown as {} replaces that value); then run the import again. The lines decide nothing as they stand.\n\nrequirements_import:\n  sources:\n    brake:\n      project: brake\n      # types:\n      #   sysreq: requirement | not imported   (1 need, for example \"Brake on request\")\n      # asil: the fields that hold the ASIL, each with what each of its values means; {} for none\n      # parent: [the fields that name the parent requirements]; [] for none\n      # document: [the fields that name the document]; [] for none\n      # status: the fields that hold the status, each value kept | removes; {} for none\n# The fields of the file (1), each with the needs that fill it and an example:\n#   safety: 1 need, for example \"SAFETY_B\"\n",
  stderr:
    "Error: needs.json: questions open, so nothing was imported: the types 'sysreq' (1) have no answer: answer each 'requirement' or 'not imported' under requirements_import.sources.brake.types\n",
  reportMarkdown:
    "# Requirements import\\: questions open\n\nRefused\\: questions open, so nothing was imported\\: the types 'sysreq' (1) have no answer\\: answer each 'requirement' or 'not imported' under requirements\\_import\\.sources\\.brake\\.types\n\nNothing was written\\.\n\nAnswer in swcraft\\.yaml\\: add the lines below; when it has a requirements\\_import block, add only the source they hold, under its sources, beside the sources already there and in place of that source's own lines if it has them\\. Write each answer in place of its comment (an answer under a value shown as {} replaces that value); then run the import again\\. The lines decide nothing as they stand\\.\n\n```yaml\nrequirements_import:\n  sources:\n    brake:\n      project: brake\n      # types:\n      #   sysreq: requirement | not imported   (1 need, for example \"Brake on request\")\n      # asil: the fields that hold the ASIL, each with what each of its values means; {} for none\n      # parent: [the fields that name the parent requirements]; [] for none\n      # document: [the fields that name the document]; [] for none\n      # status: the fields that hold the status, each value kept | removes; {} for none\n# The fields of the file (1), each with the needs that fill it and an example:\n#   safety: 1 need, for example \"SAFETY_B\"\n```\n",
};

test("importDryRunOutcome: a dry run refused with the CLI's own report shows that report, its text the fallback, no line of the extension's", () => {
  const outcome = importDryRunOutcome(QUESTIONS_OPEN, "/s", IMPORT_RUN_WORDING);
  assert.equal(outcome.kind, "refused");
  assert.deepEqual(outcome.report, {
    cliText: QUESTIONS_OPEN.stdout,
    notes: [],
    markdown: QUESTIONS_OPEN.reportMarkdown,
  });
  const markdown = importReportMarkdown(outcome.report);
  assert.equal(markdown, QUESTIONS_OPEN.reportMarkdown);
  assert.ok(markdown.includes("```yaml\nrequirements_import:\n"));
  assert.equal(markdown.match(/Nothing was written/g)?.length, 1, "said once, by the CLI");
});

test("importComponentFlow: Cancel closes the tab and a closed tab is the same no — nothing more runs or is recorded", async () => {
  for (const close of ["cancel", "closed"] as const) {
    const { log, host, open } = harness();
    let runs = 0;
    const flow = importComponentFlow(host(), async () => {
      runs += 1;
      return run(0, DRY_RUN_REPORT, "");
    });
    await until(() => open(COMPONENT_IMPORT_REPORT_TITLE)?.live.length === 2, "Write and Cancel");
    const tab = open(COMPONENT_IMPORT_REPORT_TITLE);
    assert.ok(tab !== undefined);
    if (close === "cancel") {
      tab.click("cancel");
    } else {
      tab.dispose();
    }
    await flow;
    assert.equal(tab.disposed, true, close);
    assert.equal(runs, 1, `${close}: the dry run alone`);
    assert.deepEqual(log, ["pick"], `${close}: nothing recorded`);
  }
});

test("importComponentFlow: exit 3 offers Show Update with no line beside it; the update dry run, then Update applies with --update", async () => {
  const { log, host, open, panels } = harness();
  const runs: { dryRun: boolean; update: boolean }[] = [];
  const results = [
    run(3, "", DIVERGES),
    run(0, DRY_RUN_REPORT.replace("created", "updated"), ""),
    run(0, "Component import report: SpeedSensor.arxml\nSWC SpeedSensor: updated\n", ""),
  ];
  const flow = importComponentFlow(host(), async (_file, options) => {
    runs.push(options);
    const next = results.shift();
    assert.ok(next !== undefined);
    return next;
  });
  await until(() => open(COMPONENT_IMPORT_REPORT_TITLE)?.live[0] === "showUpdate", "Show Update");
  const tab = open(COMPONENT_IMPORT_REPORT_TITLE);
  assert.ok(tab !== undefined);
  assert.deepEqual(tab.live, ["showUpdate", "cancel"]);
  // The offer is said once, at the end of the report; nothing stands beside the button.
  assert.ok(tab.page.includes(`<p>${COMPONENT_UPDATE_OFFER_LINE}</p>`));
  assert.ok(tab.page.includes('role="status"></span>'));
  assert.equal(tab.page.split("Show Update shows what").length, 2, "the offer is said once");
  tab.click("showUpdate");
  await until(() => tab.live[0] === "apply" && tab.page.includes("Update dry run"), "Update");
  assert.ok(tab.page.includes(">Update</button>"));
  tab.click("apply");
  await until(() => tab.live.includes("checkModel"), "Check Model");
  assert.ok(tab.page.includes("Run <b>Update</b>"));
  assert.ok(tab.page.includes("SpeedSensor.arxml was imported."));
  assert.deepEqual(runs, [
    { dryRun: true, update: false },
    { dryRun: true, update: true },
    { dryRun: false, update: true },
  ]);
  assert.deepEqual(
    log,
    ["pick", "record 0"],
    "a declined or answered offer records nothing of its own",
  );
  tab.dispose();
  await flow;
  assert.equal(panels.length, 1);
});

test("importComponentFlow: Cancel and a closed tab on Show Update run nothing more", async () => {
  for (const close of ["cancel", "closed"] as const) {
    const { log, host, open } = harness();
    let runs = 0;
    const flow = importComponentFlow(host(), async () => {
      runs += 1;
      return run(3, "", DIVERGES);
    });
    await until(() => open(COMPONENT_IMPORT_REPORT_TITLE)?.live.length === 2, "Show Update");
    const tab = open(COMPONENT_IMPORT_REPORT_TITLE);
    assert.ok(tab !== undefined);
    if (close === "cancel") {
      tab.click("cancel");
    } else {
      tab.dispose();
    }
    await flow;
    assert.equal(runs, 1, close);
    assert.deepEqual(log, ["pick"], close);
  }
});

test("the import flows: a tab closed while a run is busy reopens with that run's report", async () => {
  // During the update dry run, and during the applied run.
  const { log, host, open, panels } = harness();
  const update = pending<CapturedRun>();
  const applied = pending<CapturedRun>();
  const results = [Promise.resolve(run(3, "", DIVERGES)), update.promise, applied.promise];
  const flow = importComponentFlow(host(), () => {
    const next = results.shift();
    assert.ok(next !== undefined);
    return next;
  });
  await until(() => open(COMPONENT_IMPORT_REPORT_TITLE)?.live.length === 2, "Show Update");
  const first = open(COMPONENT_IMPORT_REPORT_TITLE);
  assert.ok(first !== undefined);
  first.click("showUpdate");
  await tick();
  assert.deepEqual(first.live, [], "busy: the buttons are disabled");
  assert.ok(first.page.includes(IMPORT_TAB_BUSY_LINE));
  first.dispose();
  update.settle(run(0, DRY_RUN_REPORT, ""));
  await until(() => open(COMPONENT_IMPORT_REPORT_TITLE)?.live[0] === "apply", "a new tab");
  const second = open(COMPONENT_IMPORT_REPORT_TITLE);
  assert.ok(second !== undefined && second !== first);
  second.click("apply");
  await tick();
  second.dispose();
  applied.settle(run(1, "", "Error: aborted\n"));
  await flow;
  const third = open(COMPONENT_IMPORT_REPORT_TITLE);
  assert.ok(third !== undefined && third !== second);
  assert.ok(third.page.includes(`<p>${IMPORT_INCOMPLETE_LINE}</p>`));
  assert.doesNotMatch(third.page, /<button/, "a failed applied run offers nothing");
  assert.deepEqual(log, ["pick", "record 1"]);
  assert.equal(panels.length, 3);
});

test("the import flows: a second start while a run is busy is refused, before its dialog and after it", async () => {
  const { log, host, open, tabs } = harness();
  const title = COMPONENT_IMPORT_REPORT_TITLE;
  const applied = pending<CapturedRun>();
  const results = [Promise.resolve(run(0, DRY_RUN_REPORT, "")), applied.promise];
  const first = importComponentFlow(host({ label: "Import Component" }), () => {
    const next = results.shift();
    assert.ok(next !== undefined);
    return next;
  });
  await until(() => open(title)?.live.length === 2, "Write and Cancel");
  assert.equal(tabs.isBusy(title), false, "waiting for a choice is not busy");
  // A second start opens its dialog while the first waits; Write is clicked
  // before the dialog is answered, so the first's applied run is busy by then.
  const picked = pending<string | undefined>();
  const second = importComponentFlow(
    host({
      label: "Import Component",
      pickFile: () => {
        log.push("pick 2");
        return picked.promise;
      },
    }),
    async () => assert.fail("the second flow never runs"),
  );
  await tick();
  open(title)?.click("apply");
  await tick();
  assert.equal(tabs.isBusy(title), true);
  picked.settle(SOURCE);
  await second;
  const refusal = `refuse ${importBusyMessage("Import Component")}`;
  assert.deepEqual(log, ["pick", "pick 2", refusal], "refused after its dialog");
  // A third start while the run is still busy is refused before its dialog.
  await importComponentFlow(host({ label: "Import Component" }), async () =>
    assert.fail("never runs"),
  );
  assert.deepEqual(log.slice(3), [refusal], "refused before its dialog: no pick");
  assert.equal(
    importBusyMessage("Import Requirements"),
    "SWCraft: Import Requirements is already running in this window — wait for it to finish.",
  );
  applied.settle(run(0, "Component import report: SpeedSensor.arxml\n", ""));
  await until(() => open(title)?.live.includes("checkModel") === true, "the end");
  // Waiting on Check Model is not busy either; after its click the flow has ended
  // before Check Model runs, so a new start is never refused for it.
  open(title)?.click("checkModel");
  await first;
  assert.equal(tabs.isBusy(title), false);
});

test("the import flows: a new start replaces a flow waiting for a choice; the old page's click runs nothing", async () => {
  const { log, host, open, panels } = harness();
  const runs: string[] = [];
  const firstFlow = importComponentFlow(host(), async (_file, options) => {
    runs.push(`first ${options.dryRun ? "dry" : "applied"}`);
    return run(0, DRY_RUN_REPORT, "");
  });
  await until(() => open(COMPONENT_IMPORT_REPORT_TITLE)?.live.length === 2, "the first's Write");
  const tab = open(COMPONENT_IMPORT_REPORT_TITLE);
  assert.ok(tab !== undefined);
  const staleToken = tab.token;
  const second = pending<CapturedRun>();
  const secondFlow = importComponentFlow(host(), (_file, options) => {
    runs.push(`second ${options.dryRun ? "dry" : "applied"}`);
    return options.dryRun ? second.promise : Promise.resolve(run(1, "", "Error: x\n"));
  });
  await firstFlow;
  // The first flow's choice ended with no action; its page is busy for the second's run.
  assert.deepEqual(tab.live, []);
  assert.ok(tab.page.includes(IMPORT_TAB_BUSY_LINE));
  tab.click("apply", staleToken);
  second.settle(run(0, DRY_RUN_REPORT, ""));
  await until(() => tab.live.length === 2, "the second's Write");
  // The stale token runs nothing; the new page's own does.
  tab.click("apply", staleToken);
  await tick();
  assert.deepEqual(runs, ["first dry", "second dry"]);
  tab.click("apply");
  await secondFlow;
  assert.deepEqual(runs, ["first dry", "second dry", "second applied"]);
  assert.deepEqual(log, ["pick", "pick", "record 1"]);
  assert.equal(panels.length, 1, "the tab of the title is reused");
  assert.ok(tab.reveals >= 2, "a report shown in the open tab reveals it");
});

// --- Apply in the imports' dry-run sequence: the links' write over `swcraft links apply` -----

const DIGEST = `sha256:${"ab".repeat(32)}`;
/** A dry run's document as `swcraft links apply --dry-run --format json` prints it: a confirm and a write. */
const LINKS_DOCUMENT = {
  alreadyDone: [],
  confirm: [
    {
      from: "R-1@7",
      member: "R-1@1",
      reason: "the requirement's version moved, the link stays",
      requirement: "R-1",
      target: { kind: "swc", name: "Valve", owner: null },
      version: 1,
    },
  ],
  dryRun: true,
  kind: "link-apply",
  notWritten: [],
  plan: DIGEST,
  raisedLevels: [],
  reject: [],
  schemaVersion: 1,
  stale: [],
  summary: {
    alreadyDone: 1,
    confirmed: 1,
    files: 4,
    noChange: false,
    notWritten: 2,
    rejected: 3,
    stale: 1,
    undecided: 4,
    written: 4,
  },
  write: [
    {
      member: "R-2@1",
      requirement: "R-2",
      target: { kind: "port", name: "pIn", owner: "Pump" },
      version: 1,
    },
  ],
};
const LINKS_DRY_RUN = `${JSON.stringify(LINKS_DOCUMENT, null, 2)}\n`;
/** The applied run's document (`--expect-plan … --format json`): the plan it wrote. */
const LINKS_APPLIED = `${JSON.stringify({ ...LINKS_DOCUMENT, dryRun: false }, null, 2)}\n`;
/** When the harness's host says the links were written. */
const WRITTEN_AT = new Date(2026, 11, 27, 20, 15);

/** The refusal the harness's host answers on Write while its state says no. */
const WRITE_REFUSAL = "SWCraft: the host refuses the write now.";

/** The harness's tabs and records, with Apply's own host calls logged as well. */
function applyHarness(options: { frames?: boolean } = {}) {
  const base = harness(options);
  /** Whether the host refuses Write; a test sets it while the preview waits. */
  const state = { refuses: false };
  const host: ApplyFlowHost = {
    ...base.host(),
    reload: () => {
      base.log.push("reload");
    },
    log: (line) => {
      base.log.push(`channel ${line}`);
    },
    writeRefusal: () => (state.refuses ? WRITE_REFUSAL : undefined),
    previewPage: (document) => writePreviewPage(document, linkingWriteNames(undefined)),
    resultPage: (document) => writeResultPage(document, linkingWriteNames(undefined), WRITTEN_AT),
  };
  return { ...base, applyHost: host, state };
}

test("applyFlow: a host refusing Write while the preview waits: no applied run, the refusal said", async () => {
  const { log, open, panels, applyHost, state } = applyHarness();
  const flow = applyFlow(
    applyHost,
    async (options) => {
      log.push(`run ${options.dryRun ? "dry" : "applied"}`);
      return run(0, options.dryRun ? LINKS_DRY_RUN : LINKS_APPLIED, "");
    },
    LINKS_APPLY_FLOW_WORDS,
  );
  await until(() => open(LINKS_APPLY_TITLE)?.live.length === 2, "Write and Cancel");
  const tab = open(LINKS_APPLY_TITLE);
  assert.ok(tab !== undefined);
  state.refuses = true;
  tab.click("apply");
  assert.equal(await flow, "stopped");
  assert.deepEqual(
    log,
    ["run dry", `refuse ${WRITE_REFUSAL}`],
    "no applied run, nothing recorded or reloaded",
  );
  assert.equal(panels.length, 1);
  assert.equal(tab.disposed, false, "the preview stays in its tab");
  assert.ok(tab.page.includes('<h2 class="wn">2 links for 2 elements</h2>'));
  assert.doesNotMatch(tab.page, /<button[^>]*>Write|<script/, "with no Write to click");
});

test("applyFlow: Cancel and a closed tab write nothing, record nothing and stop", async () => {
  for (const close of ["cancel", "closed"] as const) {
    const { log, open, applyHost } = applyHarness();
    const flow = applyFlow(
      applyHost,
      async (options) => {
        assert.equal(options.dryRun, true, `${close}: the dry run alone`);
        log.push("run dry");
        return run(0, LINKS_DRY_RUN, "");
      },
      LINKS_APPLY_FLOW_WORDS,
    );
    await until(() => open(LINKS_APPLY_TITLE)?.live.length === 2, "Write and Cancel");
    const tab = open(LINKS_APPLY_TITLE);
    assert.ok(tab !== undefined);
    if (close === "cancel") {
      tab.click("cancel");
    } else {
      tab.dispose();
    }
    assert.equal(await flow, "stopped", close);
    assert.equal(tab.disposed, true, close);
    assert.deepEqual(log, ["run dry"], `${close}: nothing recorded, nothing reloaded`);
  }
});

test("applyFlow: a plan of no change shows its page, a refused and an unreadable dry run their report, none with Write", async () => {
  const unchanged = {
    ...LINKS_DOCUMENT,
    confirm: [],
    write: [],
    summary: { ...LINKS_DOCUMENT.summary, written: 0, confirmed: 0, noChange: true },
  };
  const cases = [
    {
      stdout: JSON.stringify(unchanged),
      stderr: "",
      exitCode: 0,
      outcome: "applied",
      line: NOTHING_TO_WRITE,
    },
    {
      stdout: "",
      stderr: "Error: refused\n",
      exitCode: 1,
      outcome: "stopped",
      line: NOTHING_WRITTEN_LINE,
    },
    {
      stdout: "Write links to the model\nDry run: nothing was written.\n",
      stderr: "",
      exitCode: 0,
      outcome: "stopped",
      line: APPLY_UNREADABLE_LINE,
    },
  ];
  for (const { stdout, stderr, exitCode, outcome, line } of cases) {
    const { log, open, applyHost } = applyHarness();
    const got = await applyFlow(
      applyHost,
      async (options) => {
        assert.equal(options.dryRun, true, `${line}: the dry run alone`);
        return run(exitCode, stdout, stderr);
      },
      LINKS_APPLY_FLOW_WORDS,
    );
    assert.equal(got, outcome, line);
    const page = open(LINKS_APPLY_TITLE)?.page ?? "";
    assert.ok(page.includes(escapeHtml(line)), `${line}: ${page}`);
    assert.doesNotMatch(page, /<button|<script/, line);
    assert.deepEqual(
      log,
      [`record ${exitCode}`],
      `${line}: recorded as the imports' refused dry run is`,
    );
  }
});

test("applyFlow: a second start while an Apply flow is busy is refused", async () => {
  const { log, tabs, applyHost } = applyHarness();
  const ticket = tabs.begin(LINKS_APPLY_TITLE);
  assert.ok(ticket !== undefined);
  assert.equal(
    await applyFlow(applyHost, async () => assert.fail("no run"), LINKS_APPLY_FLOW_WORDS),
    "stopped",
  );
  assert.deepEqual(log, [`refuse ${BUSY_REFUSAL}`]);
  tabs.end(ticket);
});

// --- Where a page opens: VS Code keeps a replaced page's scroll -----------------------------
//
// Over FramePanel, the model of VS Code's own placing of a page: the scroll the person left on a
// preview reaches the next page unless that page answers the host's top message.

/** The links' write over frames: the flow, its one tab once the preview has loaded, the log. */
async function writeOverFrames(refuses = false) {
  const { log, open, applyHost, state } = applyHarness({ frames: true });
  const flow = applyFlow(
    applyHost,
    async (options) => run(0, options.dryRun ? LINKS_DRY_RUN : LINKS_APPLIED, ""),
    LINKS_APPLY_FLOW_WORDS,
  );
  await until(() => open(LINKS_APPLY_TITLE)?.live.length === 2, "Write and Cancel");
  const tab = open(LINKS_APPLY_TITLE) as FramePanel;
  await until(() => tab.loaded, "the preview loaded");
  state.refuses = refuses;
  return { flow, tab, log, applyHost };
}

test("the page after Write opens at its top though the preview was scrolled down: VS Code's restore runs first, the page's top message last", async () => {
  const { flow, tab } = await writeOverFrames();
  assert.equal(tab.tops, 0, "the tab's first page has no page before it");
  tab.scroll(900);
  tab.click("apply");
  assert.equal(await flow, "applied");
  await until(() => tab.loaded, "the page of what was written loaded");
  assert.ok(tab.page.includes(`<h2 class="wn">${writtenHeading(2, 2)}</h2>`));
  const busy = tab.pages[tab.pages.length - 2];
  assert.ok(busy.includes(" disabled>Write</button>"), "the preview drawn busy at the click");
  assert.deepEqual(scriptsOf(busy), [], "the same report again: no top script");
  assert.equal(tab.tops, 1, "one top message, for the page of what was written");
  assert.deepEqual(
    tab.shownFrame?.positions,
    [0, 900, 0],
    "VS Code put the new page where the preview stood, then its script took it to the top",
  );
});

test("a refused Write keeps the preview where it stood: the same report without its buttons is no new page", async () => {
  const { flow, tab } = await writeOverFrames(true);
  tab.scroll(640);
  tab.click("apply");
  assert.equal(await flow, "stopped");
  await until(() => tab.loaded, "the preview again loaded");
  assert.deepEqual(tab.live, []);
  assert.equal(tab.tops, 0);
  assert.equal(tab.shownFrame?.window.scrollY, 640);
});

test("a newer Write's preview in place of a waiting one opens at its top", async () => {
  const first = await writeOverFrames();
  first.tab.scroll(500);
  const second = applyFlow(
    first.applyHost,
    async (options) => run(0, options.dryRun ? LINKS_DRY_RUN : LINKS_APPLIED, ""),
    LINKS_APPLY_FLOW_WORDS,
  );
  assert.equal(await first.flow, "stopped", "the waiting preview's flow ends running nothing");
  await until(() => first.tab.live.length === 2 && first.tab.loaded, "the newer preview loaded");
  assert.equal(first.tab.tops, 1);
  assert.equal(first.tab.shownFrame?.window.scrollY, 0);
  first.tab.click("cancel");
  assert.equal(await second, "stopped");
});

// --- The links' write: its argv, words and done line -----------------------------------------

test("buildLinksApplyArgv: the whole store in one plan, --dry-run or --expect-plan, each in JSON, then the report", () => {
  const report = path.resolve(os.tmpdir(), "r", "import-report.md");
  assert.deepEqual(buildLinksApplyArgv("swcraft.yaml", { dryRun: true }), [
    "links",
    "apply",
    "--project",
    "swcraft.yaml",
    "--dry-run",
    "--format",
    "json",
  ]);
  assert.deepEqual(
    buildLinksApplyArgv("sub/swcraft.yaml", { dryRun: false, expectPlan: DIGEST, report }),
    [
      "links",
      "apply",
      "--project",
      "sub/swcraft.yaml",
      `--expect-plan=${DIGEST}`,
      "--format",
      "json",
      `--report=${report}`,
    ],
  );
  assert.throws(() => buildLinksApplyArgv("swcraft.yaml", { dryRun: true, report: "r.md" }));
});

test("the links' write: the preview in the Write links to the model tab with Write and Cancel, then the applied run bound by --expect-plan, its page in the same tab; neither page has the run/file line", async () => {
  const { log, open, panels, applyHost } = applyHarness();
  const runs: ApplyRunOptions[] = [];
  const flow = applyFlow(
    applyHost,
    async (options) => {
      runs.push(options);
      log.push(`run ${options.dryRun ? "dry" : "applied"}`);
      return run(0, options.dryRun ? LINKS_DRY_RUN : LINKS_APPLIED, "");
    },
    LINKS_APPLY_FLOW_WORDS,
  );
  await until(() => open(LINKS_APPLY_TITLE)?.live.length === 2, "Write and Cancel");
  const tab = open(LINKS_APPLY_TITLE);
  assert.ok(tab !== undefined);
  assert.equal(LINKS_APPLY_TITLE, "Write links to the model");
  assert.ok(
    tab.page.includes(`<header>\n<h1>${LINKS_APPLY_TITLE}</h1>\n</header>`),
    "no run/file line",
  );
  assert.doesNotMatch(tab.page, /class="meta"|Run <b>|File <b>|requirement-links/);
  assert.deepEqual(tab.live, ["apply", "cancel"]);
  assert.ok(tab.page.includes(">Write</button>") && tab.page.includes(">Cancel</button>"));
  assert.ok(tab.page.includes('role="status"></span>'), "nothing stands beside Write");
  assert.doesNotMatch(tab.page, /To apply later|Show Report/);
  // The host's page of the dry run's document in place of the report, its buttons after it.
  assert.ok(tab.page.includes('<div id="report" class="page">'));
  assert.ok(tab.page.includes('<h2 class="wn">2 links for 2 elements</h2>'));
  assert.ok(tab.page.includes("<b>Pump.pIn</b><small>port of Pump</small>"), "by its address");
  assert.ok(tab.page.indexOf('<div class="actions">') > tab.page.indexOf('<div id="report"'));
  assert.deepEqual(log, ["run dry"], "nothing recorded while the preview waits");
  tab.click("apply");
  assert.equal(await flow, "applied");
  assert.deepEqual(runs, [{ dryRun: true }, { dryRun: false, expectPlan: DIGEST }]);
  // The applied run's argv carries the previewed plan, the CLI's binding.
  assert.ok(buildLinksApplyArgv("swcraft.yaml", runs[1]).includes(`--expect-plan=${DIGEST}`));
  assert.equal(panels.length, 1, "the same tab turns into the page of what was written");
  assert.equal(tab.disposed, false);
  // The host's page of the applied run's document: the counts, the links folded, then the time.
  assert.ok(
    tab.page.includes(`<header>\n<h1>${LINKS_APPLY_TITLE}</h1>\n</header>`),
    "no run/file line",
  );
  assert.doesNotMatch(tab.page, /class="meta"|Run <b>|File <b>/);
  const order = [
    `<h2 class="wn">${writtenHeading(2, 2)}</h2>`,
    "<b>Pump.pIn</b><small>port of Pump</small>",
    "the link moved to version 1",
    writtenTimeLine(WRITTEN_AT),
  ].map((part) => tab.page.indexOf(part));
  assert.ok(
    order.every((at, index) => at > (index === 0 ? 0 : order[index - 1])),
    `${order}`,
  );
  assertOffersNothing(tab.page);
  assert.doesNotMatch(tab.page, /decisions|Nothing is written/);
  assert.deepEqual(log, [
    "run dry",
    "run applied",
    "reload",
    "record 0",
    `channel ${linksDoneMessage(LINKS_DOCUMENT.summary)}`,
  ]);
});

test("linksDoneMessage: each count the run has, a moved version apart from a written link, stale never called marked", () => {
  const none = {
    written: 0,
    confirmed: 0,
    rejected: 0,
    alreadyDone: 0,
    stale: 0,
    notWritten: 0,
    undecided: 0,
    files: 0,
  };
  assert.equal(linksDoneMessage(none), "SWCraft: nothing was written.");
  assert.equal(
    linksDoneMessage({
      ...none,
      written: 1,
      confirmed: 2,
      alreadyDone: 3,
      stale: 1,
      notWritten: 2,
      files: 1,
      rejected: 4,
      undecided: 5,
    }),
    "SWCraft: wrote 1 link and moved 2 links to the requirement's version, in 1 file; 3 already in the model; 1 stale (see the report); left 2 links to add by hand.",
  );
  assert.equal(
    linksDoneMessage({ ...none, confirmed: 1, files: 1 }),
    "SWCraft: moved 1 link to the requirement's version, in 1 file.",
  );
});

test("the links' write: a failed run shows its error and its own line, an unread document the report and the plain done line", async () => {
  for (const [stderr, line] of [
    ["Error: the plan differs from the one the dry run printed\n", LINKS_APPLY_WORDING.incomplete],
    [
      "Error: the approved links were written and its report printed, but --report r.md could not be written (boom).\n",
      LINKS_APPLY_WORDING.reportFailed,
    ],
  ]) {
    const { log, open, applyHost } = applyHarness();
    const flow = applyFlow(
      applyHost,
      async (options) => (options.dryRun ? run(0, LINKS_DRY_RUN, "") : run(1, "", stderr)),
      LINKS_APPLY_FLOW_WORDS,
    );
    await until(() => open(LINKS_APPLY_TITLE)?.live.length === 2, "Write and Cancel");
    open(LINKS_APPLY_TITLE)?.click("apply");
    assert.equal(await flow, "stopped");
    const page = open(LINKS_APPLY_TITLE)?.page ?? "";
    // The CLI's error as the imports show it (the plain report: its text, then the line).
    assert.ok(page.includes(escapeHtml(stderr.trimEnd())), stderr);
    assert.ok(page.includes(`<p>${line}</p>`), line);
    assert.doesNotMatch(page, /<button|class="page"|class="meta"/);
    // A failed write still reloads the store and records its run; it logs no done line.
    assert.deepEqual(log, ["reload", "record 1"], line);
  }
  const { log, open, applyHost } = applyHarness();
  const rendered: ImportReport[] = [];
  const flow = applyFlow(
    {
      ...applyHost,
      render: async (report) => {
        rendered.push(report);
        return PLAIN;
      },
    },
    async (options) =>
      options.dryRun ? run(0, LINKS_DRY_RUN, "") : run(0, "Write links to the model\n", ""),
    LINKS_APPLY_FLOW_WORDS,
  );
  await until(() => open(LINKS_APPLY_TITLE)?.live.length === 2, "Write and Cancel");
  open(LINKS_APPLY_TITLE)?.click("apply");
  assert.equal(await flow, "applied");
  assert.equal(rendered.length, 1, "a document it cannot read: its report rendered, no page");
  assert.doesNotMatch(open(LINKS_APPLY_TITLE)?.page ?? "", /class="page"/);
  assert.deepEqual(log, [
    "reload",
    "record 0",
    "channel SWCraft: the approved links were written.",
  ]);
  for (const words of Object.values(LINKS_APPLY_WORDING)) {
    assert.doesNotMatch(String(words), /Apply|decisions/);
  }
});

test("tabReportMarkdown: the links' report drops its heading line, which is the tab's title", () => {
  assert.equal(LINKS_APPLY_MARKDOWN_HEADING, `# ${LINKS_APPLY_TITLE}`);
  const report =
    "# Write links to the model\n\nPreview made 2026-12-24 02:52 (UTC+01:00) — nothing was written.\n\n## Result\n";
  assert.ok(isImportMarkdown(report), "taken as the CLI's Markdown");
  assert.equal(
    tabReportMarkdown(report),
    "Preview made 2026-12-24 02:52 (UTC+01:00) — nothing was written.\n\n## Result\n",
  );
  const shown = importReportMarkdown({
    cliText: "Write links to the model\n",
    notes: [],
    markdown: report,
  });
  assert.equal(shown.includes(LINKS_APPLY_TITLE), false, "the title appears once, as the tab's");
  // A heading that only starts the same words is left as written.
  const other = "# Write links to the modelling\n";
  assert.equal(tabReportMarkdown(other), other);
});

// --- The form page and the requirements import's questions ---------------------------

const SURVEYS = path.join(PROJECT_ROOT, "src", "fixtures", "requirements-import", "questions");

/** The committed survey *name*, parsed: the CLI's own document of that case. */
function surveyFixture(name: string): RequirementsSurvey {
  return parseRequirementsSurvey(
    fs.readFileSync(path.join(SURVEYS, `${name}.json`), { encoding: "utf8" }),
  );
}

/** A copy of *base* that *change* edits. */
function surveyVariant(base: RequirementsSurvey, change: (copy: RequirementsSurvey) => void) {
  const copy = structuredClone(base);
  change(copy);
  return copy;
}

/** A survey run that printed *survey*. */
function surveyRun(survey: RequirementsSurvey): CapturedRun {
  return { exitCode: 0, spawnFailed: false, stdout: JSON.stringify(survey), stderr: "" };
}

/** A form page's frame now: its token, and the generation of the render it shows. */
function frame(panel: FakePanel): { token: string; generation: number } {
  const token = panel.token;
  assert.ok(token !== undefined, "a live form page carries its token");
  const last = panel.posts[panel.posts.length - 1] as ImportFormRender | undefined;
  return { token, generation: last?.generation ?? 0 };
}

/** The body a form page shows now: the last render's, else the page as set. */
function formBody(panel: FakePanel): string {
  const last = panel.posts[panel.posts.length - 1] as ImportFormRender | undefined;
  return last?.body ?? panel.page;
}

/** A form spec over a counter, logging what reaches it. */
function countingSpec(received: Record<string, unknown>[]): ImportFormSpec {
  let bodies = 0;
  return {
    title: "Form",
    page: ({ token, generation }) => `<page token=${token ?? "none"} generation=${generation}>`,
    body: () => {
      bodies += 1;
      return `body ${bodies}`;
    },
    message: (message) => received.push(message),
  };
}

test("ImportTabs.form: many messages per page, under its token and the generation of the render shown", async () => {
  const { tabs, panels } = harness();
  const ticket = tabs.begin("Form");
  assert.ok(ticket !== undefined);
  const received: Record<string, unknown>[] = [];
  const form = tabs.form(ticket, countingSpec(received));
  const panel = panels[0];
  assert.equal(panel.page, `<page token=${form.token} generation=0>`);
  assert.equal(tabs.isBusy("Form"), false, "a live form waits, so a newer flow may replace it");
  panel.post({ token: form.token, generation: 0, n: 1 });
  panel.post({ token: form.token, generation: 0, n: 2 });
  form.update();
  assert.deepEqual(panel.posts, [{ type: "render", generation: 1, body: "body 1" }]);
  assert.equal(panel.pages.length, 1, "a render is posted, never a new page");
  // A message of the earlier render, another token or anything but a plain object is dropped.
  panel.post({ token: form.token, generation: 0, n: 3 });
  panel.post({ token: "f".repeat(32), generation: 1, n: 4 });
  panel.post({ generation: 1, n: 5 });
  panel.post(Object.assign(Object.create(null), { token: form.token, generation: 1, n: 6 }));
  panel.post([form.token, 1]);
  panel.post({ token: form.token, generation: "1", n: 7 });
  panel.post({ token: form.token, generation: 1, n: 8 });
  assert.deepEqual(
    received.map((message) => message.n),
    [1, 2, 8],
  );
  form.end();
  assert.equal(form.live, false);
  assert.equal(panel.page, "<page token=none generation=1>", "an ended form's page is inert");
  panel.post({ token: form.token, generation: 1, n: 9 });
  form.update();
  assert.equal(panel.posts.length, 1, "an ended form posts nothing");
  assert.equal(received.length, 3);
  await form.ended;
  assert.equal(tabs.isBusy("Form"), true, "the flow holds its title again");
  tabs.end(ticket);
});

test("ImportTabs.form: a newer flow, a report page in the tab and the tab's close each end the form", async () => {
  const { tabs, panels } = harness();
  const received: Record<string, unknown>[] = [];
  const first = tabs.begin("Form");
  assert.ok(first !== undefined);
  const replaced = tabs.form(first, countingSpec(received));
  const second = tabs.begin("Form");
  assert.ok(second !== undefined, "a newer flow replaces a live form");
  await replaced.ended;
  assert.equal(panels[0].page, "<page token=none generation=0>");
  panels[0].post({ token: replaced.token, generation: 0 });
  assert.deepEqual(received, []);
  const shownOver = tabs.form(second, countingSpec(received));
  tabs.show(view({ title: "Form" }), PLAIN);
  await shownOver.ended;
  assert.equal(shownOver.live, false);
  const closed = tabs.form(second, countingSpec(received));
  assert.equal(panels.length, 1, "one tab per title");
  panels[0].dispose();
  await closed.ended;
  closed.update();
  closed.end();
  assert.equal(panels[0].posts.length, 0, "nothing is posted to a closed tab");
  tabs.end(second);
});

test("surveyRunOutcome: the survey, else the CLI's Error: lines, its stderr, or the extension's sentence", () => {
  const first = surveyFixture("first-import");
  assert.deepEqual(surveyRunOutcome(surveyRun(first), "/opt/swcraft"), {
    kind: "survey",
    survey: first,
  });
  const failed = (exitCode: number | null, stderr: string, spawnFailed = false) =>
    surveyRunOutcome({ exitCode, spawnFailed, stdout: "", stderr }, "/opt/swcraft");
  assert.deepEqual(failed(1, "Traceback\nError: --new-source 'A': taken\n"), {
    kind: "refused",
    line: "Error: --new-source 'A': taken",
  });
  assert.deepEqual(failed(1, "  something odd  \n"), { kind: "refused", line: "something odd" });
  assert.deepEqual(failed(null, ""), {
    kind: "refused",
    line: "The survey stopped without a word (stopped by a signal).",
  });
  assert.deepEqual(failed(2, ""), {
    kind: "refused",
    line: "The survey ended with exit status 2 and printed nothing.",
  });
  assert.deepEqual(failed(null, "", true), {
    kind: "refused",
    line: "The SWCraft CLI could not be started (/opt/swcraft).",
  });
  const unread = surveyRunOutcome(
    { exitCode: 0, spawnFailed: false, stdout: "not json", stderr: "" },
    "/opt/swcraft",
  );
  assert.equal(unread.kind, "refused");
  assert.match(
    unread.kind === "refused" ? unread.line : "",
    /cannot be read: the document is not JSON/,
  );
});

/** A questions host whose survey runs wait until the test answers each. */
function questionsHost(tabs: ImportTabs) {
  const runs: {
    run: { draft?: string; source?: RequirementsSourceAnswer };
    settle: (run: CapturedRun) => void;
  }[] = [];
  const host: RequirementsQuestionsHost = {
    tabs,
    executable: "/opt/swcraft",
    survey: (_file, run) => {
      const waiting = pending<CapturedRun>();
      runs.push({ run, settle: waiting.settle });
      return waiting.promise;
    },
  };
  return { host, runs };
}

const ALL_KEPT = { status: { approved: "kept", open: "kept", obsolete: "kept", passed: "kept" } };

test("askRequirementsQuestions: two edits before either survey answers, answered in reverse order — the newest draft and its answer win", async () => {
  const { tabs, panels } = harness();
  const { host, runs } = questionsHost(tabs);
  const first = surveyFixture("first-import");
  const ticket = tabs.begin(REQUIREMENTS_IMPORT_TITLE);
  assert.ok(ticket !== undefined);
  const asked = askRequirementsQuestions(host, ticket, {
    title: REQUIREMENTS_IMPORT_TITLE,
    file: REQUIREMENTS_FILE,
    survey: first,
  });
  const panel = panels[0];
  // The status field settled by name is answered as shown: its values kept, sent at once.
  assert.equal(runs.length, 1);
  assert.deepEqual(JSON.parse(runs[0].run.draft ?? ""), { status: ALL_KEPT });
  assert.ok(panel.page.includes("First import of needs.json"));
  const parent = first.fields.findIndex((field) => field.key === "parent");
  panel.post({ type: "pick", question: "types", row: 0, on: true, ...frame(panel) });
  panel.post({ type: "pick", question: "parent", row: parent, on: true, ...frame(panel) });
  assert.equal(runs.length, 3, "one run per draft, none waiting for another");
  const types = { swreq: "requirement", sysreq: "not imported", test: "not imported" };
  assert.deepEqual(JSON.parse(runs[1].run.draft ?? ""), { types, status: ALL_KEPT });
  assert.deepEqual(JSON.parse(runs[2].run.draft ?? ""), {
    types,
    parent: ["parent"],
    status: ALL_KEPT,
  });
  assert.ok(formBody(panel).includes(CHECKING_ANSWERS));
  assert.match(formBody(panel), /id="go"[^>]* disabled>/);
  // The newest survey answers first; the two older ones arrive after it and are dropped.
  const newest = surveyVariant(first, (copy) => {
    copy.answers.types = { answer: types, origin: "draft" };
    copy.answers.parent = { answer: ["parent"], origin: "draft" };
    copy.answers.status = { answer: ALL_KEPT, origin: "draft" };
    copy.openQuestions = [];
  });
  runs[2].settle(surveyRun(newest));
  await until(() => formBody(panel).includes(NOTHING_WRITTEN_YET), "the newest survey shown");
  runs[1].settle(surveyRun(first));
  runs[0].settle({ exitCode: 1, spawnFailed: false, stdout: "", stderr: "Error: an old one\n" });
  await tick();
  await tick();
  assert.ok(formBody(panel).includes(NOTHING_WRITTEN_YET));
  assert.ok(!formBody(panel).includes("an old one"));
  assert.equal(runs.length, 3, "no run after the newest answer");
  // An earlier render's Show summary is dropped; the shown one ends the questions.
  panel.post({ type: "summary", token: frame(panel).token, generation: 0 });
  panel.post({ type: "summary", ...frame(panel) });
  assert.deepEqual(await asked, {
    survey: newest,
    draft: { types, parent: ["parent"], status: ALL_KEPT },
    source: undefined,
  });
  assert.equal(panel.token, undefined, "the ended form's page is inert");
  tabs.end(ticket);
});

test("askRequirementsQuestions: a refused survey shows the CLI's line and holds Show summary; the next edit asks again", async () => {
  const { tabs, panels } = harness();
  const { host, runs } = questionsHost(tabs);
  const ticket = tabs.begin(REQUIREMENTS_IMPORT_TITLE);
  assert.ok(ticket !== undefined);
  const asked = askRequirementsQuestions(host, ticket, {
    title: REQUIREMENTS_IMPORT_TITLE,
    file: REQUIREMENTS_FILE,
    survey: surveyFixture("first-import"),
  });
  const panel = panels[0];
  runs[0].settle({
    exitCode: 1,
    spawnFailed: false,
    stdout: "",
    stderr: "Error: the draft on stdin cannot be used: status: …\n",
  });
  await until(
    () => formBody(panel).includes("Error: the draft on stdin cannot be used"),
    "the refusal",
  );
  assert.match(formBody(panel), /id="go"[^>]* disabled>/);
  panel.post({ type: "summary", ...frame(panel) });
  panel.post({ type: "pick", question: "document", row: -1, on: true, ...frame(panel) });
  assert.equal(runs.length, 2);
  assert.ok(
    !formBody(panel).includes("Error: the draft"),
    "a new draft clears the old refusal's line",
  );
  panel.dispose();
  assert.equal(await asked, undefined, "a closed tab ends the questions with nothing");
  runs[1].settle(surveyRun(surveyFixture("drafted")));
  await tick();
  assert.equal(runs.length, 2, "nothing runs after the close");
  tabs.end(ticket);
});

test("askRequirementsQuestions: the source page — a refused new source shows the CLI's line, a new version goes on to the questions", async () => {
  const { tabs, panels } = harness();
  const { host, runs } = questionsHost(tabs);
  const second = surveyFixture("second-file");
  const ticket = tabs.begin(REQUIREMENTS_IMPORT_TITLE);
  assert.ok(ticket !== undefined);
  const asked = askRequirementsQuestions(host, ticket, {
    title: REQUIREMENTS_IMPORT_TITLE,
    file: REQUIREMENTS_FILE,
    survey: second,
  });
  const panel = panels[0];
  assert.equal(runs.length, 0, "the source page runs nothing until it is answered");
  assert.ok(panel.page.includes("needs.json is new to SWCraft"));
  panel.post({ type: "pick", question: "types", row: 0, on: true, ...frame(panel) });
  assert.equal(runs.length, 0, "the questions wait for the source");
  panel.post({ type: "newSource", name: null, ...frame(panel) });
  assert.deepEqual(runs[0].run, {
    draft: undefined,
    source: { kind: "new source", name: second.source.proposedName },
  });
  assert.match(formBody(panel), /id="k-new"[^>]* disabled>/);
  panel.post({ type: "asSource", known: 0, ...frame(panel) });
  assert.equal(runs.length, 1, "nothing more while the answer is checked");
  runs[0].settle({
    exitCode: 1,
    spawnFailed: false,
    stdout: "",
    stderr: "Error: --new-source 'Brake system requirements': the file shares ids with a source.\n",
  });
  await until(
    () => formBody(panel).includes("the file shares ids"),
    "the refusal on the source page",
  );
  panel.post({ type: "asSource", known: 0, ...frame(panel) });
  const newVersion = { kind: "new version", key: second.source.known[0].key };
  assert.deepEqual(runs[1].run, { draft: undefined, source: newVersion });
  // The CLI still asking the source question keeps the page, with its line.
  runs[1].settle(surveyRun(second));
  await until(() => formBody(panel).includes(SOURCE_STILL_OPEN), "the source still open");
  panel.post({ type: "asSource", known: 0, ...frame(panel) });
  const placed = surveyVariant(surveyFixture("first-import"), (copy) => {
    copy.source = { ...second.source, key: newVersion.key, recognisedBy: "new version" };
  });
  runs[2].settle(surveyRun(placed));
  await until(() => formBody(panel).includes("First import of needs.json"), "the questions");
  // Every run from now on carries the source answer, the draft beside it.
  assert.equal(runs.length, 4);
  assert.deepEqual(runs[3].run, {
    draft: JSON.stringify({ status: ALL_KEPT }),
    source: newVersion,
  });
  panel.dispose();
  assert.equal(await asked, undefined);
  tabs.end(ticket);
});

test("askRequirementsQuestions: nothing open answers at once with no tab; all six asked open the page anyway", async () => {
  const { tabs, panels } = harness();
  const { host, runs } = questionsHost(tabs);
  const drafted = surveyFixture("drafted");
  const ticket = tabs.begin(REQUIREMENTS_IMPORT_TITLE);
  assert.ok(ticket !== undefined);
  assert.deepEqual(
    await askRequirementsQuestions(host, ticket, {
      title: REQUIREMENTS_IMPORT_TITLE,
      file: REQUIREMENTS_FILE,
      survey: drafted,
    }),
    { survey: drafted, draft: {}, source: undefined },
  );
  assert.equal(panels.length, 0);
  assert.equal(runs.length, 0);
  const all = askRequirementsQuestions(host, ticket, {
    title: REQUIREMENTS_IMPORT_TITLE,
    file: REQUIREMENTS_FILE,
    survey: drafted,
    all: true,
  });
  assert.equal(panels.length, 1);
  assert.ok(panels[0].page.includes("Answers for needs.json"));
  assert.ok(panels[0].page.includes("Which other fields should be kept?"));
  assert.equal(runs.length, 0, "nothing to send before an answer changes");
  panels[0].post({ type: "summary", ...frame(panels[0]) });
  assert.deepEqual(await all, { survey: drafted, draft: {}, source: undefined });
  tabs.end(ticket);
});

// --- The requirements import's flow: the survey, the questions, the summary, the import -----
//
// The flow through the same fakes, its runs waiting until the test answers each. What this does
// not reach: the page's script in a webview (importQuestionsPage.test.ts and
// importSummaryPage.test.ts render the pages), and the runs' argv (exchangeFlows.test.ts).

const SUMMARIES = path.join(PROJECT_ROOT, "src", "fixtures", "requirements-import", "summary");

/** The committed summary *name*, parsed: the CLI's own document of that case. */
function summaryFixture(name: string): RequirementsSummary {
  return parseRequirementsSummary(
    fs.readFileSync(path.join(SUMMARIES, `${name}.json`), { encoding: "utf8" }),
  );
}

/** A copy of the summary *base* that *change* edits. */
function summaryVariant(base: RequirementsSummary, change: (copy: RequirementsSummary) => void) {
  const copy = structuredClone(base);
  change(copy);
  return copy;
}

/** A summary run that printed *summary*. */
function summaryRun(summary: RequirementsSummary): CapturedRun {
  return { exitCode: 0, spawnFailed: false, stdout: JSON.stringify(summary), stderr: "" };
}

/** One run of the flow: which, what it was given, and how the test answers it. */
interface FlowRun {
  kind: "survey" | "summary" | "apply";
  run: Record<string, unknown>;
  settle: (run: CapturedRun) => void;
}

/**
 * The harness with a requirements host whose survey, summary and applied runs wait until the test
 * answers each, logged in *log* as they start.
 */
function flowHarness() {
  const h = harness({ files: [REQUIREMENTS_FILE] });
  const runs: FlowRun[] = [];
  const queue =
    (kind: FlowRun["kind"]) =>
    (_file: string, run: object): Promise<CapturedRun> => {
      const waiting = pending<CapturedRun>();
      runs.push({ kind, run: { ...run }, settle: waiting.settle });
      h.log.push(kind);
      return waiting.promise;
    };
  const host = h.host({
    survey: queue("survey"),
    summary: queue("summary"),
    apply: queue("apply"),
  });
  /** The tab, which the flow opens with its first waiting page. */
  const tab = (): FakePanel => {
    const panel = h.open(REQUIREMENTS_IMPORT_TITLE);
    assert.ok(panel !== undefined, "the Import Requirements tab is open");
    return panel;
  };
  /** Post *message* on what the tab shows now, under its token and generation. */
  const send = (message: Record<string, unknown>): void => {
    const panel = tab();
    const token = panel.token;
    assert.ok(token !== undefined, "a live form page");
    panel.post({ ...message, token, generation: panel.generation });
  };
  /** The *at*-th run once it has started, of *kind*. */
  const started = async (at: number, kind: FlowRun["kind"]): Promise<FlowRun> => {
    await until(() => runs.length > at, `run ${at} (${kind})`);
    assert.equal(runs[at].kind, kind, `run ${at}`);
    return runs[at];
  };
  return { ...h, host, runs, tab, send, started };
}

const FIRST_TYPES = { swreq: "requirement", sysreq: "not imported", test: "not imported" };
const FIRST_DRAFT = { types: FIRST_TYPES, status: ALL_KEPT };

/**
 * A first import up to its summary page: the survey of `first-import`, the questions page (the
 * settled status sent at once, one type ticked), the newest survey with nothing open, then
 * **Show summary** and the summary of `first-import`. Answers the flow and the draft it sent.
 */
async function toSummaryPage(
  h: ReturnType<typeof flowHarness>,
  surveying: (run: FlowRun) => void = () => {},
) {
  const flow = importRequirementsFlow(h.host);
  const first = surveyFixture("first-import");
  const opening = await h.started(0, "survey");
  surveying(opening);
  opening.settle(surveyRun(first));
  const settledStatus = await h.started(1, "survey");
  await until(() => h.tab().shown.includes("First import of needs.json"), "the questions page");
  h.send({ type: "pick", question: "types", row: 0, on: true });
  const typed = await h.started(2, "survey");
  assert.deepEqual(JSON.parse(String(typed.run.draft)), FIRST_DRAFT);
  typed.settle(
    surveyRun(
      surveyVariant(first, (copy) => {
        copy.answers.types = { answer: FIRST_TYPES, origin: "draft" };
        copy.answers.status = { answer: ALL_KEPT, origin: "draft" };
        copy.openQuestions = [];
      }),
    ),
  );
  settledStatus.settle(surveyRun(first));
  await until(() => h.tab().shown.includes(NOTHING_WRITTEN_YET), "Show summary offered");
  h.send({ type: "summary" });
  const summaryAsked = await h.started(3, "summary");
  await until(() => h.tab().shown.includes(PREPARING_SUMMARY), "the summary's waiting page");
  summaryAsked.settle(summaryRun(summaryFixture("first-import")));
  await until(() => h.tab().shown.includes(SUMMARY_HEADING), "the summary page");
  return { flow, draft: JSON.stringify(FIRST_DRAFT), summaryAsked };
}

test("importRequirementsFlow: a first import — the questions, the summary page, Import with the same stdin and the digest, the done page, Link Requirements", async () => {
  const h = flowHarness();
  const {
    flow: running,
    draft,
    summaryAsked,
  } = await toSummaryPage(h, (opening) => {
    assert.ok(
      h.tab().shown.includes(readingLine(REQUIREMENTS_FILE)),
      "a page waits for the survey",
    );
    assert.equal(h.tab().token !== undefined, true, "a live page: closing it ends the flow");
    assert.deepEqual(opening.run, { draft: undefined, source: undefined });
  });
  // The sixth question was never answered, and Show summary did not wait for it.
  assert.equal(Object.hasOwn(JSON.parse(draft), "context"), false);
  assert.deepEqual(summaryAsked.run, { draft, source: undefined, baseline: undefined });
  const summary = summaryFixture("first-import");
  assert.ok(h.tab().shown.includes(">Import 4 requirements</button>"));
  assert.equal(h.tabs.isBusy(REQUIREMENTS_IMPORT_TITLE), false, "the summary page waits");
  h.send({ type: "import", version: null });
  const applied = await h.started(4, "apply");
  assert.deepEqual(applied.run, {
    draft,
    source: undefined,
    baseline: undefined,
    expectPlan: summary.plan.digest,
  });
  assert.equal(h.tabs.isBusy(REQUIREMENTS_IMPORT_TITLE), true, "the applied run is busy");
  assert.equal(h.tab().token, undefined, "the page is inert while the import runs");
  assert.ok(h.tab().shown.includes("Importing…"));
  applied.settle(run(0, `${SUMMARY}\n`, ""));
  await until(() => h.tab().shown.includes("4 requirements imported"), "the done page");
  assert.ok(h.tab().shown.includes("Left out: 1 Test Case, 1 obsolete."));
  assert.ok(h.tab().shown.includes(">Link Requirements</button>"));
  assert.ok(h.tab().shown.includes(">Check Model</button>"));
  h.send({ type: "link" });
  await running;
  assert.deepEqual(h.log, [
    "pick",
    "survey",
    "survey",
    "survey",
    "summary",
    "apply",
    "record 0",
    "linkRequirements",
  ]);
  assert.equal(h.tabs.isBusy(REQUIREMENTS_IMPORT_TITLE), false, "the flow ended first");
  assert.equal(h.panels.length, 1, "one tab for every page of the flow");
});

test("importRequirementsFlow: Check Model on the done page; closing it runs nothing", async () => {
  for (const action of ["checkModel", "close"] as const) {
    const h = flowHarness();
    const { flow } = await toSummaryPage(h);
    h.send({ type: "import", version: null });
    (await h.started(4, "apply")).settle(run(0, `${SUMMARY}\n`, ""));
    await until(() => h.tab().shown.includes("4 requirements imported"), "the done page");
    if (action === "close") {
      h.tab().dispose();
    } else {
      h.send({ type: "checkModel" });
    }
    await flow;
    assert.deepEqual(
      h.log.slice(-2),
      action === "close" ? ["apply", "record 0"] : ["record 0", "checkModel"],
    );
  }
});

test("importRequirementsFlow: Change answers keeps the draft and shows all six; Show summary runs it again with the same draft", async () => {
  const h = flowHarness();
  const { flow, draft } = await toSummaryPage(h);
  h.send({ type: "answers" });
  await until(() => h.tab().shown.includes("Answers for needs.json"), "the questions page");
  for (const text of Object.values(QUESTION_TEXTS)) {
    assert.ok(h.tab().shown.includes(text), text);
  }
  assert.match(h.tab().shown, /id="r-types-0"[^>]* checked>/, "the answer kept");
  assert.equal(h.runs.length, 4, "the kept draft needs no new survey");
  h.send({ type: "summary" });
  const again = await h.started(4, "summary");
  assert.deepEqual(again.run, { draft, source: undefined, baseline: undefined });
  h.tab().dispose();
  again.settle(summaryRun(summaryFixture("first-import")));
  await flow;
  assert.equal(h.runs.length, 5, "a closed tab runs nothing more");
  assert.deepEqual(h.log.slice(-1), ["summary"], "nothing recorded");
});

test("importRequirementsFlow: a known source shows the changes page; Show changes, Back, and Nothing changes offers no Import", async () => {
  const h = flowHarness();
  const flow = importRequirementsFlow(h.host);
  // Nothing open: the summary runs at once, with no draft.
  (await h.started(0, "survey")).settle(surveyRun(surveyFixture("drafted")));
  const asked = await h.started(1, "summary");
  assert.deepEqual(asked.run, { draft: undefined, source: undefined, baseline: undefined });
  asked.settle(summaryRun(summaryFixture("re-import")));
  await until(() => h.tab().shown.includes("New version of needs.json"), "the changes page");
  const page = h.tab().shown;
  assert.ok(page.includes(NOTHING_CHANGES));
  assert.doesNotMatch(page, /id="import"/, "nothing changes: no Import");
  assert.ok(
    page.includes(">Show changes</button>") && page.includes(`>${CHANGE_ANSWERS}</button>`),
  );
  assert.ok(page.includes("Delivery: <b>SYS-2.1</b>, from the file"));
  // Import is refused by the page even if posted.
  h.send({ type: "import", version: null });
  h.send({ type: "showChanges" });
  await until(() => h.tab().shown.includes('id="back"'), "the report");
  assert.ok(h.tab().shown.includes('<pre id="report">'), "the plain fallback");
  assert.ok(h.tab().shown.includes("No change\\."));
  h.send({ type: "back" });
  await until(() => h.tab().shown.includes('id="show"'), "the changes page again");
  h.send({ type: "answers" });
  await until(() => h.tab().shown.includes("Answers for needs.json"), "all six");
  for (const text of Object.values(QUESTION_TEXTS)) {
    assert.ok(h.tab().shown.includes(text), `from the changes page: ${text}`);
  }
  h.send({ type: "summary" });
  const counted = summaryVariant(summaryFixture("re-import"), (copy) => {
    copy.plan.counts.added = 2;
    copy.plan.counts.changed = 1;
    copy.plan.changesNothing = false;
  });
  (await h.started(2, "summary")).settle(summaryRun(counted));
  await until(
    () => h.tab().shown.includes("<b>2</b> new, <b>1</b> changed, <b>0</b> removed"),
    "the counts",
  );
  h.send({ type: "import", version: null });
  const applied = await h.started(3, "apply");
  assert.equal(applied.run.expectPlan, counted.plan.digest);
  applied.settle(run(1, "", "Error: the model is locked\n"));
  await flow;
  const failed = h.tab();
  assert.ok(failed.page.includes(`<p>${IMPORT_INCOMPLETE_LINE}</p>`), "a failed import's report");
  assertOffersNothing(failed.page);
  assert.deepEqual(h.log.slice(-2), ["apply", "record 1"]);
});

test("importRequirementsFlow: a file with no version disables Import until it is typed; the summary runs again with --baseline", async () => {
  const h = flowHarness();
  const flow = importRequirementsFlow(h.host);
  (await h.started(0, "survey")).settle(surveyRun(surveyFixture("drafted")));
  const versionless = summaryVariant(summaryFixture("first-import"), (copy) => {
    copy.delivery = { version: null, origin: null };
    copy.plan.digest = null;
  });
  (await h.started(1, "summary")).settle(summaryRun(versionless));
  await until(() => h.tab().shown.includes("Which version is this file?"), "the field");
  assert.match(h.tab().shown, /id="import"[^>]* data-needs="version" disabled>/);
  // A blank version or none is dropped by the page.
  h.send({ type: "import", version: "  " });
  h.send({ type: "import", version: null });
  assert.equal(h.runs.length, 2);
  h.send({ type: "import", version: "1.1" });
  const again = await h.started(2, "summary");
  assert.deepEqual(again.run, { draft: undefined, source: undefined, baseline: "1.1" });
  assert.ok(h.tab().shown.includes(PREPARING_SUMMARY));
  assert.match(h.tab().shown, /id="import"[^>]* disabled>/, "Import waits for the summary");
  const versioned = summaryVariant(summaryFixture("first-import"), (copy) => {
    copy.delivery = { version: "1.1", origin: "baseline" };
  });
  again.settle(summaryRun(versioned));
  await until(() => !h.tab().shown.includes(PREPARING_SUMMARY), "the summary with the version");
  assert.ok(h.tab().shown.includes('value="1.1"'));
  assert.match(h.tab().shown, /id="import"[^>]* data-needs="version">/, "Import offered");
  h.send({ type: "import", version: "1.1" });
  const applied = await h.started(3, "apply");
  assert.deepEqual(applied.run, {
    draft: undefined,
    source: undefined,
    baseline: "1.1",
    expectPlan: versioned.plan.digest,
  });
  h.tab().dispose();
  applied.settle(run(0, `${SUMMARY}\n`, ""));
  await until(
    () => h.open(REQUIREMENTS_IMPORT_TITLE)?.shown.includes("4 requirements imported") === true,
    "the done page in a new tab",
  );
  assert.equal(h.panels.length, 2);
  h.tab().dispose();
  await flow;
});

test("importRequirementsFlow: the summary run again for a typed version: refused, exit 3, or the tab closed meanwhile", async () => {
  const versionless = summaryVariant(summaryFixture("first-import"), (copy) => {
    copy.delivery = { version: null, origin: null };
    copy.plan.digest = null;
  });
  /** A flow on the versionless summary page, the version *typed* sent: its harness and the rerun. */
  const typed = async () => {
    const h = flowHarness();
    const flow = importRequirementsFlow(h.host);
    (await h.started(0, "survey")).settle(surveyRun(surveyFixture("drafted")));
    (await h.started(1, "summary")).settle(summaryRun(versionless));
    await until(() => h.tab().shown.includes("Which version is this file?"), "the field");
    h.send({ type: "import", version: "1.1" });
    const again = await h.started(2, "summary");
    assert.equal(again.run.baseline, "1.1");
    return { h, flow, again };
  };
  // Refused: its line above the buttons, the page no longer busy, Import offered for another try.
  const refused = await typed();
  refused.again.settle(run(1, "", "Error: --baseline: no such version\n"));
  await until(() => !refused.h.tab().shown.includes(PREPARING_SUMMARY), "the run settled");
  assert.ok(refused.h.tab().shown.includes("Error: --baseline: no such version"));
  assert.match(refused.h.tab().shown, /id="import"[^>]* data-needs="version">/);
  assert.ok(refused.h.tab().shown.includes('value="1.1"'), "the typed version stays");
  refused.h.send({ type: "import", version: "1.2" });
  assert.equal((await refused.h.started(3, "summary")).run.baseline, "1.2", "a new try runs");
  refused.h.tab().dispose();
  await refused.flow;
  // Exit 3: the survey runs again with the same draft.
  const open = await typed();
  open.again.settle(run(3, "Requirements import: questions open\n", "Error: questions open\n"));
  const survey = await open.h.started(3, "survey");
  assert.deepEqual(survey.run, { draft: undefined, source: undefined });
  open.h.tab().dispose();
  survey.settle(surveyRun(surveyFixture("drafted")));
  await open.flow;
  // The tab closed while the rerun is on: its answer starts nothing.
  const closed = await typed();
  closed.h.tab().dispose();
  closed.again.settle(summaryRun(versionless));
  await closed.flow;
  assert.equal(closed.h.runs.length, 3, "no run after the closed tab's");
});

test("importRequirementsFlow: exit 3 of the summary asks the survey again with the draft kept; closing the tab then runs nothing more", async () => {
  const h = flowHarness();
  const { flow, draft } = await toSummaryPage(h);
  h.send({ type: "answers" });
  await until(() => h.tab().shown.includes("Answers for needs.json"), "the questions");
  h.send({ type: "summary" });
  (await h.started(4, "summary")).settle(
    run(3, "Requirements import: questions open\n", "Error: questions open\n"),
  );
  const survey = await h.started(5, "survey");
  assert.deepEqual(survey.run, { draft, source: undefined });
  survey.settle(surveyRun(surveyFixture("first-import")));
  await until(() => h.tab().shown.includes(QUESTION_TEXTS.types), "the questions again");
  const before = h.runs.length;
  h.tab().dispose();
  for (const open of h.runs.slice(6)) {
    open.settle(surveyRun(surveyFixture("first-import")));
  }
  await flow;
  await tick();
  assert.equal(h.runs.length, before, "nothing more runs");
});

test("importRequirementsFlow: exit 4 of the applied run shows the summary again with its line, and Import holds the new digest", async () => {
  const h = flowHarness();
  const flow = importRequirementsFlow(h.host);
  (await h.started(0, "survey")).settle(surveyRun(surveyFixture("drafted")));
  (await h.started(1, "summary")).settle(summaryRun(summaryFixture("first-import")));
  await until(() => h.tab().shown.includes(SUMMARY_HEADING), "the summary");
  assert.ok(!h.tab().shown.includes(PLAN_MOVED_LINE));
  h.send({ type: "import", version: null });
  (await h.started(2, "apply")).settle(run(4, "", "Error: the plan moved\n"));
  const moved = summaryVariant(summaryFixture("first-import"), (copy) => {
    copy.plan.digest = `sha256:${"cd".repeat(32)}`;
  });
  (await h.started(3, "summary")).settle(summaryRun(moved));
  await until(() => h.tab().shown.includes(PLAN_MOVED_LINE), "the summary with its line");
  h.send({ type: "import", version: null });
  const applied = await h.started(4, "apply");
  assert.equal(applied.run.expectPlan, moved.plan.digest);
  h.tab().dispose();
  applied.settle(run(1, "", "Error: x\n"));
  await flow;
  assert.deepEqual(h.log.slice(-1), ["record 1"], "exit 4 is not recorded; the last run is");
});

test("importRequirementsFlow: exit 3 of the applied run whose survey asks nothing shows the CLI's block with no button", async () => {
  const h = flowHarness();
  const flow = importRequirementsFlow(h.host);
  (await h.started(0, "survey")).settle(surveyRun(surveyFixture("drafted")));
  (await h.started(1, "summary")).settle(summaryRun(summaryFixture("first-import")));
  await until(() => h.tab().shown.includes(SUMMARY_HEADING), "the summary");
  h.send({ type: "import", version: null });
  (await h.started(2, "apply")).settle(QUESTIONS_OPEN);
  (await h.started(3, "survey")).settle(surveyRun(surveyFixture("drafted")));
  await flow;
  assert.ok(h.tab().page.includes("#   sysreq: requirement | not imported"), "the CLI's block");
  assertOffersNothing(h.tab().page);
  assert.deepEqual(h.log.slice(-1), ["survey"], "nothing recorded");
});

test("importRequirementsFlow: a cancelled pick runs nothing; a refused survey or summary is shown with no button and not recorded", async () => {
  const cancelled = harness({ files: [undefined] });
  await importRequirementsFlow(cancelled.host());
  assert.deepEqual(cancelled.log, ["pick"]);
  assert.equal(cancelled.panels.length, 0);

  const surveyRefused = flowHarness();
  const first = importRequirementsFlow(surveyRefused.host);
  (await surveyRefused.started(0, "survey")).settle(run(1, "", "Error: needs.json: not JSON\n"));
  await first;
  const page = surveyRefused.tab().page;
  assert.ok(
    page.includes("Error: needs.json: not JSON") && page.includes(`<p>${NOTHING_WRITTEN_LINE}</p>`),
  );
  assert.ok(page.includes("Run <b>Questions</b>"));
  assertOffersNothing(page);
  assert.deepEqual(surveyRefused.log, ["pick", "survey"]);

  const summaryRefused = flowHarness();
  const second = importRequirementsFlow(summaryRefused.host);
  (await summaryRefused.started(0, "survey")).settle(surveyRun(surveyFixture("drafted")));
  (await summaryRefused.started(1, "summary")).settle(run(0, "not json", ""));
  await second;
  const unread = summaryRefused.tab().page;
  assert.match(unread, /cannot be read: the document is not JSON/);
  assert.ok(unread.includes("Run <b>Summary</b>"));
  assertOffersNothing(unread);
  assert.deepEqual(summaryRefused.log, ["pick", "survey", "summary"]);
});

/** A flow harness whose renderer waits until the test settles it: the renderings asked for, in order. */
function renderWaitingHarness() {
  const h = flowHarness();
  const renders: ((rendering: ImportReportRendering) => void)[] = [];
  h.host.render = () => {
    const waiting = pending<ImportReportRendering>();
    renders.push(waiting.settle);
    return waiting.promise;
  };
  return { ...h, renders };
}

test("importRequirementsFlow: a tab closed while a refused survey or summary is rendered stays closed", async () => {
  for (const refused of ["survey", "summary"] as const) {
    const h = renderWaitingHarness();
    const flow = importRequirementsFlow(h.host);
    const survey = await h.started(0, "survey");
    if (refused === "survey") {
      survey.settle(run(1, "", "Error: needs.json: not JSON\n"));
    } else {
      survey.settle(surveyRun(surveyFixture("drafted")));
      (await h.started(1, "summary")).settle(run(1, "", "Error: needs.json: refused\n"));
    }
    await until(() => h.renders.length === 1, `${refused}: the refusal is being rendered`);
    h.tab().dispose();
    h.renders[0](PLAIN);
    await flow;
    assert.equal(h.open(REQUIREMENTS_IMPORT_TITLE), undefined, `${refused}: no tab reopened`);
    assert.equal(h.panels.length, 1, `${refused}: no new tab`);
  }
});

test("importRequirementsFlow: a newer import begun while a refused survey is rendered keeps its page", async () => {
  const h = renderWaitingHarness();
  const first = importRequirementsFlow(h.host);
  (await h.started(0, "survey")).settle(run(1, "", "Error: needs.json: not JSON\n"));
  await until(() => h.renders.length === 1, "the refusal is being rendered");
  const second = importRequirementsFlow(h.host);
  const survey = await h.started(1, "survey");
  h.renders[0](PLAIN);
  await first;
  assert.ok(h.tab().shown.includes(readingLine(REQUIREMENTS_FILE)), "the newer flow's page");
  assert.ok(h.tab().token !== undefined, "still live");
  assert.doesNotMatch(h.tab().page, /Error: needs\.json: not JSON/);
  assert.equal(h.panels.length, 1);
  survey.settle(surveyRun(surveyFixture("drafted")));
  const summary = await h.started(2, "summary");
  assert.ok(h.tab().shown.includes(PREPARING_SUMMARY), "the newer flow goes on");
  // A closed tab ends the wait's page; the flow returns once its quiet run answers.
  h.tab().dispose();
  summary.settle(run(1, "", "Error: not scripted\n"));
  await second;
});

test("importRequirementsFlow: a start while the applied run is busy is refused; one while a page waits replaces the flow", async () => {
  const h = flowHarness();
  const first = importRequirementsFlow(h.host);
  (await h.started(0, "survey")).settle(surveyRun(surveyFixture("drafted")));
  (await h.started(1, "summary")).settle(summaryRun(summaryFixture("first-import")));
  await until(() => h.tab().shown.includes(SUMMARY_HEADING), "the summary");
  h.send({ type: "import", version: null });
  const applied = await h.started(2, "apply");
  await importRequirementsFlow(h.host);
  assert.deepEqual(h.log.slice(-1), [`refuse ${importBusyMessage("Import Requirements")}`]);
  applied.settle(run(0, `${SUMMARY}\n`, ""));
  await until(() => h.tab().shown.includes("4 requirements imported"), "the done page");
  // The done page waits: a new start replaces it, and the old flow runs nothing more.
  const second = importRequirementsFlow(h.host);
  await first;
  const survey = await h.started(3, "survey");
  assert.equal(h.tabs.isBusy(REQUIREMENTS_IMPORT_TITLE), false);
  h.tab().dispose();
  survey.settle(surveyRun(surveyFixture("drafted")));
  await second;
  assert.equal(h.runs.length, 4, "the replaced flow and the closed one run nothing more");
});

test("summaryRunOutcome: the summary, questions open by exit 3, else the refusal's line and report", () => {
  const first = summaryFixture("first-import");
  assert.deepEqual(summaryRunOutcome(summaryRun(first), "/opt/swcraft"), {
    kind: "summary",
    summary: first,
  });
  assert.deepEqual(summaryRunOutcome(run(3, "", "Error: questions open\n"), "/s"), {
    kind: "questions",
  });
  assert.deepEqual(summaryRunOutcome(run(4, "", "Error: moved\n"), "/s"), {
    kind: "refused",
    line: "Error: moved",
    report: { cliText: "Error: moved\n", notes: [NOTHING_WRITTEN_LINE] },
  });
  // A refusal once the answers are in effect: the CLI's report on stdout, every key with its fate.
  const table =
    "Requirements import: refused\nNothing was written.\n\nKeys of the needs file:\n  id: identity\n";
  assert.deepEqual(summaryRunOutcome(run(1, table, "Error: needs.json: refused\n"), "/s"), {
    kind: "refused",
    line: "Error: needs.json: refused",
    report: { cliText: `${table}Error: needs.json: refused\n`, notes: [] },
  });
  const silent = summaryRunOutcome(run(null, "", ""), "/s");
  assert.equal(
    silent.kind === "refused" && silent.line,
    "The summary stopped without a word (stopped by a signal).",
  );
  const unstarted = summaryRunOutcome(run(null, "", "", true), "/opt/swcraft");
  assert.equal(
    unstarted.kind === "refused" && unstarted.line,
    "The SWCraft CLI could not be started (/opt/swcraft).",
  );
});
