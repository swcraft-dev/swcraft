// The model exchange driven through a recording fake host over temporary workspaces: Export
// Component (the name prompt, the run, the record, then the exported file or a notification
// naming it), Import Component and Import Requirements through the real importTabCore.ts flows and
// tabs (the dialog, the questions, the dry run and the applied run, Check Model), and the
// imports' tab panels over a fake webview, and the requirements form's quiet run.
//
// What these do not reach: the host's VS Code implementation in commands.ts (one expression per
// member: which dialog, which quick pick, which setting scope, which Markdown command), the
// setting writer exchangeAdapter.ts holds, the registrations, and the dialogs and tabs as VS Code
// draws them.

import assert from "node:assert/strict";
import * as fs from "node:fs";
import * as path from "node:path";
import { test } from "node:test";

import {
  buildExportComponentArgv,
  buildImportComponentArgv,
  buildListArgv,
  buildRequirementsApplyArgv,
  buildRequirementsQuestionsArgv,
  buildRequirementsSummaryArgv,
  COMPONENT_IMPORT_REPORT_TITLE,
  decideCliUnavailablePrompt,
  decideExportComponentPrompt,
  describeRunning,
  EXPORT_COMPONENT_PROMPT_TEXT,
  formStepOf,
  LISTING_SCHEMA_VERSION,
  PLAN_MOVED_EXIT,
  parseListJson,
  QUESTIONS_OPEN_EXIT,
  REQUIREMENTS_IMPORT_TITLE,
  SPAWNING_COMMAND_LABELS,
  SWC_LAYER,
} from "./commandCore";
import {
  COMPONENT_DIALOG_TITLE,
  cliNotStartedLine,
  commandEchoLine,
  EXCHANGE_FLOWS_REACH,
  EXPORT_GONE_REASON,
  ExchangeFlows,
  exportedNoPathMessage,
  exportedToMessage,
  exportNotOpenedLine,
  failedApply,
  importTabPanels,
  LIST_FALLBACK_LINE,
  LIST_UNANSWERED_LINE,
  NO_OUTPUT_PATH_LINE,
  namePromptDecision,
  quietRun,
  REQUIREMENTS_DIALOG_TITLE,
  requirementsSummaryRun,
  requirementsSurveyRun,
} from "./exchangeFlows";
import { FAKE_IMPORT_TOKEN, FakeExchangeFlowsHost, temporaryDirectories } from "./hostFakes";
import { IMPORT_TAB_VIEW_TYPE, importBusyMessage } from "./importTabCore";
import { exited, FakeTabPanel, PROJECT_ROOT, ran, settle } from "./testSupport";
import type { TabPanel } from "./viewRunHost";

const MANIFEST = "swcraft.yaml";
const EXECUTABLE = "/opt/swcraft/bin/swcraft";
const EXPORT_ID = "swcraft.exportComponent";
const EXPORT_LABEL = "Export Component";

/** A fresh temporary directory, removed after the file's tests. */
const tempDir = temporaryDirectories("swcraft-exchange-");

/** `swcraft list swc --format json`'s document naming *names*. */
function listing(names: string[]): string {
  return JSON.stringify({
    schemaVersion: LISTING_SCHEMA_VERSION,
    layers: { swc: { elements: names } },
  });
}

/** A temporary workspace with a fake host on it. */
function setup(): { root: string; host: FakeExchangeFlowsHost; flows: ExchangeFlows<string> } {
  const root = tempDir();
  const host = new FakeExchangeFlowsHost({
    workspaceRoot: root,
    manifestPath: path.join(root, MANIFEST),
    manifestRelPath: MANIFEST,
  });
  return { root, host, flows: new ExchangeFlows(host) };
}

/** A workspace whose listing names *names*, whose pick answers *picked*, and whose export prints and writes *output*. */
function exportSetup(
  names: string[],
  picked: string | undefined,
  output: string | null = "dist/components/Beta.arxml",
): { root: string; host: FakeExchangeFlowsHost; flows: ExchangeFlows<string>; file: string } {
  const workspace = setup();
  const { root, host } = workspace;
  host.listing = { exitCode: 0, spawnFailed: false, stdout: listing(names), stderr: "" };
  host.pickAnswer = (items) => items.find((item) => item.label === picked);
  const file = path.join(root, output ?? "none");
  host.onSpawn = () => {
    fs.mkdirSync(path.dirname(file), { recursive: true });
    fs.writeFileSync(file, "<AUTOSAR/>\n", { encoding: "utf8" });
  };
  host.runs.push(ran(output === null ? "done\n" : `OUTPUT ${output}\n`));
  return { ...workspace, file };
}

/** The events of a listing of the SWC layer, then a pick over *names*. */
function listedThenPicked(root: string, names: string[]): string[] {
  return [
    `list ${EXECUTABLE} ${buildListArgv(MANIFEST, SWC_LAYER).join(" ")} @ ${root}`,
    `pick ${EXPORT_COMPONENT_PROMPT_TEXT.title} ${names.join(",")}`,
  ];
}

/** The events of Export Component's run of *name*, through its outcome *code*. */
function exportRun(root: string, name: string, code = 0): string[] {
  return [
    "channel shown",
    `indicator ${EXPORT_ID} ${describeRunning(EXPORT_ID)}`,
    `spawn ${EXECUTABLE} ${buildExportComponentArgv(MANIFEST, name).join(" ")} @ ${root}`,
    `indicator end ${EXPORT_ID}`,
    `outcome ${EXPORT_ID} ${EXPORT_LABEL} ${code}`,
  ];
}

// --- Export Component ------------------------------------------------------------

test("exportComponent opens the exported file, and falls back to a notification naming it", async () => {
  const opened = exportSetup(["Alpha", "Beta"], "Beta");
  await opened.flows.exportComponent();
  assert.deepEqual(opened.host.events, [
    ...listedThenPicked(opened.root, ["Alpha", "Beta"]),
    ...exportRun(opened.root, "Beta"),
    `open ${opened.file}`,
    `show ${opened.file}`,
  ]);
  // One resolution per press, and the spawn ran in that root (above).
  assert.equal(opened.host.queries.get("resolveManifestOrNotify"), 1);
  assert.equal(opened.host.queries.get("executable"), 1);

  const noPath = exportSetup(["Beta"], "Beta", null);
  await noPath.flows.exportComponent();
  assert.deepEqual(noPath.host.events.slice(-2), [
    `channel ${NO_OUTPUT_PATH_LINE}`,
    `inform ${exportedNoPathMessage("Beta")}`,
  ]);

  const gone = exportSetup(["Beta"], "Beta");
  gone.host.onSpawn = undefined;
  await gone.flows.exportComponent();
  assert.deepEqual(gone.host.events.slice(-3), [
    `outcome ${EXPORT_ID} ${EXPORT_LABEL} 0`,
    `channel ${exportNotOpenedLine(gone.file, EXPORT_GONE_REASON)}`,
    `inform ${exportedToMessage("Beta", gone.file)}`,
  ]);

  const openRefused = exportSetup(["Beta"], "Beta");
  openRefused.host.openRejection = new Error("no editor");
  await openRefused.flows.exportComponent();
  assert.deepEqual(openRefused.host.events.slice(-3), [
    `open ${openRefused.file}`,
    `channel ${exportNotOpenedLine(openRefused.file, "no editor")}`,
    `inform ${exportedToMessage("Beta", openRefused.file)}`,
  ]);

  const showRefused = exportSetup(["Beta"], "Beta");
  showRefused.host.showRejection = "binary file";
  await showRefused.flows.exportComponent();
  assert.deepEqual(showRefused.host.events.slice(-3), [
    `show ${showRefused.file}`,
    `channel ${exportNotOpenedLine(showRefused.file, "binary file")}`,
    `inform ${exportedToMessage("Beta", showRefused.file)}`,
  ]);
});

test("exportComponent: a failed run ends at its outcome and opens nothing", async () => {
  const { root, host, flows } = exportSetup(["Beta"], "Beta");
  host.runs[0] = exited(2, { stderr: "unknown SWC" });
  await flows.exportComponent();
  assert.deepEqual(host.events, [
    ...listedThenPicked(root, ["Beta"]),
    ...exportRun(root, "Beta", 2),
  ]);
});

test("exportComponent records its outcome after its run, through recordCliOutcome", async () => {
  // No status of its own: the host has no recordCommandStatus member (held by tsc).
  const { host, flows } = exportSetup(["Beta"], "Beta");
  await flows.exportComponent();
  const ended = host.events.indexOf(`indicator end ${EXPORT_ID}`);
  const recorded = host.events.indexOf(`outcome ${EXPORT_ID} ${EXPORT_LABEL} 0`);
  assert.ok(ended !== -1 && recorded === ended + 1, "the outcome follows the run");
  assert.equal(host.events.filter((event) => event.startsWith("outcome ")).length, 1);
});

test("a prompt is not a run: Export Component's indicator starts on the answer, never over the pick", async () => {
  const { root, host, flows } = exportSetup(["Beta"], "Beta");
  const release = host.hold("pick");
  const press = flows.exportComponent();
  await settle();
  assert.deepEqual(host.events, listedThenPicked(root, ["Beta"]), "the pick is open, nothing runs");
  release();
  await press;
  assert.deepEqual(host.events, [
    ...listedThenPicked(root, ["Beta"]),
    ...exportRun(root, "Beta"),
    `open ${path.join(root, "dist/components/Beta.arxml")}`,
    `show ${path.join(root, "dist/components/Beta.arxml")}`,
  ]);
});

test("the name prompt: an empty listing informs with the decision's message and runs nothing", async () => {
  const { root, host, flows } = exportSetup([], undefined);
  await flows.exportComponent();
  const decision = decideExportComponentPrompt([{ layer: SWC_LAYER, elements: [] }]);
  assert.equal(decision.kind, "inform");
  assert.deepEqual(host.events, [
    `list ${EXECUTABLE} ${buildListArgv(MANIFEST, SWC_LAYER).join(" ")} @ ${root}`,
    `inform ${decision.kind === "inform" ? decision.message : ""}`,
  ]);
});

test("the name prompt: an unanswered listing writes its lines, then asks for the name", async () => {
  const { root, host, flows } = exportSetup([], undefined);
  host.listing = { exitCode: 2, spawnFailed: false, stdout: "", stderr: "unparseable element\n" };
  host.inputAnswers.push(" Gamma ");
  host.runs[0] = ran("OUTPUT dist/components/Gamma.arxml\n");
  host.onSpawn = undefined;
  await flows.exportComponent();
  const argv = buildListArgv(MANIFEST, SWC_LAYER);
  assert.deepEqual(host.events.slice(0, 5), [
    `list ${EXECUTABLE} ${argv.join(" ")} @ ${root}`,
    `channel ${commandEchoLine(argv)}`,
    "append unparseable element\n",
    `channel ${LIST_UNANSWERED_LINE}`,
    `input ${EXPORT_COMPONENT_PROMPT_TEXT.title} = `,
  ]);
  // The typed name is the CLI's to judge; the notification names it trimmed.
  assert.ok(
    host.events.includes(
      `spawn ${EXECUTABLE} ${buildExportComponentArgv(MANIFEST, " Gamma ").join(" ")} @ ${root}`,
    ),
  );
  assert.equal(
    host.events.at(-1),
    `inform ${exportedToMessage("Gamma", path.join(root, "dist/components/Gamma.arxml"))}`,
  );

  const unreadable = exportSetup([], undefined);
  unreadable.host.listing = { exitCode: 0, spawnFailed: false, stdout: "not json", stderr: "" };
  await unreadable.flows.exportComponent();
  let detail = "";
  try {
    parseListJson("not json");
  } catch (error) {
    detail = (error as Error).message;
  }
  assert.deepEqual(unreadable.host.events.slice(1), [
    `channel ${commandEchoLine(argv)}`,
    `channel SWCraft: ${detail}`,
    `channel ${LIST_FALLBACK_LINE}`,
    `input ${EXPORT_COMPONENT_PROMPT_TEXT.title} = `,
  ]);

  // A document without the swc layer logs the decision's note before the box.
  const noLayer = exportSetup([], undefined);
  noLayer.host.listing = {
    exitCode: 0,
    spawnFailed: false,
    stdout: JSON.stringify({ schemaVersion: LISTING_SCHEMA_VERSION, layers: {} }),
    stderr: "",
  };
  await noLayer.flows.exportComponent();
  const note = decideExportComponentPrompt([]);
  assert.deepEqual(noLayer.host.events.slice(1), [
    `channel ${note.kind === "input" ? note.note : ""}`,
    `input ${EXPORT_COMPONENT_PROMPT_TEXT.title} = `,
  ]);
});

test("the name prompt: a CLI that cannot start is a warning and no prompt", async () => {
  const { root, host, flows } = exportSetup(["Beta"], "Beta");
  host.listing = { exitCode: null, spawnFailed: true, stdout: "", stderr: "ENOENT\n" };
  await flows.exportComponent();
  const argv = buildListArgv(MANIFEST, SWC_LAYER);
  const decision = decideCliUnavailablePrompt(EXECUTABLE);
  assert.deepEqual(host.events, [
    `list ${EXECUTABLE} ${argv.join(" ")} @ ${root}`,
    `channel ${commandEchoLine(argv)}`,
    "append ENOENT\n",
    `channel ${cliNotStartedLine(EXECUTABLE)}`,
    `warn ${decision.kind === "inform" ? decision.message : ""}`,
  ]);
});

test("the name prompt: Esc at the pick or the box runs nothing", async () => {
  const picked = exportSetup(["Beta"], undefined);
  await picked.flows.exportComponent();
  assert.deepEqual(picked.host.events, listedThenPicked(picked.root, ["Beta"]));

  const typed = exportSetup([], undefined);
  typed.host.listing = { exitCode: 1, spawnFailed: false, stdout: "", stderr: "" };
  await typed.flows.exportComponent();
  assert.equal(typed.host.events.at(-1), `input ${EXPORT_COMPONENT_PROMPT_TEXT.title} = `);
  assert.ok(!typed.host.events.some((event) => /^(spawn|indicator) /.test(event)));
});

test("namePromptDecision: an unavailable CLI never reaches the model's decision", () => {
  const decide = (): never => assert.fail("decided over a CLI that did not start");
  assert.deepEqual(
    namePromptDecision({ kind: "unavailable" }, decide, EXECUTABLE),
    decideCliUnavailablePrompt(EXECUTABLE),
  );
  const seen: unknown[] = [];
  const record = (listings: unknown) => {
    seen.push(listings);
    return { kind: "input" } as const;
  };
  namePromptDecision({ kind: "unanswered" }, record, EXECUTABLE);
  namePromptDecision({ kind: "listed", listings: [] }, record, EXECUTABLE);
  assert.deepEqual(seen, [undefined, []]);
});

// --- The imports ------------------------------------------------------------------

test("importTabPanels: the review tab's webview kept while hidden, in the active column, its listeners, its posts, a focused reveal and a fresh nonce", () => {
  const events: string[] = [];
  const panels: FakeTabPanel[] = [];
  const created: unknown[][] = [];
  const tabs = importTabPanels((viewType, title, showOptions, options): TabPanel => {
    created.push([viewType, title, showOptions, options]);
    const panel = new FakeTabPanel(events, viewType, title, showOptions, options);
    panels.push(panel);
    return panel;
  }, -1);
  const received: unknown[] = [];
  let disposed = 0;
  const panel = tabs.openPanel("Report", {
    message: (message) => received.push(message),
    disposed: () => {
      disposed += 1;
    },
  });
  assert.deepEqual(created, [
    [
      IMPORT_TAB_VIEW_TYPE,
      "Report",
      { viewColumn: -1, preserveFocus: false },
      { enableScripts: true, localResourceRoots: [], retainContextWhenHidden: true },
    ],
  ]);
  panel.setHtml("<p>page</p>");
  assert.equal(panels[0].webview.html, "<p>page</p>");
  panel.postMessage({ type: "render", generation: 1, body: "<p>next</p>" });
  assert.deepEqual(panels[0].posts, [{ type: "render", generation: 1, body: "<p>next</p>" }]);
  assert.equal(panels[0].webview.html, "<p>page</p>", "a post leaves the page in place");
  events.length = 0;
  panel.reveal();
  assert.deepEqual(events, ["reveal undefined false"]);
  panels[0].receive({ action: "apply" });
  assert.deepEqual(received, [{ action: "apply" }]);
  panel.dispose();
  assert.equal(disposed, 1);
  assert.notEqual(tabs.nonce(), tabs.nonce(), "a fresh nonce per page");
});

/** The `--report=` file an argv names. */
function reportOf(argv: string[]): string {
  const option = argv.find((token) => token.startsWith("--report="));
  assert.ok(option !== undefined, "the run carries --report=");
  return option.slice("--report=".length);
}

/**
 * The tab titled *title* once its page offers *action*, raced against the flow's end, so a flow
 * that ends without that page fails and never hangs.
 */
async function pageOffering(
  host: FakeExchangeFlowsHost,
  press: Promise<void>,
  title: string,
  action: string,
): Promise<FakeTabPanel> {
  return Promise.race([
    host.pageOffering(title, action),
    press.then(() => assert.fail(`the flow ended without offering ${action}`)),
  ]);
}

/** Click *action* on the tab titled *title* once its page offers it. */
async function click(
  host: FakeExchangeFlowsHost,
  press: Promise<void>,
  title: string,
  action: string,
): Promise<void> {
  (await pageOffering(host, press, title, action)).receive({ action, token: FAKE_IMPORT_TOKEN });
}

test("importComponent: the ARXML dialog, the dry run, Write, the applied run, its record, then Check Model", async () => {
  const { root, host, flows } = setup();
  const source = path.join(root, "SpeedSensor.arxml");
  host.dialogAnswers.push([source]);
  const reports: string[] = [];
  host.onSpawn = (argv) => reports.push(reportOf(argv));
  host.runs.push(ran("SWC SpeedSensor: created\n"), ran("written\n"));
  const press = flows.importComponent();
  await click(host, press, COMPONENT_IMPORT_REPORT_TITLE, "apply");
  await click(host, press, COMPONENT_IMPORT_REPORT_TITLE, "checkModel");
  await press;

  const id = "swcraft.importComponent";
  const label = SPAWNING_COMMAND_LABELS[id];
  const run = (dryRun: boolean, report: string) =>
    `spawn ${EXECUTABLE} ${buildImportComponentArgv(MANIFEST, source, { dryRun, update: false, report }).join(" ")} @ ${root} quiet`;
  const flow = host.events.filter((event) => !/^(post|reveal|render)\b/.test(event));
  assert.deepEqual(flow, [
    `dialog ${COMPONENT_DIALOG_TITLE} ${root} ${JSON.stringify({ ARXML: ["arxml"] })}`,
    "channel shown",
    `indicator ${id} ${describeRunning(id)}`,
    run(true, reports[0]),
    `indicator end ${id}`,
    `create ${IMPORT_TAB_VIEW_TYPE} ${COMPONENT_IMPORT_REPORT_TITLE} -1 false {"enableScripts":true,"localResourceRoots":[],"retainContextWhenHidden":true}`,
    "channel shown",
    `indicator ${id} ${describeRunning(id)}`,
    run(false, reports[1]),
    `indicator end ${id}`,
    `outcome ${id} ${label} 0`,
    "checkModel",
  ]);
  assert.ok(host.events.includes("render"), "the report is rendered through the Markdown member");
  // Resolved once: the applied run runs where the dry run ran, with the same executable.
  assert.equal(host.queries.get("resolveManifestOrNotify"), 1);
  assert.equal(host.queries.get("executable"), 1);
  // The runs' report files are gone once each run ended.
  for (const report of reports) {
    assert.equal(fs.existsSync(path.dirname(report)), false, report);
  }
});

test("importComponent: a start while a run of it is busy is one error and no record", async () => {
  const { root, host, flows } = setup();
  host.dialogAnswers.push([path.join(root, "A.arxml")]);
  const release = host.hold("spawn");
  const first = flows.importComponent();
  await settle();
  await flows.importComponent();
  const label = SPAWNING_COMMAND_LABELS["swcraft.importComponent"];
  assert.equal(host.events.at(-1), `error ${importBusyMessage(label)}`);
  assert.ok(
    !host.events.some((event) => event.startsWith("outcome ")),
    "a refusal records nothing",
  );
  release();
  (await pageOffering(host, first, COMPONENT_IMPORT_REPORT_TITLE, "cancel")).close();
  await first;
});

test("importComponent: a cancelled dialog runs and records nothing", async () => {
  const { root, host, flows } = setup();
  await flows.importComponent();
  assert.deepEqual(host.events, [
    `dialog ${COMPONENT_DIALOG_TITLE} ${root} ${JSON.stringify({ ARXML: ["arxml"] })}`,
  ]);
});

/** The committed survey or summary vector *name* of the requirements form, as the CLI printed it. */
function formFixture(kind: "questions" | "summary", name: string): string {
  return fs.readFileSync(
    path.join(PROJECT_ROOT, "src", "fixtures", "requirements-import", kind, `${name}.json`),
    { encoding: "utf8" },
  );
}

/** Post *message* on the form page *panel* shows, as its script posts it on a page just set. */
function formPost(panel: FakeTabPanel, message: Record<string, unknown>): void {
  panel.receive({ ...message, token: FAKE_IMPORT_TOKEN, generation: 0 });
}

test("importRequirements: the JSON dialog, the survey and the summary quiet, then Import with the draft's stdin and the digest, the channel not revealed, and Link Requirements", async () => {
  const { root, host, flows } = setup();
  const needs = path.join(root, "needs.json");
  host.dialogAnswers.push([needs]);
  const reports: string[] = [];
  const argvs: string[][] = [];
  host.onSpawn = (argv) => {
    argvs.push(argv);
    if (argv.some((arg) => arg.startsWith("--report="))) {
      reports.push(reportOf(argv));
    }
  };
  const summary = formFixture("summary", "first-import");
  host.runs.push(ran(formFixture("questions", "drafted")), ran(summary), ran("written\n"));
  const press = flows.importRequirements();
  formPost(await host.formOffering(REQUIREMENTS_IMPORT_TITLE, "import"), {
    type: "import",
    version: null,
  });
  formPost(await host.formOffering(REQUIREMENTS_IMPORT_TITLE, "link"), { type: "link" });
  await press;

  const id = "swcraft.importRequirements";
  const digest = JSON.parse(summary).plan.digest as string;
  const questions = buildRequirementsQuestionsArgv(MANIFEST, needs, { draft: false });
  const summaryArgv = buildRequirementsSummaryArgv(MANIFEST, needs, { draft: false });
  const apply = buildRequirementsApplyArgv(MANIFEST, needs, {
    draft: false,
    expectPlan: digest,
    report: reports[0],
  });
  const flow = host.events.filter((event) => !/^(post|reveal|render|create|dispose)\b/.test(event));
  assert.deepEqual(flow, [
    `dialog ${REQUIREMENTS_DIALOG_TITLE} ${root} ${JSON.stringify({ JSON: ["json"] })}`,
    `spawn ${EXECUTABLE} ${questions.join(" ")} @ ${root} quiet`,
    `spawn ${EXECUTABLE} ${summaryArgv.join(" ")} @ ${root} quiet`,
    `indicator ${id} ${describeRunning(id)}`,
    `spawn ${EXECUTABLE} ${apply.join(" ")} @ ${root} quiet`,
    `indicator end ${id}`,
    `outcome ${id} ${SPAWNING_COMMAND_LABELS[id]} 0`,
    "linkRequirements",
  ]);
  assert.ok(apply.includes(`--expect-plan=${digest}`));
  assert.ok(argvs.every((argv) => !argv.some((arg) => arg.startsWith("--mapping"))));
  assert.equal(reports.length, 1, "only the applied run writes a report file");
  assert.equal(fs.existsSync(path.dirname(reports[0])), false, "and it is removed");
  // Resolved once: the applied run runs where the summary ran.
  assert.equal(host.queries.get("resolveManifestOrNotify"), 1);
  assert.equal(host.queries.get("executable"), 1);
});

/** Run *body* with the OS temporary directory moved to *dir* (`TMPDIR`, `TMP`, `TEMP`), restored after. */
async function withTemporaryDirectory(dir: string, body: () => Promise<void>): Promise<void> {
  const names = ["TMPDIR", "TMP", "TEMP"] as const;
  const saved = names.map((name) => process.env[name]);
  for (const name of names) {
    process.env[name] = dir;
  }
  try {
    await body();
  } finally {
    names.forEach((name, index) => {
      const value = saved[index];
      if (value === undefined) {
        delete process.env[name];
      } else {
        process.env[name] = value;
      }
    });
  }
}

test("importRequirements: a successful Import still writes its lines to the channel and does not reveal it", async () => {
  const { root, host, flows } = setup();
  const needs = path.join(root, "needs.json");
  host.dialogAnswers.push([needs]);
  const summary = formFixture("summary", "first-import");
  host.runs.push(ran(formFixture("questions", "drafted")), ran(summary), ran("written\n"));
  // The OS temporary directory inside the workspace folder: the applied run goes ahead without
  // a report file, and says why in a line of the channel.
  const inside = path.join(root, "tmp");
  fs.mkdirSync(inside);
  await withTemporaryDirectory(inside, async () => {
    const press = flows.importRequirements();
    formPost(await host.formOffering(REQUIREMENTS_IMPORT_TITLE, "import"), {
      type: "import",
      version: null,
    });
    formPost(await host.formOffering(REQUIREMENTS_IMPORT_TITLE, "link"), { type: "link" });
    await press;
  });

  const id = "swcraft.importRequirements";
  const apply = buildRequirementsApplyArgv(MANIFEST, needs, {
    draft: false,
    expectPlan: JSON.parse(summary).plan.digest as string,
  });
  const flow = host.events.filter((event) => /^(channel|indicator|outcome|spawn)\b/.test(event));
  assert.deepEqual(flow.slice(-5), [
    `indicator ${id} ${describeRunning(id)}`,
    "channel SWCraft: the temporary directory lies in the workspace folder, so the import writes no report file there; the report is the CLI's printed text",
    // The host's spawn: its command line and its stderr reach the channel, as the component
    // import's do.
    `spawn ${EXECUTABLE} ${apply.join(" ")} @ ${root} quiet`,
    `indicator end ${id}`,
    `outcome ${id} ${SPAWNING_COMMAND_LABELS[id]} 0`,
  ]);
  assert.ok(!host.events.includes("channel shown"), "a successful import reveals no channel");
});

test("importRequirements: a failed Import reveals the channel once, after its run, and records it", async () => {
  const { root, host, flows } = setup();
  host.dialogAnswers.push([path.join(root, "needs.json")]);
  host.runs.push(
    ran(formFixture("questions", "drafted")),
    ran(formFixture("summary", "first-import")),
    exited(1, { stderr: "Error: refused\n" }),
  );
  const press = flows.importRequirements();
  formPost(await host.formOffering(REQUIREMENTS_IMPORT_TITLE, "import"), {
    type: "import",
    version: null,
  });
  await press;

  const id = "swcraft.importRequirements";
  const flow = host.events.filter((event) => /^(channel shown|indicator|outcome)\b/.test(event));
  assert.deepEqual(flow, [
    `indicator ${id} ${describeRunning(id)}`,
    `indicator end ${id}`,
    "channel shown",
    `outcome ${id} ${SPAWNING_COMMAND_LABELS[id]} 1`,
  ]);
});

test("importRequirements: an Import that exits 3 or 4 carries on in the form and reveals no channel", async () => {
  // Exit 4: the plan moved; the summary is run again (here refused, so the form stops there).
  const moved = setup();
  moved.host.dialogAnswers.push([path.join(moved.root, "needs.json")]);
  const summary = formFixture("summary", "first-import");
  moved.host.runs.push(
    ran(formFixture("questions", "drafted")),
    ran(summary),
    exited(PLAN_MOVED_EXIT, { stderr: "Error: the plan moved\n" }),
    exited(1, { stderr: "Error: refused\n" }),
  );
  const press = moved.flows.importRequirements();
  formPost(await moved.host.formOffering(REQUIREMENTS_IMPORT_TITLE, "import"), {
    type: "import",
    version: null,
  });
  await press;
  assert.equal(moved.host.runs.length, 0, "the summary was run again");
  assert.ok(!moved.host.events.includes("channel shown"), "exit 4 reveals no channel");

  // Exit 3: questions open; the survey is run again (here it asks nothing, so the form stops).
  const open = setup();
  open.host.dialogAnswers.push([path.join(open.root, "needs.json")]);
  open.host.runs.push(
    ran(formFixture("questions", "drafted")),
    ran(summary),
    exited(QUESTIONS_OPEN_EXIT, { stderr: "Error: questions open\n" }),
    ran(formFixture("questions", "drafted")),
  );
  const again = open.flows.importRequirements();
  formPost(await open.host.formOffering(REQUIREMENTS_IMPORT_TITLE, "import"), {
    type: "import",
    version: null,
  });
  await again;
  assert.equal(open.host.runs.length, 0, "the survey was run again");
  assert.ok(!open.host.events.includes("channel shown"), "exit 3 reveals no channel");
});

test("failedApply: a run that did not start or exited other than 0, 3 or 4; formStepOf: the page 3 and 4 carry on to", () => {
  const run = (exitCode: number | null, spawnFailed = false) => ({
    exitCode,
    spawnFailed,
    stdout: "",
    stderr: "",
  });
  assert.equal(failedApply(run(0)), false);
  assert.equal(failedApply(run(QUESTIONS_OPEN_EXIT)), false);
  assert.equal(failedApply(run(PLAN_MOVED_EXIT)), false);
  for (const failed of [run(1), run(2), run(null), run(null, true)]) {
    assert.equal(failedApply(failed), true, JSON.stringify(failed));
  }
  assert.equal(formStepOf(run(QUESTIONS_OPEN_EXIT)), "questions");
  assert.equal(formStepOf(run(PLAN_MOVED_EXIT)), "summary");
  for (const other of [run(0), run(1), run(QUESTIONS_OPEN_EXIT, true), run(null, true)]) {
    assert.equal(formStepOf(other), undefined, JSON.stringify(other));
  }
});

test("importRequirements: no input box, no pick and no setting: an old value of the retired mapping setting is neither read nor written", async () => {
  const { root, host, flows } = setup();
  const retired = "swcraft.requirementsImport.mapping";
  host.settings.set(retired, "old.yaml");
  host.dialogAnswers.push([path.join(root, "needs.json")]);
  host.runs.push(exited(1, { stderr: "Error: refused\n" }));
  await flows.importRequirements();
  assert.ok(!host.events.some((event) => /^(input|pick) /.test(event)), "no box, no pick");
  assert.equal(host.queries.get(`setting ${root} ${retired}`), undefined);
  assert.equal(host.settings.get(retired), "old.yaml");
});

test("requirementsSummaryRun: --dry-run --summary over the project, quiet, the draft on stdin, the source answer and --baseline in the argv", async () => {
  const { root, host } = setup();
  const needs = path.join(root, "needs.json");
  const summary = requirementsSummaryRun(host, EXECUTABLE, root, MANIFEST);
  const before = snapshot(root);
  await summary(needs, {});
  await summary(needs, {
    draft: '{"context":[]}',
    source: { kind: "new source", name: "Steering" },
    baseline: "1.1",
  });
  const plain = buildRequirementsSummaryArgv(MANIFEST, needs, { draft: false });
  const full = buildRequirementsSummaryArgv(MANIFEST, needs, {
    draft: true,
    source: { kind: "new source", name: "Steering" },
    baseline: "1.1",
  });
  assert.deepEqual(host.events, [
    `spawn ${EXECUTABLE} ${plain.join(" ")} @ ${root} quiet`,
    `spawn ${EXECUTABLE} ${full.join(" ")} @ ${root} quiet stdin`,
  ]);
  assert.ok(full.includes("--baseline=1.1") && full.includes("--new-source=Steering"));
  assert.ok(full.includes("--dry-run") && full.includes("--summary"));
  assert.deepEqual(host.inputs, ['{"context":[]}']);
  assert.deepEqual(snapshot(root), before, "nothing written: no report file");
});

test("quietRun: the form's run shows no channel, no indicator, no report file and records nothing", async () => {
  const { root, host } = setup();
  const before = snapshot(root);
  const needs = path.join(root, "needs.json");
  const argv = buildRequirementsQuestionsArgv(MANIFEST, needs, { draft: true });
  host.runs.push(ran('{"kind": "requirements-questions"}'));
  const run = await quietRun(host, EXECUTABLE, root, argv, '{"types": {}}');
  assert.equal(run.stdout, '{"kind": "requirements-questions"}');
  assert.deepEqual(host.events, [`spawn ${EXECUTABLE} ${argv.join(" ")} @ ${root} quiet stdin`]);
  assert.deepEqual(host.inputs, ['{"types": {}}']);
  assert.deepEqual(snapshot(root), before);
});

test("requirementsSurveyRun: --questions over the project, quiet, the draft on stdin and the source answer in the argv", async () => {
  const { root, host } = setup();
  const needs = path.join(root, "needs.json");
  const survey = requirementsSurveyRun(host, EXECUTABLE, root, MANIFEST);
  const before = snapshot(root);
  await survey(needs, {});
  await survey(needs, {
    draft: '{"parent":[]}',
    source: { kind: "new version", key: "Brake system requirements" },
  });
  await survey(needs, { source: { kind: "new source", name: "Steering" } });
  const plain = buildRequirementsQuestionsArgv(MANIFEST, needs, { draft: false });
  const drafted = buildRequirementsQuestionsArgv(MANIFEST, needs, {
    draft: true,
    source: { kind: "new version", key: "Brake system requirements" },
  });
  const named = buildRequirementsQuestionsArgv(MANIFEST, needs, {
    draft: false,
    source: { kind: "new source", name: "Steering" },
  });
  assert.deepEqual(host.events, [
    `spawn ${EXECUTABLE} ${plain.join(" ")} @ ${root} quiet`,
    `spawn ${EXECUTABLE} ${drafted.join(" ")} @ ${root} quiet stdin`,
    `spawn ${EXECUTABLE} ${named.join(" ")} @ ${root} quiet`,
  ]);
  assert.ok(drafted.includes("--answers-on-stdin"));
  assert.ok(drafted.includes("--as-source=Brake system requirements"));
  assert.ok(named.includes("--new-source=Steering"));
  assert.deepEqual(host.inputs, ['{"parent":[]}']);
  assert.deepEqual(snapshot(root), before, "nothing written: no report file");
});

test("quietRun: a run with no draft gives the child no stdin", async () => {
  const { root, host } = setup();
  const argv = buildRequirementsQuestionsArgv(MANIFEST, path.join(root, "needs.json"), {
    draft: false,
  });
  await quietRun(host, EXECUTABLE, root, argv);
  assert.deepEqual(host.events, [`spawn ${EXECUTABLE} ${argv.join(" ")} @ ${root} quiet`]);
  assert.deepEqual(host.inputs, []);
});

/** Every file under *dir* with its bytes, as one sorted listing. */
function snapshot(dir: string): string[] {
  return fs
    .readdirSync(dir, { recursive: true, encoding: "utf8" })
    .map((entry) => {
      const full = path.join(dir, entry);
      return fs.statSync(full).isFile() ? `${entry}=${fs.readFileSync(full, "utf8")}` : entry;
    })
    .sort();
}

test("the import tab is not the review channel: a dry run and its apply write no file but the CLI's report file", async () => {
  // The flows reach no SWCraft home (no host member, no environment read), so the reviews are held
  // by commandCore.build.test.ts's token ban over exchangeFlows.ts; this holds the project's tree.
  const { root, host, flows } = setup();
  fs.writeFileSync(path.join(root, MANIFEST), "model_root: model\n", { encoding: "utf8" });
  const source = path.join(root, "SpeedSensor.arxml");
  fs.writeFileSync(source, "<AUTOSAR/>\n", { encoding: "utf8" });
  const before = snapshot(root);
  host.dialogAnswers.push([source]);
  const reports: string[] = [];
  host.onSpawn = (argv) => {
    const report = reportOf(argv);
    reports.push(report);
    fs.writeFileSync(report, "# Component import\\: SpeedSensor\n", { encoding: "utf8" });
  };
  host.runs.push(ran("SWC SpeedSensor: created\n"), ran("written\n"));
  const press = flows.importComponent();
  await click(host, press, COMPONENT_IMPORT_REPORT_TITLE, "apply");
  (await pageOffering(host, press, COMPONENT_IMPORT_REPORT_TITLE, "checkModel")).close();
  await press;
  assert.equal(reports.length, 2);
  assert.deepEqual(snapshot(root), before);
  for (const report of reports) {
    assert.equal(fs.existsSync(path.dirname(report)), false, "the report's directory is removed");
  }
});

test("renderReport renders through the Markdown member", async () => {
  const { host, flows } = setup();
  host.rendered = "<h1>Report</h1>";
  const rendering = await flows.renderReport({ cliText: "SWC A: created\n", notes: [] });
  assert.deepEqual(host.events, ["render"]);
  assert.deepEqual(rendering, { kind: "markdown", html: "<h1>Report</h1>" });
});

test("every public method reaches what EXCHANGE_FLOWS_REACH says", async () => {
  const drive: Record<
    keyof ExchangeFlows,
    (flows: ExchangeFlows<string>, host: FakeExchangeFlowsHost, root: string) => Promise<unknown>
  > = {
    exportComponent: (flows, host) => {
      host.listing = { exitCode: 0, spawnFailed: false, stdout: listing(["A"]), stderr: "" };
      host.pickAnswer = (items) => items[0];
      return flows.exportComponent();
    },
    importRequirements: async (flows, host, root) => {
      host.dialogAnswers.push([path.join(root, "needs.json")]);
      host.runs.push(
        ran(formFixture("questions", "drafted")),
        ran(formFixture("summary", "first-import")),
        exited(1, { stderr: "refused" }),
      );
      const press = flows.importRequirements();
      formPost(await host.formOffering(REQUIREMENTS_IMPORT_TITLE, "import"), {
        type: "import",
        version: null,
      });
      await press;
    },
    importComponent: async (flows, host, root) => {
      host.dialogAnswers.push([path.join(root, "A.arxml")]);
      host.runs.push(exited(1, { stderr: "refused" }));
      await flows.importComponent();
    },
    listModel: (flows, _host, root) => flows.listModel(EXECUTABLE, root, MANIFEST, undefined),
    renderReport: (flows) => flows.renderReport({ cliText: "x\n", notes: [] }),
  };
  for (const [method, reach] of Object.entries(EXCHANGE_FLOWS_REACH)) {
    const { root, host, flows } = setup();
    await drive[method as keyof ExchangeFlows](flows, host, root);
    assert.equal(
      host.events.some((event) => /^(spawn|list) /.test(event)),
      reach.spawns,
      `${method} spawns`,
    );
    assert.equal(
      host.events.some((event) => event.startsWith("indicator ")),
      reach.showsIndicator,
      `${method} shows the indicator`,
    );
    assert.equal(
      host.queries.has("resolveManifestOrNotify"),
      reach.needsProject,
      `${method} needs a project`,
    );
  }
});

test("a method taken off its instance keeps it", async () => {
  const { root, host, flows } = exportSetup(["Beta"], "Beta");
  const { exportComponent } = flows;
  await exportComponent();
  assert.deepEqual(host.events.slice(0, 7), [
    ...listedThenPicked(root, ["Beta"]),
    ...exportRun(root, "Beta"),
  ]);
});

test("an unresolved project ends each command after its one query", async () => {
  for (const method of ["exportComponent", "importRequirements", "importComponent"] as const) {
    const { host, flows } = setup();
    host.project = undefined;
    await flows[method]();
    assert.deepEqual(host.events, [], method);
    assert.deepEqual([...host.queries.keys()], ["resolveManifestOrNotify"], method);
  }
});
