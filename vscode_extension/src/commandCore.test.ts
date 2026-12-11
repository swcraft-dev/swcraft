import assert from "node:assert/strict";
import { type ChildProcess, spawn } from "node:child_process";
import { getEventListeners, once } from "node:events";
import * as fs from "node:fs";
import * as os from "node:os";
import * as path from "node:path";
import { test } from "node:test";
import * as commandCore from "./commandCore";
import {
  buildBuildSteps,
  buildCliArgv,
  buildExportComponentArgv,
  buildGenerateDiagramsArgv,
  buildImpactJsonArgv,
  buildImpactTreeArgv,
  buildInitArgv,
  buildListArgv,
  buildPreflightArgv,
  type CliCommandKind,
  COMMAND_IDS,
  captureChild,
  currentPlatform,
  decideCliUnavailablePrompt,
  decideExportComponentPrompt,
  diagramsArgument,
  EXPORT_COMPONENT_PROMPT_TEXT,
  elementsInLayer,
  type LayerListing,
  LISTING_SCHEMA_VERSION,
  METRICS_SINCE_SETTING,
  mapExitCodeToOutcome,
  mapPreflightResult,
  metricsArgv,
  metricsSinceRefusal,
  outcomeMessage,
  PROBLEMS_PANEL_DETAILS,
  parseListJson,
  planOnboardingSteps,
  preflightNotFoundMessage,
  resolveManifest,
  resourceReportJsonArgv,
  SPAWNING_COMMAND_LABELS,
  validateSwcNameInput,
} from "./commandCore";
import { readSource } from "./testSupport";
import { TREE_COMMAND_DEFINITIONS } from "./treeView";

function mkWorkspace(): string {
  return fs.mkdtempSync(path.join(os.tmpdir(), "swcraft-vscode-commandCore-test-"));
}

function cleanup(dir: string): void {
  fs.rmSync(dir, { recursive: true, force: true });
}

// --- buildCliArgv ------------------------------------------------------
//
// argv is what follows the resolved `swcraft` executable: no `-m`, no module name and no
// interpreter. `toolchain.ts` resolves the executable by absolute path, so nothing here works
// around a PATH lookup.
//
// `validate` and `generate-c4` are not `CliCommandKind`s: `swcraft validate` is Build's last step,
// `swcraft generate diagrams` is Build's fourth and Diagrams' first, and no step records a status
// of its own (see buildBuildSteps below).

test("buildCliArgv: the retired kinds have no command id and no argv shape", () => {
  // The TYPE refuses a retired kind: only a cast reaches `buildCliArgv` with one, and there the
  // TypeError (the spread of an absent subcommand list) is thrown before any argv exists, so
  // nothing can be spawned from it.
  for (const kind of ["validate", "generate-c4"]) {
    assert.equal(kind in COMMAND_IDS, false, `'${kind}' is no CLI passthrough kind any more`);
    assert.throws(() => buildCliArgv(kind as CliCommandKind, "swcraft.yaml"), TypeError);
  }
});

// --- buildCliArgv: the three read-only commands ------
//
// Each argv shape below was run on `examples/basic` before it was written here; these tests compare
// argv arrays only. They add no behaviour beyond the argv: nothing is parsed or re-rendered.

test("buildCliArgv: 'change-report' passes no revision arguments at all", () => {
  const argv = buildCliArgv("change-report", "examples/basic/swcraft.yaml");
  assert.deepEqual(argv, ["change-report", "--project", "examples/basic/swcraft.yaml"]);
  // The CLI's `change-report` subparser has two optional revision positionals defaulting to "HEAD
  // vs. the working tree", the question the panel asks; anything between the subcommand and
  // `--project` would be a revision the panel never asked the user for.
  assert.equal(argv.indexOf("--project"), argv.indexOf("change-report") + 1);
});

test("buildCliArgv: 'diff' is no CLI passthrough kind any more (Change Report replaced it)", () => {
  // The `swcraft diff` CLI command stays; the panel has no Diff item.
  assert.equal("diff" in COMMAND_IDS, false);
  assert.throws(() => buildCliArgv("diff" as CliCommandKind, "swcraft.yaml"), TypeError);
});

// `check-model` is the cheap half of `validate`: the same model checks with no ARXML written and
// therefore no AUTOSAR XSD compiled (the 5-6 s a `validate` costs on a host with a licensed
// schema). One hyphenated subcommand, like `resource-report`, and no positional.
test("buildCliArgv: 'check-model' is one hyphenated subcommand and takes no argument", () => {
  assert.deepEqual(buildCliArgv("check-model", "swcraft.yaml"), [
    "check-model",
    "--project",
    "swcraft.yaml",
  ]);
  assert.throws(
    () => buildCliArgv("check-model", "swcraft.yaml", "BrakeController"),
    /takes no positional argument/,
  );
});

test("buildCliArgv: 'resource-report' is one hyphenated subcommand and takes no argument", () => {
  assert.deepEqual(buildCliArgv("resource-report", "swcraft.yaml"), [
    "resource-report",
    "--project",
    "swcraft.yaml",
  ]);
});

// --- Architecture Metrics: the argv from swcraft.metricsSince ---------------

test("metricsArgv: an empty setting passes --since-head and no --since", () => {
  const argv = metricsArgv(buildCliArgv("metrics", "swcraft.yaml"), []);
  assert.deepEqual(argv, ["metrics", "--project", "swcraft.yaml", "--report", "--since-head"]);
  assert.equal(
    argv.some((word) => word.startsWith("--since=") || word === "--since"),
    false,
  );
});

test("metricsArgv: one revision is one --since=<rev> word, and no --since-head", () => {
  assert.deepEqual(metricsArgv(buildCliArgv("metrics", "swcraft.yaml"), ["v1.0"]), [
    "metrics",
    "--project",
    "swcraft.yaml",
    "--report",
    "--since=v1.0",
  ]);
});

test("metricsArgv: two revisions keep the setting's order, the first the base", () => {
  const argv = metricsArgv(buildCliArgv("metrics", "swcraft.yaml"), ["v1.0", "HEAD~2"]);
  assert.deepEqual(argv.slice(-3), ["--report", "--since=v1.0", "--since=HEAD~2"]);
  assert.equal(argv.includes("--since-head"), false);
});

test("metricsArgv: a revision opening with '-' stays inside its one word", () => {
  // Two words would hand argparse an option it does not know (exit 2); the joined
  // word reaches the command, whose refusal names the revision.
  const argv = metricsArgv(buildCliArgv("metrics", "swcraft.yaml"), ["-x"]);
  assert.equal(argv.at(-1), "--since=-x");
  assert.equal(argv.includes("-x"), false);
});

test("metricsSinceRefusal: a list of strings or unset runs, anything else is refused", () => {
  for (const value of [undefined, null, [], ["v1"], ["v1", "HEAD~1"]]) {
    assert.equal(metricsSinceRefusal(value), undefined, JSON.stringify(value));
  }
  for (const value of ["v1", 3, {}, [1], ["v1", null]]) {
    assert.match(
      metricsSinceRefusal(value) ?? "",
      new RegExp(`${METRICS_SINCE_SETTING.replace(".", "\\.")} must be a list of revisions`),
      JSON.stringify(value),
    );
  }
});

test("buildCliArgv: 'impact' passes the name last, after --project and a bare --", () => {
  assert.deepEqual(buildCliArgv("impact", "examples/basic/swcraft.yaml", "ExampleSWC"), [
    "impact",
    "--project",
    "examples/basic/swcraft.yaml",
    "--",
    "ExampleSWC",
  ]);
});

test("buildCliArgv: a name starting with '-' reaches the CLI as the positional, not as an option", () => {
  // argparse reads any token starting with `-` as an option, so `swcraft impact -foo --project p`
  // exits 2 ("the following arguments are required: NAME") instead of answering "element not
  // found". A leading `-` is reachable from the Impact QuickPick (`Requirement.id` is a free
  // string); `--` ends option parsing.
  const argv = buildCliArgv("impact", "swcraft.yaml", "-foo");
  assert.deepEqual(argv.slice(-2), ["--", "-foo"]);
  assert.ok(
    argv.indexOf("--") > argv.indexOf("--project"),
    "the separator must come after every option this argv carries",
  );
});

test("buildCliArgv: the kinds with no positional carry no -- separator", () => {
  for (const kind of [
    "change-report",
    "check-model",
    "metrics",
    "resource-report",
  ] as CliCommandKind[]) {
    assert.equal(
      buildCliArgv(kind, "swcraft.yaml").includes("--"),
      false,
      `${kind} must not carry an empty argument separator`,
    );
  }
});

test("buildCliArgv: 'impact' trims surrounding whitespace from the name", () => {
  assert.deepEqual(
    buildCliArgv("impact", "swcraft.yaml", "  ISpeed \n"),
    buildCliArgv("impact", "swcraft.yaml", "ISpeed"),
  );
});

test("buildCliArgv: 'impact' without a name throws rather than spawning a nameless run", () => {
  assert.throws(() => buildCliArgv("impact", "swcraft.yaml"), /needs an element name/);
  assert.throws(() => buildCliArgv("impact", "swcraft.yaml", "   "), /needs an element name/);
});

test("buildCliArgv: a positional handed to a kind that takes none throws, never dropped silently", () => {
  for (const kind of [
    "change-report",
    "check-model",
    "metrics",
    "resource-report",
  ] as CliCommandKind[]) {
    assert.throws(
      () => buildCliArgv(kind, "swcraft.yaml", "HEAD~1"),
      /takes no positional argument/,
      `${kind} must refuse a positional argument`,
    );
  }
});

// --- COMMAND_IDS -----------------------------------------------------------
//
// The kinds whose panel item is one spawn, each with its own command id, so no run is recorded
// against another kind's tree item.

test("COMMAND_IDS: every CLI kind maps to its own VS Code command id", () => {
  assert.deepEqual(COMMAND_IDS, {
    "change-report": "swcraft.changeReport",
    "check-model": "swcraft.checkModel",
    impact: "swcraft.impact",
    metrics: "swcraft.metrics",
    "resource-report": "swcraft.resourceReport",
  });
});

test("COMMAND_IDS: the ids are distinct and every kind buildCliArgv accepts has one", () => {
  const ids = Object.values(COMMAND_IDS);
  assert.equal(new Set(ids).size, ids.length, `command ids must be unique: ${ids}`);
  for (const kind of Object.keys(COMMAND_IDS) as CliCommandKind[]) {
    // A kind with no argv shape would throw here rather than produce one.
    const argv = kind === "impact" ? buildCliArgv(kind, "p", "N") : buildCliArgv(kind, "p");
    assert.ok(argv.length > 0, `${kind} must have an argv shape`);
  }
});

// --- buildExportComponentArgv --------------------------
//
// `swcraft generate arxml --component <name>` omits `--output`: the CLI (cli/build_commands.py's
// cmd_generate) computes the default `<dist_root>/components/<name>.arxml` (`<name>~N.arxml` for a
// case-only twin) from the manifest, so the extension never has to know the dist_root.

test("buildExportComponentArgv: produces 'swcraft generate arxml --component=<name> --project <manifest>'", () => {
  assert.deepEqual(buildExportComponentArgv("swcraft.yaml", "SpeedSensor"), [
    "generate",
    "arxml",
    "--component=SpeedSensor",
    "--project",
    "swcraft.yaml",
  ]);
});

test("buildExportComponentArgv: trims surrounding whitespace from the SWC name", () => {
  const argv = buildExportComponentArgv("swcraft.yaml", "  SpeedSensor  ");
  assert.equal(argv[argv.length - 3], "--component=SpeedSensor");
});

// A leading `-` is unreachable from the QuickPick (AUTOSAR identifiers) but reachable from the
// free-text fallback, whose only validator is non-emptiness. As two argv entries argparse reads
// the value as an option and exits 2; the `=` form carries it through to the CLI's own "SWC not
// found".
test("buildExportComponentArgv: a name starting with '-' stays one token", () => {
  const argv = buildExportComponentArgv("swcraft.yaml", "-foo");
  assert.ok(argv.includes("--component=-foo"));
  assert.ok(!argv.includes("--component"));
});

// --- buildListArgv ---------------------------------------------------------

test("buildListArgv: no layer lists every layer as JSON", () => {
  assert.deepEqual(buildListArgv("swcraft.yaml"), [
    "list",
    "--project",
    "swcraft.yaml",
    "--format",
    "json",
  ]);
});

test("buildListArgv: a layer is passed as the positional, before --project", () => {
  assert.deepEqual(buildListArgv("examples/basic/swcraft.yaml", "swc"), [
    "list",
    "swc",
    "--project",
    "examples/basic/swcraft.yaml",
    "--format",
    "json",
  ]);
});

// --- buildImpactJsonArgv (Find All References) -------------------

test("buildImpactJsonArgv: impact as JSON, one level deep, the name after --", () => {
  assert.deepEqual(buildImpactJsonArgv("swcraft.yaml", "IExample"), [
    "impact",
    "--project",
    "swcraft.yaml",
    "--format",
    "json",
    "--depth",
    "1",
    "--",
    "IExample",
  ]);
  // A name that starts with `-` stays a name: it follows the `--`.
  assert.deepEqual(buildImpactJsonArgv("swcraft.yaml", "-x").slice(-2), ["--", "-x"]);
});

// --- buildImpactTreeArgv (the Impact view) -------------------

test("buildImpactTreeArgv: impact as JSON, the whole walk (no --depth), the name after --", () => {
  assert.deepEqual(buildImpactTreeArgv("swcraft.yaml", "IExample"), [
    "impact",
    "--project",
    "swcraft.yaml",
    "--format",
    "json",
    "--",
    "IExample",
  ]);
  assert.ok(!buildImpactTreeArgv("swcraft.yaml", "IExample").includes("--depth"));
  assert.deepEqual(buildImpactTreeArgv("swcraft.yaml", "-x").slice(-2), ["--", "-x"]);
});

test("buildImpactJsonArgv keeps its --depth 1: Find All References still asks one level", () => {
  const argv = buildImpactJsonArgv("swcraft.yaml", "IExample");
  assert.deepEqual(argv.slice(argv.indexOf("--depth"), argv.indexOf("--depth") + 2), [
    "--depth",
    "1",
  ]);
});

// --- No interpreter is left in any argv, and none is left in any spawn -------

test("no argv builder emits an interpreter token: the first word is a swcraft subcommand", () => {
  // The extension spawns the installed `swcraft`, never a Python interpreter, so an interpreter
  // token anywhere in an argv would reach the CLI's argparse as a subcommand and be refused there,
  // with a message naming neither this rule nor this file.
  const argvs: Record<string, string[]> = {
    ...Object.fromEntries(
      buildBuildSteps("swcraft.yaml").map((step) => [`build: ${step.label}`, [...step.argv]]),
    ),
    "check-model": buildCliArgv("check-model", "swcraft.yaml"),
    "generate diagrams (Diagrams)": buildGenerateDiagramsArgv("swcraft.yaml"),
    impact: buildCliArgv("impact", "swcraft.yaml", "ISpeed"),
    "impact --format json (Find All References)": buildImpactJsonArgv("swcraft.yaml", "ISpeed"),
    "impact --format json (the Impact view)": buildImpactTreeArgv("swcraft.yaml", "ISpeed"),
    "generate arxml --component": buildExportComponentArgv("swcraft.yaml", "SpeedSensor"),
    list: buildListArgv("swcraft.yaml"),
    "list swc": buildListArgv("swcraft.yaml", "swc"),
    init: buildInitArgv("/some/target"),
    "--help": buildPreflightArgv(),
  };
  for (const [label, argv] of Object.entries(argvs)) {
    for (const token of ["-m", "-c", "swcraft_tools.cli", "swcraft_mcp"]) {
      assert.ok(
        !argv.includes(token),
        `${label}'s argv still carries the interpreter token ${token}`,
      );
    }
    assert.ok(
      argv[0] !== undefined && !argv[0].startsWith("-") === (label !== "--help"),
      `${label}'s argv must start with what the CLI's parser reads first`,
    );
  }
});

// --- parseListJson ---------------------------------------------------------
//
// The well-formed fixture below is the *verbatim* stdout of
//   .venv/bin/python -m swcraft_tools.cli list swc \
//       --project examples/basic/swcraft.yaml --format json
// so the parser is tested against the contract it consumes, not its author's assumptions.

const REAL_LIST_STDOUT = `{
  "schemaVersion": 1,
  "layers": {
    "swc": {
      "identityField": "name",
      "elements": [
        "ExampleConsumerSWC",
        "ExampleSWC"
      ]
    }
  }
}
`;

test("parseListJson: reads the real CLI output for examples/basic's swc layer", () => {
  assert.deepEqual(parseListJson(REAL_LIST_STDOUT), [
    { layer: "swc", elements: ["ExampleConsumerSWC", "ExampleSWC"] },
  ]);
});

test("parseListJson: keeps the document's layer order and each layer's element order", () => {
  const stdout = JSON.stringify({
    schemaVersion: LISTING_SCHEMA_VERSION,
    layers: {
      swc: { identityField: "name", elements: ["Zulu", "Alpha"] },
      interfaces: { identityField: "name", elements: ["ISpeed"] },
    },
  });
  assert.deepEqual(parseListJson(stdout), [
    { layer: "swc", elements: ["Zulu", "Alpha"] },
    { layer: "interfaces", elements: ["ISpeed"] },
  ]);
});

test("parseListJson: an empty element list is a valid answer, not an error", () => {
  const stdout = JSON.stringify({
    schemaVersion: LISTING_SCHEMA_VERSION,
    layers: { swc: { identityField: "name", elements: [] } },
  });
  assert.deepEqual(parseListJson(stdout), [{ layer: "swc", elements: [] }]);
});

test("parseListJson: an unknown schemaVersion is refused, and the message names the version it got", () => {
  const stdout = JSON.stringify({ schemaVersion: 7, layers: {} });
  assert.throws(
    () => parseListJson(stdout),
    (error: Error) => {
      assert.match(error.message, /schemaVersion/);
      assert.match(error.message, /\b7\b/);
      assert.match(error.message, new RegExp(String(LISTING_SCHEMA_VERSION)));
      return true;
    },
  );
});

test("parseListJson: a missing schemaVersion is refused the same way", () => {
  assert.throws(() => parseListJson(JSON.stringify({ layers: {} })), /schemaVersion/);
});

test("parseListJson: malformed JSON throws rather than yielding an empty list", () => {
  assert.throws(() => parseListJson("not json at all"), /as JSON/);
});

test("parseListJson: an empty stdout (a CLI that printed nothing) throws", () => {
  assert.throws(() => parseListJson(""), /as JSON/);
});

test("parseListJson: a JSON document that is not an object is refused", () => {
  assert.throws(() => parseListJson("[1, 2, 3]"), /not a JSON object/);
});

test("parseListJson: a document without a `layers` object is refused", () => {
  const stdout = JSON.stringify({ schemaVersion: LISTING_SCHEMA_VERSION });
  assert.throws(() => parseListJson(stdout), /`layers` object/);
});

test("parseListJson: a layer entry whose elements are not strings is refused, naming the layer", () => {
  const stdout = JSON.stringify({
    schemaVersion: LISTING_SCHEMA_VERSION,
    layers: { swc: { identityField: "name", elements: [{ name: "ExampleSWC" }] } },
  });
  assert.throws(() => parseListJson(stdout), /layer 'swc'/);
});

// --- elementsInLayer -------------------------------------------------------

test("elementsInLayer: an absent layer directory yields an empty list, not undefined", () => {
  // The key is present with an empty list — `listing.py` distinguishes "no
  // SWCs" from "no such layer" and the extension depends on that distinction.
  const listings = parseListJson(
    JSON.stringify({
      schemaVersion: LISTING_SCHEMA_VERSION,
      layers: { swc: { identityField: "name", elements: [] } },
    }),
  );
  assert.deepEqual(elementsInLayer(listings, "swc"), []);
});

test("elementsInLayer: a structurally valid document missing the requested layer yields undefined", () => {
  const listings = parseListJson(
    JSON.stringify({
      schemaVersion: LISTING_SCHEMA_VERSION,
      layers: { interfaces: { identityField: "name", elements: ["ISpeed"] } },
    }),
  );
  assert.equal(elementsInLayer(listings, "swc"), undefined);
});

test("elementsInLayer: the requested layer's names come back in the document's order", () => {
  assert.deepEqual(elementsInLayer(parseListJson(REAL_LIST_STDOUT), "swc"), [
    "ExampleConsumerSWC",
    "ExampleSWC",
  ]);
});

// --- decideExportComponentPrompt ------------------------------------------
//
// The three-way branch the name prompt carries, kept out of the flow so a wrong branch fails
// here instead of only in a hand-opened picker; exchangeFlows.ts's `runNamePrompt()` is only the
// host's prompt calls each outcome names. `undefined` (the CLI could not answer) and `[]` (the
// CLI answered "nothing") must never take the same branch, or a project with no SWCs gets an
// empty dead-end picker instead of the message that says what to do.

function listing(layers: Record<string, string[]>): LayerListing[] {
  return Object.entries(layers).map(([layer, elements]) => ({ layer, elements }));
}

test("decideExportComponentPrompt: a populated swc layer becomes a picker of its names", () => {
  const decision = decideExportComponentPrompt(listing({ swc: ["ExampleSWC", "SpeedSensor"] }));
  assert.equal(decision.kind, "pick");
  assert.deepEqual(decision.kind === "pick" ? decision.items : [], [
    { label: "ExampleSWC" },
    { label: "SpeedSensor" },
  ]);
});

test("decideExportComponentPrompt: an empty swc layer informs rather than opening an empty picker", () => {
  const decision = decideExportComponentPrompt(listing({ swc: [] }));
  assert.equal(decision.kind, "inform");
  assert.match(
    decision.kind === "inform" ? decision.message : "",
    /no SWCs to export/,
    "the message must say what to do, not just that the list is empty",
  );
});

test("decideExportComponentPrompt: an unobtainable listing falls back to free text, silently", () => {
  const decision = decideExportComponentPrompt(undefined);
  assert.equal(decision.kind, "input");
  // `listModel()` has already written the reason to the output channel; a
  // second note here would say it twice.
  assert.equal(decision.kind === "input" ? decision.note : "unreachable", undefined);
});

test("decideExportComponentPrompt: a document with no swc key is not the same answer as an empty one", () => {
  const decision = decideExportComponentPrompt(listing({ interfaces: ["ISpeed"] }));
  assert.equal(decision.kind, "input", "no `swc` key is not a claim that the project has no SWCs");
  assert.match(decision.kind === "input" ? (decision.note ?? "") : "", /no `swc` layer/);
  assert.notEqual(
    decision.kind,
    decideExportComponentPrompt(listing({ swc: [] })).kind,
    "an absent layer and an empty layer must take different branches",
  );
});

// --- decideCliUnavailablePrompt --------------------------------------------
//
// "The CLI could not run at all" must not take the free-text branch: every answer there would
// lead to a second failure, with the cause left in an output channel nothing had shown.

test("decideCliUnavailablePrompt: a spawn failure informs and cancels rather than prompting", () => {
  const decision = decideCliUnavailablePrompt("/home/u/.proto/shims/python");
  assert.equal(
    decision.kind,
    "inform",
    "a prompt whose every answer ends in a second failure is a dead end",
  );
  assert.notEqual(
    decision.kind,
    decideExportComponentPrompt(undefined).kind,
    "a spawn failure must not take the same branch as a listing that merely failed",
  );
});

test("decideCliUnavailablePrompt: it is a warning, unlike the model-shaped inform", () => {
  // "This project has no SWCs yet" is a statement about a young project;
  // "the interpreter is not there" is something wrong.
  const unavailable = decideCliUnavailablePrompt("/p");
  assert.equal(unavailable.kind === "inform" && unavailable.severity, "warning");
  const empty = decideExportComponentPrompt(listing({ swc: [] }));
  assert.equal(empty.kind === "inform" && empty.severity, undefined);
});

test("decideCliUnavailablePrompt: the message names the executable and the surface that diagnoses it", () => {
  const decision = decideCliUnavailablePrompt("/home/u/.swcraft/current/bin/swcraft");
  const message = decision.kind === "inform" ? decision.message : "";
  assert.match(message, /\/home\/u\/\.swcraft\/current\/bin\/swcraft/);
  assert.match(message, /Check Editor Tooling/);
  // The repair for an executable that will not start is the installer, not
  // onboarding: a project that installs nothing cannot create it.
  assert.match(message, /SWCraft: Install Toolchain/);
});

// --- One resolution per command run (the QuickPick TOCTOU) ------------------

test("the name prompt declares a title, a picker placeholder and both free-text strings", () => {
  for (const text of [EXPORT_COMPONENT_PROMPT_TEXT]) {
    for (const [field, value] of Object.entries(text)) {
      assert.ok(value.trim().length > 0, `${text.title}: ${field} must not be empty`);
    }
    assert.match(text.title, /^SWCraft: /, "every prompt title names the extension");
  }
});

// --- validateSwcNameInput --------------------------------------------------
//
// The Export Component fallback's validator: when `swcraft list` cannot answer, the free-text
// prompt is what the user gets.

test("validateSwcNameInput: a non-empty name is valid (undefined = no error)", () => {
  assert.equal(validateSwcNameInput("SpeedSensor"), undefined);
});

test("validateSwcNameInput: empty input yields a user-facing error message", () => {
  const message = validateSwcNameInput("");
  assert.ok(message !== undefined);
  assert.match(message, /SWC name/);
});

test("validateSwcNameInput: whitespace-only input yields the same error as empty", () => {
  assert.equal(validateSwcNameInput("   "), validateSwcNameInput(""));
});

// --- mapExitCodeToOutcome / outcomeMessage ------------------------------

test("mapExitCodeToOutcome: exit code 0 is success", () => {
  assert.deepEqual(mapExitCodeToOutcome(0), { kind: "success" });
});

test("mapExitCodeToOutcome: non-zero exit code is failure carrying the code", () => {
  assert.deepEqual(mapExitCodeToOutcome(1), { kind: "failure", exitCode: 1 });
});

test("mapExitCodeToOutcome: null exit code (process never launched) is failure", () => {
  assert.deepEqual(mapExitCodeToOutcome(null), { kind: "failure", exitCode: null });
});

test("outcomeMessage: success has no message", () => {
  assert.equal(outcomeMessage("Check Model", { kind: "success" }), undefined);
});

test("outcomeMessage: failure includes the command label and exit code", () => {
  const message = outcomeMessage("Check Model", { kind: "failure", exitCode: 2 });
  assert.match(message ?? "", /Check Model/);
  assert.match(message ?? "", /2/);
});

test("outcomeMessage: the details default to the output channel", () => {
  const message = outcomeMessage("Diagrams", { kind: "failure", exitCode: 1 });
  assert.equal(
    message,
    "SWCraft: Diagrams failed (exit code 1). See the SWCraft output channel for details.",
  );
});

test("outcomeMessage: Check Model's failure names the Problems panel, not the channel", () => {
  // Check Model ends in Problems and reveals no channel, so its warning points
  // at the view it has just opened.
  const message =
    outcomeMessage("Check Model", { kind: "failure", exitCode: 1 }, PROBLEMS_PANEL_DETAILS) ?? "";
  assert.equal(
    message,
    "SWCraft: Check Model failed (exit code 1). See the Problems panel for details.",
  );
  assert.doesNotMatch(message, /output channel/);
});

test("outcomeMessage: null exit code renders as 'unknown'", () => {
  const message = outcomeMessage("Diagrams", { kind: "failure", exitCode: null });
  assert.match(message ?? "", /unknown/);
});

// --- the read-only commands are not the gate ---------
//
// `swcraft resource-report` ALWAYS exits 0 on a successful run, even over budget, because
// `swcraft validate` is the gate and the read-only commands are not (`cli/read_commands.py`'s
// `cmd_resource_report`). The extension warns exactly when `outcomeMessage()` returns a message,
// so a zero exit mapping to success, and success having no message, pin "no invented warning".
// Warning on "over budget" in the report's text would make the panel disagree with the CLI about
// whether the command failed.

test("mapExitCodeToOutcome: a zero exit from resource-report is success, over budget or not", () => {
  const outcome = mapExitCodeToOutcome(0);
  assert.deepEqual(outcome, { kind: "success" });
  assert.equal(
    outcomeMessage("Resource Report", outcome),
    undefined,
    "a successful resource-report must produce no warning notification — its exit code is 0 " +
      "even when the report is over budget, and the extension must not invent a failure the " +
      "CLI did not report",
  );
});

test("mapExitCodeToOutcome: only a non-zero exit from a read-only command warns", () => {
  // The CLI still fails non-zero for a project it could not read at all, and that must still warn.
  const message = outcomeMessage("Resource Report", mapExitCodeToOutcome(1));
  assert.match(message ?? "", /Resource Report/);
});

// --- resolveManifest -----------------------------------------------------

test("resolveManifest: manifest present at workspace root (success)", () => {
  const dir = mkWorkspace();
  try {
    fs.writeFileSync(path.join(dir, "swcraft.yaml"), "name: test\n");
    const result = resolveManifest(dir);
    assert.equal(result.ok, true);
    if (result.ok) {
      assert.equal(result.manifestPath, path.join(dir, "swcraft.yaml"));
      assert.equal(result.manifestRelPath, "swcraft.yaml");
    }
  } finally {
    cleanup(dir);
  }
});

test("resolveManifest: no manifest yields an error result naming swcraft.yaml", () => {
  const dir = mkWorkspace();
  try {
    const result = resolveManifest(dir);
    assert.equal(result.ok, false);
    if (!result.ok) {
      assert.match(result.message, /swcraft\.yaml/);
    }
  } finally {
    cleanup(dir);
  }
});
// --- currentPlatform -----------------------------------------------------

test("currentPlatform: 'win32' maps to 'windows'", () => {
  assert.equal(currentPlatform("win32"), "windows");
});

test("currentPlatform: any non-'win32' platform maps to 'posix'", () => {
  assert.equal(currentPlatform("darwin"), "posix");
  assert.equal(currentPlatform("linux"), "posix");
});

// --- Onboarding: buildInitArgv / buildPreflightArgv / mapPreflightResult /
//     preflightNotFoundMessage / planOnboardingSteps -----------------------

test("buildInitArgv: produces 'swcraft init <targetDir>'", () => {
  assert.deepEqual(buildInitArgv("/some/target"), ["init", "/some/target"]);
});

test("buildPreflightArgv: produces 'swcraft --help'", () => {
  assert.deepEqual(buildPreflightArgv(), ["--help"]);
});

test("mapPreflightResult: exit code 0 with no spawn failure is ok", () => {
  assert.deepEqual(mapPreflightResult(0, false), { kind: "ok" });
});

test("mapPreflightResult: non-zero exit code (the launcher ran, its venv did not) is cli-not-found", () => {
  assert.deepEqual(mapPreflightResult(1, false), { kind: "cli-not-found" });
});

test("mapPreflightResult: null exit code with no spawn failure is cli-not-found", () => {
  assert.deepEqual(mapPreflightResult(null, false), { kind: "cli-not-found" });
});

test("mapPreflightResult: spawn failure (the executable is not there) is cli-not-found regardless of exit code", () => {
  assert.deepEqual(mapPreflightResult(0, true), { kind: "cli-not-found" });
});

test("preflightNotFoundMessage: names the executable, the install command and a 'no files written' note", () => {
  const message = preflightNotFoundMessage("/Users/dev/.swcraft/current/bin/swcraft");
  assert.match(message, /SWCraft CLI not found/);
  assert.match(message, /\/Users\/dev\/\.swcraft\/current\/bin\/swcraft/);
  // The repair is the workstation installer, never a `pip install` into an interpreter the
  // extension does not resolve.
  assert.match(message, /SWCraft: Install Toolchain/);
  assert.doesNotMatch(message, /pip install/);
  assert.match(message, /no files were written/);
});

test("planOnboardingSteps: always includes the preflight argv", () => {
  const steps = planOnboardingSteps("/some/target", true);
  assert.deepEqual(steps.preflightArgv, buildPreflightArgv());
});

test("planOnboardingSteps: there is no second, interpreter-shaped preflight any more", () => {
  // The extension resolves no interpreter to ask whether `swcraft_mcp` imports, and the
  // installation delivers all three packages through one declared requirement (`swcraft-agent`),
  // so no preflight step asks it.
  const steps = planOnboardingSteps("/some/target", true) as unknown as Record<string, unknown>;
  assert.equal(steps.mcpPreflightArgv, undefined);
});

test("planOnboardingSteps: hasExistingManifest true is a no-op for init (initArgv undefined)", () => {
  const steps = planOnboardingSteps("/some/target", true);
  assert.equal(steps.initArgv, undefined);
});

test("planOnboardingSteps: hasExistingManifest false runs swcraft init against targetDir", () => {
  const steps = planOnboardingSteps("/some/target", false);
  assert.deepEqual(steps.initArgv, buildInitArgv("/some/target"));
});

// --- captureChild: the settle logic behind spawnCliCapture --

/** A real child that never exits on its own. */
function idleChild(): ChildProcess {
  return spawn(process.execPath, ["-e", "setInterval(() => {}, 1000)"]);
}

test("captureChild: a child that exits is captured once, its stdout and exit code", async () => {
  const child = spawn(process.execPath, ["-e", "process.stdout.write('out'); process.exit(3)"]);
  const controller = new AbortController();
  const result = await captureChild(child, "node", 30_000, controller.signal);
  assert.deepEqual(result, { exitCode: 3, spawnFailed: false, stdout: "out", stderr: "" });
  // Settling removed the abort listener: a later abort reaches nothing.
  assert.equal(getEventListeners(controller.signal, "abort").length, 0);
  controller.abort();
});

test("captureChild: an abort mid-run kills the child and settles exitCode null, nothing added", async () => {
  const child = idleChild();
  const controller = new AbortController();
  const pending = captureChild(child, "node", 30_000, controller.signal);
  assert.equal(getEventListeners(controller.signal, "abort").length, 1);
  controller.abort();
  const result = await pending;
  assert.deepEqual(result, { exitCode: null, spawnFailed: false, stdout: "", stderr: "" });
  assert.equal(child.killed, true, "the child was killed, not left running");
  assert.equal(getEventListeners(controller.signal, "abort").length, 0);
  if (child.exitCode === null && child.signalCode === null) {
    await once(child, "close");
  }
});

test("captureChild: a signal aborted before the call kills the child at once", async () => {
  const child = idleChild();
  const controller = new AbortController();
  controller.abort();
  const result = await captureChild(child, "node", 30_000, controller.signal);
  assert.equal(result.exitCode, null);
  assert.equal(result.spawnFailed, false);
  assert.equal(child.killed, true);
  if (child.exitCode === null && child.signalCode === null) {
    await once(child, "close");
  }
});

test("captureChild: the timeout kills the child and appends its did-not-answer line", async () => {
  const child = idleChild();
  const result = await captureChild(child, "/opt/swcraft", 50);
  assert.equal(result.exitCode, null);
  assert.equal(result.spawnFailed, false);
  assert.equal(
    result.stderr,
    "SWCraft: /opt/swcraft did not answer within 50 ms and was stopped.\n",
  );
  assert.equal(child.killed, true);
  if (child.exitCode === null && child.signalCode === null) {
    await once(child, "close");
  }
});

test("captureChild: an executable that cannot be started is spawnFailed", async () => {
  const missing = path.join(os.tmpdir(), "swcraft-no-such-executable-xyz");
  const result = await captureChild(spawn(missing, []), missing, 30_000);
  assert.equal(result.spawnFailed, true);
  assert.equal(result.exitCode, null);
  assert.match(result.stderr, /ENOENT/);
});

// --- The two commands a CodeLens runs with an argument ------

test("diagramsArgument: only a listed view id of the generator's shape is accepted", () => {
  const listing = ["index.html", "ibd-Chassis.html", "ibd-Chassis.svg", "sequence-Brake~1.html"];
  assert.equal(diagramsArgument({ view: "ibd-Chassis" }, listing), "ibd-Chassis");
  assert.equal(diagramsArgument({ view: "sequence-Brake~1" }, listing), "sequence-Brake~1");
  const refused: unknown[] = [
    undefined, // the palette
    { label: "Diagrams", command: { command: "swcraft.diagrams" } }, // the panel's TreeItem
    { view: "../x" },
    { view: "/abs/ibd-Chassis" },
    { view: "C:\\views\\ibd-Chassis" },
    { view: "ibd-Other" }, // the shape is right, the page is not listed
    { view: "ibd-chassis" }, // a case variant of a listed page
    { view: "ibd-Chassis.html" },
    { view: "ibd-Chassis~0" },
    { view: 3 },
    "ibd-Chassis",
    null,
  ];
  for (const arg of refused) {
    assert.equal(diagramsArgument(arg, listing), undefined, `${JSON.stringify(arg)} is refused`);
  }
  assert.equal(diagramsArgument({ view: "ibd-Chassis" }, undefined), undefined, "no listing");
});

test("diagramsArgument: the tab's Generate asks for its page by its shape alone", () => {
  // Generate on the missing-page refusal must regenerate that page, not show the index because the
  // page is no longer listed.
  const listing = ["index.html", "ibd-Vehicle.html"];
  assert.equal(
    diagramsArgument({ view: "ibd-Chassis" }, listing),
    undefined,
    "a lens: listed only",
  );
  assert.equal(
    diagramsArgument({ view: "ibd-Chassis" }, listing, { regenerate: true }),
    "ibd-Chassis",
  );
  assert.equal(
    diagramsArgument({ view: "ibd-Chassis" }, undefined, { regenerate: true }),
    "ibd-Chassis",
  );
  for (const arg of [undefined, { view: "../x" }, { view: "ibd-Chassis.html" }, { view: 3 }, "x"]) {
    assert.equal(
      diagramsArgument(arg, listing, { regenerate: true }),
      undefined,
      `${JSON.stringify(arg)} is refused`,
    );
  }
});

// --- Experiments: the kinds table, the argv, the report's path, the handler ---

const { EXPERIMENT_KINDS, buildExperimentArgv, experimentReportPath } = commandCore;

test("buildExperimentArgv: the kind and the project, and no --config without a file", () => {
  assert.deepEqual(buildExperimentArgv("allocation", "swcraft.yaml"), [
    "experiment",
    "allocation",
    "--project",
    "swcraft.yaml",
  ]);
  for (const blank of ["", "   ", "\t"]) {
    assert.deepEqual(
      buildExperimentArgv("allocation", "swcraft.yaml", blank),
      ["experiment", "allocation", "--project", "swcraft.yaml"],
      "an empty or whitespace-only setting is no configuration file",
    );
  }
});

test("buildExperimentArgv: a configuration file is one trimmed --config= token", () => {
  assert.deepEqual(buildExperimentArgv("allocation", "swcraft.yaml", " experiments/try.yaml "), [
    "experiment",
    "allocation",
    "--project",
    "swcraft.yaml",
    "--config=experiments/try.yaml",
  ]);
  // A value that starts with `-` stays a value: split across two tokens argparse
  // would read it as an option.
  const argv = buildExperimentArgv("allocation", "swcraft.yaml", "-odd.yaml");
  assert.equal(argv.at(-1), "--config=-odd.yaml");
  assert.equal(argv.includes("-odd.yaml"), false);
});

test("experimentReportPath: the report line of a real transcript", () => {
  const cwd = path.resolve("/work/project");
  const report = path.join(cwd, "dist", "experiments", "allocation", "report.md");
  const result = path.join(cwd, "dist", "experiments", "allocation", "result.json");
  const stdout =
    "Experiment 'allocation': no component is free to move; nothing to search.\n" +
    `Generated report: ${report}\n` +
    `Generated result: ${result}\n`;
  assert.equal(experimentReportPath(stdout, cwd), report);
});

test("experimentReportPath: CRLF line ends are trimmed", () => {
  const cwd = path.resolve("/work/project");
  const report = path.join(cwd, "dist", "experiments", "try", "report.md");
  const stdout = `summary\r\nGenerated report: ${report}\r\nGenerated result: x\r\n`;
  assert.equal(experimentReportPath(stdout, cwd), report);
});

test("experimentReportPath: with two runs' output, the last report line wins", () => {
  const cwd = path.resolve("/work/project");
  const first = path.join(cwd, "dist", "experiments", "allocation", "report.md");
  const second = path.join(cwd, "dist", "experiments", "try", "report.md");
  const stdout = `Generated report: ${first}\nGenerated report: ${second}\n`;
  assert.equal(experimentReportPath(stdout, cwd), second);
});

test("experimentReportPath: no report line is no path", () => {
  const cwd = path.resolve("/work/project");
  assert.equal(experimentReportPath("", cwd), undefined);
  assert.equal(experimentReportPath("Error: the configuration file is refused\n", cwd), undefined);
  assert.equal(experimentReportPath("Generated result: x\n", cwd), undefined);
});

test("experimentReportPath: change-report's resolved absolute line is kept as printed", () => {
  // `swcraft change-report` prints the resolved absolute path of change-report.md, because the
  // extension's spawn cwd is the workspace root and not necessarily the project directory: the cwd
  // must not move it.
  const cwd = path.resolve("/work/workspace");
  const report = path.resolve("/work/workspace/projects/brake/dist/change-report/change-report.md");
  assert.equal(experimentReportPath(`Generated report: ${report}\n`, cwd), report);
  assert.equal(
    experimentReportPath(`Generated report: ${report}\n`, path.resolve("/elsewhere")),
    report,
  );
});

test("experimentReportPath: a captured stderr holding other lines names the report", () => {
  const cwd = path.resolve("/workspace");
  const report = path.join(cwd, "dist", "resource-report", "resource-report.md");
  const stderr = [
    "Warning: this project pins another toolchain release",
    `Generated report: ${report}`,
    "Warning: something after the line",
    "",
  ].join("\n");
  assert.equal(experimentReportPath(stderr, cwd), report);
  // A run that wrote no file: the warnings alone name no report, so no tab opens.
  assert.equal(
    experimentReportPath("Warning: the resource report was not written: refused\n", cwd),
    undefined,
  );
});

test("experimentReportPath: a relative path is resolved against the working directory", () => {
  const cwd = path.resolve("/work/project");
  assert.equal(
    experimentReportPath("Generated report: reports/allocation/report.md\n", cwd),
    path.join(cwd, "reports", "allocation", "report.md"),
  );
});

test("experimentReportPath: a value holding a control character is no report line", () => {
  const cwd = path.resolve("/work/project");
  const report = path.join(cwd, "dist", "build-report.md");
  for (const character of ["\r", "\t", "\u001b", "\u0000", "\u007f", "\u0085"]) {
    assert.equal(
      experimentReportPath(`Generated report: ${report}${character}x\n`, cwd),
      undefined,
      `a ${JSON.stringify(character)} inside the value`,
    );
  }
  // A carriage return inside the line hides a second report line from a terminal.
  assert.equal(
    experimentReportPath(`Generated report: ${report}\rGenerated report: /elsewhere/x.md\n`, cwd),
    undefined,
  );
  // Non-ASCII text is no control character.
  const accented = path.join(cwd, "Bericht-\u00e9t\u00e9", "report.md");
  assert.equal(experimentReportPath(`Generated report: ${accented}\n`, cwd), accented);
});

const { reportInsideWorkspace } = commandCore;

/** A realpath over a fixed map: a listed path resolves to its target, any other to itself. */
function fakeRealpath(links: Record<string, string>): (candidate: string) => string {
  return (candidate) => {
    for (const [link, target] of Object.entries(links)) {
      if (candidate === link || candidate.startsWith(link + path.sep)) {
        return target + candidate.slice(link.length);
      }
    }
    return candidate;
  };
}

test("reportInsideWorkspace: a report inside the workspace folder is kept, resolved", () => {
  const root = path.resolve("/work/ws");
  const report = path.join(root, "projects", "brake", "dist", "build-report.md");
  assert.equal(reportInsideWorkspace(report, root, fakeRealpath({})), report);
});

test("reportInsideWorkspace: a path outside the workspace, the folder itself or a sibling sharing its prefix is refused", () => {
  const root = path.resolve("/work/ws");
  const realpath = fakeRealpath({});
  assert.equal(
    reportInsideWorkspace(path.resolve("/elsewhere/build-report.md"), root, realpath),
    undefined,
  );
  assert.equal(reportInsideWorkspace(path.join(root, "..", "x.md"), root, realpath), undefined);
  assert.equal(reportInsideWorkspace(root, root, realpath), undefined);
  assert.equal(
    reportInsideWorkspace(path.resolve("/work/ws2/build-report.md"), root, realpath),
    undefined,
  );
});

test("reportInsideWorkspace: a folder inside the workspace whose name starts with two dots is kept", () => {
  const root = path.resolve("/work/ws");
  const report = path.join(root, "..dist", "build-report.md");
  assert.equal(reportInsideWorkspace(report, root, fakeRealpath({})), report);
  const nested = path.join(root, "..", "ws", "..a", "b.md");
  assert.equal(
    reportInsideWorkspace(nested, root, fakeRealpath({})),
    path.join(root, "..a", "b.md"),
  );
});

test("reportInsideWorkspace: both sides are compared resolved, so a symlinked folder still holds its report", () => {
  // The CLI prints the resolved path; the workspace may be opened through a link (`/tmp` on macOS).
  const linked = path.resolve("/tmp/ws");
  const real = path.resolve("/private/tmp/ws");
  const printed = path.join(real, "dist", "build-report.md");
  assert.equal(reportInsideWorkspace(printed, linked, fakeRealpath({ [linked]: real })), printed);
  // A link inside the workspace pointing out of it is outside.
  const outward = path.join(real, "dist", "out");
  assert.equal(
    reportInsideWorkspace(
      path.join(outward, "build-report.md"),
      linked,
      fakeRealpath({ [linked]: real, [outward]: path.resolve("/etc") }),
    ),
    undefined,
  );
});

test("reportInsideWorkspace: a path that cannot be resolved is refused", () => {
  const root = path.resolve("/work/ws");
  const throwing = (): string => {
    throw new Error("ENOENT");
  };
  assert.equal(reportInsideWorkspace(path.join(root, "r.md"), root, throwing), undefined);
});

test("a dist_root holding a newline cannot make the preview open a file outside the workspace", () => {
  // What a CLI printing the path raw would have printed: the newline forges a second report line.
  const root = path.resolve("/work/ws");
  const stdout = `Generated report: ${path.join(root, "x")}\nGenerated report: /elsewhere/build-report.md\nValidation passed.\n`;
  const report = experimentReportPath(stdout, root);
  assert.equal(report, path.resolve("/elsewhere/build-report.md"));
  assert.equal(reportInsideWorkspace(report ?? "", root, fakeRealpath({})), undefined);
});

// --- Export Component: the exported file's path, and the open ---

const { EXPORT_OUTPUT_LINE_PREFIX, exportedArxmlPath, lastPrefixedLine } = commandCore;

test("EXPORT_OUTPUT_LINE_PREFIX is the OUTPUT line ComponentExportReport.render() prints", () => {
  assert.equal(EXPORT_OUTPUT_LINE_PREFIX, "OUTPUT ");
});

test("exportedArxmlPath: an absolute OUTPUT path of a real transcript is kept as printed", () => {
  const cwd = path.resolve("/work/workspace");
  const output = path.resolve("/work/workspace/project/dist/components/TargetSwc.arxml");
  const stdout =
    "Component export report: TargetSwc\n" +
    "STATUS ok\n" +
    `OUTPUT ${output}\n` +
    "EXPORTED 2 interface(s)\n" +
    "  - ISpeed\n";
  assert.equal(exportedArxmlPath(stdout, cwd), output);
  assert.equal(exportedArxmlPath(stdout, path.resolve("/elsewhere")), output);
});

test("exportedArxmlPath: a relative OUTPUT path is resolved against the working directory", () => {
  const cwd = path.resolve("/work/project");
  assert.equal(
    exportedArxmlPath("STATUS ok\nOUTPUT dist/components/TargetSwc.arxml\n", cwd),
    path.join(cwd, "dist", "components", "TargetSwc.arxml"),
  );
});

test("exportedArxmlPath: CRLF line ends are trimmed", () => {
  const cwd = path.resolve("/work/project");
  const output = path.join(cwd, "dist", "components", "TargetSwc.arxml");
  assert.equal(
    exportedArxmlPath(`STATUS ok\r\nOUTPUT ${output}\r\nEXPORTED 0 interface(s)\r\n`, cwd),
    output,
  );
});

test("exportedArxmlPath: no OUTPUT line, or an empty value, is no path", () => {
  const cwd = path.resolve("/work/project");
  assert.equal(exportedArxmlPath("", cwd), undefined);
  // A failed export renders no OUTPUT line (TestExportReportRenderer).
  assert.equal(exportedArxmlPath("STATUS failed\nERROR IUndeclared\n", cwd), undefined);
  assert.equal(exportedArxmlPath("OUTPUT \n", cwd), undefined);
  assert.equal(exportedArxmlPath("OUTPUT    \r\n", cwd), undefined);
  // The prefix carries its space: a bare word is not the line.
  assert.equal(exportedArxmlPath("OUTPUTS x.arxml\n", cwd), undefined);
});

test("exportedArxmlPath: with two OUTPUT lines the last wins, and an empty one does not erase it", () => {
  const cwd = path.resolve("/work/project");
  const first = path.join(cwd, "dist", "components", "A.arxml");
  const second = path.join(cwd, "dist", "components", "B.arxml");
  assert.equal(exportedArxmlPath(`OUTPUT ${first}\nOUTPUT ${second}\n`, cwd), second);
  assert.equal(exportedArxmlPath(`OUTPUT ${second}\nOUTPUT \n`, cwd), second);
});

test("exportedArxmlPath: a path with spaces and non-ASCII characters survives whole", () => {
  const cwd = path.resolve("/work/my project");
  const output = path.join(cwd, "dist", "components", "Brémse Steuerung~1.arxml");
  assert.equal(exportedArxmlPath(`STATUS ok\nOUTPUT ${output}\n`, cwd), output);
  assert.equal(
    exportedArxmlPath("OUTPUT dist/components/Brémse Steuerung.arxml\n", cwd),
    path.join(cwd, "dist", "components", "Brémse Steuerung.arxml"),
  );
});

test("lastPrefixedLine: the shared loop returns the raw value, unresolved", () => {
  assert.equal(lastPrefixedLine("x: a\r\nx:  b \nx: \n", "x: "), "b");
  assert.equal(lastPrefixedLine("y: a\n", "x: "), undefined);
});

/** The package.json the experiment tests read, typed as far as they read it. */
function experimentManifest(): {
  contributes: {
    commands: Array<{ command: string; title: string }>;
    configuration: { properties: Record<string, { scope?: string }> };
  };
} {
  return JSON.parse(readSource("package.json"));
}

test("every experiment kind's command and setting are declared, labelled and in the panel", () => {
  const manifest = experimentManifest();
  const declared = new Set(manifest.contributes.commands.map((entry) => entry.command));
  for (const [kind, entry] of Object.entries(EXPERIMENT_KINDS)) {
    assert.match(entry.commandId, /^swcraft\.[A-Za-z0-9]+$/, `${kind}: a dotless command id`);
    assert.ok(declared.has(entry.commandId), `${kind}: package.json declares ${entry.commandId}`);
    assert.equal(
      manifest.contributes.configuration.properties[entry.setting]?.scope,
      "resource",
      `${kind}: package.json declares ${entry.setting} with resource scope`,
    );
    assert.equal(SPAWNING_COMMAND_LABELS[entry.commandId], entry.label, `${kind}: run label`);
    const item = TREE_COMMAND_DEFINITIONS.find((def) => def.commandId === entry.commandId);
    assert.ok(item, `${kind}: a panel item invokes ${entry.commandId}`);
    assert.equal(item.section, "experiments", `${kind}: filed under Experiments`);
    assert.equal(item.label, entry.label, `${kind}: the panel's label is the table's`);
  }
});

test("package.json activates the extension on a URI, so a rule link wakes it", () => {
  const manifest = JSON.parse(readSource("package.json")) as { activationEvents: string[] };
  assert.ok(manifest.activationEvents.includes("onUri"));
});

test("experimentSettingRefusal: unset and a string pass, anything else is refused naming the setting", () => {
  const setting = "swcraft.experiments.allocation.config";
  for (const value of [undefined, null, "", "experiments/try.yaml"]) {
    assert.equal(commandCore.experimentSettingRefusal(setting, value), undefined, String(value));
  }
  for (const value of [123, ["a.yaml"], { path: "a.yaml" }, true]) {
    assert.equal(
      commandCore.experimentSettingRefusal(setting, value),
      `SWCraft: the setting ${setting} must be the path of a configuration file, so the experiment did not run`,
    );
  }
});

test("decodeChunks: a character split across two chunks is decoded whole", () => {
  const bytes = Buffer.from("Generated report: /p/Bericht-\u00e9t\u00e9/report.md\n", "utf8");
  const split = bytes.indexOf(0xc3) + 1;
  const chunks = [bytes.subarray(0, split), bytes.subarray(split)];
  assert.equal(chunks[0].toString("utf8").endsWith("\ufffd"), true, "a per-chunk decode breaks it");
  assert.equal(commandCore.decodeChunks(chunks), bytes.toString("utf8"));
  assert.equal(commandCore.decodeChunks([]), "");
});

// --- the Problems panel ---------------------------------------------

test("SPAWNING_COMMAND_LABELS keeps Check Model's entry: no command was added for the panel", () => {
  assert.equal(SPAWNING_COMMAND_LABELS["swcraft.checkModel"], "Check Model");
});

// --- The Resources view ---------------------------------------------

test("resourceReportJsonArgv appends --format json, and --report for a press, and never inserts", () => {
  const base = buildCliArgv("resource-report", "swcraft.yaml");
  const plain = ["resource-report", "--project", "swcraft.yaml", "--format", "json"];
  assert.deepEqual(resourceReportJsonArgv(base, { report: false }), plain);
  assert.deepEqual(resourceReportJsonArgv(base, { report: true }), [...plain, "--report"]);
  assert.deepEqual(base, ["resource-report", "--project", "swcraft.yaml"], "the base is untouched");
  assert.equal(SPAWNING_COMMAND_LABELS["swcraft.resourcesRefresh"], "Resource Report");
  assert.equal(SPAWNING_COMMAND_LABELS["swcraft.resourcesFit"], undefined);
});
