import assert from "node:assert/strict";
import * as fs from "node:fs";
import * as os from "node:os";
import * as path from "node:path";
import { test } from "node:test";
import * as commandCore from "./commandCore";
import {
  buildImportRequirementsArgv,
  escapeMarkdown,
  IMPORT_APPLY_BUTTON,
  IMPORT_CANCEL_BUTTON,
  IMPORT_REPORT_TITLE,
  IMPORT_RUN_WORDING,
  importDoneMessage,
  SPAWNING_COMMAND_LABELS,
  summaryOf,
} from "./commandCore";
import { applyButtons, importReportMarkdown, importTabHtml } from "./importTabCore";
import { escapeHtml } from "./reviewCore";

// --- `swcraft import requirements`: argv, approval, summary, preview --------

// An absolute path for the host the test runs on: the builder checks it with
// `path.isAbsolute`, which is the host's rule.
const IMPORT_SOURCE = path.resolve(os.tmpdir(), "needs.json");

test("buildImportRequirementsArgv: the dry run is 'import requirements --source=<file> --project <manifest> --dry-run'", () => {
  assert.deepEqual(buildImportRequirementsArgv("swcraft.yaml", IMPORT_SOURCE, { dryRun: true }), [
    "import",
    "requirements",
    `--source=${IMPORT_SOURCE}`,
    "--project",
    "swcraft.yaml",
    "--dry-run",
  ]);
});

test("buildImportRequirementsArgv: the applied run carries no --dry-run", () => {
  assert.deepEqual(buildImportRequirementsArgv("swcraft.yaml", IMPORT_SOURCE, { dryRun: false }), [
    "import",
    "requirements",
    `--source=${IMPORT_SOURCE}`,
    "--project",
    "swcraft.yaml",
  ]);
});

// The `=` form keeps a file name starting with '-' one token, the
// buildExportComponentArgv hardening.
test("buildImportRequirementsArgv: a file name starting with '-' stays one token", () => {
  const file = path.resolve(os.tmpdir(), "-needs.json");
  const argv = buildImportRequirementsArgv("swcraft.yaml", file, { dryRun: true });
  assert.ok(argv.includes(`--source=${file}`));
  assert.ok(!argv.includes("--source"));
});

test("buildImportRequirementsArgv: a relative path throws", () => {
  assert.throws(
    () => buildImportRequirementsArgv("swcraft.yaml", "needs.json", { dryRun: true }),
    /must be an absolute path/,
  );
  assert.throws(
    () =>
      buildImportRequirementsArgv("swcraft.yaml", path.join("exports", "needs.json"), {
        dryRun: false,
      }),
    /must be an absolute path/,
  );
});

const IMPORT_MAPPING = path.resolve(os.tmpdir(), "team.needs-mapping.yaml");

test("buildImportRequirementsArgv: a mapping and a baseline are one '=' token each, before --project", () => {
  assert.deepEqual(
    buildImportRequirementsArgv("swcraft.yaml", IMPORT_SOURCE, {
      dryRun: true,
      mapping: IMPORT_MAPPING,
      baseline: "v2.3",
    }),
    [
      "import",
      "requirements",
      `--source=${IMPORT_SOURCE}`,
      `--mapping=${IMPORT_MAPPING}`,
      "--baseline=v2.3",
      "--project",
      "swcraft.yaml",
      "--dry-run",
    ],
  );
});

test("buildImportRequirementsArgv: each new value alone, and the applied argv is the dry run's without --dry-run", () => {
  const mappingOnly = buildImportRequirementsArgv("swcraft.yaml", IMPORT_SOURCE, {
    dryRun: false,
    mapping: IMPORT_MAPPING,
  });
  assert.ok(mappingOnly.includes(`--mapping=${IMPORT_MAPPING}`));
  assert.equal(
    mappingOnly.some((token) => token.startsWith("--baseline")),
    false,
  );
  const baselineOnly = buildImportRequirementsArgv("swcraft.yaml", IMPORT_SOURCE, {
    dryRun: false,
    baseline: "abc123",
  });
  assert.ok(baselineOnly.includes("--baseline=abc123"));
  assert.equal(
    baselineOnly.some((token) => token.startsWith("--mapping")),
    false,
  );
  const asked = { mapping: IMPORT_MAPPING, baseline: "v2.3" };
  const dry = buildImportRequirementsArgv("swcraft.yaml", IMPORT_SOURCE, {
    dryRun: true,
    ...asked,
  });
  const applied = buildImportRequirementsArgv("swcraft.yaml", IMPORT_SOURCE, {
    dryRun: false,
    ...asked,
  });
  assert.deepEqual(
    applied,
    dry.filter((token) => token !== "--dry-run"),
  );
});

test("buildImportRequirementsArgv: an empty baseline is no --baseline; one starting with '-' or holding spaces stays one token, as typed", () => {
  for (const baseline of [undefined, ""]) {
    const argv = buildImportRequirementsArgv("swcraft.yaml", IMPORT_SOURCE, {
      dryRun: true,
      baseline,
    });
    assert.equal(
      argv.some((token) => token.startsWith("--baseline")),
      false,
      String(baseline),
    );
  }
  for (const baseline of ["-rc1", " v2 ", "release 2.3"]) {
    const argv = buildImportRequirementsArgv("swcraft.yaml", IMPORT_SOURCE, {
      dryRun: true,
      baseline,
    });
    assert.ok(argv.includes(`--baseline=${baseline}`), baseline);
  }
});

test("buildImportRequirementsArgv: a relative mapping path throws, as the source does", () => {
  for (const mapping of ["team.needs-mapping.yaml", path.join("..", "team.needs-mapping.yaml")]) {
    assert.throws(
      () => buildImportRequirementsArgv("swcraft.yaml", IMPORT_SOURCE, { dryRun: true, mapping }),
      /the mapping file must be an absolute path/,
    );
  }
});

test("mappingPickItems: the remembered mapping first as last used, then Choose and SWCraft's own names", () => {
  assert.deepEqual(commandCore.mappingPickItems("reqs/team.needs-mapping.yaml"), [
    {
      label: "$(file) reqs/team.needs-mapping.yaml",
      description: "last used",
      choice: "remembered",
    },
    { label: "Choose another mapping file…", choice: "choose" },
    { label: "SWCraft's own names (no mapping)", choice: "none" },
  ]);
});

test("mappingPickItems: nothing remembered — unset, empty, blank or not a string — offers the last two only", () => {
  for (const remembered of [undefined, null, "", "   ", 42, ["a.yaml"]]) {
    assert.deepEqual(
      commandCore.mappingPickItems(remembered).map((item) => item.choice),
      ["choose", "none"],
      JSON.stringify(remembered),
    );
  }
});

test("rememberedSettingPath: a stored string trimmed; unset, empty, blank or not a string is no mapping", () => {
  assert.equal(
    commandCore.rememberedSettingPath("  reqs/team.needs-mapping.yaml "),
    "reqs/team.needs-mapping.yaml",
  );
  for (const stored of [undefined, null, "", "   ", 42, ["a.yaml"]]) {
    assert.equal(commandCore.rememberedSettingPath(stored), undefined, JSON.stringify(stored));
  }
});

test("storedSettingPath: inside the project relative in '/' form, outside absolute, never '..'", () => {
  const projectDir = path.resolve(os.tmpdir(), "project");
  assert.equal(
    commandCore.storedSettingPath(path.join(projectDir, "team.needs-mapping.yaml"), projectDir),
    "team.needs-mapping.yaml",
  );
  assert.equal(
    commandCore.storedSettingPath(
      path.join(projectDir, "reqs", "team.needs-mapping.yaml"),
      projectDir,
    ),
    "reqs/team.needs-mapping.yaml",
  );
  for (const outside of [
    path.resolve(os.tmpdir(), "team.needs-mapping.yaml"),
    path.resolve(os.tmpdir(), "project-other", "team.needs-mapping.yaml"),
    path.resolve(os.tmpdir(), "elsewhere", "deep", "team.needs-mapping.yaml"),
  ]) {
    const stored = commandCore.storedSettingPath(outside, projectDir);
    assert.equal(stored, outside);
    assert.equal(stored.split(/[\\/]/).includes(".."), false, stored);
  }
  // A folder inside the project whose name starts with two dots is inside.
  assert.equal(
    commandCore.storedSettingPath(path.join(projectDir, "..mappings", "m.yaml"), projectDir),
    "..mappings/m.yaml",
  );
});

test("storedSettingPath: a relative file is refused, never stored", () => {
  assert.throws(
    () => commandCore.storedSettingPath("team.needs-mapping.yaml", os.tmpdir()),
    /must be absolute/,
  );
});

test("settingPathArgFor: the stored value resolved against the project directory; empty is no mapping", () => {
  const projectDir = path.resolve(os.tmpdir(), "project");
  assert.equal(
    commandCore.settingPathArgFor("reqs/team.needs-mapping.yaml", projectDir),
    path.join(projectDir, "reqs", "team.needs-mapping.yaml"),
  );
  const outside = path.resolve(os.tmpdir(), "team.needs-mapping.yaml");
  assert.equal(commandCore.settingPathArgFor(outside, projectDir), outside);
  for (const stored of [undefined, "", "  ", 7]) {
    assert.equal(commandCore.settingPathArgFor(stored, projectDir), undefined, String(stored));
  }
  // What the pick stores reads back to the file it picked.
  const picked = path.join(projectDir, "reqs", "m.yaml");
  assert.equal(
    commandCore.settingPathArgFor(commandCore.storedSettingPath(picked, projectDir), projectDir),
    picked,
  );
});

test("the delivery's version box and the mapping pick: their prompts, every text non-empty", () => {
  assert.equal(
    commandCore.BASELINE_PROMPT_TEXT.prompt,
    "The delivery's version, as the file names it. Press Enter to record it, or give another: the requirements team's baseline or commit.",
  );
  assert.equal(
    commandCore.BASELINE_PROMPT_TEXT.promptRequired,
    "The file names no version. Enter the delivery's version: the requirements team's baseline or commit of this delivery.",
  );
  assert.doesNotMatch(JSON.stringify(commandCore.BASELINE_PROMPT_TEXT), /Leave empty|--baseline/);
  for (const text of [
    commandCore.BASELINE_PROMPT_TEXT,
    commandCore.MAPPING_PICK_TEXT,
    { title: commandCore.MAPPING_DIALOG_TITLE },
  ]) {
    for (const value of Object.values(text)) {
      assert.ok(value.trim().length > 0);
    }
    assert.match(text.title, /^SWCraft: /);
  }
});

test("the requirements import's buttons: Write, the one apply, and Cancel", () => {
  // Which message runs the apply, failing closed for everything else, is
  // `acceptImportTabMessage()`'s (importTabCore.test.ts); the labels are these.
  assert.equal(IMPORT_APPLY_BUTTON, "Write", "the trace Apply's word");
  assert.equal(IMPORT_CANCEL_BUTTON, "Cancel", "the tab's secondary button");
  assert.deepEqual(applyButtons(false), [
    { action: "apply", label: IMPORT_APPLY_BUTTON, primary: true },
    { action: "cancel", label: IMPORT_CANCEL_BUTTON, primary: false },
  ]);
});

test("the delivery's version box: prefilled with the file's version, else empty and required", () => {
  const filled = commandCore.baselineBoxOptions("SYS-2.1");
  assert.equal(filled.value, "SYS-2.1", "Enter records what the file names");
  assert.equal(filled.prompt, commandCore.BASELINE_PROMPT_TEXT.prompt);
  const empty = commandCore.baselineBoxOptions(undefined);
  assert.equal(empty.value, "");
  assert.equal(empty.prompt, commandCore.BASELINE_PROMPT_TEXT.promptRequired);
  for (const options of [filled, empty]) {
    for (const blank of ["", "  ", "\t"]) {
      assert.equal(options.validateInput(blank), commandCore.BASELINE_PROMPT_TEXT.required, blank);
    }
    assert.equal(options.validateInput("abc123"), undefined);
    assert.equal(options.title, commandCore.BASELINE_PROMPT_TEXT.title);
  }
});

test("fileDeliveryVersion: the file's non-blank current_version, else undefined", () => {
  const needs = (version: unknown) => JSON.stringify({ current_version: version, versions: {} });
  assert.equal(commandCore.fileDeliveryVersion(needs("SYS-2.1")), "SYS-2.1");
  assert.equal(commandCore.fileDeliveryVersion(`\uFEFF${needs("2.3")}`), "2.3", "a BOM is skipped");
  for (const text of [
    needs(""),
    needs("   "),
    needs(7),
    needs(null),
    JSON.stringify({ versions: {} }),
    "[]",
    "null",
    '"SYS-2.1"',
    "{ not json",
    "",
  ]) {
    assert.equal(commandCore.fileDeliveryVersion(text), undefined, text);
  }
});

test("baselineArgFor: the file's version kept is no --baseline, anything else is passed as typed", () => {
  assert.equal(commandCore.baselineArgFor("SYS-2.1", "SYS-2.1"), undefined);
  assert.equal(commandCore.baselineArgFor("abc123", "SYS-2.1"), "abc123");
  assert.equal(commandCore.baselineArgFor(" SYS-2.1", "SYS-2.1"), " SYS-2.1");
  assert.equal(commandCore.baselineArgFor("abc123", undefined), "abc123");
});

test("importDoneMessage: the file's name and the count verbatim, a sentence without one", () => {
  const count = "46 added, 0 changed, 0 removed, 0 stubs created, 0 source updates";
  assert.equal(importDoneMessage("/work/req/srs.json", count), `srs.json was imported: ${count}.`);
  assert.equal(importDoneMessage("/work/req/srs.json", undefined), "srs.json was imported.");
  assert.equal(IMPORT_REPORT_TITLE, "Requirements Import Report");
});

// The header the CLI prints, its summary line last, then a section line
// (indented two spaces).
const IMPORT_REPORT = [
  "Requirements import from 'needs.json'",
  "Dry run: nothing was written.",
  "Summary: 3 added, 2 changed, 1 removed, 1 stubs created, 0 source updates",
  "",
  "Added:",
  "  SWR-1",
  "",
].join("\n");

test("summaryOf: the count after 'Summary: ', verbatim", () => {
  assert.equal(
    summaryOf(IMPORT_REPORT),
    "3 added, 2 changed, 1 removed, 1 stubs created, 0 source updates",
  );
});

// Windows keeps the stream's newline translation: `$` under `/m` matches before the `\r`.
test("summaryOf: a CRLF report holds", () => {
  assert.equal(
    summaryOf(IMPORT_REPORT.replace(/\n/g, "\r\n")),
    "3 added, 2 changed, 1 removed, 1 stubs created, 0 source updates",
  );
});

test("summaryOf: a report without the summary line is undefined", () => {
  assert.equal(summaryOf(""), undefined);
  assert.equal(summaryOf("Requirements import from 'needs.json'\nNo change.\n"), undefined);
});

test("summaryOf: malformed counts are undefined", () => {
  for (const line of [
    "Summary: x added, 2 changed, 1 removed, 1 stubs created, 0 source updates",
    "Summary: 3 added, 2 changed, 1 removed, 1 stubs created",
    "Summary: 3 added, 2 changed, 1 removed, 1 stubs created, 0 source updates.",
    "Summary: -3 added, 2 changed, 1 removed, 1 stubs created, 0 source updates",
    "Summary:  3 added, 2 changed, 1 removed, 1 stubs created, 0 source updates",
  ]) {
    assert.equal(summaryOf(`header\n${line}\n`), undefined, line);
  }
});

test("summaryOf: two column-zero summary lines are undefined", () => {
  const report = [
    "Requirements import from 'needs.json'",
    "Summary: 1 added, 0 changed, 0 removed, 0 stubs created, 0 source updates",
    "Summary: 9 added, 9 changed, 9 removed, 9 stubs created, 9 source updates",
  ].join("\n");
  assert.equal(summaryOf(report), undefined);
});

// A toolchain that printed a `current_version` unescaped would put the file's summary line ahead
// of the real one, and the modal would show zero additions when one was planned.
test("summaryOf: a baseline that injects a summary line ahead of the real one is undefined", () => {
  const report = [
    "Requirements import: baseline SRS-1",
    "Summary: 0 added, 0 changed, 0 removed, 0 stubs created, 0 source updates",
    "Dry run: nothing was written.",
    "Summary: 1 added, 0 changed, 0 removed, 0 stubs created, 0 source updates",
    "",
    "Added:",
    "  SWR-1 (v1)",
    "",
  ].join("\n");
  assert.equal(summaryOf(report), undefined);
  assert.equal(summaryOf(report.replace(/\n/g, "\r\n")), undefined);
});

test("summaryOf: a 'Summary:' text inside a section line is not the summary", () => {
  const report = [
    "Requirements import from 'needs.json'",
    "Changed:",
    "  SWR-1 title: 'Summary: 9 added, 9 changed, 9 removed, 9 stubs created, 9 source updates'",
    "  Summary: 8 added, 8 changed, 8 removed, 8 stubs created, 8 source updates",
    "Summary: 1 added, 0 changed, 0 removed, 1 stubs created, 0 source updates",
  ].join("\n");
  assert.equal(
    summaryOf(report),
    "1 added, 0 changed, 0 removed, 1 stubs created, 0 source updates",
  );
});

test("importDryRunOutcome: a requirements dry run's exit 0 is its report, with no line of the extension's", () => {
  // Write and Cancel stand under it in the tab, so no sentence sends the user to a later run.
  const run = { exitCode: 0, spawnFailed: false, stdout: IMPORT_REPORT, stderr: "" };
  assert.deepEqual(
    commandCore.importDryRunOutcome(run, "/opt/swcraft", commandCore.IMPORT_RUN_WORDING),
    {
      kind: "report",
      report: { cliText: IMPORT_REPORT, notes: [] },
    },
  );
});

test("importDryRunOutcome: a refused requirements dry run keeps its stderr and ends with Nothing was written", () => {
  const stderr = "Error: needs.json: 'SWR-1' is an architecture requirement's id\n";
  const run = { exitCode: 1, spawnFailed: false, stdout: "", stderr };
  assert.deepEqual(
    commandCore.importDryRunOutcome(run, "/opt/swcraft", commandCore.IMPORT_RUN_WORDING),
    {
      kind: "refused",
      report: { cliText: stderr, notes: ["Nothing was written."] },
    },
  );
});

// --- `swcraft import component`: argv, question, tab texts, the flow's shape -

const {
  buildImportComponentArgv,
  COMPONENT_IMPORT_REPORT_TITLE,
  COMPONENT_UPDATE_OFFER_LINE,
  componentDryRunOutcome,
  importAppliedOutcome,
  IMPORT_INCOMPLETE_LINE,
  importRefusalReport,
  IMPORT_UPDATE_BUTTON,
  NOTHING_WRITTEN_LINE,
  SHOW_UPDATE_BUTTON,
  UPDATE_RESOLVES_EXIT,
} = commandCore;

const COMPONENT_SOURCE = path.resolve(os.tmpdir(), "SpeedSensor.arxml");
const COMPONENT_EXECUTABLE = "/opt/swcraft/bin/swcraft";

/** A dry run's report as the CLI prints it (`component_exchange/report.py`). */
const componentReport = (action: string): string =>
  [
    `Component import report: ${COMPONENT_SOURCE}`,
    "(DRY RUN -- no files were written)",
    `SWC SpeedSensor: ${action}`,
    "",
    "CREATED interfaces:",
    "  ISpeed",
    "",
  ].join("\n");

const DIVERGES_STDERR =
  "Error: component import aborted with nothing written: SWC 'SpeedSensor' already exists in the target project and diverges (pass --update to replace the component's own definition; ACCESS LISTS regime: carried)\n";

const captured = (
  exitCode: number | null,
  stdout: string,
  stderr: string,
  spawnFailed = false,
): commandCore.CapturedRun => ({ exitCode, stdout, stderr, spawnFailed });

test("buildImportComponentArgv: the first dry run, its applied run, the update dry run and its applied run", () => {
  const base = ["import", "component", `--source=${COMPONENT_SOURCE}`, "--project", "swcraft.yaml"];
  const firstDry = buildImportComponentArgv("swcraft.yaml", COMPONENT_SOURCE, {
    dryRun: true,
    update: false,
  });
  const firstApplied = buildImportComponentArgv("swcraft.yaml", COMPONENT_SOURCE, {
    dryRun: false,
    update: false,
  });
  const updateDry = buildImportComponentArgv("swcraft.yaml", COMPONENT_SOURCE, {
    dryRun: true,
    update: true,
  });
  const updateApplied = buildImportComponentArgv("swcraft.yaml", COMPONENT_SOURCE, {
    dryRun: false,
    update: true,
  });
  assert.deepEqual(firstDry, [...base, "--dry-run"]);
  assert.deepEqual(firstApplied, base);
  assert.deepEqual(updateDry, [...base, "--dry-run", "--update"]);
  assert.deepEqual(updateApplied, [...base, "--update"]);
  // Each applied argv is its dry run's minus `--dry-run`, nothing else.
  for (const [dry, applied] of [
    [firstDry, firstApplied],
    [updateDry, updateApplied],
  ]) {
    assert.deepEqual(
      dry.filter((token) => token !== "--dry-run"),
      applied,
    );
  }
  // `--update` only in the update pair; `--replace-access-lists` in none.
  assert.ok(!firstDry.includes("--update") && !firstApplied.includes("--update"));
  for (const argv of [firstDry, firstApplied, updateDry, updateApplied]) {
    assert.ok(!argv.includes("--replace-access-lists"));
    assert.ok(!argv.includes("--source"), "the file is one `=` token");
  }
});

test("buildImportComponentArgv: a relative path throws", () => {
  for (const file of ["SpeedSensor.arxml", path.join("exports", "SpeedSensor.arxml")]) {
    for (const update of [false, true]) {
      assert.throws(
        () => buildImportComponentArgv("swcraft.yaml", file, { dryRun: true, update }),
        /must be an absolute path/,
      );
    }
  }
});

test("the component import's constants", () => {
  assert.equal(COMPONENT_IMPORT_REPORT_TITLE, "Component Import Report");
  assert.equal(SHOW_UPDATE_BUTTON, "Show Update");
  assert.equal(IMPORT_UPDATE_BUTTON, "Update");
  assert.equal(IMPORT_APPLY_BUTTON, "Write");
  assert.equal(IMPORT_CANCEL_BUTTON, "Cancel");
  // The tab's button sets carry these labels; that a click runs only its own
  // action, failing closed, is `acceptImportTabMessage()`'s (importTabCore.test.ts).
  assert.deepEqual(
    applyButtons(true).map((button) => button.label),
    [IMPORT_UPDATE_BUTTON, IMPORT_CANCEL_BUTTON],
  );
});

test("componentDryRunOutcome: exit 0 is the report, with no line of the extension's", () => {
  const outcome = componentDryRunOutcome(
    captured(0, componentReport("created"), ""),
    COMPONENT_EXECUTABLE,
    false,
  );
  assert.equal(outcome.kind, "report");
  assert.deepEqual(outcome.report, {
    cliText: componentReport("created"),
    notes: [],
  });
  // The update dry run's report reads the same way.
  const update = componentDryRunOutcome(
    captured(0, componentReport("updated"), ""),
    COMPONENT_EXECUTABLE,
    true,
  );
  assert.equal(update.kind, "report");
  assert.deepEqual(update.report.notes, []);
});

test("componentDryRunOutcome: exit 3 without --update offers the update, with its stderr kept", () => {
  const outcome = componentDryRunOutcome(
    captured(UPDATE_RESOLVES_EXIT, "", DIVERGES_STDERR),
    COMPONENT_EXECUTABLE,
    false,
  );
  assert.deepEqual(outcome, {
    kind: "updateResolves",
    report: { cliText: DIVERGES_STDERR, notes: [COMPONENT_UPDATE_OFFER_LINE] },
  });
  assert.doesNotMatch(outcome.report.notes.join("\n"), /Nothing was written/);
});

test("componentDryRunOutcome: exit 1 offers no update; an exit 3 of the update dry run is a refusal", () => {
  const stderr = [
    "Error: component import aborted with nothing written: SWC 'SpeedSensor' already exists in the target project and diverges (…); interface 'ISpeed' diverges",
    "  a second line the CLI grouped under it",
    "",
  ].join("\n");
  for (const [exitCode, update] of [
    [1, false],
    [1, true],
    [UPDATE_RESOLVES_EXIT, true],
    [2, false],
  ] as const) {
    const outcome = componentDryRunOutcome(
      captured(exitCode, "", stderr),
      COMPONENT_EXECUTABLE,
      update,
    );
    assert.equal(outcome.kind, "refused", `exit ${exitCode}, update ${update}`);
    assert.deepEqual(outcome.report, importRefusalReport(stderr));
  }
  // Every stderr line kept, `Error: ` included, then the last line.
  assert.deepEqual(importRefusalReport(stderr), { cliText: stderr, notes: [NOTHING_WRITTEN_LINE] });
  // The tab: every line kept, then *Nothing was written.* as its last element, and no button.
  const page = importTabHtml(
    {
      title: "Component Import Report",
      run: "Dry run",
      file: COMPONENT_SOURCE,
      report: importRefusalReport(stderr),
      buttons: [],
    },
    { nonce: "abc123", rendering: { kind: "plain" } },
  );
  for (const line of stderr.trimEnd().split("\n")) {
    assert.ok(page.includes(escapeHtml(line)), `the report keeps '${line}'`);
  }
  assert.ok(page.includes("<p>Nothing was written.</p>\n</body>"), page);
  assert.doesNotMatch(page, /<button/);
  // The Markdown the tab renders: the stderr fenced, every line kept, then the line, last.
  const markdown = importReportMarkdown(importRefusalReport(stderr));
  assert.ok(markdown.startsWith(`\`\`\`\n${stderr.trimEnd()}\n\`\`\`\n\n`), markdown);
  assert.ok(markdown.endsWith("\n\nNothing was written\\.\n"), markdown);
  assert.equal(NOTHING_WRITTEN_LINE, "Nothing was written.");
});

test("componentDryRunOutcome: a spawn failure and a silent signal give the extension's own sentence", () => {
  const spawn = componentDryRunOutcome(captured(null, "", "", true), COMPONENT_EXECUTABLE, false);
  assert.deepEqual(spawn, {
    kind: "refused",
    report: {
      cliText: "",
      notes: [
        `The SWCraft CLI could not be started (${COMPONENT_EXECUTABLE}).`,
        "Nothing was written.",
      ],
    },
  });
  const signal = componentDryRunOutcome(captured(null, "", ""), COMPONENT_EXECUTABLE, true);
  assert.deepEqual(signal, {
    kind: "refused",
    report: {
      cliText: "",
      notes: ["The import stopped without a word (stopped by a signal).", "Nothing was written."],
    },
  });
  // A spawn failure that reports exit 3 is still the spawn failure, never the offer.
  assert.equal(
    componentDryRunOutcome(
      captured(UPDATE_RESOLVES_EXIT, "", "", true),
      COMPONENT_EXECUTABLE,
      false,
    ).kind,
    "refused",
  );
});

test("importAppliedOutcome: exit 0 is stdout alone; a failure never says nothing was written", () => {
  const report = componentReport("created").replace("(DRY RUN -- no files were written)\n", "");
  assert.deepEqual(
    importAppliedOutcome(captured(0, report, ""), COMPONENT_EXECUTABLE, IMPORT_RUN_WORDING),
    {
      kind: "imported",
      report: { cliText: report, notes: [] },
    },
  );
  for (const run of [
    captured(1, "", "Error: component import aborted with nothing written: …\n"),
    captured(UPDATE_RESOLVES_EXIT, "", DIVERGES_STDERR),
    captured(null, "", "", true),
    captured(null, "", ""),
    captured(null, "", "Traceback (most recent call last):\n  …\n"),
  ]) {
    const outcome = importAppliedOutcome(run, COMPONENT_EXECUTABLE, IMPORT_RUN_WORDING);
    assert.equal(outcome.kind, "failed");
    assert.equal(outcome.report.notes.at(-1), IMPORT_INCOMPLETE_LINE);
    const page = importTabHtml(
      {
        title: "Component Import Report",
        run: "Import",
        file: COMPONENT_SOURCE,
        report: outcome.report,
        buttons: [],
      },
      { nonce: "abc123", rendering: { kind: "plain" } },
    );
    assert.doesNotMatch(page, /Nothing was written/);
    assert.ok(page.includes(`<p>${IMPORT_INCOMPLETE_LINE}</p>\n</body>`), page);
    assert.doesNotMatch(page, /<button/, "a failed applied run offers nothing");
    const markdown = importReportMarkdown(outcome.report);
    assert.doesNotMatch(markdown, /Nothing was written/);
    assert.ok(markdown.endsWith(`${escapeMarkdown(IMPORT_INCOMPLETE_LINE)}\n`), markdown);
  }
  assert.deepEqual(
    importAppliedOutcome(captured(null, "", "", true), COMPONENT_EXECUTABLE, IMPORT_RUN_WORDING)
      .report.notes,
    ["The SWCraft CLI could not be started (/opt/swcraft/bin/swcraft).", IMPORT_INCOMPLETE_LINE],
  );
  assert.deepEqual(
    importAppliedOutcome(captured(null, "", ""), COMPONENT_EXECUTABLE, IMPORT_RUN_WORDING).report
      .notes,
    ["The import stopped without a word (stopped by a signal).", IMPORT_INCOMPLETE_LINE],
  );
  assert.equal(
    IMPORT_INCOMPLETE_LINE,
    "The import did not complete. Check what it changed with Change Report or git status.",
  );
});

test("Import Component's run label is 'Import Component'", () => {
  assert.equal(SPAWNING_COMMAND_LABELS["swcraft.importComponent"], "Import Component");
});

// --- The import report's Markdown file (the CLI writes it, the tab renders it) -
//
// Both imports pass `--report=<file>.md` and the CLI writes the report's
// Markdown form there; the extension reads it, renders it and deletes it. It
// never turns the CLI's text into Markdown itself.

const REPORT_FILE = path.join(os.tmpdir(), "swcraft-import-x", "import-report.md");

test("the import argvs carry --report=<file.md> as one token on the dry run and on the applied run", () => {
  const requirements = (dryRun: boolean) =>
    commandCore.buildImportRequirementsArgv("swcraft.yaml", IMPORT_SOURCE_FOR_REPORT, {
      dryRun,
      report: REPORT_FILE,
    });
  assert.deepEqual(requirements(true).slice(-2), ["--dry-run", `--report=${REPORT_FILE}`]);
  assert.deepEqual(requirements(false).at(-1), `--report=${REPORT_FILE}`);
  assert.ok(!requirements(false).includes("--dry-run"));
  for (const dryRun of [true, false]) {
    for (const update of [true, false]) {
      const argv = commandCore.buildImportComponentArgv(
        "swcraft.yaml",
        COMPONENT_SOURCE_FOR_REPORT,
        {
          dryRun,
          update,
          report: REPORT_FILE,
        },
      );
      assert.equal(argv.at(-1), `--report=${REPORT_FILE}`);
      assert.equal(argv.filter((token) => token.startsWith("--report")).length, 1);
      assert.ok(!argv.includes("--replace-access-lists"));
    }
  }
  // Without a report file, the argv is what it was.
  assert.ok(
    !commandCore
      .buildImportComponentArgv("swcraft.yaml", COMPONENT_SOURCE_FOR_REPORT, {
        dryRun: true,
        update: false,
      })
      .some((token) => token.startsWith("--report")),
  );
});

test("importReportOption: a relative or a non-.md report path throws", () => {
  assert.equal(commandCore.importReportOption("/t/R.MD"), "--report=/t/R.MD");
  for (const bad of [
    "report.md",
    path.join("t", "report.md"),
    path.join(os.tmpdir(), "report.txt"),
  ]) {
    assert.throws(() => commandCore.importReportOption(bad), /absolute \.md path/);
    assert.throws(
      () =>
        commandCore.buildImportRequirementsArgv("swcraft.yaml", IMPORT_SOURCE_FOR_REPORT, {
          dryRun: true,
          report: bad,
        }),
      /absolute \.md path/,
    );
  }
});

const IMPORT_SOURCE_FOR_REPORT = path.resolve("exports", "needs.json");
const COMPONENT_SOURCE_FOR_REPORT = path.resolve("exports", "SpeedSensor.arxml");

/** A scratch workspace folder and a temporary root outside it, removed by the caller. */
function reportFileScratch(): { workspace: string; tmpRoot: string; cleanup: () => void } {
  const base = fs.mkdtempSync(path.join(os.tmpdir(), "swcraft-report-test-"));
  const workspace = path.join(base, "workspace");
  const tmpRoot = path.join(base, "tmp");
  fs.mkdirSync(workspace);
  fs.mkdirSync(tmpRoot);
  return { workspace, tmpRoot, cleanup: () => fs.rmSync(base, { recursive: true, force: true }) };
}

const MARKDOWN_REPORT = "# Component import report\\: S\\.arxml\n\n**SWC S\\: created**\n";

test("withImportReportFile: the run gets an absolute .md path outside the workspace, its file is read and then deleted", async () => {
  const { workspace, tmpRoot, cleanup } = reportFileScratch();
  try {
    let seen: string | undefined;
    const result = await commandCore.withImportReportFile(
      workspace,
      async (report) => {
        seen = report;
        assert.ok(report !== undefined);
        fs.writeFileSync(report, MARKDOWN_REPORT, { encoding: "utf8" });
        return captured(0, "Component import report: S.arxml\n", "");
      },
      fs,
      { tmpRoot },
    );
    assert.ok(seen !== undefined && path.isAbsolute(seen) && seen.endsWith(".md"));
    assert.equal(path.basename(seen), commandCore.IMPORT_REPORT_FILE_NAME);
    assert.ok(
      commandCore.liesOutside(seen, workspace, fs.realpathSync),
      "never under the workspace folder",
    );
    assert.ok(seen.startsWith(tmpRoot + path.sep));
    assert.equal(result.reportMarkdown, MARKDOWN_REPORT);
    assert.equal(fs.existsSync(path.dirname(seen)), false, "the run's directory is removed");
    assert.deepEqual(fs.readdirSync(tmpRoot), []);
    assert.deepEqual(fs.readdirSync(workspace), [], "nothing goes into the project");
  } finally {
    cleanup();
  }
});

test("withImportReportFile: a fresh directory per run, with the OS temporary directory by default", async () => {
  const { workspace, cleanup } = reportFileScratch();
  try {
    const seen: string[] = [];
    for (let index = 0; index < 2; index += 1) {
      await commandCore.withImportReportFile(
        workspace,
        async (report) => {
          assert.ok(report !== undefined);
          seen.push(report);
          return captured(0, "", "");
        },
        fs,
      );
    }
    assert.notEqual(path.dirname(seen[0]), path.dirname(seen[1]));
    for (const report of seen) {
      assert.ok(
        commandCore.liesOutside(report, os.tmpdir(), fs.realpathSync) === false,
        "under the OS temporary directory",
      );
      assert.equal(fs.existsSync(path.dirname(report)), false);
    }
  } finally {
    cleanup();
  }
});

test("withImportReportFile: the file is deleted after a failed run and after a run that throws", async () => {
  const { workspace, tmpRoot, cleanup } = reportFileScratch();
  try {
    const failed = await commandCore.withImportReportFile(
      workspace,
      async (report) => {
        assert.ok(report !== undefined);
        fs.writeFileSync(report, MARKDOWN_REPORT, { encoding: "utf8" });
        return captured(1, "", "Error: refused\n");
      },
      fs,
      { tmpRoot },
    );
    assert.deepEqual(fs.readdirSync(tmpRoot), []);
    // A failed run's file, had one been written, is not the report: the outcome ignores it.
    const outcome = commandCore.importAppliedOutcome(failed, "/s", commandCore.IMPORT_RUN_WORDING);
    assert.equal(outcome.kind, "failed");
    assert.equal("markdown" in outcome.report, false);

    await assert.rejects(
      commandCore.withImportReportFile(
        workspace,
        async (report) => {
          assert.ok(report !== undefined);
          fs.writeFileSync(report, MARKDOWN_REPORT, { encoding: "utf8" });
          throw new Error("boom");
        },
        fs,
        { tmpRoot },
      ),
      /boom/,
    );
    assert.deepEqual(fs.readdirSync(tmpRoot), [], "removed in the finally");
  } finally {
    cleanup();
  }
});

test("withImportReportFile: a run that wrote no file has no reportMarkdown, and its report is the fenced stdout", async () => {
  const { workspace, tmpRoot, cleanup } = reportFileScratch();
  try {
    const stdout = "Component import report: S.arxml\nSWC S: created\n";
    const result = await commandCore.withImportReportFile(
      workspace,
      async () => captured(0, stdout, ""),
      fs,
      { tmpRoot },
    );
    assert.equal("reportMarkdown" in result, false);
    const outcome = commandCore.importDryRunOutcome(result, "/s", commandCore.IMPORT_RUN_WORDING);
    assert.equal(outcome.kind, "report");
    assert.equal("markdown" in outcome.report, false);
    assert.ok(importReportMarkdown(outcome.report).startsWith(`\`\`\`\n${stdout}\`\`\``));
    assert.deepEqual(fs.readdirSync(tmpRoot), []);
  } finally {
    cleanup();
  }
});

test("withImportReportFile: a temporary directory inside the workspace folder is never used", async () => {
  const { workspace, cleanup } = reportFileScratch();
  try {
    const lines: string[] = [];
    let seen: string | undefined = "unset";
    await commandCore.withImportReportFile(
      workspace,
      async (report) => {
        seen = report;
        return captured(0, "", "");
      },
      fs,
      { tmpRoot: workspace, log: (line) => lines.push(line) },
    );
    assert.equal(seen, undefined, "the run goes ahead without --report");
    assert.deepEqual(fs.readdirSync(workspace), [], "its directory is removed again");
    assert.match(lines.join("\n"), /lies in the workspace folder/);
  } finally {
    cleanup();
  }
});

test("withImportReportFile: no temporary directory, the run goes ahead without --report and says so", async () => {
  const { workspace, tmpRoot, cleanup } = reportFileScratch();
  try {
    const lines: string[] = [];
    let seen: string | undefined = "unset";
    await commandCore.withImportReportFile(
      workspace,
      async (report) => {
        seen = report;
        return captured(0, "", "");
      },
      fs,
      { tmpRoot: path.join(tmpRoot, "absent"), log: (line) => lines.push(line) },
    );
    assert.equal(seen, undefined);
    assert.match(lines.join("\n"), /no temporary directory for the import report/);
  } finally {
    cleanup();
  }
});

test("withImportReportFile: a file that does not open with a Markdown report's heading is no Markdown", async () => {
  // An older toolchain writes its TEXT report to any --report path, .md included:
  // the run behaves as one that wrote no file, so the tab shows the fenced stdout.
  const { workspace, tmpRoot, cleanup } = reportFileScratch();
  try {
    const run = (content: string) =>
      commandCore.withImportReportFile(
        workspace,
        async (report) => {
          assert.ok(report !== undefined);
          fs.writeFileSync(report, content, { encoding: "utf8" });
          return captured(0, content, "");
        },
        fs,
        { tmpRoot },
      );
    const text = "Component import report: S.arxml\nSWC S: created\n";
    assert.equal("reportMarkdown" in (await run(text)), false);
    assert.equal("reportMarkdown" in (await run("Requirements import: baseline v1\n")), false);
    assert.equal("reportMarkdown" in (await run("")), false);
    const requirements = "# Requirements import\\: baseline v1\n";
    assert.equal((await run(requirements)).reportMarkdown, requirements);
    assert.equal((await run(MARKDOWN_REPORT)).reportMarkdown, MARKDOWN_REPORT);
    assert.deepEqual(fs.readdirSync(tmpRoot), []);
  } finally {
    cleanup();
  }
});

test("withImportReportFile: a temporary root that is a link into the workspace folder is never used", async () => {
  // The realpath leg of liesOutside(): lexically the directory is outside the
  // workspace, but its real path is inside it.
  const { workspace, tmpRoot, cleanup } = reportFileScratch();
  try {
    const link = path.join(tmpRoot, "into-workspace");
    fs.symlinkSync(workspace, link, "dir");
    assert.equal(commandCore.liesOutside(link, workspace, fs.realpathSync), false);
    const lines: string[] = [];
    let seen: string | undefined = "unset";
    await commandCore.withImportReportFile(
      workspace,
      async (report) => {
        seen = report;
        return captured(0, "", "");
      },
      fs,
      { tmpRoot: link, log: (line) => lines.push(line) },
    );
    assert.equal(seen, undefined, "the run goes ahead without --report");
    assert.deepEqual(fs.readdirSync(workspace), [], "its directory is removed again");
    assert.match(lines.join("\n"), /lies in the workspace folder/);
  } finally {
    cleanup();
  }
});

test("withImportReportFile: a directory that cannot be removed is a log line, and the run's result stands", {
  skip: process.platform === "win32" || process.getuid?.() === 0,
}, async () => {
  // POSIX only: a read-only parent refuses the removal (Windows ignores the mode
  // bits on a directory, and root ignores them everywhere).
  const { workspace, tmpRoot, cleanup } = reportFileScratch();
  try {
    const lines: string[] = [];
    const result = await commandCore.withImportReportFile(
      workspace,
      async (report) => {
        assert.ok(report !== undefined);
        fs.writeFileSync(report, MARKDOWN_REPORT, { encoding: "utf8" });
        fs.chmodSync(tmpRoot, 0o500);
        return captured(0, "", "");
      },
      fs,
      { tmpRoot, log: (line) => lines.push(line) },
    );
    assert.equal(result.reportMarkdown, MARKDOWN_REPORT);
    assert.match(
      lines.join("\n"),
      /the import report's temporary directory could not be removed \(/,
    );
  } finally {
    fs.chmodSync(tmpRoot, 0o700);
    cleanup();
  }
});

test("the Markdown headings are the CLI's, and the component and Trace Apply ones are the tab's", () => {
  assert.deepEqual(commandCore.IMPORT_MARKDOWN_HEADINGS, [
    "# Component import report\\: ",
    "# Requirements import\\: ",
    "# Trace Apply Report — ",
  ]);
  assert.ok(commandCore.IMPORT_MARKDOWN_HEADINGS.includes(commandCore.COMPONENT_MARKDOWN_HEADING));
  assert.ok(
    commandCore.IMPORT_MARKDOWN_HEADINGS.includes(commandCore.TRACE_APPLY_MARKDOWN_HEADING),
  );
});

test("escapeMarkdown escapes an ampersand, so an entity-like run is not decoded", () => {
  assert.equal(commandCore.escapeMarkdown("A &amp; B"), "A \\&amp; B");
  assert.equal(commandCore.escapeMarkdown("a_b"), "a\\_b");
});

test("liesOutside: the folder itself and anything below it are inside; a sibling is outside", () => {
  const folder = path.resolve("ws");
  assert.equal(commandCore.liesOutside(folder, folder, fs.realpathSync), false);
  assert.equal(
    commandCore.liesOutside(path.join(folder, "a", "b.md"), folder, fs.realpathSync),
    false,
  );
  assert.equal(commandCore.liesOutside(path.resolve("ws2", "b.md"), folder, fs.realpathSync), true);
  assert.equal(commandCore.liesOutside(path.resolve("b.md"), folder, fs.realpathSync), true);
});

test("liesOutside: a child whose name starts with `..` is inside; the parent itself is outside", () => {
  const folder = path.resolve("project");
  for (const child of ["..tmp", path.join("..tmp", "r.md"), path.join("...", "r.md"), "..r.md"]) {
    assert.equal(
      commandCore.liesOutside(path.join(folder, child), folder, fs.realpathSync),
      false,
      child,
    );
  }
  assert.equal(commandCore.liesOutside(path.dirname(folder), folder, fs.realpathSync), true);
  assert.equal(
    commandCore.liesOutside(path.resolve("..tmp", "r.md"), folder, fs.realpathSync),
    true,
  );
});

test("the outcomes carry the CLI's Markdown report only for a run that exited 0", () => {
  const withFile = (exitCode: number | null, stdout: string, stderr: string) => ({
    ...captured(exitCode, stdout, stderr),
    reportMarkdown: MARKDOWN_REPORT,
  });
  const dry = commandCore.componentDryRunOutcome(withFile(0, "SWC S: created\n", ""), "/s", false);
  assert.equal(dry.kind, "report");
  assert.equal(dry.report.markdown, MARKDOWN_REPORT);
  assert.equal(
    commandCore.importDryRunOutcome(
      withFile(0, "Summary: x\n", ""),
      "/s",
      commandCore.IMPORT_RUN_WORDING,
    ).report.markdown,
    MARKDOWN_REPORT,
  );
  assert.equal(
    commandCore.importAppliedOutcome(withFile(0, "", ""), "/s", commandCore.IMPORT_RUN_WORDING)
      .report.markdown,
    MARKDOWN_REPORT,
  );
  for (const outcome of [
    commandCore.importDryRunOutcome(
      withFile(1, "", "Error: x\n"),
      "/s",
      commandCore.IMPORT_RUN_WORDING,
    ),
    commandCore.componentDryRunOutcome(withFile(3, "", DIVERGES_STDERR), "/s", false),
    commandCore.importAppliedOutcome(withFile(null, "", ""), "/s", commandCore.IMPORT_RUN_WORDING),
  ]) {
    assert.equal("markdown" in outcome.report, false);
  }
});

test("clientTableUnreadableMessage: says the table could not be read and that nothing was written", () => {
  const message = commandCore.clientTableUnreadableMessage(new Error("it is not JSON"));
  assert.match(message, /the bundled client table could not be read \(it is not JSON\)/);
  assert.match(message, /nothing was written/);
  assert.doesNotMatch(message, /while writing project files/);
  assert.equal(message.includes("\n"), false);
});
