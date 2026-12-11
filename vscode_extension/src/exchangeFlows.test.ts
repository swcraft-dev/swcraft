// The model exchange driven through a recording fake host over temporary workspaces: Export
// Component (the name prompt, the run, the record, then the exported file or a notification
// naming it), Import Component and Import Requirements through the real importTabCore.ts flows and
// tabs (the dialog, the questions, the dry run and the applied run, Check Model), and the
// imports' tab panels over a fake webview.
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
  BASELINE_PROMPT_TEXT,
  buildExportComponentArgv,
  buildImportComponentArgv,
  buildImportRequirementsArgv,
  buildListArgv,
  COMPONENT_IMPORT_REPORT_TITLE,
  decideCliUnavailablePrompt,
  decideExportComponentPrompt,
  describeRunning,
  EXPORT_COMPONENT_PROMPT_TEXT,
  IMPORT_REPORT_TITLE,
  LISTING_SCHEMA_VERSION,
  MAPPING_DIALOG_TITLE,
  MAPPING_PICK_TEXT,
  type MappingPickItem,
  mappingPickItems,
  parseListJson,
  REQUIREMENTS_MAPPING_SETTING,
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
  importTabPanels,
  LIST_FALLBACK_LINE,
  LIST_UNANSWERED_LINE,
  NO_OUTPUT_PATH_LINE,
  namePromptDecision,
  REQUIREMENTS_DIALOG_TITLE,
} from "./exchangeFlows";
import { FAKE_IMPORT_TOKEN, FakeExchangeFlowsHost, temporaryDirectories } from "./hostFakes";
import { IMPORT_TAB_VIEW_TYPE, importBusyMessage } from "./importTabCore";
import { exited, FakeTabPanel, ran, settle } from "./testSupport";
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

test("importTabPanels: the review tab's webview in the active column, its listeners, a focused reveal and a fresh nonce", () => {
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
      { enableScripts: true, localResourceRoots: [] },
    ],
  ]);
  panel.setHtml("<p>page</p>");
  assert.equal(panels[0].webview.html, "<p>page</p>");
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
    `create ${IMPORT_TAB_VIEW_TYPE} ${COMPONENT_IMPORT_REPORT_TITLE} -1 false {"enableScripts":true,"localResourceRoots":[]}`,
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

/** *items*' labels, as the fake's pick event joins them. */
function labels(items: readonly { label: string }[]): string {
  return items.map((item) => item.label).join(",");
}

/** The requirements import's pick answering the item of *choice*. */
function choose(choice: MappingPickItem["choice"]) {
  return (items: readonly { label: string }[]) =>
    (items as MappingPickItem[]).find((item) => item.choice === choice);
}

test("importRequirements: the JSON dialog, the mapping and the version, both runs in one root with the same answers", async () => {
  const { root, host, flows } = setup();
  const needs = path.join(root, "needs.json");
  fs.writeFileSync(needs, JSON.stringify({ current_version: "1.2" }), { encoding: "utf8" });
  host.dialogAnswers.push([needs]);
  host.pickAnswer = choose("none");
  host.inputAnswers.push("2.0");
  const reports: string[] = [];
  host.onSpawn = (argv) => reports.push(reportOf(argv));
  host.runs.push(ran("1 need created\n"), ran("written\n"));
  const press = flows.importRequirements();
  await click(host, press, IMPORT_REPORT_TITLE, "apply");
  (await pageOffering(host, press, IMPORT_REPORT_TITLE, "checkModel")).close();
  await press;

  const id = "swcraft.importRequirements";
  const answers = { mapping: undefined, baseline: "2.0" };
  const run = (dryRun: boolean, report: string) =>
    `spawn ${EXECUTABLE} ${buildImportRequirementsArgv(MANIFEST, needs, { dryRun, ...answers, report }).join(" ")} @ ${root} quiet`;
  const flow = host.events.filter(
    (event) => !/^(post|reveal|render|create|dispose|channel shown|indicator)\b/.test(event),
  );
  assert.deepEqual(flow, [
    `dialog ${REQUIREMENTS_DIALOG_TITLE} ${root} ${JSON.stringify({ JSON: ["json"] })}`,
    `pick ${MAPPING_PICK_TEXT.title} ${labels(mappingPickItems(undefined))}`,
    `remember ${root} ${REQUIREMENTS_MAPPING_SETTING} undefined`,
    `input ${BASELINE_PROMPT_TEXT.title} = 1.2`,
    run(true, reports[0]),
    run(false, reports[1]),
    `outcome ${id} ${SPAWNING_COMMAND_LABELS[id]} 0`,
  ]);
  // Resolved once: the applied run runs where the dry run ran.
  assert.equal(host.queries.get("resolveManifestOrNotify"), 1);
  assert.equal(host.queries.get("executable"), 1);
});

test("importRequirements: the mapping is the workspace folder's setting, stored relative to the project; its dialog filters YAML; a pick runs nothing", async () => {
  // A project below the workspace folder: the setting belongs to the folder, the dialog and the
  // stored path to the manifest's directory.
  const root = tempDir();
  const projectDir = path.join(root, "arch");
  const host = new FakeExchangeFlowsHost({
    workspaceRoot: root,
    manifestPath: path.join(projectDir, MANIFEST),
    manifestRelPath: `arch/${MANIFEST}`,
  });
  const flows = new ExchangeFlows(host);
  const needs = path.join(root, "needs.json");
  host.settings.set(REQUIREMENTS_MAPPING_SETTING, "old.yaml");
  host.dialogAnswers.push([needs], [path.join(projectDir, "maps", "team.yaml")]);
  host.pickAnswer = choose("choose");
  // Esc at the version: the flow ends after the pick and its write, before any run.
  await flows.importRequirements();
  assert.equal(host.queries.get(`setting ${root} ${REQUIREMENTS_MAPPING_SETTING}`), 1);
  assert.deepEqual(host.events, [
    `dialog ${REQUIREMENTS_DIALOG_TITLE} ${root} ${JSON.stringify({ JSON: ["json"] })}`,
    `pick ${MAPPING_PICK_TEXT.title} ${labels(mappingPickItems("old.yaml"))}`,
    `dialog ${MAPPING_DIALOG_TITLE} ${projectDir} ${JSON.stringify({ YAML: ["yaml", "yml"] })}`,
    `remember ${root} ${REQUIREMENTS_MAPPING_SETTING} maps/team.yaml`,
    `input ${BASELINE_PROMPT_TEXT.title} = `,
  ]);
});

test("importRequirements: the mapping setting is read once, when the mapping is asked: an edit while the file dialog is open is seen", async () => {
  const { root, host, flows } = setup();
  host.settings.set(REQUIREMENTS_MAPPING_SETTING, "before.yaml");
  host.dialogAnswers.push([path.join(root, "needs.json")]);
  const release = host.hold("openDialog");
  const press = flows.importRequirements();
  await settle();
  assert.equal(host.queries.get(`setting ${root} ${REQUIREMENTS_MAPPING_SETTING}`), undefined);
  host.settings.set(REQUIREMENTS_MAPPING_SETTING, "after.yaml");
  release();
  // Esc at the mapping pick: the flow ends there.
  await press;
  assert.equal(host.queries.get(`setting ${root} ${REQUIREMENTS_MAPPING_SETTING}`), 1);
  assert.equal(
    host.events.at(-1),
    `pick ${MAPPING_PICK_TEXT.title} ${labels(mappingPickItems("after.yaml"))}`,
  );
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
      host.pickAnswer = choose("none");
      host.inputAnswers.push("1.0");
      host.runs.push(exited(1, { stderr: "refused" }));
      await flows.importRequirements();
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
