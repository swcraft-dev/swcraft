// The boundary between the VS Code adapters and the vscode-free modules, read from each
// production module's imports. Only an adapter can be loaded by VS Code alone; every other module
// runs under plain `node --test`, and an adapter never imports the command adapter or the entry
// point, so no import cycle forms.
//
// What it does not reach: a computed specifier (`importedModules()`'s limits), and what an
// adapter does: `*Adapter.ts` is a name, not a check of its content.

import assert from "node:assert/strict";
import * as path from "node:path";
import { test } from "node:test";
import * as ts from "typescript";

import {
  assertNoProductionModuleNames,
  importedModules,
  isAdapterModule,
  productionModules,
  readSource,
  sweptModules,
  withoutCommentLines,
} from "./testSupport";

/** The `src/` basename a relative specifier names (`./commands` → `commands.ts`), else `undefined`. */
function localModule(specifier: string): string | undefined {
  const match = /^\.\/([\w.]+?)(?:\.(?:ts|js))?$/.exec(specifier);
  return match === null ? undefined : `${match[1]}.ts`;
}

/** The imports of *module* (a `src/` basename) with *source* as its text that break the rule. */
function boundaryViolations(module: string, source: string): string[] {
  const entryPoints = new Set(["commands.ts", "extension.ts"]);
  return importedModules(source).filter((specifier) => {
    const local = localModule(specifier);
    if (entryPoints.has(module)) {
      return false;
    }
    if (isAdapterModule(module)) {
      return local !== undefined && entryPoints.has(local);
    }
    return specifier === "vscode" || (local !== undefined && isAdapterModule(local));
  });
}

test("only extension.ts, commands.ts and the *Adapter.ts modules import 'vscode', and no adapter imports those two", () => {
  for (const module of productionModules()) {
    assert.deepEqual(
      boundaryViolations(module, readSource(path.posix.join("src", module))),
      [],
      `${module} imports across the adapter boundary`,
    );
  }
});

test("the boundary check flags each kind of crossing and passes the allowed imports", () => {
  const vscode = 'import * as vscode from "vscode";\n';
  const crossings: [string, string][] = [
    ["someCore.ts", vscode],
    ["someCore.ts", 'import type { TreeItem } from "vscode";\n'],
    ["someCore.ts", 'const vscode = require("vscode");\n'],
    ["someCore.ts", 'import { registerCommands } from "./commands";\n'],
    ["someCore.ts", 'import { activate } from "./extension";\n'],
    ["someCore.ts", 'import { registerReportView } from "./reportViewsAdapter";\n'],
    ["reportViewsAdapter.ts", 'import { registerCommands } from "./commands";\n'],
    ["reportViewsAdapter.ts", 'import { activate } from "./extension.js";\n'],
  ];
  for (const [module, source] of crossings) {
    assert.notDeepEqual(boundaryViolations(module, source), [], `${module}: ${source}`);
  }
  const allowed: [string, string][] = [
    ["someCore.ts", 'import { resourceNodes } from "./resourceCore";\n'],
    ["reportViewsAdapter.ts", `${vscode}import { ResourceView } from "./resourceView";\n`],
    ["commands.ts", `${vscode}import { registerReportView } from "./reportViewsAdapter";\n`],
    ["extension.ts", `${vscode}import { registerCommands } from "./commands";\n`],
  ];
  for (const [module, source] of allowed) {
    assert.deepEqual(boundaryViolations(module, source), [], `${module}: ${source}`);
  }
});

// --- token bans over the production modules --------------------------

test("every spawn is the resolved executable, never an interpreter", () => {
  // The spellings an interpreter resolution would have to bring back; none is in the source.
  assertNoProductionModuleNames(
    [".proto/shims", "swcraft_tools.cli", "swcraft_mcp.server"],
    "every spawn is the resolved executable, never an interpreter",
  );
});

test("the spawning modules rewrite no environment variable of a CLI run", () => {
  // A CLI run, a Diagrams generation included, gets cliEnv() and nothing of its own: the
  // spellings a rewrite would bring back. `BROWSER:` is the key, since helpLinks.ts names the
  // word in two command ids. The modules read are those importing `node:child_process`; what
  // this does not reach: a spawn through a module that imports none (a child started by another
  // module's export is read in that module).
  const spawning = productionModules().filter((module) =>
    importedModules(readSource(path.posix.join("src", module))).some(
      (specifier) => specifier === "node:child_process" || specifier === "child_process",
    ),
  );
  for (const module of ["cliRun.ts", "extensionLinks.ts"]) {
    assert.ok(spawning.includes(module), `${module} is read as a spawning module`);
  }
  for (const module of spawning) {
    const source = withoutCommentLines(readSource(path.posix.join("src", module)));
    for (const spelling of [
      "NO_COLOR",
      "BROWSER:",
      '"TEST"',
      "TEST: ",
      'mkdtempSync(path.join(os.tmpdir(), "swcraft-diagrams-',
    ]) {
      assert.equal(source.includes(spelling), false, `${module} spells ${spelling}`);
    }
  }
});

test("no production module shows a run's progress in a notification", () => {
  // A run is shown in the panel and the status bar (`RunServices.withRunIndicator`), never in a
  // popup.
  assertNoProductionModuleNames(
    ["ProgressLocation.Notification"],
    "a run is shown in the panel and the status bar, never in a notification",
  );
});

test("the Learn more button's text is written once, in runServices.ts", () => {
  const writers = productionModules().filter((module) =>
    withoutCommentLines(readSource(path.posix.join("src", module))).includes('"Learn more"'),
  );
  assert.deepEqual(writers, ["runServices.ts"]);
  const source = withoutCommentLines(readSource("src/runServices.ts"));
  assert.equal(source.split('"Learn more"').length - 1, 1, "the button's text is written once");
});

/** Each swept module writing *spelling*, with its count. */
function writersOf(spelling: string): Array<[string, number]> {
  return sweptModules().flatMap((module): Array<[string, number]> => {
    const count =
      withoutCommentLines(readSource(path.posix.join("src", module))).split(spelling).length - 1;
    return count === 0 ? [] : [[module, count]];
  });
}

/** Each swept module whose text matches *pattern* (a global regex), with its count. */
function matchersOf(pattern: RegExp): Array<[string, number]> {
  return sweptModules().flatMap((module): Array<[string, number]> => {
    const count = (
      withoutCommentLines(readSource(path.posix.join("src", module))).match(pattern) ?? []
    ).length;
    return count === 0 ? [] : [[module, count]];
  });
}

test("one views_root queue per window, with three tasks: Build's queueViewsRootWrite member, the Diagrams press's and the traceability tab's", () => {
  // Every views_root writer of a window waits its turn in one SerialRunner; the traceability
  // tab's runs wait there too, since Build's clean-outputs empties dist_root. What the three queued
  // tasks run is buildFlow.test.ts's, diagramsPress.test.ts's and tracePageTab.test.ts's; that the press spawns nothing
  // else is its private `runGenerateDiagrams` (tsc), and that a save generates nothing is
  // modelChanges.test.ts's. What this does not reach: two windows on one folder, a terminal run,
  // and which host member each `viewsRootWrites.run(` is (the hosts' one-expression rule).
  assert.deepEqual(writersOf("new SerialRunner("), [["commands.ts", 1]], "one runner per window");
  assert.deepEqual(
    writersOf("viewsRootWrites.run("),
    [["commands.ts", 3]],
    "exactly three serialised tasks: Build's run, a Diagrams press's generate diagrams run and the traceability tab's generate trace run",
  );
});

test("no production module writes the editor's URI scheme as a literal", () => {
  // A rule link is built on `vscode.env.uriScheme` (`ruleLinkMapper()`'s *scheme*), so an Insiders
  // or VSCodium window links to itself; extensionLinks.test.ts drives the map on a given scheme.
  // What this does not reach: a scheme spelled any other way than a `vscode://` string literal.
  assert.deepEqual(writersOf('"vscode://'), [], "no double-quoted vscode:// literal");
  assert.deepEqual(writersOf("'vscode://"), [], "no single-quoted vscode:// literal");
});

/**
 * Each swept module declaring a top-level `registerCommands` function, with *pattern*'s count in
 * that declaration's body as the TypeScript parser bounds it, so a helper defined after it (an
 * arrow assigned to a `const` included) is never read as part of it.
 */
function registeringMatchersOf(pattern: RegExp): Array<[string, number]> {
  return sweptModules().flatMap((module): Array<[string, number]> => {
    const file = ts.createSourceFile(
      module,
      readSource(path.posix.join("src", module)),
      ts.ScriptTarget.Latest,
      true,
    );
    const bodies = file.statements.flatMap((statement) =>
      ts.isFunctionDeclaration(statement) &&
      statement.name?.text === "registerCommands" &&
      statement.body !== undefined
        ? [statement.body.getText(file)]
        : [],
    );
    if (bodies.length === 0) {
      return [];
    }
    assert.equal(bodies.length, 1, `${module} declares registerCommands more than once`);
    return [[module, (withoutCommentLines(bodies[0]).match(pattern) ?? []).length]];
  });
}

test("one UriHandler per extension, registered in registerCommands and handed to ExtensionLinks", () => {
  // VS Code takes one handler per extension, and the `onUri` activation event wakes the extension
  // for it (packageCommands.test.ts), so the registration sits in `registerCommands()`, which
  // activation runs; its two routes are `ExtensionLinks.handleUri`'s (extensionLinks.test.ts). What
  // this does not reach: that `extensionLinks` is the instance built just before it (one
  // expression), and the call's spelling in a string literal of that body, which still counts.
  assert.deepEqual(writersOf("registerUriHandler("), [["commands.ts", 1]]);
  assert.deepEqual(
    registeringMatchersOf(
      /\bvscode\.window\.registerUriHandler\(\s*\{\s*handleUri:\s*\(uri\)\s*=>\s*extensionLinks\.handleUri\(uri\)\s*,?\s*\}\s*,?\s*\)/g,
    ),
    [["commands.ts", 1]],
  );
});

test("the links store's approvals file is the panel's one write site, and no other rename touches a model", () => {
  // A rename is how a file is replaced whole; the Link Requirements tab renames into place only a
  // document's approvals file in the links store (linkingStore.test.ts drives the lock, the byte
  // check, the exclusive sibling and the rename), and
  // onboarding its agent files, the panel review its own `panel.json` in the user's SWCraft home. What this does not reach: a write through another spelling
  // (`fs.writeFileSync` straight onto a model file), and which file a rename names.
  assert.deepEqual(writersOf("fs.renameSync("), [
    ["linkingStore.ts", 1],
    ["onboarding.ts", 1],
    ["reviewCore.ts", 1],
  ]);
});

test("no command of the extension splits the editor, the diagrams' and the traceability tabs aside", () => {
  // Every file the Resources view and the Impact view open is the active group's preview tab
  // (reportViewsAdapter.ts's `showPreviewTab`, `ViewColumn.Active`); the two splits are the diagrams' tab and the
  // traceability tab opening a file beside themselves (diagramsTabPanel.test.ts,
  // tracePageTab.test.ts), their columns mapped in diagramsAdapter.ts and in commands.ts's
  // traceability host. What this does not reach: a split through another spelling than
  // `ViewColumn.Beside`.
  assert.deepEqual(writersOf("ViewColumn.Beside"), [
    ["commands.ts", 1],
    ["diagramsAdapter.ts", 1],
  ]);
});

test("one production module writes a review decision: writeDecision is called in reviewTabs.ts alone", () => {
  // The review tab's answer is the only write of a decision (reviewTabs.test.ts drives it, and
  // that the open and refresh commands write none); reviewCore.ts holds the declaration. What
  // this does not reach: a decision file written by hand through `fs`, and which of the module's
  // methods makes the one call (reviewTabs.test.ts's).
  assert.deepEqual(writersOf("function writeDecision("), [["reviewCore.ts", 1]]);
  assert.deepEqual(writersOf("writeDecision("), [
    ["reviewCore.ts", 1],
    ["reviewTabs.ts", 1],
  ]);
});

test("one production module writes panel.json: the re-read's", () => {
  // A server refuses every change plan until the file is there; reviewTabs.test.ts drives when the
  // re-read writes it. So no one line of the registration carries it: any of its re-reads does, the
  // first, the timer's or an event's. That the registration starts one is reviewActivation.test.ts's.
  assert.deepEqual(writersOf("writePanelRecord("), [
    ["reviewCore.ts", 1],
    ["reviewTabs.ts", 1],
  ]);
});

test("a quick fix is never preferred and nothing listens to a save", () => {
  // A preferred action is applied unpicked by Auto Fix, and a save listener would apply or run
  // something on a save; navigationFlow.test.ts drives the fixes themselves. What this does not
  // reach: an action made preferred through another spelling, and the providers' registration
  // options (the `QuickFix` kind), which no gated test reads.
  assert.deepEqual(writersOf("isPreferred"), [], "no code action is marked preferred");
  assert.deepEqual(writersOf("onDidSaveTextDocument"), [], "no module listens to a save");
});

test("the lenses are complete when provided, and one emitter redraws them after a press or a reload", () => {
  // A per-document `impact` run held the lens row for seconds on a large project, so no lens is
  // resolved later; the one refresh is the diagrams' index, which changes outside the model
  // watch. Who calls `refreshLenses` is diagramsPress.test.ts's and diagramsTabPanel.test.ts's.
  // What this does not reach: which host each `refreshLenses` member belongs to, and that the
  // emitter handed to the provider is the one `refreshDiagramLenses` fires.
  assert.deepEqual(writersOf("resolveCodeLens"), [], "no lens is resolved later");
  assert.deepEqual(writersOf("onDidChangeCodeLenses"), [["navigationAdapter.ts", 1]]);
  const fires = callSites(
    (call) =>
      ts.isPropertyAccessExpression(call.expression) &&
      call.expression.name.text === "fire" &&
      ts.isIdentifier(call.expression.expression) &&
      call.expression.expression.text === "diagramLensChanges",
  );
  assert.deepEqual(
    fires.map(({ module, inside }) => [module, inside]),
    [["commands.ts", "refreshDiagramLenses"]],
    "the emitter is fired in refreshDiagramLenses alone",
  );
  // Called in the two hosts' `refreshLenses` members, nothing else.
  const refreshes = callSites(
    (call) => ts.isIdentifier(call.expression) && call.expression.text === "refreshDiagramLenses",
  );
  assert.deepEqual(
    refreshes.map(({ module, member }) => [module, member]),
    [
      ["commands.ts", "refreshLenses"],
      ["commands.ts", "refreshLenses"],
    ],
  );
});

/** A call of a production module: the module, the function declaration and the property it sits in. */
interface CallSite {
  module: string;
  inside: string | undefined;
  member: string | undefined;
  call: ts.CallExpression;
}

/**
 * Every call matching *matches* in *source*, with the function declaration and the property it
 * sits in.
 */
function callSitesIn(
  module: string,
  source: string,
  matches: (call: ts.CallExpression) => boolean,
): CallSite[] {
  const found: CallSite[] = [];
  const file = ts.createSourceFile(module, source, ts.ScriptTarget.Latest, true);
  const visit = (node: ts.Node, inside?: string, member?: string): void => {
    const within = ts.isFunctionDeclaration(node) ? node.name?.text : inside;
    const property =
      ts.isPropertyAssignment(node) && ts.isIdentifier(node.name) ? node.name.text : member;
    if (ts.isCallExpression(node) && matches(node)) {
      found.push({ module, inside: within, member: property, call: node });
    }
    ts.forEachChild(node, (child) => visit(child, within, property));
  };
  visit(file);
  return found;
}

/** Every call matching *matches* in the swept modules. */
function callSites(matches: (call: ts.CallExpression) => boolean): CallSite[] {
  return sweptModules().flatMap((module) =>
    callSitesIn(module, readSource(path.posix.join("src", module)), matches),
  );
}

/** Each `loadReferences(…)` call of *source*, as its first argument. */
function loadReferencesCalls(module: string, source: string): ts.Expression[] {
  return callSitesIn(
    module,
    source,
    (call) => ts.isIdentifier(call.expression) && call.expression.text === "loadReferences",
  ).map(({ call }) => call.arguments[0]);
}

/** Whether *node* is `referencesArtifactPath(…)`. */
function isArtifactPathCall(node: ts.Node): boolean {
  return (
    ts.isCallExpression(node) &&
    ts.isIdentifier(node.expression) &&
    node.expression.text === "referencesArtifactPath"
  );
}

/** The initializers of every `const|let <name> = …` declaration in *file*. */
function declaredAs(file: ts.SourceFile, name: string): ts.Expression[] {
  const found: ts.Expression[] = [];
  const visit = (node: ts.Node): void => {
    if (
      ts.isVariableDeclaration(node) &&
      ts.isIdentifier(node.name) &&
      node.name.text === name &&
      node.initializer !== undefined
    ) {
      found.push(node.initializer);
    }
    ts.forEachChild(node, visit);
  };
  visit(file);
  return found;
}

test("the reference table's path is spelled once, and every reader reads it through referencesArtifactPath", () => {
  // The installed table is the one `schemas/references.json`: one function joins its name onto a
  // path, and every `loadReferences(` call of the extension reads that function's answer, directly
  // or through a constant declared from it. navigationCore.ts declares `loadReferences` and calls
  // it nowhere; the tests' own modules are not read. What this does not reach: a
  // reader that resolves the name to another file, and a parameter that carries the path (Check
  // Model's host's `artifactPath`), which is matched by its name to the constant registerCommands
  // declares and hands it (the hand-over's sweeps, *one diagnostic collection, and the reference
  // table read per run…* below).
  assert.deepEqual(
    writersOf("REFERENCES_ARTIFACT"),
    [["commands.ts", 2]],
    "declared and joined once",
  );
  const joins = callSites((call) =>
    call.arguments.some(
      (argument) => ts.isIdentifier(argument) && argument.text === "REFERENCES_ARTIFACT",
    ),
  );
  assert.deepEqual(
    joins.map(({ module, inside }) => [module, inside]),
    [["commands.ts", "referencesArtifactPath"]],
    "the table's name is joined onto a path inside referencesArtifactPath alone",
  );
  const readers: string[] = [];
  for (const module of sweptModules()) {
    const source = readSource(path.posix.join("src", module));
    const calls = loadReferencesCalls(module, source);
    if (calls.length > 0) {
      readers.push(module);
    }
    for (const argument of calls) {
      assert.ok(
        ts.isCallExpression(argument) &&
          ts.isPropertyAccessExpression(argument.expression) &&
          argument.expression.getText() === "fs.readFileSync",
        `${module}: loadReferences(${argument.getText()}) reads the file it names`,
      );
      const file = argument.arguments[0];
      if (ts.isIdentifier(file)) {
        const declarations = declaredAs(argument.getSourceFile(), file.text);
        assert.ok(
          declarations.length > 0 && declarations.every(isArtifactPathCall),
          `${module}: ${file.text} is declared from referencesArtifactPath(…) alone`,
        );
      } else {
        assert.ok(
          isArtifactPathCall(file),
          `${module}: ${file.getText()} is referencesArtifactPath(…)`,
        );
      }
    }
  }
  assert.deepEqual(readers, ["commands.ts"], "the table is read in commands.ts alone");
});

test("the table's loop is the one registration path, and the retired lens command is named nowhere", () => {
  // Every command is an entry of commandTable.ts (its ids and calls are commandTable.test.ts's and
  // packageCommands.test.ts's); commands.ts hands each to VS Code in one loop. What this does not
  // reach: that the loop runs (the activation smoke runs it), and a registration spelled another
  // way than `registerCommand(`.
  assert.deepEqual(writersOf("registerCommand("), [["commands.ts", 1]]);
  assert.deepEqual(writersOf("swcraft.showCountedReferences"), []);
});

test("two output channels, the guide's from its exported name and disposed with the extension", () => {
  // `swcraft docs` logs one line per HTTP request for as long as the server is up; in the shared
  // `SWCraft` channel those lines would land between every later command's answer. A Diagrams
  // press is one CLI run, so its transcript belongs in the shared channel and has no channel of
  // its own. What Open Guide does with the guide controller it is handed is commandTable.test.ts's;
  // what `serveGuideTo()` does with the channel is guideServer.test.ts's. What this does not reach:
  // which of the two channels a host member writes (the hosts' one-expression rule).
  // Each is created and disposed in registerCommands(), which activation runs, and nowhere else.
  assert.deepEqual(writersOf("createOutputChannel("), [["commands.ts", 2]]);
  assert.deepEqual(registeringMatchersOf(/\bcreateOutputChannel\(/g), [["commands.ts", 2]]);
  assert.deepEqual(writersOf("createOutputChannel(GUIDE_OUTPUT_CHANNEL_NAME)"), [
    ["commands.ts", 1],
  ]);
  assert.deepEqual(writersOf("DIAGRAMS_OUTPUT_CHANNEL_NAME"), []);
  assert.deepEqual(writersOf("diagramsChannel"), []);
  const guideDisposed = /context\.subscriptions\.push\(\s*guideChannel\s*,?\s*\)/g;
  assert.deepEqual(matchersOf(guideDisposed), [["commands.ts", 1]]);
  assert.deepEqual(registeringMatchersOf(guideDisposed), [["commands.ts", 1]]);
  // The guide's channel is the one created from its name, and every guide session is paired with
  // it, never with the shared one: the table's guide controller (Open Guide) and the help links'.
  const guideCreated =
    /\bconst guideChannel = vscode\.window\.createOutputChannel\(GUIDE_OUTPUT_CHANNEL_NAME\);/g;
  assert.deepEqual(registeringMatchersOf(guideCreated), [["commands.ts", 1]]);
  const paired = /\bsession:\s*guideSession,\s*channel:\s*guideChannel\s*,?\s*\}/g;
  assert.deepEqual(matchersOf(/\bsession:\s*guideSession\b/g), [["commands.ts", 2]]);
  assert.deepEqual(matchersOf(paired), [["commands.ts", 2]]);
  assert.deepEqual(
    registeringMatchersOf(
      /\bguide:\s*\{\s*session:\s*guideSession,\s*channel:\s*guideChannel\s*,?\s*\}/g,
    ),
    [["commands.ts", 1]],
    "the command table's guide controller is handed the guide's own channel",
  );
  assert.deepEqual(
    registeringMatchersOf(
      /\bhelpGuide = \{\s*session:\s*guideSession,\s*channel:\s*guideChannel\s*\}/g,
    ),
    [["commands.ts", 1]],
    "the help links' guide is handed the guide's own channel",
  );
});

test("one diagnostic collection, and the reference table read per run, never at registration", () => {
  // A damaged references.json must take no command with it: every `loadReferences(` call sits in
  // a host's `references` member, read per run (checkModelFlow.test.ts's *the reference table is
  // read per run…*), or in registerNavigation, which activate() guards. Check Model's host is
  // handed the path registerCommands declares, and Check Model and Build are built on their own
  // hosts; their two commands are commandTable.test.ts's bindings. What this does not reach: a
  // host member that reads a table it was not handed, and the matched spellings' meaning beyond
  // their text.
  // The collection is created in registerCommands(), which activation runs, and nowhere else.
  assert.deepEqual(writersOf("createDiagnosticCollection("), [["commands.ts", 1]]);
  const created = /createDiagnosticCollection\(\s*DIAGNOSTIC_SOURCE\s*,?\s*\)/g;
  assert.deepEqual(matchersOf(created), [["commands.ts", 1]]);
  assert.deepEqual(registeringMatchersOf(created), [["commands.ts", 1]]);
  const reads = callSites(
    (call) => ts.isIdentifier(call.expression) && call.expression.text === "loadReferences",
  );
  assert.deepEqual(
    reads.map(({ module, inside, member }) => [module, inside, member]),
    [
      ["commands.ts", "createCheckModelHost", "references"],
      ["commands.ts", "registerNavigation", undefined],
      ["commands.ts", "createViewRunHost", "references"],
    ],
    "the table is read in a host's references member or in registerNavigation, never in registerCommands",
  );
  assert.deepEqual(
    matchersOf(
      /\breferences:\s*\(\)\s*=>\s*loadReferences\(\s*fs\.readFileSync\(\s*artifactPath\b/g,
    ),
    [["commands.ts", 1]],
    "Check Model's host reads the table at each call of its references member",
  );
  // Built in registerCommands(), as the collection is, and nowhere else.
  for (const [pattern, why] of [
    [/\bcheckModelFlow\s*=\s*new\s+CheckModelFlow\(\s*createCheckModelHost\(/g, "Check Model's"],
    [/\bbuildFlow\s*=\s*new\s+BuildFlow\(\s*createBuildHost\(/g, "Build's"],
    [
      /\bconst\s+artifactPath\s*=\s*referencesArtifactPath\(\s*context\s*\)/g,
      "the path declared once",
    ],
    [
      /\bcreateCheckModelHost\(\s*outputChannel\s*,\s*diagnostics\s*,\s*findingsItem\s*,\s*artifactPath\s*,?\s*\)/g,
      "and handed to Check Model's host",
    ],
  ] as const) {
    assert.deepEqual(matchersOf(pattern), [["commands.ts", 1]], why);
    assert.deepEqual(
      registeringMatchersOf(pattern),
      [["commands.ts", 1]],
      `${why}, in registerCommands`,
    );
  }
});

test("the retired Impact picker and text run are written nowhere", () => {
  // Impact takes the lens's name and document (navigationFlow.test.ts, impactView.test.ts).
  assertNoProductionModuleNames(
    ["promptForImpactName(", "impactArgument(", "runCliCommandIn("],
    "gone with the picker and the text run",
  );
});

/** One `notifyWithHelp(…)` call: its arguments' count and its topic's text and verdict. */
interface HelpCall {
  argumentCount: number;
  topic: string;
  allowed: boolean;
}

/** Whether *node* is `helpTopicForRun(<one argument>)`. */
function isHelpTopicForRun(node: ts.Expression): boolean {
  return (
    ts.isCallExpression(node) &&
    ts.isIdentifier(node.expression) &&
    node.expression.text === "helpTopicForRun" &&
    node.arguments.length === 1
  );
}

/**
 * Whether *call* is the one forwarding member: inside the arrow function that is the value of
 * a `notifyWithHelp:` property, passing on that arrow's own `topic` parameter.
 */
function isForwardingMember(call: ts.CallExpression, topic: ts.Expression): boolean {
  const arrow = call.parent;
  return (
    ts.isIdentifier(topic) &&
    ts.isArrowFunction(arrow) &&
    arrow.body === call &&
    arrow.parameters.some(
      (parameter) => ts.isIdentifier(parameter.name) && parameter.name.text === topic.text,
    ) &&
    ts.isPropertyAssignment(arrow.parent) &&
    ts.isIdentifier(arrow.parent.name) &&
    arrow.parent.name.text === "notifyWithHelp"
  );
}

/**
 * Every call of `notifyWithHelp` in *source* (a bare call or a member call), read from the
 * TypeScript syntax tree: a declaration is not a call. Its topic is allowed when it is
 * `"project"`, `helpTopicForRun(run)` bare or behind `x === undefined ? undefined : …`, or the
 * forwarding member's own `topic`.
 */
function notifyWithHelpCalls(source: string): HelpCall[] {
  const file = ts.createSourceFile("module.ts", source, ts.ScriptTarget.Latest, true);
  const calls: HelpCall[] = [];
  const visit = (node: ts.Node): void => {
    if (ts.isCallExpression(node)) {
      const callee = node.expression;
      const name = ts.isIdentifier(callee)
        ? callee.text
        : ts.isPropertyAccessExpression(callee)
          ? callee.name.text
          : undefined;
      if (name === "notifyWithHelp") {
        const topic = node.arguments.at(-1);
        const allowed =
          topic !== undefined &&
          ((ts.isStringLiteral(topic) && topic.text === "project") ||
            isHelpTopicForRun(topic) ||
            (ts.isConditionalExpression(topic) &&
              ts.isIdentifier(topic.whenTrue) &&
              topic.whenTrue.text === "undefined" &&
              isHelpTopicForRun(topic.whenFalse)) ||
            isForwardingMember(node, topic));
        calls.push({
          argumentCount: node.arguments.length,
          topic: topic?.getText() ?? "",
          allowed,
        });
      }
    }
    ts.forEachChild(node, visit);
  };
  visit(file);
  return calls;
}

test("Learn more's topic is the project refusal's, a failed run's classification or the caller's own", () => {
  // The closed set of notifyWithHelp callers: the two refusals without a project ("project"),
  // a failed run's notification (helpTopicForRun's answer for its run, bare or behind an
  // `undefined` check), and the one host member passing on its own `topic` parameter; in the
  // modules below alone. What this does not reach: a call through another name (a destructured
  // or aliased `notifyWithHelp`), and which run a `helpTopicForRun(…)` argument is.
  const callers = new Map<string, number>();
  for (const module of productionModules()) {
    for (const call of notifyWithHelpCalls(readSource(path.posix.join("src", module)))) {
      callers.set(module, (callers.get(module) ?? 0) + 1);
      assert.equal(call.argumentCount, 3, `${module}: notifyWithHelp(…, ${call.topic})`);
      assert.ok(
        call.allowed,
        `${module}: notifyWithHelp(…, ${call.topic}) passes a topic of no allowed shape`,
      );
    }
  }
  assert.ok(callers.has("runServices.ts"), "the scan reads the refusals' calls");
  assert.ok(callers.has("commands.ts"), "the scan reads the forwarding member");
  assert.deepEqual(
    [...callers.keys()].filter(
      (module) =>
        !["runServices.ts", "buildFlow.ts", "diagramsPress.ts", "commands.ts"].includes(module),
    ),
    [],
    "no other module calls notifyWithHelp",
  );
});

test("the notifyWithHelp sweep reads calls alone and classifies each topic", () => {
  const allowed = [
    'run.notifyWithHelp("error", "SWCraft: \\"x\\" (a)", "project");',
    "notifyWithHelp(`a ${f(1, 2)} )`, m, helpTopicForRun(result.run));",
    "notifyWithHelp(s, /[(]/.source, run === undefined ? undefined : helpTopicForRun(run));",
    "const host = { notifyWithHelp: (severity, message, topic) => notifyWithHelp(severity, message, topic) };",
  ];
  for (const source of allowed) {
    assert.deepEqual(
      notifyWithHelpCalls(source).map((call) => call.allowed),
      [true],
      source,
    );
  }
  const declarations = [
    "interface H { notifyWithHelp(severity: string, message: string, topic: string): void; }",
    "class F { notifyWithHelp(severity: string, message: string, topic: string): void {} }",
    "class G { readonly notifyWithHelp = (severity: string, message: string, topic: string) => {}; }",
  ];
  for (const source of declarations) {
    assert.deepEqual(notifyWithHelpCalls(source), [], source);
  }
  const refused = [
    "function f(topic) { notifyWithHelp(s, m, topic); }",
    'notifyWithHelp(s, m, "pin");',
    "notifyWithHelp(s, m, topicFor(run));",
    "const host = { other: (s, m, topic) => notifyWithHelp(s, m, topic) };",
  ];
  for (const source of refused) {
    assert.deepEqual(
      notifyWithHelpCalls(source).map((call) => call.allowed),
      [false],
      source,
    );
  }
});

test("only Check Model's recorded outcome is worded for the Problems panel", () => {
  // Check Model ends in Problems, so its warning points there (checkModelFlow.test.ts drives
  // it); every other run's warning points to the output channel it reveals. What this does not
  // reach: a module that passes the constant through another name.
  const namers = productionModules().filter(
    (module) =>
      module !== "commandCore.ts" &&
      withoutCommentLines(readSource(path.posix.join("src", module))).includes(
        "PROBLEMS_PANEL_DETAILS",
      ),
  );
  assert.deepEqual(namers, ["checkModelFlow.ts"]);
  const source = withoutCommentLines(readSource("src/checkModelFlow.ts"));
  assert.equal(
    source.split("PROBLEMS_PANEL_DETAILS)").length - 1,
    1,
    "one outcome is worded for the Problems panel",
  );
});

test("which artifact state is marked, and how, is written in treeView.ts alone", () => {
  // The adapter draws an item's icon from its descriptor (the tree's own read) and decides no
  // state. `"charts.yellow"` is not swept: resourceCore.ts colours its own icons
  // with it. The fakes' modules (TEST_SUPPORT_MODULES) are not read: a fake may answer any state.
  for (const literal of ['"circle-filled"', '"outOfDate"']) {
    const writers = sweptModules().filter((module) =>
      withoutCommentLines(readSource(path.posix.join("src", module))).includes(literal),
    );
    assert.deepEqual(writers, ["treeView.ts"], literal);
  }
});

test("the Markdown preview is opened in one place: the report runs' host", () => {
  // The report runs reach the preview through their host's one member (reportRuns.test.ts drives
  // the order and the refused preview); the imports' reports are the import tab's, never a preview.
  // What this does not reach: which host member each spelling is (the one-expression rule).
  assert.deepEqual(writersOf('"markdown.showPreview"'), [["commands.ts", 1]]);
});

test("the read-only report document is written nowhere: no content provider, no swcraft-report scheme", () => {
  // Reports open in the built-in Markdown preview. Swept over every production module,
  // extension.ts and commands.ts among them.
  for (const spelling of [
    "registerTextDocumentContentProvider",
    "reportDocument",
    "swcraft-report",
    "function showReportTab(",
  ]) {
    assert.deepEqual(writersOf(spelling), [], spelling);
  }
});

test("one import tab controller: ImportTabs built once, its panels only through importTabPanels", () => {
  // importTabPanels' webview options, listeners and reveal are exchangeFlows.test.ts's, and the
  // flows' tabs importTabCore.test.ts's. What this does not reach: the factory commands.ts hands
  // it (createTabPanel, tabPanelAdapter.ts') and the column it passes.
  assert.deepEqual(matchersOf(/createWebviewPanel\(\s*IMPORT_TAB_VIEW_TYPE/g), []);
  assert.deepEqual(writersOf("new ImportTabs("), [["commands.ts", 1]]);
});

test("the import report is rendered through one markdown.api.render call", () => {
  // exchangeFlows.test.ts drives the rendering through its host's renderMarkdown member; this
  // holds that no second module renders Markdown by its own command.
  assert.deepEqual(writersOf('"markdown.api.render"'), [["commands.ts", 1]]);
});

test("the extension's one setting writer is exchangeAdapter.ts's rememberWorkspaceSetting", () => {
  // Each setting is written into the workspace folder, never the user's or the workspace file's
  // settings. What this does not reach: the write itself (no fake reaches VS Code's settings
  // API); the annotations folder's write through the host is testTablesTab.test.ts's.
  assert.deepEqual(writersOf("ConfigurationTarget."), [["exchangeAdapter.ts", 1]]);
  assert.deepEqual(writersOf(".update(setting,"), [["exchangeAdapter.ts", 1]]);
  assert.deepEqual(matchersOf(/\.update\(\s*[A-Z_]+_SETTING/g), []);
});

test("the swcraft executable is resolved in one place, and the spawn path passes the setting", () => {
  // `resolveSwcraft(` is toolchain.ts's declaration and editorHealth.ts's `resolutionOf` call;
  // every reading goes through `resolutionOf`, and each call says whether it reads
  // `swcraft.executable`: the one that passes `executableSetting()` is `swcraftResolution`, the
  // spawn path's, and editorHealth.ts's pass the setting they are given or the host's. Which
  // argument each reading passes is editorHealth.test.ts's and toolchainRun.test.ts's. What this
  // does not reach: that the one `resolutionOf(executableSetting(),` is `swcraftResolution`'s
  // body.
  assert.deepEqual(writersOf("resolveSwcraft("), [
    ["editorHealth.ts", 1],
    ["toolchain.ts", 1],
  ]);
  assert.deepEqual(matchersOf(/\bresolutionOf\(\s*executableSetting\(\)\s*,/g), [
    ["commands.ts", 1],
  ]);
  // The declaration, and every call naming a setting: none passes `undefined` or a value of its own.
  assert.deepEqual(writersOf("export function resolutionOf("), [["editorHealth.ts", 1]]);
  assert.deepEqual(matchersOf(/\bresolutionOf\(/g), [
    ["commands.ts", 1],
    ["editorHealth.ts", 4],
  ]);
  assert.deepEqual(
    matchersOf(
      /\bresolutionOf\(\s*(?:setting|this\.host\.executableSetting\(\)|executableSetting\(\)),/g,
    ),
    [
      ["commands.ts", 1],
      ["editorHealth.ts", 3],
    ],
  );
  // Every spawn's executable is `swcraftResolution`'s: each host's `executable` member is
  // `resolveSwcraftExecutable()`, whose one body reads it.
  assert.deepEqual(matchersOf(/\breturn\s+swcraftResolution\(\)\.executable\s*;/g), [
    ["commands.ts", 1],
  ]);
  assert.deepEqual(
    matchersOf(/\bexecutable:\s*\(\)\s*=>/g),
    matchersOf(/\bexecutable:\s*\(\)\s*=>\s*resolveSwcraftExecutable\(\)/g),
  );
  // The toolchain readings: Check Editor Tooling's reads the setting, the toolchain run's the
  // installation, and the host forwards the argument it is given.
  assert.deepEqual(matchersOf(/\.readToolchainHealth\(/g), [
    ["commands.ts", 1],
    ["editorHealth.ts", 1],
    ["toolchainRun.ts", 1],
  ]);
  assert.deepEqual(
    matchersOf(/\bthis\.readToolchainHealth\(\s*this\.host\.executableSetting\(\)\s*,/g),
    [["editorHealth.ts", 1]],
  );
  assert.deepEqual(matchersOf(/\bthis\.host\.readToolchainHealth\(\s*undefined\s*,?\s*\)/g), [
    ["toolchainRun.ts", 1],
  ]);
  assert.deepEqual(matchersOf(/\beditorHealth\.readToolchainHealth\(\s*setting\s*,?\s*\)/g), [
    ["commands.ts", 1],
  ]);
  assert.deepEqual(matchersOf(/\.installedToolchainVersion\(|\.installedVersion\(/g), [
    ["commands.ts", 1],
    ["toolchainRun.ts", 1],
  ]);
  assert.deepEqual(matchersOf(/\bthis\.host\.installedVersion\(\s*undefined\s*,?\s*\)/g), [
    ["toolchainRun.ts", 1],
  ]);
  assert.deepEqual(matchersOf(/\beditorHealth\.installedToolchainVersion\(\s*setting\s*,?\s*\)/g), [
    ["commands.ts", 1],
  ]);
});

test("the toolchain run's host members: the refusal reads the Resources refresh, the cleanup retries, the reload is VS Code's", () => {
  // toolchainRun.test.ts drives each decision through the member; these are the members' own
  // expressions, which no fake reaches. A Build, its closing refresh and a press's generation run
  // from the installation a toolchain run may replace; a Windows handle about to close keeps a
  // directory busy for a moment, hence the retries.
  assert.deepEqual(
    matchersOf(
      /\bviewsRootBusy:\s*\(\)\s*=>\s*viewsRootWrites\.busy\s*\|\|\s*resourceView\.refreshing\(\)/g,
    ),
    [["commands.ts", 1]],
  );
  assert.deepEqual(matchersOf(/\bmaxRetries:\s*3\b/g), [["commands.ts", 1]]);
  assert.deepEqual(matchersOf(/\bretryDelay:\s*100\b/g), [["commands.ts", 1]]);
  assert.deepEqual(writersOf('"workbench.action.reloadWindow"'), [["commands.ts", 1]]);
  assert.deepEqual(
    matchersOf(
      /\breloadWindow:\s*\(\)\s*=>\s*void\s+vscode\.commands\.executeCommand\(\s*"workbench\.action\.reloadWindow"/g,
    ),
    [["commands.ts", 1]],
  );
});

test("the exported component opens in a non-preview tab", () => {
  // exchangeFlows.test.ts drives the open and the show through the host; the tab's kind is the
  // show member's own expression.
  assert.deepEqual(
    matchersOf(/\bshowTextDocument\(\s*document\s*,\s*\{\s*preview:\s*false\s*\},?\s*\)/g),
    [["commands.ts", 1]],
  );
});

test("the activity tree: Setup's state lives in the workspace's memento, and the adapter draws a record as it says", () => {
  // activityTree.test.ts drives the records; the record of the Setup section is kept in
  // `workspaceState`, so a reload draws the same id. Every collapsible state an adapter maps is
  // its own (expanded to Expanded, never swapped), and an artifact's icon keeps its colour.
  assert.deepEqual(writersOf("new SetupSectionRecord("), [["commands.ts", 1]]);
  assert.deepEqual(matchersOf(/\bnew SetupSectionRecord\(\s*context\.workspaceState\s*,?\s*\)/g), [
    ["commands.ts", 1],
  ]);
  const entries = sweptModules().flatMap((module) =>
    [
      ...withoutCommentLines(readSource(path.posix.join("src", module))).matchAll(
        /\b(expanded|collapsed|none): vscode\.TreeItemCollapsibleState\.(\w+)/g,
      ),
    ].map((match) => [module, match[1], match[2]] as const),
  );
  assert.equal(
    entries.filter(([module]) => module === "treeAdapter.ts").length,
    3,
    "treeAdapter.ts maps the three states",
  );
  for (const [module, state, member] of entries) {
    assert.equal(member.toLowerCase(), state, `${module} maps ${state} to ${member}`);
  }
  assert.deepEqual(
    matchersOf(
      /\bnew vscode\.ThemeIcon\(\s*record\.icon\.id\s*,\s*new vscode\.ThemeColor\(\s*record\.icon\.color\s*,?\s*\)/g,
    ),
    [["treeAdapter.ts", 1]],
  );
});

test("the MCP publication registers under its provider's id and refreshes on a folder change", () => {
  // mcpPublication.test.ts holds the id against package.json and the configuration trigger; the
  // registration and the folder subscription are mcpAdapter.ts's own calls.
  assert.deepEqual(matchersOf(/\bregisterMcpServerDefinitionProvider\(/g), [["mcpAdapter.ts", 1]]);
  assert.deepEqual(matchersOf(/\bregisterMcpServerDefinitionProvider\(\s*published\.id\s*,/g), [
    ["mcpAdapter.ts", 1],
  ]);
  assert.deepEqual(
    matchersOf(/\bonDidChangeWorkspaceFolders\(\s*\(\)\s*=>\s*provider\.refresh\(\)\s*,?\s*\)/g),
    [["mcpAdapter.ts", 1]],
  );
  assert.deepEqual(
    matchersOf(
      /\brefreshOnConfiguration\(\s*provider\s*,\s*\(section\)\s*=>\s*event\.affectsConfiguration\(\s*section\s*,?\s*\)\s*,?\s*\)/g,
    ),
    [["mcpAdapter.ts", 1]],
  );
});

test("the SWCraft view is one createTreeView, and its badge is describeBadge's", () => {
  // Only a `TreeView` carries the badge counting the out-of-date artifacts on the activity-bar
  // icon, so the view is created once and never registered a second way. One place computes the
  // badge (`ModelChanges.artifactsChanged`, driven in modelChanges.test.ts) and the adapter writes
  // the tree's badge once (`showBadge`); `reviewView.badge` is the Pending Change Sets view's, a
  // different write. What the badge counts is treeView.test.ts's `describeBadge` cases; the
  // activation smoke runs `registerTreeView`. What this does not reach: that VS Code shows the
  // badge, and that `showBadge`'s write is the badge it was handed.
  assert.deepEqual(writersOf("registerTreeDataProvider"), []);
  assert.deepEqual(writersOf("createTreeView(TREE_VIEW_ID"), [["commands.ts", 1]]);
  assert.deepEqual(writersOf("showBadge(describeBadge("), [["modelChanges.ts", 1]]);
  assert.deepEqual(writersOf("treeView.badge ="), [["commands.ts", 1]]);
});

test("the window's one model watch is built by ModelChanges, and the adapter hands its start the window", () => {
  // The arming, the folder change and the record on the state it is given are
  // modelChanges.test.ts's (`startWindow`). What only the adapter can get wrong is the hand-over:
  // the watch and its subscription disposed with the extension, and the record built on the
  // folder's `workspaceState`. A Diagrams press arms nothing: `DiagramsPressHost` has no member
  // that reaches the watch (a type fact), and no other module builds one. The folder change it is
  // handed is the workspace's `onDidChangeWorkspaceFolders`, subscribed with the listener as is.
  // What this does not reach: that VS Code fires that event on a folder change.
  assert.deepEqual(writersOf("new ModelWatchSession("), [["modelChanges.ts", 1]]);
  // Started in registerCommands(), which activation runs, and nowhere else.
  const started =
    /context\.subscriptions\.push\(\s*\.\.\.modelChanges\.startWindow\(\s*context\.workspaceState\s*,\s*\(listener\)\s*=>\s*vscode\.workspace\.onDidChangeWorkspaceFolders\(\s*listener\s*\)\s*,?\s*\)/g;
  assert.deepEqual(matchersOf(started), [["commands.ts", 1]]);
  assert.deepEqual(registeringMatchersOf(started), [["commands.ts", 1]]);
});

test("the Pending Change Sets view is one createTreeView, under the core's REVIEW_VIEW_ID", () => {
  // The id is the one package.json contributes (packageCommands.test.ts holds the manifest side).
  // What this does not reach: the view's options and its badge (one expression each; the
  // activation smoke creates the view).
  assert.deepEqual(writersOf("createTreeView(REVIEW_VIEW_ID"), [["commands.ts", 1]]);
});

test("the adapter sets a context key in one place, setContextKey", () => {
  // Which keys are set is decided in vscode-free modules: `LayerFileContext` (layerFile.test.ts)
  // and the controllers' `host.setContext(` calls (walkthrough.test.ts reads both). What only an
  // adapter could get wrong is a second way to set a key that neither reaches. What this does not
  // reach: that `setContextKey` forwards the key and value it is handed (one expression).
  assert.deepEqual(writersOf('"setContext"'), [["commands.ts", 1]]);
});

test("a folder setting is read as the workspace folder's own value, by the one reader", () => {
  // The annotations folder is the workspace folder's own answer: a user or workspace-file value
  // must not stand in for it. The host member reading it is the model exchange's
  // `workspaceFolderValue` (the Test Tables pick is built over it,
  // testTablesTab.test.ts's `annotationsHostOver`); no fake can see which VS Code value a member
  // reads, so its one expression is pinned here. What this does not reach: a setting named
  // through another variable than `setting`, read by another API than `getConfiguration`.
  assert.deepEqual(
    matchersOf(/\.inspect<unknown>\(\s*setting\s*\)\s*\?\.\s*workspaceFolderValue\b/g),
    [["commands.ts", 1]],
  );
  assert.deepEqual(writersOf(".inspect<unknown>(TEST_TABLES_ANNOTATIONS_SETTING)"), []);
  assert.deepEqual(
    matchersOf(/\.(?:get|inspect)\s*(?:<[^>]*>)?\(\s*TEST_TABLES_ANNOTATIONS_SETTING\b/g),
    [],
  );
});
