// The values the extension shares with `swcraft_tools` and the repository scripts, held to the
// parity vectors by behaviour.
//
// `src/fixtures/parity/tools.json` holds each value as the Python side computes it
// (`packages/tools/tests/test_extension_parity_vector.py` holds it equal and writes it under
// `--regenerate-fixtures`), and `src/fixtures/parity/scripts.json` the scripts'
// (`scripts/tests/test_scripts_parity_vector.py` holds it equal; `scripts/scripts_parity_vector.py` writes it).
// These tests run the extension's own constants and parsers against them, so a value changed on
// one side alone fails once the vector is regenerated. No test here reads a Python file.
//
// What it does not reach: the vector proves both languages agree on the values it holds, not that
// either is right; a listing key the extension reads through a computed property is invisible to
// the structural read, as it was to a text search.

import assert from "node:assert/strict";
import * as path from "node:path";
import { test } from "node:test";
import * as ts from "typescript";

import {
  type CapturedRun,
  COMPONENT_MARKDOWN_HEADING,
  EXPERIMENT_KINDS,
  IMPORT_INCOMPLETE_LINE,
  IMPORT_REPORT_FAILED_LINE,
  IMPORT_RUN_WORDING,
  importAppliedOutcome,
  KEPT,
  LINKS_APPLY_MARKDOWN_HEADING,
  LISTING_SCHEMA_VERSION,
  NOT_IMPORTED,
  NOT_SET,
  PLAN_MOVED_EXIT,
  parseListJson,
  QUESTIONS_OPEN_EXIT,
  REMOVES,
  REQUIREMENT,
  SUMMARY_SCHEMA_VERSION,
  SURVEY_SCHEMA_VERSION,
  UPDATE_RESOLVES_EXIT,
  VIEW_ID_PATTERN,
} from "./commandCore";
import { helpTopicForRun, PIN_REFUSAL_PREFIX } from "./helpLinks";
import { tabReportMarkdown } from "./importTabCore";
import { COMPONENT_REPORT_HEADER, MODEL_REPORT_HEADER, reportKind } from "./linkCore";
import { definitionTarget, type Reader, resolveElement } from "./navigationCore";
import * as project from "./project";
import { parityVector, readSource, shippedReferences, type ToolsVector } from "./testSupport";
import { archivePlatformToken, CMD_REPARSED_CHARACTERS } from "./toolchainInstall";

/** The scripts vector. */
interface ScriptsVector {
  workstation: {
    platformTokens: Record<string, string>;
    returnedTokens: string[];
    cmdReparsedCharacters: string;
  };
}

function toolsVector(): ToolsVector {
  return parityVector("tools.json") as ToolsVector;
}

/**
 * Every key the listing document carries, at both levels. Held equal to the vector's, so a key
 * added in Python fails here until it is listed and either read or declared unread.
 */
const KNOWN_LISTING_KEYS = ["elements", "identityField", "layers", "schemaVersion"];

function parsed(file: string): ts.SourceFile {
  return ts.createSourceFile(file, readSource(file), ts.ScriptTarget.Latest, true);
}

/** Every property name *file*'s code reads: `.key`, `?.key` and `["key"]`; comments are not code. */
function propertyNamesRead(file: ts.SourceFile): Set<string> {
  const names = new Set<string>();
  const visit = (node: ts.Node): void => {
    if (ts.isPropertyAccessExpression(node)) {
      names.add(node.name.text);
    } else if (
      ts.isElementAccessExpression(node) &&
      ts.isStringLiteralLike(node.argumentExpression)
    ) {
      names.add(node.argumentExpression.text);
    }
    ts.forEachChild(node, visit);
  };
  visit(file);
  return names;
}

/** The keys read from the parsed document while *run* parses *document*'s JSON text. */
function keysReadWhileParsing(document: unknown, run: (text: string) => void): Set<string> {
  const read = new Set<string>();
  const wrap = (value: unknown): unknown =>
    typeof value !== "object" || value === null
      ? value
      : new Proxy(value, {
          get(target, key, receiver) {
            if (typeof key === "string") {
              read.add(key);
            }
            return wrap(Reflect.get(target, key, receiver));
          },
        });
  const text = JSON.stringify(document);
  const realParse = JSON.parse;
  JSON.parse = ((source: string) => wrap(realParse(source))) as typeof JSON.parse;
  try {
    run(text);
  } finally {
    JSON.parse = realParse;
  }
  return read;
}

const byLayer = (listings: { layer: string; elements: string[] }[]) =>
  [...listings].sort((a, b) => a.layer.localeCompare(b.layer));

test("the listing: the extension reads the schema version and the document swcraft list writes", () => {
  const { listing } = toolsVector();
  assert.equal(LISTING_SCHEMA_VERSION, listing.schemaVersion);
  assert.deepEqual(byLayer(parseListJson(JSON.stringify(listing.document))), [
    { layer: "requirements", elements: [] },
    { layer: "swc", elements: ["A", "B"] },
  ]);
});

test("the listing: every key the document carries is known, and every known key is read or declared unread", () => {
  const { listing } = toolsVector();
  assert.deepEqual([...listing.documentKeys].sort(), KNOWN_LISTING_KEYS);
  const unread = Object.keys(listing.unreadByTheExtension);
  assert.ok(
    unread.every((key) => KNOWN_LISTING_KEYS.includes(key)),
    "an unread key the document does not carry",
  );
  const read = propertyNamesRead(parsed("src/commandCore.ts"));
  for (const key of KNOWN_LISTING_KEYS) {
    assert.equal(
      read.has(key),
      !unread.includes(key),
      unread.includes(key)
        ? `commandCore.ts reads ${key}, declared unread: remove the exemption`
        : `commandCore.ts reads no ${key}, which swcraft list --format json emits`,
    );
  }
});

test("the listing: a key declared unread is never read, and the document parses without it", () => {
  const { listing } = toolsVector();
  const unread = Object.keys(listing.unreadByTheExtension);
  const stripped = structuredClone(listing.document);
  for (const entry of Object.values(stripped.layers)) {
    for (const key of unread) {
      delete entry[key];
    }
  }
  assert.deepEqual(
    byLayer(parseListJson(JSON.stringify(stripped))),
    byLayer(parseListJson(JSON.stringify(listing.document))),
  );
  const read = keysReadWhileParsing(listing.document, (text) => parseListJson(text));
  assert.ok(read.has("layers") && read.has("elements"), "the recorder saw the parser's reads");
  assert.deepEqual(
    unread.filter((key) => read.has(key)),
    [],
  );
});

test("project.ts's output names are the loader's", () => {
  const python = toolsVector().project;
  assert.equal(project.DEFAULT_NEEDS_OUTPUT, python.needsDefault);
  assert.equal(project.AUDIT_LOG_FILE, python.auditLogFile);
  assert.equal(project.BUILD_REPORT_FILE, python.buildReportFile);
  assert.equal(project.TRACE_PAGE_FILE, python.tracePageFile);
  assert.equal(project.DIAGRAM_REPORT_FILE, python.diagramReportFile);
  assert.deepEqual(project.DIAGRAM_FILE_SUFFIXES, python.diagramFileSuffixes);
  assert.deepEqual(project.REPORT_DIRECTORIES, python.reportDirectories);
  assert.deepEqual(project.NAMED_OUTPUT_DIRECTORIES, python.namedOutputDirectories);
});

/** Every token of *text*, trivia included, so their texts join back to the whole file. */
function tokenTexts(text: string): string[] {
  const scanner = ts.createScanner(
    ts.ScriptTarget.Latest,
    false,
    ts.LanguageVariant.Standard,
    text,
  );
  const tokens: string[] = [];
  while (scanner.scan() !== ts.SyntaxKind.EndOfFileToken) {
    tokens.push(scanner.getTokenText());
  }
  return tokens;
}

test("project.ts names no RST_FILE_REFUSAL, in code, a string or a comment", () => {
  const text = readSource("src/project.ts");
  const tokens = tokenTexts(text);
  assert.equal(tokens.join(""), text, "the scan covers the whole file");
  assert.deepEqual(
    tokens.filter((token) => token.includes("RST_FILE_REFUSAL")),
    [],
  );
});

/** The string literals of `LINKABLE_LAYERS`'s `new Set([...])` initializer in navigationCore.ts. */
function linkableLayersInitializer(): string[] {
  let initializer: ts.Expression | undefined;
  const visit = (node: ts.Node): void => {
    if (
      ts.isVariableDeclaration(node) &&
      ts.isIdentifier(node.name) &&
      node.name.text === "LINKABLE_LAYERS"
    ) {
      initializer = node.initializer;
    }
    ts.forEachChild(node, visit);
  };
  visit(parsed("src/navigationCore.ts"));
  assert.ok(
    initializer !== undefined &&
      ts.isNewExpression(initializer) &&
      ts.isIdentifier(initializer.expression) &&
      initializer.expression.text === "Set" &&
      initializer.arguments?.length === 1,
    "LINKABLE_LAYERS is a new Set(...) of one argument",
  );
  const [list] = initializer.arguments;
  assert.ok(ts.isArrayLiteralExpression(list), "LINKABLE_LAYERS's argument is an array literal");
  return list.elements.map((element) => {
    assert.ok(ts.isStringLiteral(element), `not a string literal: ${element.getText()}`);
    return element.text;
  });
}

test("LINKABLE_LAYERS is written as distinct string literals, the leaf's layers", () => {
  const layers = linkableLayersInitializer();
  assert.equal(new Set(layers).size, layers.length, `an entry written twice: ${layers}`);
  assert.deepEqual([...layers].sort(), toolsVector().trace.linkableLayers);
});

test("an element-form derived_from member resolves exactly at the leaf's linkable layers", () => {
  const linkable = new Set(toolsVector().trace.linkableLayers);
  const refs = shippedReferences();
  const modelRoot = path.resolve("/projects/parity/model");
  const requirement = path.join(modelRoot, "requirements", "REQ-20.yaml");
  const text = (member: string) =>
    ["id: REQ-20", "version: 1", "derived_from:", `  - ${member}`, ""].join("\n");
  assert.ok(refs.layers.size > 0);
  for (const facts of refs.layers.values()) {
    const directory = path.join(
      modelRoot,
      ...facts.directory.split("/"),
      ...(facts.nesting === "flat" ? [] : ["group"]),
    );
    const file = path.join(directory, `Target${facts.fileSuffix}`);
    const reader: Reader = {
      readText: (candidate) =>
        candidate === file ? `${facts.identityField}: Target\n` : undefined,
      listDir: (candidate) => {
        if (candidate === directory) {
          return [path.basename(file)];
        }
        return candidate === path.dirname(directory) && facts.nesting !== "flat"
          ? ["group"]
          : undefined;
      },
    };
    assert.ok(
      resolveElement(facts, "Target", modelRoot, reader),
      `${facts.name}: the fixture element resolves as an element of its layer`,
    );
    const found = definitionTarget(
      refs,
      text(`${facts.token}:Target`),
      "requirements",
      3,
      requirement,
      modelRoot,
      reader,
    );
    assert.equal(
      found?.targetLayer,
      linkable.has(facts.name) ? facts.name : undefined,
      `${facts.token}:Target`,
    );
  }
});

test("the tab drops the links' Apply heading off the report the CLI writes", () => {
  for (const report of toolsVector().traceApply.reports) {
    assert.ok(report.startsWith(`${LINKS_APPLY_MARKDOWN_HEADING}\n`), report.split("\n")[0]);
    assert.equal(
      tabReportMarkdown(report),
      report.slice(report.indexOf("\n") + 1).replace(/^\n+/, ""),
    );
  }
});

test("UPDATE_RESOLVES_EXIT is the CLI's exit for the refusal --update resolves", () => {
  assert.equal(UPDATE_RESOLVES_EXIT, toolsVector().cli.updateResolvesExit);
});

test("QUESTIONS_OPEN_EXIT and PLAN_MOVED_EXIT are the requirements import's exits for questions open and a moved plan", () => {
  assert.equal(QUESTIONS_OPEN_EXIT, toolsVector().cli.questionsOpenExit);
  assert.equal(PLAN_MOVED_EXIT, toolsVector().cli.planMovedExit);
});

test("the requirements form reads the CLI's document versions and posts its answer words", () => {
  const form = toolsVector().cli.requirementsForm;
  assert.equal(SURVEY_SCHEMA_VERSION, form.surveySchemaVersion);
  assert.equal(SUMMARY_SCHEMA_VERSION, form.summarySchemaVersion);
  assert.deepEqual([REQUIREMENT, NOT_IMPORTED], form.typeAnswers);
  assert.deepEqual([KEPT, REMOVES], form.statusAnswers);
  assert.equal(NOT_SET, form.notSet);
});

test("VIEW_ID_PATTERN is the generator's VIEW_ID_RE, and judges each sample id as it does", () => {
  const { viewIdPattern, viewIds } = toolsVector().diagrams;
  assert.equal(VIEW_ID_PATTERN.source, `^${viewIdPattern}$`);
  assert.ok(viewIds.some(([, valid]) => valid) && viewIds.some(([, valid]) => !valid));
  for (const [id, valid] of viewIds) {
    assert.equal(VIEW_ID_PATTERN.test(id), valid, JSON.stringify(id));
  }
});

test("importAppliedOutcome: an import applied before its report failed says so, for either import", () => {
  const failures = toolsVector().cli.importReportFailures;
  // Both imports, both failures, applied and dry: the eight runs the vector records.
  assert.equal(
    new Set(failures.map((run) => `${run.command}/${run.failure}/${run.dryRun}`)).size,
    8,
  );
  assert.ok(failures.some((run) => run.applied));
  assert.equal(
    IMPORT_REPORT_FAILED_LINE,
    "The import was applied, but its report could not be shown. Check what it changed with Change Report or git status.",
  );
  const executable = "/opt/swcraft/bin/swcraft";
  const run = (stderr: string): CapturedRun => ({
    exitCode: 1,
    stdout: "",
    stderr,
    spawnFailed: false,
  });
  for (const failure of failures) {
    // The vector cuts each line at its platform-specific reason; the CLI writes it after ` (`.
    for (const stderr of [`${failure.stderr}\n`, `${failure.stderr} (denied).\r\n`]) {
      const outcome = importAppliedOutcome(run(stderr), executable, IMPORT_RUN_WORDING);
      assert.equal(outcome.kind, "failed", "no Check Model button");
      assert.deepEqual(
        outcome.report.notes,
        [failure.applied ? IMPORT_REPORT_FAILED_LINE : IMPORT_INCOMPLETE_LINE],
        JSON.stringify(failure),
      );
      assert.equal(outcome.report.cliText, stderr);
    }
  }
  // A line after another counts; the sentence not at a line's start, or another error, does not.
  assert.deepEqual(
    importAppliedOutcome(
      run(
        "Warning: a line first\nError: the import was applied, but its report could not be rendered (x).\n",
      ),
      executable,
      IMPORT_RUN_WORDING,
    ).report.notes,
    [IMPORT_REPORT_FAILED_LINE],
  );
  for (const stderr of [
    "Error: requirement R1: the import was applied? no\n",
    "Error: component import aborted with nothing written: …\n",
  ]) {
    assert.deepEqual(
      importAppliedOutcome(run(stderr), executable, IMPORT_RUN_WORDING).report.notes,
      [IMPORT_INCOMPLETE_LINE],
    );
  }
});

test("the experiment kinds are exactly the kind choices the CLI accepts", () => {
  assert.deepEqual(
    Object.keys(EXPERIMENT_KINDS).sort(),
    [...toolsVector().cli.experimentKinds].sort(),
  );
});

test("PIN_REFUSAL_PREFIX opens the CLI's pin refusal, and the refusal's run offers the pin topic", () => {
  const refusal = toolsVector().cli.pinRefusal;
  assert.ok(refusal.startsWith(`${PIN_REFUSAL_PREFIX} 0.0.0`), refusal);
  assert.equal(helpTopicForRun({ exitCode: 1, stderr: `${refusal}\n`, spawnFailed: false }), "pin");
});

test("the two report headers are the first line each --report renderer writes", () => {
  const { reports } = toolsVector();
  assert.equal(reports.modelImportFirstLine, `${MODEL_REPORT_HEADER}<tmp>/model.arxml`);
  assert.equal(reportKind(reports.modelImportFirstLine), "model");
  assert.equal(reports.componentImportFirstLine, `${COMPONENT_REPORT_HEADER}<tmp>/model.arxml`);
  assert.equal(reportKind(reports.componentImportFirstLine), "component");
  const markdown = reports.componentImportMarkdownFirstLine;
  assert.ok(markdown.startsWith(COMPONENT_MARKDOWN_HEADING), markdown);
  assert.equal(
    tabReportMarkdown(markdown),
    `# ${markdown.slice(COMPONENT_MARKDOWN_HEADING.length)}`,
  );
});

function scriptsVector(): ScriptsVector {
  return parityVector("scripts.json") as ScriptsVector;
}

test("archivePlatformToken answers exactly the tokens artifact_base.py's workstation_platform_token returns", () => {
  const { platformTokens, returnedTokens } = scriptsVector().workstation;
  const ours = [
    archivePlatformToken("win32", "x64"),
    archivePlatformToken("linux", "x64"),
    archivePlatformToken("darwin", "arm64"),
  ].sort();
  assert.deepEqual(ours, returnedTokens);
  assert.equal(archivePlatformToken("win32", "x64"), platformTokens["win-amd64"]);
  assert.equal(archivePlatformToken("linux", "x64"), platformTokens["linux-x86_64"]);
  assert.equal(archivePlatformToken("darwin", "arm64"), platformTokens["macosx-11.0-arm64"]);
});

test("the characters refused are install.py's own CMD_REPARSED_CHARACTERS", () => {
  assert.deepEqual(
    [...CMD_REPARSED_CHARACTERS].sort(),
    [...scriptsVector().workstation.cmdReparsedCharacters].sort(),
  );
});
