// Helpers shared by the unit tests that read the extension's own manifest,
// schemas and sources. A plain module rather than an export from a *.test.ts
// file: `node --test` registers a file's tests at import time, so importing a
// test file would run its tests a second time.
import assert from "node:assert/strict";
import * as fs from "node:fs";
import * as os from "node:os";
import * as path from "node:path";
import * as ts from "typescript";

import { BUILD_REACH, type BuildHost } from "./buildFlow";
import type {
  CheckModelHost,
  FindingsStatus,
  ProblemEntry,
  ProblemsTarget,
} from "./checkModelFlow";
import { CHECK_MODEL_REACH } from "./checkModelFlow";
import {
  type BuildRunGenerations,
  type ChildCapture,
  type DetailsAt,
  type ManifestResolution,
  mapExitCodeToOutcome,
  type RunOutput,
  SerialRunner,
} from "./commandCore";
import { type CommandControllers, commandTable } from "./commandTable";
import type { TabShow, WatchDisposable } from "./diagrams";
import {
  DIAGRAMS_PRESS_REACH,
  type DiagramsPressHost,
  type ModelFileTarget,
  type ViewPickItem,
} from "./diagramsPress";
import type { RevealRequest, TabEntry } from "./diagramsTab";
import type { DiagramsTabHost, DiagramsTabPanel } from "./diagramsTabPanel";
import { EDITOR_HEALTH_REACH } from "./editorHealth";
import { EXCHANGE_FLOWS_REACH } from "./exchangeFlows";
import {
  EXTENSION_LINKS_REACH,
  type ExtensionLinksHost,
  type HelpGuide,
  type LinksGuideChannel,
} from "./extensionLinks";
import { GuideSession } from "./guideServer";
import type { HelpTopic, MappedLink, RuleLinkResolver } from "./helpLinks";
import { IMPACT_VIEW_REACH } from "./impactView";
import {
  type ImportAction,
  type ImportReportRendering,
  type ImportTabPanel,
  ImportTabs,
} from "./importTabCore";
import type {
  ChangeMarked,
  FileTimes,
  ModelChangesHost,
  PatternWatcher,
  ReportMarked,
  ViewBadge,
  WatcherEvent,
} from "./modelChanges";
import {
  type LayerFacts,
  loadReferences,
  type Reader,
  type ReferenceEdge,
  type References,
  requestReader,
} from "./navigationCore";
import type { Cancellation, DocumentFacts, NavigationHost } from "./navigationFlow";
import { ONBOARD_PROJECT_REACH } from "./onboardProject";
import type { ManifestPaths } from "./project";
import { REPORT_RUNS_REACH } from "./reportRuns";
import { RESOURCE_VIEW_REACH } from "./resourceView";
import { REVIEW_TABS_REACH, type ReviewBadge, type ReviewTabsHost } from "./reviewTabs";
import type { ProgressReporter, ProgressSite, RunServicesHost } from "./runServices";
import { TEST_TABLES_PRESS_REACH, type TestTablesPressHost } from "./testTablesPress";
import type { AnnotationsPickItem, TestTablesAnnotationsHost } from "./testTablesTab";
import { TOOLCHAIN_RUN_REACH } from "./toolchainRun";
import { TRACE_LINKS_REACH, type TraceLinksHost, type TraceWorkspaceState } from "./traceLinks";
import type {
  Artifact,
  ArtifactRecord,
  ArtifactState,
  ArtifactStates,
  CommandOutcome,
} from "./treeView";
import { UUID_HELP_REACH } from "./uuidHelp";
import type {
  Disposal,
  EditorFacts,
  ImpactViewHost,
  ListResult,
  PickItem,
  ResolvedProject,
  RunProject,
  SpawnCliResult,
  TabPanel,
  TabPanelOptions,
  ViewMethodReach,
} from "./viewRunHost";

/** The extension root: tsc emits src/*.ts to out/ (rootDir: src), one level below it. */
export const PROJECT_ROOT = path.join(__dirname, "..");

/** Return the parsed parity vector *name*, a file of `src/fixtures/parity/` that Python writes. */
export function parityVector(name: string): unknown {
  return JSON.parse(
    fs.readFileSync(path.join(PROJECT_ROOT, "src", "fixtures", "parity", name), "utf8"),
  );
}

/** The tools parity vector, `src/fixtures/parity/tools.json`, as Python writes it. */
export interface ToolsVector {
  listing: {
    schemaVersion: number;
    document: { layers: Record<string, Record<string, unknown>> } & Record<string, unknown>;
    documentKeys: string[];
    unreadByTheExtension: Record<string, string>;
  };
  project: {
    needsDefault: string;
    auditLogFile: string;
    buildReportFile: string;
    diagramReportFile: string;
    diagramFileSuffixes: string[];
    reportDirectories: string[];
    namedOutputDirectories: string[];
    previousArxmlNames: [string, string][];
  };
  trace: { linkableLayers: string[]; splitTable: [string, string | null][] };
  traceApply: { reports: string[] };
  cli: {
    updateResolvesExit: number;
    experimentKinds: string[];
    pinRefusal: string;
    /**
     * `swcraft uuid assign --dry-run`'s first line before and after an assign over `examples/basic`
     * without its `uuid` lines.
     */
    uuidAssignDryRuns: string[];
    importReportFailures: {
      command: string;
      failure: string;
      dryRun: boolean;
      applied: boolean;
      stderr: string;
    }[];
  };
  diagrams: { viewIdPattern: string; viewIds: [string, boolean][] };
  reports: {
    modelImportFirstLine: string;
    componentImportFirstLine: string;
    componentImportMarkdownFirstLine: string;
  };
}

/**
 * The smallest number of production modules `productionModules()` accepts: a
 * little below the current count, so merging two modules needs no edit here
 * while a `src/` that stopped being read still fails.
 */
export const PRODUCTION_MODULE_FLOOR = 24;
export const SCHEMAS_DIR = path.join(PROJECT_ROOT, "schemas");

/** One `contributes.commands` entry, typed only as far as the tests read it. */
export interface CommandContribution {
  command: string;
  title: string;
}

/**
 * One step of a `contributes.walkthroughs` entry.
 *
 * `media` is typed as the markdown variant alone, the only one SWCraft uses; a
 * step switched to `image` or `svg` fails `walkthrough.test.ts`'s media
 * assertions.
 */
export interface WalkthroughStep {
  id: string;
  title: string;
  description?: string;
  media: { markdown?: string };
  completionEvents?: string[];
}

/** One `contributes.walkthroughs` entry. */
export interface Walkthrough {
  id: string;
  title: string;
  description: string;
  steps: WalkthroughStep[];
}

/**
 * One `contributes.languages` entry.
 *
 * Typed with the keys `languageAssociation.test.ts` reads and the keys it asserts
 * absent (`aliases`, `configuration`). VS Code 1.134.0 requires only `id`.
 */
export interface LanguageContribution {
  id: string;
  extensions?: string[];
  filenames?: string[];
  firstLine?: string;
  aliases?: string[];
  configuration?: string;
}

/**
 * One `capabilities.*` entry.
 *
 * VS Code 1.134.0 admits a bare boolean or this object for `virtualWorkspaces`,
 * and only this object for `untrustedWorkspaces` (`supported` required).
 * `restrictedConfigurations` is read only when `supported` is `"limited"`.
 */
export interface CapabilityDeclaration {
  supported?: boolean | "limited";
  description?: string;
  restrictedConfigurations?: string[];
}

/** One `contributes.mcpServerDefinitionProviders` entry. */
export interface McpServerDefinitionProviderContribution {
  id: string;
  label: string;
}

/** The parsed `package.json` of the extension, typed only as far as the tests read it. */
export interface Manifest {
  activationEvents?: string[];
  categories?: string[];
  version?: string;
  engines?: Record<string, string>;
  icon?: string;
  main?: string;
  capabilities?: {
    untrustedWorkspaces?: CapabilityDeclaration;
    virtualWorkspaces?: boolean | CapabilityDeclaration;
  };
  devDependencies?: Record<string, string>;
  contributes?: {
    yamlValidation?: unknown;
    commands?: CommandContribution[];
    walkthroughs?: Walkthrough[];
    languages?: LanguageContribution[];
    configurationDefaults?: Record<string, unknown>;
    configuration?: unknown;
    mcpServerDefinitionProviders?: McpServerDefinitionProviderContribution[];
    views?: Record<string, Array<{ id: string; name: string }>>;
    viewsContainers?: Record<string, Array<{ id: string; title: string; icon: string }>>;
  };
  extensionPack?: string[];
  extensionDependencies?: string[];
}

export function readManifest(): Manifest {
  return JSON.parse(fs.readFileSync(path.join(PROJECT_ROOT, "package.json"), "utf8")) as Manifest;
}

/** The `*.schema.json` basenames under `schemas/`, the files `contributes.yamlValidation` points at. */
export function schemaFiles(): string[] {
  return fs.readdirSync(SCHEMAS_DIR).filter((name) => name.endsWith(".schema.json"));
}

/** The walkthroughs `package.json` declares; empty when it declares none. */
export function walkthroughs(): Walkthrough[] {
  return readManifest().contributes?.walkthroughs ?? [];
}

/**
 * Every walkthrough step's `media.markdown`, as extension-relative POSIX paths
 * (`media/walkthrough/01-panel.md`). A step without markdown media contributes
 * nothing, so `walkthrough.test.ts` asserts the list's length against the step
 * count.
 */
export function walkthroughMediaPaths(): string[] {
  return walkthroughs().flatMap((walkthrough) =>
    walkthrough.steps
      .map((step) => step.media?.markdown)
      .filter((markdown): markdown is string => typeof markdown === "string"),
  );
}

/**
 * Every file under `media/` the manifest points at: the extension icon, the
 * Activity Bar container's icon and every walkthrough step's Markdown, as
 * extension-relative POSIX paths. Derived from the manifest, not the directory,
 * so a declared file that stops shipping fails and a stray one does not. The
 * extension icon is listed because nothing at runtime would notice it missing.
 */
export function declaredMediaPaths(): string[] {
  const manifest = readManifest();
  const containers = manifest.contributes?.viewsContainers ?? {};
  const containerIcons = Object.values(containers).flatMap((container) =>
    container.map((entry) => entry.icon),
  );
  const extensionIcon = typeof manifest.icon === "string" ? [manifest.icon] : [];
  return [...extensionIcon, ...containerIcons, ...walkthroughMediaPaths()].filter((mediaPath) =>
    mediaPath.startsWith("media/"),
  );
}

/**
 * The text of a source file, addressed by its POSIX path relative to the
 * extension root (`src/commands.ts`). A guard reading text proves what the
 * source says, never what it does (the `vscode` adapters cannot load under
 * `node --test`).
 */
export function readSource(relativePosixPath: string): string {
  return fs.readFileSync(path.join(PROJECT_ROOT, ...relativePosixPath.split("/")), "utf8");
}

/**
 * What each controller method the command table calls reaches, keyed `<singleton>.<method>`:
 * every controller's own `*_REACH` table below, which its tests hold by driving every method
 * through its fake host. `tableReach()` looks a command's one call up here.
 */
export function viewControllerReach(): Map<string, ViewMethodReach> {
  const tables: Record<string, Readonly<Record<string, ViewMethodReach>>> = {
    resourceView: RESOURCE_VIEW_REACH,
    impactView: IMPACT_VIEW_REACH,
    checkModelFlow: CHECK_MODEL_REACH,
    buildFlow: BUILD_REACH,
    diagramsPress: DIAGRAMS_PRESS_REACH,
    testTablesPress: TEST_TABLES_PRESS_REACH,
    extensionLinks: EXTENSION_LINKS_REACH,
    traceLinks: TRACE_LINKS_REACH,
    reviewTabs: REVIEW_TABS_REACH,
    reportRuns: REPORT_RUNS_REACH,
    exchangeFlows: EXCHANGE_FLOWS_REACH,
    onboardProject: ONBOARD_PROJECT_REACH,
    editorHealth: EDITOR_HEALTH_REACH,
    toolchainRun: TOOLCHAIN_RUN_REACH,
    uuidHelp: UUID_HELP_REACH,
  };
  return new Map(
    Object.entries(tables).flatMap(([singleton, table]) =>
      Object.entries(table).map(([method, reach]) => [`${singleton}.${method}`, reach] as const),
    ),
  );
}

/** One call a recorder of {@link recordingControllers} saw: `<singleton>.<method>` and its arguments. */
export interface ControllerCall {
  member: string;
  args: readonly unknown[];
}

/** The command table's controllers as recorders, and every call they saw, in order. */
export interface RecordingControllers extends CommandControllers<LinksGuideChannel> {
  readonly calls: ControllerCall[];
}

/**
 * A recorder for *singleton*: every method called on it is logged into *calls* as
 * `<singleton>.<method>` with its arguments, kept by identity, and answers a resolved promise.
 * `then` and every symbol read `undefined`, so an awaited or printed recorder is no promise.
 */
function controllerRecorder(singleton: string, calls: ControllerCall[]): never {
  return new Proxy(
    {},
    {
      get: (_target, property) =>
        typeof property === "symbol" || property === "then"
          ? undefined
          : (...args: unknown[]) => {
              calls.push({ member: `${singleton}.${property}`, args });
              return Promise.resolve();
            },
    },
  ) as never;
}

/** A recorder per singleton of the command table, and a guide whose session spawns nothing. */
export function recordingControllers(): RecordingControllers {
  const calls: ControllerCall[] = [];
  const record = (singleton: string): never => controllerRecorder(singleton, calls);
  return {
    calls,
    buildFlow: record("buildFlow"),
    checkModelFlow: record("checkModelFlow"),
    diagramsPress: record("diagramsPress"),
    testTablesPress: record("testTablesPress"),
    reportRuns: record("reportRuns"),
    exchangeFlows: record("exchangeFlows"),
    onboardProject: record("onboardProject"),
    editorHealth: record("editorHealth"),
    toolchainRun: record("toolchainRun"),
    extensionLinks: record("extensionLinks"),
    resourceView: record("resourceView"),
    impactView: record("impactView"),
    reviewTabs: record("reviewTabs"),
    uuidHelp: record("uuidHelp"),
    traceLinks: record("traceLinks"),
    guide: {
      session: new GuideSession(() => {
        throw new Error("the command table's tests spawn nothing");
      }),
      channel: { append: () => undefined, appendLine: () => undefined, show: () => undefined },
    },
  };
}

/** Every command id the table registers, in registration order. */
export function tableCommandIds(): string[] {
  return commandTable(recordingControllers()).map((entry) => entry.id);
}

/** A command's one controller call, `<singleton>.<method>`, and that method's reach. */
export interface CommandReach {
  member: string;
  reach: ViewMethodReach;
}

/**
 * Runs a command table entry's *run* with *args* to its end: awaits what it returns, then lets the
 * event loop turn once, so a recorder call made after an `await` (each recorder answers a resolved
 * promise) or in a `.then` the entry did not return is recorded too. What this does not reach: a
 * call scheduled by a timer.
 */
export async function runToTheEnd(
  run: (...args: unknown[]) => unknown,
  ...args: unknown[]
): Promise<void> {
  await run(...args);
  await new Promise<void>((resolve) => setImmediate(resolve));
}

/**
 * Each command id of the table, run to its end (`runToTheEnd()`) with two sentinel arguments
 * against fresh recorders, with its one recorded controller call and that call's reach in
 * `viewControllerReach()`. Asserts that each command makes exactly one call, an awaited one's
 * later calls counted, that the call is in a reach table and that no id repeats.
 */
export async function tableReach(): Promise<Map<string, CommandReach>> {
  const reaches = viewControllerReach();
  const answer = new Map<string, CommandReach>();
  const count = commandTable(recordingControllers()).length;
  for (let index = 0; index < count; index += 1) {
    const controllers = recordingControllers();
    const { id, run } = commandTable(controllers)[index];
    await runToTheEnd(run, { sentinel: "first" }, { sentinel: "second" });
    assert.equal(controllers.calls.length, 1, `${id} makes ${controllers.calls.length} calls`);
    const { member } = controllers.calls[0];
    const reach = reaches.get(member);
    assert.ok(reach !== undefined, `${id} calls ${member}, which no reach table holds`);
    assert.ok(!answer.has(id), `${id} is in the table twice`);
    answer.set(id, { member, reach });
  }
  return answer;
}

/**
 * The text of the `swcraft_tools.cli` package: every module, in POSIX path order, joined, so a
 * text that moves between modules stays found. Asserts more than one module is read.
 */
export function readCliPackageSource(): string {
  const directory = path.join(
    PROJECT_ROOT,
    "..",
    "packages",
    "tools",
    "src",
    "swcraft_tools",
    "cli",
  );
  const modules = fs
    .readdirSync(directory, { encoding: "utf8", recursive: true })
    .filter((name) => name.endsWith(".py"))
    .map((name) => name.split(path.sep).join("/"))
    .sort();
  assert.ok(
    modules.length > 1,
    `the cli package has ${modules.length} module(s); the read has gone blind`,
  );
  return modules
    .map((name) => fs.readFileSync(path.join(directory, ...name.split("/")), "utf8"))
    .join("\n");
}

/**
 * Every production module under `src/`, as basenames, `*.test.ts` excluded.
 * Does not reach `src/test/` or `scripts/`.
 *
 * Asserts `PRODUCTION_MODULE_FLOOR`: every caller asserts an absence, which a
 * short list would satisfy vacuously. Never lower the floor to make a run pass.
 */
export function productionModules(): string[] {
  const modules = fs
    .readdirSync(path.join(PROJECT_ROOT, "src"))
    .filter((name) => name.endsWith(".ts") && !name.endsWith(".test.ts"))
    .sort();
  assert.ok(
    modules.length >= PRODUCTION_MODULE_FLOOR,
    `only ${modules.length} production modules found under src/ (${modules.join(", ")}); the guards ` +
      "that scan every module assert an absence and would pass vacuously on a short list",
  );
  return modules;
}

/** The tests' own modules among the production modules: the loader and the recording fakes. */
export const TEST_SUPPORT_MODULES: readonly string[] = ["testSupport.ts", "hostFakes.ts"];

/** The production modules a sweep reads: every one but the tests' own support modules. */
export function sweptModules(): string[] {
  return productionModules().filter((module) => !TEST_SUPPORT_MODULES.includes(module));
}

/**
 * Whether *module* (a basename under `src/`) may `import "vscode"`: the entry point, the
 * command adapter and every `*Adapter.ts`. A name pattern, not a check of what the module does.
 */
export function isAdapterModule(module: string): boolean {
  return module === "extension.ts" || module === "commands.ts" || module.endsWith("Adapter.ts");
}

/**
 * The production modules allowed to `import "vscode"`, as basenames. Asserts the entry point is
 * among them, since every caller asserts an absence over their text.
 */
export function adapterModules(): string[] {
  const modules = productionModules().filter(isAdapterModule);
  assert.ok(
    modules.includes("extension.ts"),
    `the adapter modules (${modules.join(", ")}) miss the entry point; the read has gone blind`,
  );
  return modules;
}

/**
 * *source* with its comment lines removed: every line whose first non-space
 * character starts `//`, `/*` or `*`, so a scan for a forbidden spelling reads
 * code, not explanation.
 *
 * What it does not reach: a block comment opened after code, a trailing `//`
 * after code, a line inside a block comment that does not start with `*` (kept
 * as code), a code line whose first character is `*` (a continued
 * multiplication, `yield*`; dropped), and a line inside a string literal that
 * starts like a comment. It is a line filter, not a lexer.
 */
export function withoutCommentLines(source: string): string {
  return source
    .split("\n")
    .filter((line) => !/^\s*(\/\/|\/\*|\*)/.test(line))
    .join("\n");
}

/**
 * The module specifiers *source* names, read from its syntax tree: every
 * `import` and `export ... from` declaration, `import x = require()`, and every
 * `import()` or `require()` call whose first argument is a string literal.
 * Comments and string literals are never read as imports.
 *
 * What it does not reach: a computed specifier (a non-literal argument), and a
 * `require` or `import()` called through another name.
 */
export function importedModules(source: string): string[] {
  const file = ts.createSourceFile("source.ts", source, ts.ScriptTarget.Latest, false);
  const modules: string[] = [];
  const visit = (node: ts.Node): void => {
    if (
      (ts.isImportDeclaration(node) || ts.isExportDeclaration(node)) &&
      node.moduleSpecifier !== undefined &&
      ts.isStringLiteral(node.moduleSpecifier)
    ) {
      modules.push(node.moduleSpecifier.text);
    } else if (ts.isExternalModuleReference(node) && ts.isStringLiteral(node.expression)) {
      modules.push(node.expression.text);
    } else if (
      ts.isCallExpression(node) &&
      (node.expression.kind === ts.SyntaxKind.ImportKeyword ||
        (ts.isIdentifier(node.expression) && node.expression.text === "require")) &&
      node.arguments.length > 0 &&
      ts.isStringLiteralLike(node.arguments[0])
    ) {
      modules.push(node.arguments[0].text);
    }
    ts.forEachChild(node, visit);
  };
  visit(file);
  return modules;
}

/**
 * One function declaration's body, sliced out of *source* by text.
 *
 * Asserts *declaration* is found: a missed `indexOf` would slice the file's last
 * character, on which every absence assertion passes. *declaration* is matched
 * verbatim (`export function registerCommands(`); the body ends at the next
 * `function `, `async function `, `export ` or `class ` at column zero, or at
 * the end of the file.
 *
 * What it does not reach: it is a text slice, not a parser. A column-zero
 * declaration inside a template literal, an arrow function assigned to a
 * `const` (no terminator matches it), and a declaration named inside a string
 * read as what they look like.
 */
export function functionBody(source: string, declaration: string): string {
  const at = source.indexOf(declaration);
  assert.notEqual(
    at,
    -1,
    `the source declares no \`${declaration}\` — this guard reads a function body and would ` +
      "pass vacuously on an empty slice. Rename it here too, or say why it is gone.",
  );
  const rest = source.slice(at);
  const ends = ["\nasync function ", "\nfunction ", "\nexport ", "\nclass "]
    .map((terminator) => rest.indexOf(terminator, 1))
    .filter((index) => index !== -1);
  return ends.length === 0 ? rest : rest.slice(0, Math.min(...ends));
}

/**
 * The text of *source* between two verbatim markers. Both markers and their
 * order are asserted, since an empty slice satisfies every absence assertion.
 *
 * What it does not reach: it takes the first occurrence of each marker, so a
 * marker that also appears earlier bounds the wrong region.
 */
export function sourceRegion(source: string, from: string, to: string): string {
  const start = source.indexOf(from);
  assert.notEqual(start, -1, `the source does not contain \`${from}\``);
  const end = source.indexOf(to);
  assert.notEqual(end, -1, `the source does not contain \`${to}\``);
  assert.ok(start < end, `\`${from}\` must precede \`${to}\`; the slice between them is empty`);
  return source.slice(start, end);
}

/** An `exists` predicate that records every candidate it was asked about. */
export function spy(answer: (candidate: string) => boolean): {
  exists: (candidate: string) => boolean;
  probed: string[];
} {
  const probed: string[] = [];
  return {
    exists: (candidate: string) => {
      probed.push(candidate);
      return answer(candidate);
    },
    probed,
  };
}

/**
 * Assert that no production module under `src/` names any of *spellings* in its
 * code (comment lines removed). *why* is appended to the failure.
 *
 * What it does not reach: what a running extension host does, and the limits
 * of {@link withoutCommentLines}' line filter.
 */
export function assertNoProductionModuleNames(spellings: readonly string[], why: string): void {
  for (const module of productionModules()) {
    const source = withoutCommentLines(readSource(path.posix.join("src", module)));
    for (const spelling of spellings) {
      assert.equal(source.includes(spelling), false, `${module} names ${spelling} — ${why}`);
    }
  }
}

/**
 * The text of a document of `src/fixtures/impact/`: the stdout of `swcraft impact
 * --format json -- <name>` on `examples/basic` with no `--depth`, or shaped from
 * one. Re-recorded by `scripts/panel_fixtures.py impact`;
 * `packages/tools/tests/test_impact_panel_fixtures.py` holds every file equal to a fresh run.
 */
export function impactFixture(name: string): string {
  return fs.readFileSync(path.join(PROJECT_ROOT, "src", "fixtures", "impact", name), "utf8");
}

/** `examples/basic`'s model root, read from disk: the files the recorded documents name. */
export const BASIC_MODEL = path.join(PROJECT_ROOT, "..", "examples", "basic", "model");

/** A reader of the disk as it is: a file or directory that cannot be read is `undefined`. */
export const diskReader: Reader = {
  readText: (filePath) => {
    try {
      return fs.readFileSync(filePath, "utf8");
    } catch {
      return undefined;
    }
  },
  listDir: (directory) => {
    try {
      return fs.readdirSync(directory);
    } catch {
      return undefined;
    }
  },
};

/** A promise and the function that settles it. */
function deferred(): { promise: Promise<void>; release: () => void } {
  let release = (): void => {};
  const promise = new Promise<void>((resolve) => {
    release = resolve;
  });
  return { promise, release };
}

/**
 * What the recording fakes share: `events` for the calls that act, `queries` for the counted
 * reads, and a hold per member: `hold()` keeps the member's next call open until its answer is
 * called, so an awaited call and a voided one tell apart.
 */
export class HostRecorder<M extends string> {
  readonly events: string[] = [];
  readonly queries = new Map<string, number>();
  private readonly holds = new Map<M, Promise<void>[]>();

  /** Hold the next call of *member* open until the returned function is called. */
  hold(member: M): () => void {
    const gate = deferred();
    this.holds.set(member, [...(this.holds.get(member) ?? []), gate.promise]);
    return gate.release;
  }

  protected count(member: string): void {
    this.queries.set(member, (this.queries.get(member) ?? 0) + 1);
  }

  protected async held(member: M): Promise<void> {
    const gate = (this.holds.get(member) ?? []).shift();
    if (gate !== undefined) {
      await gate;
    }
  }
}

/**
 * Turns {@link settle} waits. A `setImmediate` turn starts only once the microtask queue is
 * empty, so one turn already settles every await on the fake host's promises; the rest are
 * margin for a flow that itself waits a turn.
 */
const SETTLE_TURNS = 20;

/** Let every pending turn run, so a held {@link FakeViewRunHost} call is the only thing waiting. */
export async function settle(): Promise<void> {
  for (let turn = 0; turn < SETTLE_TURNS; turn += 1) {
    await new Promise((resolve) => setImmediate(resolve));
  }
}

/** A run that exited 0 with *stdout* and *stderr*. */
export function ran(stdout: string, stderr = ""): SpawnCliResult {
  return { exitCode: 0, stdout, stderr, spawnFailed: false };
}

/** A run that exited *exitCode* with no stdout, and *stderr* or a launch failure if given. */
export function exited(
  exitCode: number | null,
  { stderr = "", spawnFailed = false }: { stderr?: string; spawnFailed?: boolean } = {},
): SpawnCliResult {
  return { exitCode, stdout: "", stderr, spawnFailed };
}

/** Every node of a tree, depth first. */
export function flatten<T extends { children: readonly T[] }>(nodes: readonly T[]): T[] {
  return nodes.flatMap((node) => [node, ...flatten(node.children)]);
}

/** The shipped `references.json`, read now. */
export function shippedReferences(): References {
  return loadReferences(fs.readFileSync(path.join(SCHEMAS_DIR, "references.json"), "utf8"));
}

/** The members of {@link FakeViewRunHost} a test can hold open. */
export type HeldMember = "runCaptured" | "setContext" | "focusView";

/**
 * An {@link ImpactViewHost} that answers from fields the test sets and appends one entry to
 * `events` per call that acts (`spawn …`, `context <key> <value>`, `focus <view>`, `warn …`);
 * a query is counted in `queries` instead. A spawn takes the next result of `runs` and is also
 * kept whole in `spawns`. The reader reads `files`, cached per `createReader()` call.
 */
export class FakeViewRunHost extends HostRecorder<HeldMember> implements ImpactViewHost {
  root: string | undefined = "/w";
  project: ResolvedProject | undefined = {
    workspaceRoot: "/w",
    manifestPath: path.join("/w", "swcraft.yaml"),
    manifestRelPath: "swcraft.yaml",
  };
  detected = true;
  toolchain = false;
  runs: SpawnCliResult[] = [];
  refs: References | undefined;
  modelRootPath: string | undefined = path.join("/w", "model");
  files = new Map<string, string>();
  editor: EditorFacts | undefined;
  time = 0;
  readonly spawns: { commandId: string; argv: string[]; cwd: string }[] = [];

  resolveProject(): ResolvedProject | undefined {
    this.count("resolveProject");
    return this.project;
  }

  workspaceRoot(): string | undefined {
    this.count("workspaceRoot");
    return this.root;
  }

  projectDetected(): boolean {
    this.count("projectDetected");
    return this.detected;
  }

  toolchainRunning(): boolean {
    this.count("toolchainRunning");
    return this.toolchain;
  }

  async runCaptured(commandId: string, argv: string[], cwd: string): Promise<SpawnCliResult> {
    this.events.push(`spawn ${commandId}: ${argv.join(" ")} @ ${cwd}`);
    this.spawns.push({ commandId, argv: [...argv], cwd });
    const run = this.runs.shift();
    assert.ok(run !== undefined, `${commandId} spawned with no run left in the fake's queue`);
    await this.held("runCaptured");
    return run;
  }

  channelLine(line: string): void {
    this.events.push(`channel ${line}`);
  }

  recordOutcome(commandId: string, run: RunOutput): void {
    this.events.push(`outcome ${commandId} ${run.exitCode}`);
  }

  recordFailure(commandId: string, message: string): void {
    this.events.push(`failure ${commandId} ${message}`);
  }

  warn(message: string): void {
    this.events.push(`warn ${message}`);
  }

  inform(message: string): void {
    this.events.push(`inform ${message}`);
  }

  async setContext(key: string, value: boolean): Promise<void> {
    this.events.push(`context ${key} ${value}`);
    await this.held("setContext");
  }

  async focusView(viewId: string): Promise<void> {
    this.events.push(`focus ${viewId}`);
    await this.held("focusView");
  }

  async openPreviewTab(file: string, line: number): Promise<void> {
    this.events.push(`preview ${file}:${line}`);
  }

  async previewReport(stderr: string, workspaceRoot: string): Promise<void> {
    this.events.push(`report ${workspaceRoot} ${stderr}`);
  }

  references(): References {
    this.count("references");
    assert.ok(this.refs !== undefined, "the test set no references for the fake host");
    return this.refs;
  }

  modelRoot(): string | undefined {
    this.count("modelRoot");
    return this.modelRootPath;
  }

  resolveModelRoot(_manifestPath: string): string | undefined {
    this.count("resolveModelRoot");
    return this.modelRootPath;
  }

  createReader(): Reader {
    this.count("createReader");
    // The disk as `files` holds it at each read, so an edit between two readers is seen.
    return requestReader({
      readText: (filePath) => this.files.get(filePath),
      listDir: (directory) => {
        const names = [...this.files.keys()]
          .map((file) => path.relative(directory, file))
          .filter((relative) => relative !== "" && !relative.startsWith(".."))
          .filter((relative) => !path.isAbsolute(relative))
          .map((relative) => relative.split(path.sep)[0]);
        return names.length === 0 ? undefined : [...new Set(names)].sort();
      },
    });
  }

  now(): number {
    this.count("now");
    return this.time;
  }

  artifactsChanged(): void {
    this.events.push("artifacts");
  }

  activeEditor(): EditorFacts | undefined {
    this.count("activeEditor");
    return this.editor;
  }
}

/** The guide a {@link FakeRunServicesHost} hands out: a name the log can show. */
export interface FakeGuide {
  name: string;
}

/** The window location a {@link FakeRunServicesHost} is built with. */
export const FAKE_WINDOW_LOCATION = "window";

/**
 * A {@link RunServicesHost} that answers from fields the test sets and appends one entry to
 * `events` per call that acts: `error <message> [<items>]`, `warning …`, `open <guide> <page>#<anchor>`,
 * `refresh`, `progress <options as JSON>` and `report <message>`. A manifest resolution is counted
 * in `queries`. A notification answers `choice` once its `notify` hold, if any, is released.
 */
export class FakeRunServicesHost
  extends HostRecorder<"notify">
  implements RunServicesHost<FakeGuide, typeof FAKE_WINDOW_LOCATION>
{
  root: string | undefined = "/w";
  resolution: ManifestResolution = {
    ok: true,
    manifestPath: path.join("/w", "swcraft.yaml"),
    manifestRelPath: "swcraft.yaml",
  };
  guide: FakeGuide | undefined = { name: "guide" };
  choice: string | undefined;

  workspaceRoot(): string | undefined {
    return this.root;
  }

  resolveManifest(folder: string): ManifestResolution {
    this.count(`resolveManifest ${folder}`);
    return this.resolution;
  }

  showError(message: string, ...items: string[]): Promise<string | undefined> {
    return this.notify("error", message, items);
  }

  showWarning(message: string, ...items: string[]): Promise<string | undefined> {
    return this.notify("warning", message, items);
  }

  helpGuide(): FakeGuide | undefined {
    return this.guide;
  }

  openHelp(guide: FakeGuide, page: string, anchor: string): void {
    this.events.push(`open ${guide.name} ${page}#${anchor}`);
  }

  refreshTree(): void {
    this.events.push("refresh");
  }

  withProgress<T>(
    options: ProgressSite<typeof FAKE_WINDOW_LOCATION>,
    task: (progress: ProgressReporter) => PromiseLike<T>,
  ): PromiseLike<T> {
    this.events.push(`progress ${JSON.stringify(options)}`);
    return task({ report: (value) => this.events.push(`report ${value.message}`) });
  }

  private async notify(
    severity: string,
    message: string,
    items: string[],
  ): Promise<string | undefined> {
    this.events.push(`${severity} ${message} [${items.join(", ")}]`);
    await this.held("notify");
    return this.choice;
  }
}

/**
 * A {@link ProblemsTarget} that appends one entry to *events* per call: `clear`, `clearTargets`,
 * `target <file> <rule> <target> :: <message>`, `set <file> <count>` and `status <text> | <tooltip>`. The entries
 * last set per file are kept in `published`.
 */
export class RecordingProblemsTarget<L> implements ProblemsTarget<L> {
  readonly published = new Map<string, readonly ProblemEntry<L>[]>();

  constructor(readonly events: string[] = []) {}

  clear(): void {
    this.events.push("clear");
    this.published.clear();
  }

  clearTargets(): void {
    this.events.push("clearTargets");
  }

  setTarget(file: string, rule: string, message: string, target: string): void {
    this.events.push(`target ${file} ${rule} ${target} :: ${message}`);
  }

  set(file: string, entries: readonly ProblemEntry<L>[]): void {
    this.events.push(`set ${file} ${entries.length}`);
    this.published.set(file, entries);
  }

  showStatus(status: FindingsStatus): void {
    this.events.push(`status ${status.text} | ${status.tooltip}`);
  }
}

/** The members of {@link FakeCheckModelHost} a test can hold open. */
export type CheckModelHeldMember = "spawnCaptured" | "resolveRuleLinks";

/** `examples/basic`'s project folder, whose model files the Check Model fake reads from disk. */
export const BASIC_PROJECT = path.dirname(BASIC_MODEL);

/** `examples/basic` resolved, as the Check Model and Build fakes start. */
export const BASIC_RESOLVED: Readonly<ResolvedProject> = {
  workspaceRoot: BASIC_PROJECT,
  manifestPath: path.join(BASIC_PROJECT, "swcraft.yaml"),
  manifestRelPath: "swcraft.yaml",
};

/**
 * A {@link CheckModelHost} that answers from fields the test sets and appends one entry to
 * `events` per call that acts: `indicator <id> <text>` and `indicator end <id>` around the task,
 * `spawn <executable> <argv> @ <cwd>`, `channel <line>`, `links <rules>`, `outcome <id> <label>
 * <exit code> <details at>`, `focus problems`, and its {@link RecordingProblemsTarget}'s entries.
 * A query is counted in `queries`. A spawn takes the next result of `runs`; the reader reads
 * the disk, so `examples/basic`'s files place a finding.
 */
export class FakeCheckModelHost
  extends HostRecorder<CheckModelHeldMember>
  implements CheckModelHost<string>
{
  project: ResolvedProject | undefined = BASIC_RESOLVED;
  executablePath = "/opt/swcraft/bin/swcraft";
  runs: SpawnCliResult[] = [];
  refs: References | undefined;
  /** Thrown by `references()` when set, as a damaged `references.json` would. */
  refsError: Error | undefined;
  modelRootPath: string | undefined = BASIC_MODEL;
  /** What `realpath()` answers for a spelling; any other spelling is its own. */
  readonly realpaths = new Map<string, string>();
  /** The guide link of each rule that has one. */
  ruleLinks = new Map<string, string>();
  /** What `recordCliOutcome` answers. */
  succeeded = true;
  readonly target = new RecordingProblemsTarget<string>(this.events);

  resolveManifestOrNotify(): ResolvedProject | undefined {
    this.count("resolveManifestOrNotify");
    return this.project;
  }

  executable(): string {
    this.count("executable");
    return this.executablePath;
  }

  async withRunIndicator<T>(commandId: string, text: string, task: () => Promise<T>): Promise<T> {
    this.events.push(`indicator ${commandId} ${text}`);
    try {
      return await task();
    } finally {
      this.events.push(`indicator end ${commandId}`);
    }
  }

  async spawnCaptured(executable: string, argv: string[], cwd: string): Promise<SpawnCliResult> {
    this.events.push(`spawn ${executable} ${argv.join(" ")} @ ${cwd}`);
    const run = this.runs.shift();
    assert.ok(run !== undefined, "check-model spawned with no run left in the fake's queue");
    await this.held("spawnCaptured");
    return run;
  }

  channelLine(line: string): void {
    this.events.push(`channel ${line}`);
  }

  references(): References {
    this.count("references");
    if (this.refsError !== undefined) {
      throw this.refsError;
    }
    assert.ok(this.refs !== undefined, "the test set no references for the fake host");
    return this.refs;
  }

  resolveModelRoot(_manifestFile: string): string | undefined {
    return this.modelRootPath;
  }

  realpath(file: string): string {
    return this.realpaths.get(file) ?? file;
  }

  createReader(): Reader {
    this.count("createReader");
    return requestReader(diskReader);
  }

  async resolveRuleLinks(rules: readonly string[]): Promise<ReadonlyMap<string, string>> {
    this.events.push(`links ${rules.join(" ")}`);
    await this.held("resolveRuleLinks");
    return new Map(
      rules.flatMap((rule) => {
        const link = this.ruleLinks.get(rule);
        return link === undefined ? [] : [[rule, link] as const];
      }),
    );
  }

  problemsTarget(): ProblemsTarget<string> {
    return this.target;
  }

  recordCliOutcome(
    commandId: string,
    label: string,
    run: RunOutput,
    detailsAt?: DetailsAt,
  ): boolean {
    this.events.push(`outcome ${commandId} ${label} ${run.exitCode} ${detailsAt}`);
    return this.succeeded;
  }

  focusProblems(): void {
    this.events.push("focus problems");
  }
}

/** The members of {@link FakeBuildHost} a test can hold open. */
export type BuildHeldMember = "spawn" | "previewReport" | "refreshResources";

/** The words of a Build step's argv before `--project`: its label, as the fake keys its runs. */
function stepLabel(argv: readonly string[]): string {
  const end = argv.indexOf("--project");
  return argv.slice(0, end === -1 ? argv.length : end).join(" ");
}

/**
 * A {@link BuildHost} that answers from fields the test sets and appends one entry to `events`
 * per call that acts: `status <id> <kind>[ :: <message>]`, `error <message>`, `channel shown`,
 * `stamp <now>`, `indicator <id> <text>`, `report <text>` and `indicator end <id>` around the
 * task, `queue` and `queue end` around the queued task, `spawn <executable> <argv> @ <cwd>`,
 * `check-model <executable> <argv> @ <cwd> <manifest>`, `record-build <root> <startedAt>
 * arxml=<b> views=<b>`, `reload views`, `notify <severity> <topic> :: <message>`, `focus
 * problems`, `preview <root> :: <stdout>` and `refresh resources <root>`. A query is counted in
 * `queries`. A step's run is `runs`' entry for its label, else a clean exit; the queue is a real
 * {@link SerialRunner}, so a second Build waits for the first.
 */
export class FakeBuildHost extends HostRecorder<BuildHeldMember> implements BuildHost {
  project: ResolvedProject | undefined = BASIC_RESOLVED;
  executablePath = "/opt/swcraft/bin/swcraft";
  inFlight = false;
  clock = 1000;
  /** Each step's run, by its label (`generate arxml`); a step with none exits 0. */
  readonly runs = new Map<string, SpawnCliResult>();
  readonly queue = new SerialRunner();
  /** Thrown by `refreshResources()` when set. */
  refreshError: Error | undefined;

  resolveManifestOrNotify(): ResolvedProject | undefined {
    this.count("resolveManifestOrNotify");
    return this.project;
  }

  toolchainRunning(): boolean {
    this.count("toolchainRunning");
    return this.inFlight;
  }

  recordCommandStatus(commandId: string, outcome: CommandOutcome): void {
    this.events.push(
      `status ${commandId} ${outcome.kind}${outcome.kind === "failure" ? ` :: ${outcome.message}` : ""}`,
    );
  }

  showError(message: string): void {
    this.events.push(`error ${message}`);
  }

  showChannel(): void {
    this.events.push("channel shown");
  }

  executable(): string {
    return this.executablePath;
  }

  now(): number {
    this.events.push(`stamp ${this.clock}`);
    return this.clock;
  }

  async withRunIndicator<T>(
    commandId: string,
    text: string,
    task: (report: (text: string) => void) => Promise<T>,
  ): Promise<T> {
    this.events.push(`indicator ${commandId} ${text}`);
    try {
      return await task((next) => this.events.push(`report ${next}`));
    } finally {
      this.events.push(`indicator end ${commandId}`);
    }
  }

  queueViewsRootWrite<T>(task: () => Promise<T>): Promise<T> {
    this.events.push("queue");
    return this.queue.run(async () => {
      try {
        return await task();
      } finally {
        this.events.push("queue end");
      }
    });
  }

  async spawn(executable: string, argv: string[], cwd: string): Promise<SpawnCliResult> {
    this.events.push(`spawn ${executable} ${argv.join(" ")} @ ${cwd}`);
    await this.held("spawn");
    return this.runs.get(stepLabel(argv)) ?? ran("");
  }

  async checkModelRun(
    executable: string,
    workspaceRoot: string,
    baseArgv: readonly string[],
    manifestRelPath: string,
  ): Promise<SpawnCliResult> {
    this.events.push(
      `check-model ${executable} ${baseArgv.join(" ")} @ ${workspaceRoot} ${manifestRelPath}`,
    );
    return this.runs.get(stepLabel(baseArgv)) ?? ran("");
  }

  recordBuild(root: string, startedAt: number, generations: BuildRunGenerations): void {
    this.events.push(
      `record-build ${root} ${startedAt} arxml=${generations.arxml} views=${generations.views}`,
    );
  }

  reloadViews(): void {
    this.events.push("reload views");
  }

  notifyWithHelp(
    severity: "warning" | "error",
    message: string,
    topic: HelpTopic | undefined,
  ): void {
    this.events.push(`notify ${severity} ${topic} :: ${message}`);
  }

  focusProblems(): void {
    this.events.push("focus problems");
  }

  async previewReport(stdout: string, root: string): Promise<void> {
    this.events.push(`preview ${root} :: ${stdout}`);
    await this.held("previewReport");
  }

  async refreshResources(resolved: RunProject): Promise<void> {
    this.events.push(`refresh resources ${resolved.workspaceRoot}`);
    await this.held("refreshResources");
    if (this.refreshError !== undefined) {
      throw this.refreshError;
    }
  }
}

/** The kinds of event a {@link FakeFsWatcher} fires. */
export type WatcherEventKind = "create" | "change" | "delete";

/**
 * A {@link PatternWatcher} over *base* and *glob* that appends `dispose watcher <base> <glob>`
 * and `dispose listener <kind> <base>` to *events*; `fire()` calls the listeners of one kind.
 */
export class FakeFsWatcher implements PatternWatcher {
  private readonly listeners = new Map<WatcherEventKind, ((file: { fsPath: string }) => void)[]>();

  constructor(
    readonly base: string,
    readonly glob: string,
    private readonly events: string[],
  ) {}

  readonly onDidCreate: WatcherEvent = (listener) => this.listen("create", listener);
  readonly onDidChange: WatcherEvent = (listener) => this.listen("change", listener);
  readonly onDidDelete: WatcherEvent = (listener) => this.listen("delete", listener);

  dispose(): void {
    this.events.push(`dispose watcher ${this.base} ${this.glob}`);
  }

  /** Report a *kind* event for *fsPath* to every listener still attached. */
  fire(kind: WatcherEventKind, fsPath: string): void {
    for (const listener of this.listeners.get(kind) ?? []) {
      listener({ fsPath });
    }
  }

  private listen(
    kind: WatcherEventKind,
    listener: (file: { fsPath: string }) => void,
  ): WatchDisposable {
    this.listeners.set(kind, [...(this.listeners.get(kind) ?? []), listener]);
    return {
      dispose: () => {
        this.listeners.set(
          kind,
          (this.listeners.get(kind) ?? []).filter((each) => each !== listener),
        );
        this.events.push(`dispose listener ${kind} ${this.base}`);
      },
    };
  }
}

/** The members of {@link FakeModelChangesHost} a test can hold open. */
export type ModelChangesHeldMember = "stat" | "newestSourceChange";

/**
 * A {@link ModelChangesHost} that answers from fields the test sets and appends one entry to
 * `events` per call that acts or probes: `resources marked <at>`, `impact marked <at>`,
 * `stat <file>`, `scan <modelRoot> <manifest>`, `exists <file>`, `watch <base> <glob>` (with the
 * dispose entries of {@link FakeFsWatcher}), `refresh tree`, `badge <value> <tooltip>` (or
 * `badge none`) and `sync diagrams`. A query is counted in `queries`. `stat` answers `mtimes`'
 * entry, and rejects for a file it has none for.
 *
 * `trackerRecorder` stands in for the record's `changeStamp`, `rescan` and `states`, recording
 * `change-stamp <arrivedAt>` and `stamp <at>` (the stamp and its call), `rescan <folder>` and
 * `states <folder> arxml=<b> views=<b>`; `states` answers `trackerStates`.
 */
export class FakeModelChangesHost
  extends HostRecorder<ModelChangesHeldMember>
  implements ModelChangesHost
{
  root: string | undefined = "/w";
  resolution: ManifestResolution = {
    ok: true,
    manifestPath: path.join("/w", "swcraft.yaml"),
    manifestRelPath: "swcraft.yaml",
  };
  modelRoot: string | undefined = path.join("/w", "model");
  newest: number | undefined = 500;
  refusal: ManifestPaths["refusal"];
  readonly resolved: ManifestPaths["resolved"] = {
    model_root: path.join("/w", "model"),
    dist_root: path.join("/w", "dist"),
    views_root: path.join("/w", "dist", "views"),
    "outputs.arxml": path.join("/w", "dist", "model.arxml"),
    "outputs.needs": path.join("/w", "dist", "needs.json"),
  };
  readonly files = new Set<string>();
  readonly mtimes = new Map<string, number>();
  clock = 1000;
  /** What the tracker recorder's `states()` answers. */
  trackerStates: ArtifactStates = { arxml: "current", views: "absent" };
  resources: ArtifactState | undefined;
  readonly watchers: FakeFsWatcher[] = [];

  readonly trackerRecorder: Pick<ArtifactRecord, "changeStamp" | "rescan" | "states"> = {
    changeStamp: (arrivedAt) => {
      this.events.push(`change-stamp ${arrivedAt}`);
      return (at) => this.events.push(`stamp ${at}`);
    },
    rescan: async (folder) => {
      this.events.push(`rescan ${folder}`);
    },
    states: (folder, onDisk: Record<Artifact, boolean>) => {
      this.events.push(`states ${folder} arxml=${onDisk.arxml} views=${onDisk.views}`);
      return this.trackerStates;
    },
  };

  private readonly fakeResources: ReportMarked = {
    markOutOfDate: (changedAt) => this.events.push(`resources marked ${changedAt}`),
    reportState: () => this.resources,
  };

  resourceView(): ReportMarked {
    return this.fakeResources;
  }

  impactView(): ChangeMarked {
    return { markOutOfDate: (changedAt) => this.events.push(`impact marked ${changedAt}`) };
  }

  async stat(file: string): Promise<FileTimes> {
    this.events.push(`stat ${file}`);
    await this.held("stat");
    const mtimeMs = this.mtimes.get(file);
    if (mtimeMs === undefined) {
      throw new Error(`ENOENT: ${file}`);
    }
    return { mtimeMs };
  }

  now(): number {
    return this.clock;
  }

  resolveManifest(_folder: string): ManifestResolution {
    return this.resolution;
  }

  resolveModelRoot(manifest: string): string | undefined {
    this.count(`resolveModelRoot ${manifest}`);
    return this.modelRoot;
  }

  async newestSourceChange(
    modelRoot: string | undefined,
    manifest: string,
  ): Promise<number | undefined> {
    this.events.push(`scan ${modelRoot} ${manifest}`);
    await this.held("newestSourceChange");
    return this.newest;
  }

  readManifestPaths(manifest: string): Pick<ManifestPaths, "refusal" | "resolved"> {
    this.count(`readManifestPaths ${manifest}`);
    return { refusal: this.refusal, resolved: this.resolved };
  }

  exists(file: string): boolean {
    this.events.push(`exists ${file}`);
    return this.files.has(file);
  }

  workspaceRoot(): string | undefined {
    return this.root;
  }

  createFsWatcher(base: string, glob: string): PatternWatcher {
    this.events.push(`watch ${base} ${glob}`);
    const watcher = new FakeFsWatcher(base, glob, this.events);
    this.watchers.push(watcher);
    return watcher;
  }

  refreshTree(): void {
    this.events.push("refresh tree");
  }

  showBadge(badge: ViewBadge): void {
    this.events.push(badge === undefined ? "badge none" : `badge ${badge.value} ${badge.tooltip}`);
  }

  syncDiagramsTab(): void {
    this.events.push("sync diagrams");
  }
}

// --- the diagrams: the press's and the tab's fakes ---------------------------------

/** The columns {@link FakeDiagramsTabHost} hands the tab: VS Code's `Active` and `Beside`. */
export const FAKE_COLUMNS = { active: -1, beside: -2 } as const;

/**
 * A {@link TabPanel} that records what is set and posted: `events` gets `post <json>`,
 * `reveal <column> <preserveFocus>` and `dispose`; `webview.html` and `title` hold what was
 * set last. `receive()` hands a message to the listener the tab registered, `moveTo()` moves
 * it to a column and `close()` closes it as the user would.
 */
export class FakeTabPanel implements TabPanel {
  title: string;
  viewColumn: number | undefined;
  visible = true;
  readonly posts: unknown[] = [];
  readonly webview: TabPanel["webview"];
  private readonly messageListeners: Array<(message: unknown) => unknown> = [];
  private readonly viewStateListeners: Array<() => unknown> = [];
  private readonly disposeListeners: Array<() => unknown> = [];
  /** Closed: as VS Code's, a post or reveal then throws and the dispose listeners fired once. */
  disposed = false;
  /** Set: a close marks the panel disposed but holds its dispose listeners until fireDisposal(). */
  holdDisposal = false;

  constructor(
    private readonly events: string[],
    readonly viewType: string,
    title: string,
    readonly showOptions: { viewColumn: number; preserveFocus: boolean },
    readonly options: TabPanelOptions,
  ) {
    this.title = title;
    this.viewColumn = showOptions.viewColumn;
    const listeners = this.messageListeners;
    const posts = this.posts;
    this.webview = {
      html: "",
      postMessage: (message: unknown) => {
        this.refuseIfDisposed("post");
        posts.push(message);
        events.push(`post ${JSON.stringify(message)}`);
        return Promise.resolve(true);
      },
      onDidReceiveMessage: (listener: (message: unknown) => unknown) => {
        listeners.push(listener);
        return { dispose: () => undefined };
      },
    };
  }

  reveal(viewColumn?: number, preserveFocus?: boolean): void {
    this.refuseIfDisposed("reveal");
    this.events.push(`reveal ${viewColumn} ${preserveFocus}`);
  }

  dispose(): void {
    this.close();
  }

  onDidChangeViewState(listener: () => unknown): Disposal {
    this.viewStateListeners.push(listener);
    return { dispose: () => undefined };
  }

  onDidDispose(listener: () => unknown): Disposal {
    this.disposeListeners.push(listener);
    return { dispose: () => undefined };
  }

  private refuseIfDisposed(call: string): void {
    if (this.disposed) {
      throw new Error(`${call} on a disposed panel`);
    }
  }

  /** Deliver *message* from the page to the tab. */
  receive(message: unknown): void {
    for (const listener of this.messageListeners) {
      listener(message);
    }
  }

  /** The user moved the panel into *column*. */
  moveTo(column: number): void {
    this.viewColumn = column;
    for (const listener of this.viewStateListeners) {
      listener();
    }
  }

  /** The user hid the panel, or showed it again. */
  setVisible(visible: boolean): void {
    this.visible = visible;
    for (const listener of this.viewStateListeners) {
      listener();
    }
  }

  /** The user closed the panel; a second close does nothing. */
  close(): void {
    if (this.disposed) {
      return;
    }
    this.disposed = true;
    this.events.push("dispose");
    if (!this.holdDisposal) {
      this.fireDisposal();
    }
  }

  /** Run the dispose listeners, as VS Code reports a disposal after the fact. */
  fireDisposal(): void {
    for (const listener of this.disposeListeners) {
      listener();
    }
  }
}

/** The members of {@link FakeDiagramsTabHost} a test can hold open. */
type DiagramsTabHeldMember = "openFile" | "openModelFile";

/**
 * A {@link DiagramsTabHost} that answers from fields the test sets and appends one entry to
 * `events` per call that acts: `create <viewType> <title> <column> <preserveFocus> <options>`,
 * `channel <line>`, `press <arg json> <options json>`, `refresh lenses`, `open file <path>
 * <column>` and `open model <storage name> <member> <column>`; each panel it creates logs into
 * the same `events` ({@link FakeTabPanel}). A query is counted in `queries`.
 */
export class FakeDiagramsTabHost
  extends HostRecorder<DiagramsTabHeldMember>
  implements DiagramsTabHost
{
  readonly columns = FAKE_COLUMNS;
  readonly panels: FakeTabPanel[] = [];
  extensionPath = PROJECT_ROOT;
  extensionVersion = "0.0.0-test";
  outOfDate = false;
  root: string | undefined;
  /** The column `openModelFile` answers: the editor's, or `undefined` for a file that did not open. */
  editorColumn: number | undefined = 1;

  createPanel(
    viewType: string,
    title: string,
    showOptions: { viewColumn: number; preserveFocus: boolean },
    options: TabPanelOptions,
  ): TabPanel {
    this.events.push(
      `create ${viewType} ${title} ${showOptions.viewColumn} ${showOptions.preserveFocus} ${JSON.stringify(options)}`,
    );
    const panel = new FakeTabPanel(this.events, viewType, title, showOptions, options);
    this.panels.push(panel);
    return panel;
  }

  /** The one panel the tab created. */
  get panel(): FakeTabPanel {
    assert.equal(this.panels.length, 1, "the tab created one panel");
    return this.panels[0];
  }

  sharedChannelLine(line: string): void {
    this.events.push(`channel ${line}`);
  }

  viewsOutOfDate(): boolean {
    this.count("viewsOutOfDate");
    return this.outOfDate;
  }

  press(): { press(arg?: unknown, options?: { regenerate?: boolean }): Promise<void> } {
    return {
      press: async (arg, options) => {
        this.events.push(`press ${JSON.stringify(arg)} ${JSON.stringify(options)}`);
      },
    };
  }

  refreshLenses(): void {
    this.events.push("refresh lenses");
  }

  async openFile(file: string, column: number): Promise<void> {
    this.events.push(`open file ${file} ${column}`);
    await this.held("openFile");
  }

  async openModelFile(target: ModelFileTarget, column: number): Promise<number | undefined> {
    this.events.push(`open model ${target.storageName} ${target.member} ${column}`);
    await this.held("openModelFile");
    return this.editorColumn;
  }

  modelRoot(): string | undefined {
    this.count("modelRoot");
    return this.root;
  }
}

/** The members of {@link FakeDiagramsPressHost} a test can hold open. */
type DiagramsPressHeldMember = "spawn" | "pickView" | "offerGenerate";

/** How the fake tab of {@link FakeDiagramsPressHost} logs a show. */
function tabShowEvent(
  viewsRoot: string,
  entry: TabEntry,
  options: { reveal?: RevealRequest; justGenerated?: boolean },
): string {
  const reveal = options.reveal;
  return [
    `tab show ${viewsRoot} ${entry.view ?? "index"}`,
    ...(options.justGenerated === true ? ["generated"] : []),
    ...(reveal === undefined ? [] : [`reveal ${reveal.file} ${reveal.member} ${reveal.name}`]),
  ].join(" ");
}

/**
 * A {@link DiagramsPressHost} that answers from fields the test sets and appends one entry to
 * `events` per call that acts: `status <id> <kind>[ :: <message>]`, `notify <severity> <topic>
 * :: <message>`, `inform <message>`, `warn <message>`, `channel shown`, `stamp <now>`,
 * `indicator <id> <text>` and `indicator end <id>` around the task, `queue` and `queue end`
 * around the queued task, `spawn <executable> <argv> @ <cwd>`, `refresh lenses`, `forget
 * <artifact> <root>`, `record <artifact> <root> <startedAt>`, `pick <views> :: <placeholder>`,
 * `offer <line>` and its tab's `tab show <views root> <view or index>[ generated][ reveal <file>
 * <member> <name>]`. A query is counted in `queries`. A spawn runs `onSpawn` (the generation's
 * writes), then answers `run`; the queue is a real {@link SerialRunner}.
 */
export class FakeDiagramsPressHost
  extends HostRecorder<DiagramsPressHeldMember>
  implements DiagramsPressHost
{
  project: ResolvedProject | undefined;
  executablePath = "/opt/swcraft/bin/swcraft";
  inFlight = false;
  busy = false;
  onDisk: Record<Artifact, boolean> | undefined = { arxml: true, views: true };
  /** Whether a tracker exists, and what its `opensDirectly` answers. */
  hasTracker = true;
  direct = false;
  clock = 1000;
  run: SpawnCliResult = ran("");
  /** What the generation writes before it answers. */
  onSpawn: (() => void) | undefined;
  /** What the fake tab answers a show with, and the view it says it shows. */
  showAnswer: TabShow = { kind: "shown" };
  shownView: string | undefined;
  root: string | undefined;
  refs: References | undefined;
  editor: EditorFacts | undefined;
  /** The index of the views the quick pick answers with; `undefined` dismisses it. */
  picked: number | undefined;
  readonly queue = new SerialRunner();

  constructor(project?: ResolvedProject) {
    super();
    this.project = project;
  }

  resolveManifestOrNotify(): ResolvedProject | undefined {
    this.count("resolveManifestOrNotify");
    return this.project;
  }

  toolchainRunning(): boolean {
    this.count("toolchainRunning");
    return this.inFlight;
  }

  viewsRootBusy(): boolean {
    this.count("viewsRootBusy");
    return this.busy;
  }

  artifactsOnDisk(root: string): Record<Artifact, boolean> | undefined {
    this.count(`artifactsOnDisk ${root}`);
    return this.onDisk;
  }

  tracker():
    | Pick<ArtifactRecord, "opensDirectly" | "forgetWindowGeneration" | "recordGeneration">
    | undefined {
    if (!this.hasTracker) {
      return undefined;
    }
    return {
      opensDirectly: (artifact, folder, onDisk) => {
        this.count(`opensDirectly ${artifact} ${folder} ${JSON.stringify(onDisk)}`);
        return this.direct;
      },
      forgetWindowGeneration: (artifact, folder) =>
        void this.events.push(`forget ${artifact} ${folder}`),
      recordGeneration: (artifact, folder, startedAt) =>
        void this.events.push(`record ${artifact} ${folder} ${startedAt}`),
    };
  }

  showChannel(): void {
    this.events.push("channel shown");
  }

  now(): number {
    this.events.push(`stamp ${this.clock}`);
    return this.clock;
  }

  async withRunIndicator<T>(
    commandId: string,
    text: string,
    task: (report: (text: string) => void) => Promise<T>,
  ): Promise<T> {
    this.events.push(`indicator ${commandId} ${text}`);
    try {
      return await task((next) => this.events.push(`report ${next}`));
    } finally {
      this.events.push(`indicator end ${commandId}`);
    }
  }

  queueViewsRootWrite<T>(task: () => Promise<T>): Promise<T> {
    this.events.push("queue");
    return this.queue.run(async () => {
      try {
        return await task();
      } finally {
        this.events.push("queue end");
      }
    });
  }

  async spawn(executable: string, argv: string[], cwd: string): Promise<SpawnCliResult> {
    this.events.push(`spawn ${executable} ${argv.join(" ")} @ ${cwd}`);
    await this.held("spawn");
    this.onSpawn?.();
    return this.run;
  }

  executable(): string {
    return this.executablePath;
  }

  recordCommandStatus(commandId: string, outcome: CommandOutcome): void {
    this.events.push(
      `status ${commandId} ${outcome.kind}${outcome.kind === "failure" ? ` :: ${outcome.message}` : ""}`,
    );
  }

  notifyWithHelp(
    severity: "warning" | "error",
    message: string,
    topic: HelpTopic | undefined,
  ): void {
    this.events.push(`notify ${severity} ${topic} :: ${message}`);
  }

  inform(message: string): void {
    this.events.push(`inform ${message}`);
  }

  warn(message: string): void {
    this.events.push(`warn ${message}`);
  }

  refreshLenses(): void {
    this.events.push("refresh lenses");
  }

  tab(): Pick<DiagramsTabPanel, "show" | "shownViewIn"> {
    return {
      show: (viewsRoot, entry, options = {}) => {
        this.events.push(tabShowEvent(viewsRoot, entry, options));
        return this.showAnswer;
      },
      shownViewIn: (viewsRoot) => {
        this.count(`shownViewIn ${viewsRoot}`);
        return this.shownView;
      },
    };
  }

  modelRoot(): string | undefined {
    this.count("modelRoot");
    return this.root;
  }

  references(): References | undefined {
    this.count("references");
    return this.refs;
  }

  activeEditor(): EditorFacts | undefined {
    this.count("activeEditor");
    return this.editor;
  }

  async pickView(
    items: ViewPickItem[],
    options: { placeHolder: string },
  ): Promise<ViewPickItem | undefined> {
    this.events.push(`pick ${items.map((item) => item.view).join(",")} :: ${options.placeHolder}`);
    await this.held("pickView");
    return this.picked === undefined ? undefined : items[this.picked];
  }

  async offerGenerate(line: string): Promise<void> {
    this.events.push(`offer ${line}`);
    await this.held("offerGenerate");
  }
}

/** A copy of `examples/basic`: its manifest and model, and, when asked, its golden views. */
export interface DiagramsProject {
  root: string;
  modelRoot: string;
  viewsRoot: string;
  resolved: ResolvedProject;
}

/** `examples/basic`'s views as the generator writes them (`diagrams_golden/basic`). */
const BASIC_GOLDEN_VIEWS = path.join(
  PROJECT_ROOT,
  "..",
  "packages",
  "tools",
  "tests",
  "fixtures",
  "diagrams_golden",
  "basic",
);

/**
 * A temporary copy of `examples/basic` (its manifest, `views_root: views`, and its model)
 * under `os.tmpdir()`, with its golden views in `views/` when *views* is true. *manifest*
 * replaces the manifest's text. The caller removes `root`.
 */
export function diagramsProject(
  options: { views?: boolean; manifest?: string } = {},
): DiagramsProject {
  const root = fs.mkdtempSync(path.join(os.tmpdir(), "swcraft-diagrams-press-"));
  const manifestPath = path.join(root, "swcraft.yaml");
  fs.writeFileSync(
    manifestPath,
    options.manifest ?? fs.readFileSync(path.join(BASIC_PROJECT, "swcraft.yaml"), "utf8"),
    { encoding: "utf8" },
  );
  fs.cpSync(BASIC_MODEL, path.join(root, "model"), { recursive: true });
  const viewsRoot = path.join(root, "views");
  if (options.views === true) {
    fs.cpSync(BASIC_GOLDEN_VIEWS, viewsRoot, { recursive: true });
  }
  return {
    root,
    modelRoot: path.join(root, "model"),
    viewsRoot,
    resolved: { workspaceRoot: root, manifestPath, manifestRelPath: "swcraft.yaml" },
  };
}

// --- Test Tables and the extension's links: their fakes -----------------------------

/** The members of {@link FakeTestTablesPressHost} a test can hold open. */
type TestTablesPressHeldMember = "spawn" | "pickAnnotations";

/**
 * A {@link TestTablesPressHost} that answers from fields the test sets and appends one entry to
 * `events` per call that acts: `channel shown`, `indicator <id> <text>` and `indicator end <id>`
 * around the task, `spawn <executable> <argv> @ <cwd>`, `outcome <id> <label> <exit code>`,
 * `channel <line>`, `create <viewType> <title> <column> <preserveFocus> <options>`, and the
 * annotations pick's `pick <choices>`, `folder dialog` and `remember <value>`; each panel it
 * creates logs into the same `events` ({@link FakeTabPanel}). A query is counted in `queries`.
 * A spawn runs `onSpawn` (the CLI's writes), then answers `run`, or throws `spawnError`.
 */
export class FakeTestTablesPressHost
  extends HostRecorder<TestTablesPressHeldMember>
  implements TestTablesPressHost
{
  project: ResolvedProject | undefined;
  executablePath = "/opt/swcraft/bin/swcraft";
  run: SpawnCliResult = ran("");
  onSpawn: (() => void) | undefined;
  spawnError: Error | undefined;
  /** The workspace folder's stored answer; a string means the pick is not asked. */
  remembered: unknown = "";
  /** The choice the pick answers with; `undefined` dismisses it. */
  picked: AnnotationsPickItem["choice"] | undefined;
  /** What the folder dialog answers. */
  folder: string | undefined;
  readonly activeColumn = FAKE_COLUMNS.active;
  readonly panels: FakeTabPanel[] = [];

  constructor(project?: ResolvedProject) {
    super();
    this.project = project;
  }

  /** The one panel the press created. */
  get panel(): FakeTabPanel {
    assert.equal(this.panels.length, 1, "the press created one panel");
    return this.panels[0];
  }

  resolveManifestOrNotify(): ResolvedProject | undefined {
    this.count("resolveManifestOrNotify");
    return this.project;
  }

  annotationsHost(workspaceRoot: string, projectDir: string): TestTablesAnnotationsHost {
    this.count(`annotationsHost ${workspaceRoot} ${projectDir}`);
    return {
      projectDir,
      rememberedAnnotations: () => {
        this.count("rememberedAnnotations");
        return this.remembered;
      },
      pickAnnotations: async (items) => {
        this.events.push(`pick ${items.map((item) => item.choice).join(",")}`);
        await this.held("pickAnnotations");
        return items.find((item) => item.choice === this.picked);
      },
      pickAnnotationsFolder: async () => {
        this.events.push("folder dialog");
        return this.folder;
      },
      rememberAnnotations: async (value) => {
        this.events.push(`remember ${value}`);
        this.remembered = value;
      },
    };
  }

  executable(): string {
    return this.executablePath;
  }

  showChannel(): void {
    this.events.push("channel shown");
  }

  async withRunIndicator<T>(
    commandId: string,
    text: string,
    task: (report: (text: string) => void) => Promise<T>,
  ): Promise<T> {
    this.events.push(`indicator ${commandId} ${text}`);
    try {
      return await task((next) => this.events.push(`report ${next}`));
    } finally {
      this.events.push(`indicator end ${commandId}`);
    }
  }

  async spawn(executable: string, argv: string[], cwd: string): Promise<SpawnCliResult> {
    this.events.push(`spawn ${executable} ${argv.join(" ")} @ ${cwd}`);
    await this.held("spawn");
    if (this.spawnError !== undefined) {
      throw this.spawnError;
    }
    this.onSpawn?.();
    return this.run;
  }

  recordCliOutcome(commandId: string, label: string, run: RunOutput): boolean {
    this.events.push(`outcome ${commandId} ${label} ${run.exitCode}`);
    return mapExitCodeToOutcome(run.exitCode).kind === "success";
  }

  sharedChannelLine(line: string): void {
    this.events.push(`channel ${line}`);
  }

  createPanel(
    viewType: string,
    title: string,
    showOptions: { viewColumn: number; preserveFocus: boolean },
    options: TabPanelOptions,
  ): TabPanel {
    this.events.push(
      `create ${viewType} ${title} ${showOptions.viewColumn} ${showOptions.preserveFocus} ${JSON.stringify(options)}`,
    );
    const panel = new FakeTabPanel(this.events, viewType, title, showOptions, options);
    this.panels.push(panel);
    return panel;
  }
}

/** A mapped link as {@link FakeExtensionLinksHost}'s rule-link resolver answers it. */
export interface FakeLink extends MappedLink {
  text: string;
}

/** The members of {@link FakeExtensionLinksHost} a test can hold open. */
type ExtensionLinksHeldMember = "asExternalUri" | "openModelFile";

/**
 * An {@link ExtensionLinksHost} that answers from fields the test sets and appends one entry to
 * `events` per call that acts: `asExternal <address>`, `execute <command> <args as JSON>`,
 * `openExternal <address>`, `error <message>`, `inform <message>`, `warn <message>`, `channel
 * <line>` and `open model <storage name> <member> <column>`. The commands query and the readings
 * are counted in `queries`. `mapExternal` answers a mapping, or throws; `executeError` makes the
 * open throw; `externalOpens` is what the fallback answers.
 */
export class FakeExtensionLinksHost
  extends HostRecorder<ExtensionLinksHeldMember>
  implements ExtensionLinksHost<FakeLink>
{
  readonly extensionId: string;
  readonly activeColumn = FAKE_COLUMNS.active;
  root: string | undefined = undefined;
  home = path.join(os.tmpdir(), "swcraft-links-home");
  executablePath = "/opt/swcraft/bin/swcraft";
  guide: HelpGuide | undefined;
  model: string | undefined;
  mapExternal: (address: string) => string = (address) => address;
  commandList: readonly string[] = [];
  executeError: Error | undefined;
  externalOpens = true;
  resolver: RuleLinkResolver<FakeLink> | undefined;
  /** Every model file `openModelFile` was asked for, in order. */
  readonly openedTargets: ModelFileTarget[] = [];

  constructor(extensionId: string) {
    super();
    this.extensionId = extensionId;
  }

  workspaceRoot(): string | undefined {
    this.count("workspaceRoot");
    return this.root;
  }

  executable(): string {
    return this.executablePath;
  }

  homedir(): string {
    this.count("homedir");
    return this.home;
  }

  helpGuide(): HelpGuide | undefined {
    this.count("helpGuide");
    return this.guide;
  }

  modelRoot(): string | undefined {
    this.count("modelRoot");
    return this.model;
  }

  async asExternalUri(address: string): Promise<string> {
    this.events.push(`asExternal ${address}`);
    await this.held("asExternalUri");
    return this.mapExternal(address);
  }

  async commands(): Promise<readonly string[]> {
    this.count("commands");
    return this.commandList;
  }

  async executeCommand(command: string, args: readonly unknown[]): Promise<unknown> {
    this.events.push(`execute ${command} ${JSON.stringify(args)}`);
    if (this.executeError !== undefined) {
      throw this.executeError;
    }
    return undefined;
  }

  async openExternal(address: string): Promise<boolean> {
    this.events.push(`openExternal ${address}`);
    return this.externalOpens;
  }

  showError(message: string): void {
    this.events.push(`error ${message}`);
  }

  inform(message: string): void {
    this.events.push(`inform ${message}`);
  }

  warn(message: string): void {
    this.events.push(`warn ${message}`);
  }

  sharedChannelLine(line: string): void {
    this.events.push(`channel ${line}`);
  }

  async openModelFile(target: ModelFileTarget, column: number): Promise<unknown> {
    this.events.push(`open model ${target.storageName} ${target.member} ${column}`);
    this.openedTargets.push(target);
    await this.held("openModelFile");
    return column;
  }

  ruleLinkResolver(): RuleLinkResolver<FakeLink> | undefined {
    this.count("ruleLinkResolver");
    return this.resolver;
  }
}

// --- navigation: its fake -----------------------------------------------------------

/** The URI {@link FakeNavigationHost}'s documents carry: opaque to the flow, handed back. */
interface FakeUri {
  uri: string;
}

/** *file* read now as navigationFlow.ts reads a document: a saved `file` document by default. */
export function documentOf(
  file: string,
  options: { text?: string; isDirty?: boolean; scheme?: string } = {},
): DocumentFacts<FakeUri> {
  const text = options.text ?? fs.readFileSync(file, "utf8");
  return {
    scheme: options.scheme ?? "file",
    file,
    text: () => text,
    isDirty: options.isDirty ?? false,
    uri: { uri: `file://${file}` },
  };
}

/** A request's cancellation the test fires with `cancel()`; `listening` counts live listeners. */
export class FakeCancellation implements Cancellation {
  isCancellationRequested = false;
  listening = 0;
  private readonly listeners = new Set<() => void>();

  onCancellationRequested(listener: () => void): { dispose(): void } {
    this.listeners.add(listener);
    this.listening += 1;
    return {
      dispose: () => {
        if (this.listeners.delete(listener)) {
          this.listening -= 1;
        }
      },
    };
  }

  cancel(): void {
    this.isCancellationRequested = true;
    for (const listener of this.listeners) {
      listener();
    }
  }
}

/** The members of {@link FakeNavigationHost} a test can hold open. */
type NavigationHeldMember = "spawnCaptured";

/**
 * A {@link NavigationHost} that answers from fields the test sets and appends one entry to
 * `events` per call that acts: `spawn <executable> <argv> @ <cwd> <timeout ms>`, `inform
 * <message>` and `warn <message>`. The readings are counted in `queries`; `findingTarget`'s
 * questions are kept in `targetsAsked` and answered from `targets`, keyed by
 * `<uri> <rule> <message>`. A spawn keeps its signal in `signals`, then answers `capture`, or
 * throws `spawnError`.
 */
export class FakeNavigationHost
  extends HostRecorder<NavigationHeldMember>
  implements NavigationHost<FakeUri>
{
  root: string | undefined;
  model: string | undefined;
  executablePath = "/opt/swcraft/bin/swcraft";
  capture: ChildCapture = { exitCode: 0, spawnFailed: false, stdout: "", stderr: "" };
  spawnError: Error | undefined;
  readonly signals: AbortSignal[] = [];
  readonly targets = new Map<string, string>();
  readonly targetsAsked: string[] = [];

  workspaceRoot(): string | undefined {
    this.count("workspaceRoot");
    return this.root;
  }

  modelRoot(): string | undefined {
    this.count("modelRoot");
    return this.model;
  }

  executable(): string {
    this.count("executable");
    return this.executablePath;
  }

  async spawnCaptured(
    executable: string,
    argv: string[],
    cwd: string,
    timeoutMs: number,
    signal: AbortSignal,
  ): Promise<ChildCapture> {
    this.events.push(`spawn ${executable} ${argv.join(" ")} @ ${cwd} ${timeoutMs}`);
    this.signals.push(signal);
    await this.held("spawnCaptured");
    if (this.spawnError !== undefined) {
      throw this.spawnError;
    }
    return this.capture;
  }

  inform(message: string): void {
    this.events.push(`inform ${message}`);
  }

  warn(message: string): void {
    this.events.push(`warn ${message}`);
  }

  findingTarget(uri: FakeUri, rule: string, message: string): string | undefined {
    const key = `${uri.uri} ${rule} ${message}`;
    this.targetsAsked.push(key);
    return this.targets.get(key);
  }
}

/** One tab of the imports' tabs that {@link FakeTraceLinksHost} opens: its pages and a click. */
class FakeImportPanel implements ImportTabPanel {
  readonly pages: string[] = [];
  disposed = false;

  constructor(
    readonly title: string,
    private readonly log: string[],
    private readonly handlers: { message: (message: unknown) => void; disposed: () => void },
    private readonly shown: (panel: FakeImportPanel) => void,
  ) {}

  setHtml(html: string): void {
    this.pages.push(html);
    this.shown(this);
  }

  reveal(): void {
    this.log.push(`tab reveal ${this.title}`);
  }

  dispose(): void {
    if (!this.disposed) {
      this.disposed = true;
      this.handlers.disposed();
    }
  }

  /** The page shown now. */
  get page(): string {
    return this.pages[this.pages.length - 1] ?? "";
  }

  /** The live buttons' actions on the page now. */
  get live(): string[] {
    return [...this.page.matchAll(/<button [^>]*data-action="(\w+)">/g)].map((match) => match[1]);
  }

  /** Every action a page of this tab offered, live or disabled, in order. */
  get offered(): string[] {
    return this.pages.flatMap((page) =>
      [...page.matchAll(/data-action="(\w+)"/g)].map((match) => match[1]),
    );
  }

  /** What a click on *action* posts: the page's own token. */
  click(action: ImportAction): void {
    const token = /const token = "([0-9a-f]{32})"/.exec(this.page)?.[1];
    this.handlers.message({ action, token });
  }
}

/** The members of {@link FakeTraceLinksHost} a test can hold open. */
type TraceLinksHeldMember = "spawn" | "ask" | "listModel";

/**
 * A {@link TraceLinksHost} that answers from fields the test sets and appends one entry to
 * `events` per call that acts: `context <key> <value>`, `focus <id>`, `tree`, `view`,
 * `description <text>`, `watch <file>` and `unwatch <file>`, `inform`/`warn`/`error <message>`,
 * `ask <message> [<buttons>]`, `pick <title>`, `pickMany <title>`, `channel shown`, `channel
 * <line>`, `indicator <id> <text>` and `indicator end <id>` around the task, `spawn <argv> @
 * <cwd>` (` quiet` without the stdout echo), `list <cwd>`, `outcome <id> <label> <exit code>`,
 * `tab open <title>`, `preview <file> <line>`, `open <file>`, `markdown <file>` and `state <key>
 * <value as JSON>`. The readings are counted in `queries`. A spawn answers `onSpawn(argv)`, or
 * throws `spawnError`; a question answers the next of `answers`; a pick `onPick(items)`.
 */
export class FakeTraceLinksHost
  extends HostRecorder<TraceLinksHeldMember>
  implements TraceLinksHost
{
  project: ResolvedProject | undefined;
  directory: string | undefined;
  model: string | undefined;
  executablePath = "/opt/swcraft/bin/swcraft";
  /** Whether the proposals file is open with unsaved changes. */
  dirty = false;
  config: unknown;
  answers: (string | undefined)[] = [];
  onPick: (items: readonly PickItem[], title: string) => PickItem | undefined = () => undefined;
  onPickMany: (items: readonly PickItem[]) => PickItem[] | undefined = () => undefined;
  onSpawn: (argv: readonly string[]) => SpawnCliResult = () => ran("");
  spawnError: Error | undefined;
  listing: ListResult = { kind: "unavailable" };
  readonly stored = new Map<string, unknown>();
  readonly watchers = new Map<string, () => void>();
  readonly tabPanels: FakeImportPanel[] = [];
  private pageWaiters: {
    ready: (panel: FakeImportPanel) => boolean;
    resolve: (panel: FakeImportPanel) => void;
  }[] = [];
  private readonly tabs = new ImportTabs({
    openPanel: (title, handlers) => {
      this.events.push(`tab open ${title}`);
      const panel = new FakeImportPanel(title, this.events, handlers, (shown) => {
        const met = this.pageWaiters.filter((waiter) => waiter.ready(shown));
        this.pageWaiters = this.pageWaiters.filter((waiter) => !met.includes(waiter));
        for (const waiter of met) {
          waiter.resolve(shown);
        }
      });
      this.tabPanels.push(panel);
      return panel;
    },
    nonce: () => "nonce",
  });

  readonly workspaceState: TraceWorkspaceState = {
    get: (key) => {
      this.count(`state ${key}`);
      return this.stored.get(key);
    },
    update: async (key, value) => {
      this.events.push(`state ${key} ${JSON.stringify(value)}`);
      this.stored.set(key, value);
    },
  };

  constructor(project?: ResolvedProject) {
    super();
    this.project = project;
    this.directory = project === undefined ? undefined : path.dirname(project.manifestPath);
  }

  projectDir(): string | undefined {
    this.count("projectDir");
    return this.directory;
  }

  modelRoot(): string | undefined {
    this.count("modelRoot");
    return this.model;
  }

  references(): References {
    this.count("references");
    return shippedReferences();
  }

  resolveManifestOrNotify(): ResolvedProject | undefined {
    this.count("resolveManifestOrNotify");
    return this.project;
  }

  executable(): string {
    this.count("executable");
    return this.executablePath;
  }

  setContext(key: string, value: unknown): void {
    this.events.push(`context ${key} ${String(value)}`);
  }

  async focusView(id: string): Promise<void> {
    this.events.push(`focus ${id}`);
  }

  refreshTree(): void {
    this.events.push("tree");
  }

  treeChanged(): void {
    this.events.push("view");
  }

  setDescription(text: string): void {
    this.events.push(`description ${text}`);
  }

  dirtyDocument(file: string): boolean {
    this.count(`dirty ${file}`);
    return this.dirty;
  }

  sameFile(left: string, right: string): boolean {
    this.count("sameFile");
    try {
      return fs.realpathSync.native(left) === fs.realpathSync.native(right);
    } catch {
      return path.resolve(left) === path.resolve(right);
    }
  }

  watchFile(file: string, onChange: () => void): Disposal {
    this.events.push(`watch ${file}`);
    this.watchers.set(file, onChange);
    return {
      dispose: () => {
        this.events.push(`unwatch ${file}`);
        this.watchers.delete(file);
      },
    };
  }

  inform(message: string): void {
    this.events.push(`inform ${message}`);
  }

  warn(message: string): void {
    this.events.push(`warn ${message}`);
  }

  showError(message: string): void {
    this.events.push(`error ${message}`);
  }

  async ask(message: string, buttons: readonly string[]): Promise<string | undefined> {
    this.events.push(`ask ${message} [${buttons.join("|")}]`);
    await this.held("ask");
    return this.answers.shift();
  }

  async pick<T extends PickItem>(
    items: readonly T[],
    options: { title: string },
  ): Promise<T | undefined> {
    this.events.push(`pick ${options.title}`);
    return this.onPick(items, options.title) as T | undefined;
  }

  async pickMany<T extends PickItem>(
    items: readonly T[],
    options: { title: string },
  ): Promise<T[] | undefined> {
    this.events.push(`pickMany ${options.title}`);
    return this.onPickMany(items) as T[] | undefined;
  }

  configuration(workspaceRoot: string, setting: string): unknown {
    this.count(`configuration ${workspaceRoot} ${setting}`);
    return this.config;
  }

  showChannel(): void {
    this.events.push("channel shown");
  }

  sharedChannelLine(line: string): void {
    this.events.push(`channel ${line}`);
  }

  async withRunIndicator<T>(
    commandId: string,
    text: string,
    task: (report: (text: string) => void) => Promise<T>,
  ): Promise<T> {
    this.events.push(`indicator ${commandId} ${text}`);
    try {
      return await task((next) => this.events.push(`report ${next}`));
    } finally {
      this.events.push(`indicator end ${commandId}`);
    }
  }

  async spawn(
    executable: string,
    argv: string[],
    cwd: string,
    options?: { echoStdout?: boolean },
  ): Promise<SpawnCliResult> {
    assert.equal(executable, this.executablePath);
    this.events.push(
      `spawn ${argv.join(" ")} @ ${cwd}${options?.echoStdout === false ? " quiet" : ""}`,
    );
    await this.held("spawn");
    if (this.spawnError !== undefined) {
      throw this.spawnError;
    }
    return this.onSpawn(argv);
  }

  async listModel(
    executable: string,
    workspaceRoot: string,
    manifestRelPath: string,
  ): Promise<ListResult> {
    assert.equal(executable, this.executablePath);
    this.events.push(`list ${manifestRelPath} @ ${workspaceRoot}`);
    await this.held("listModel");
    return this.listing;
  }

  recordCliOutcome(commandId: string, label: string, run: RunOutput): boolean {
    this.events.push(`outcome ${commandId} ${label} ${run.exitCode}`);
    return mapExitCodeToOutcome(run.exitCode).kind === "success";
  }

  importTabs(): ImportTabs {
    return this.tabs;
  }

  /**
   * Resolve with the first tab whose page satisfies *ready*: one shown already, or the next page
   * set. A test awaits the page itself, not a count of turns, because a flow reaches its tab
   * through real file I/O whose duration no number of turns bounds.
   */
  pageWhere(ready: (panel: FakeImportPanel) => boolean): Promise<FakeImportPanel> {
    const now = this.tabPanels.find(ready);
    if (now !== undefined) {
      return Promise.resolve(now);
    }
    return new Promise((resolve) => {
      this.pageWaiters.push({ ready, resolve });
    });
  }

  async renderImportReport(): Promise<ImportReportRendering> {
    this.count("renderImportReport");
    return { kind: "plain" };
  }

  async openPreviewTab(file: string, line: number): Promise<void> {
    this.events.push(`preview ${file} ${line}`);
  }

  async openDocument(file: string): Promise<void> {
    this.events.push(`open ${file}`);
  }

  async markdownPreview(file: string): Promise<void> {
    this.events.push(`markdown ${file}`);
  }
}

/**
 * A {@link ReviewTabsHost} over a reviews directory the test names, answering from fields the
 * test sets and appending one entry to `events` per call that acts: `context <key> <value>`,
 * `badge <value> <tooltip>` or `badge none`, `tree changed`, `no project`, and `create
 * <viewType> <title> <column> <preserveFocus> <options>`; each panel it creates logs into the
 * same `events` ({@link FakeTabPanel}). The readings are counted in `queries`.
 */
export class FakeReviewTabsHost extends HostRecorder<never> implements ReviewTabsHost {
  /** The real paths of the window's manifests; none means no project is detected. */
  manifests: string[];
  /** The clock `liveReviews` reads. */
  nowMs = Date.now();
  readonly activeColumn = FAKE_COLUMNS.active;
  readonly panels: FakeTabPanel[] = [];
  readonly errors: string[] = [];

  constructor(
    readonly reviews: string,
    manifests: string[] = [],
  ) {
    super();
    this.manifests = manifests;
  }

  reviewsDir(): string {
    this.count("reviewsDir");
    return this.reviews;
  }

  manifestRealPaths(): string[] {
    this.count("manifestRealPaths");
    return [...this.manifests];
  }

  resolveManifestOrNotify(): ResolvedProject | undefined {
    this.count("resolveManifestOrNotify");
    this.events.push("no project");
    return undefined;
  }

  setContext(key: string, value: unknown): void {
    this.events.push(`context ${key} ${String(value)}`);
  }

  createPanel(
    viewType: string,
    title: string,
    showOptions: { viewColumn: number; preserveFocus: boolean },
    options: TabPanelOptions,
  ): TabPanel {
    this.events.push(
      `create ${viewType} ${title} ${showOptions.viewColumn} ${showOptions.preserveFocus} ${JSON.stringify(options)}`,
    );
    const panel = new FakeTabPanel(this.events, viewType, title, showOptions, options);
    this.panels.push(panel);
    return panel;
  }

  treeChanged(): void {
    this.events.push("tree changed");
  }

  setBadge(badge: ReviewBadge | undefined): void {
    this.events.push(badge === undefined ? "badge none" : `badge ${badge.value} ${badge.tooltip}`);
  }

  now(): number {
    return this.nowMs;
  }

  logError(line: string): void {
    this.errors.push(line);
  }
}

// --- navigationCore's tests: the helpers more than one of its test files uses ---

export const MODEL_ROOT = path.resolve("/projects/vc/model");

export function shippedText(): string {
  return fs.readFileSync(path.join(SCHEMAS_DIR, "references.json"), "utf8");
}

export function shipped(): References {
  return loadReferences(shippedText());
}

/** The text of *lines*, and the 0-based index of the line holding *marker*. */
export function doc(lines: string[]): string {
  return `${lines.join("\n")}\n`;
}

export function lineOf(text: string, needle: string, occurrence = 0): number {
  const lines = text.split("\n");
  let seen = 0;
  for (let i = 0; i < lines.length; i += 1) {
    if (lines[i].includes(needle)) {
      if (seen === occurrence) {
        return i;
      }
      seen += 1;
    }
  }
  throw new Error(`no line holds ${needle} (#${occurrence})`);
}

export function edge(refs: References, field: string): ReferenceEdge {
  const found = refs.references.find((candidate) => candidate.field === field);
  assert.ok(found, `no edge ${field}`);
  return found;
}

/**
 * A fake file system over *files* (absolute path → text). Case-insensitive by
 * default, as macOS's and Windows's are; `caseSensitive` answers the exact
 * spelling only, as Linux does.
 */
export function fakeReader(files: Record<string, string>, caseSensitive = false): Reader {
  const fold = (value: string) => (caseSensitive ? value : value.toLowerCase());
  const find = (filePath: string) =>
    Object.keys(files).find((candidate) => fold(candidate) === fold(filePath));
  return {
    readText: (filePath) => {
      const found = find(filePath);
      return found === undefined ? undefined : files[found];
    },
    listDir: (directory) => {
      const prefix = `${directory}${path.sep}`;
      const entries = new Set<string>();
      for (const candidate of Object.keys(files)) {
        if (fold(candidate).startsWith(fold(prefix))) {
          entries.add(candidate.slice(prefix.length).split(path.sep)[0]);
        }
      }
      return entries.size === 0 ? undefined : [...entries];
    },
  };
}

export function at(...parts: string[]): string {
  return path.join(MODEL_ROOT, ...parts);
}

export function layer(refs: References, name: string): LayerFacts {
  const found = refs.layers.get(name);
  assert.ok(found, `no layer ${name}`);
  return found;
}

export function impactDoc(matched: object, schemaVersion: unknown = 3): string {
  return JSON.stringify({ schemaVersion, name: "X", direction: "dependents", depth: 1, matched });
}

export function capture(overrides: Partial<ChildCapture>): ChildCapture {
  return { exitCode: 0, spawnFailed: false, stdout: "", stderr: "", ...overrides };
}

export const OPTIONS = { cancelled: false, executable: "/opt/swcraft/bin/swcraft" };

export const INDENTED_MEMORY = doc([
  "name: RAM",
  "kind: memory",
  "accessible:",
  "  - Core0",
  "  - 'Core1'",
  '  - "Core#2" # a comment',
  "size: 1",
]);

export const INDENTLESS_MEMORY = doc([
  "name: RAM",
  "kind: memory",
  "accessible:",
  "- Core0",
  "- 'Core1'",
  '- "Core#2" # a comment',
  "size: 1",
]);

/** The range of *value* on the *occurrence*-th line of *text* holding *needle*. */
export function rangeOf(text: string, needle: string, value: string, occurrence = 0) {
  const line = lineOf(text, needle, occurrence);
  const start = text.split("\n")[line].indexOf(value);
  assert.notEqual(start, -1);
  return { line, start, end: start + value.length };
}

/** ExampleSWC links the requirement three times; ExampleConsumerSWC in a flow list only. */
export function requirementDependents(): Reader {
  return fakeReader({
    [at("requirements", "REQ_EXAMPLE_001.yaml")]: doc(["id: REQ_EXAMPLE_001", "version: 1"]),
    [at("swc", "example", "ExampleSWC.yaml")]: doc([
      "name: ExampleSWC",
      "ports:",
      "  - name: pOut",
      "    satisfies:",
      "      - REQ_EXAMPLE_001",
      "runnables:",
      "  - name: ExampleRun",
      "    satisfies:",
      "      - REQ_EXAMPLE_001@x",
      "satisfies:",
      "- REQ_EXAMPLE_001@1",
    ]),
    [at("swc", "example", "ExampleConsumerSWC.yaml")]: doc([
      "name: ExampleConsumerSWC",
      "satisfies: [REQ_EXAMPLE_001@1]",
    ]),
  });
}
