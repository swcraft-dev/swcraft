// Navigation's decisions over a model file: the layer gate every provider shares, Go to
// Definition's target, the hover's card, Find All References' run and locations, and the lenses
// and quick fixes as plain records, behind `NavigationHost`; navigationAdapter.ts turns the
// records into VS Code objects.

import * as fs from "node:fs";
import { LIST_PROBE_TIMEOUT_MS } from "./cliRun";
import { buildImpactJsonArgv, type ChildCapture, resolveManifest } from "./commandCore";
import {
  DIAGNOSTIC_SOURCE,
  DUPLICATE_UUID_RULE,
  linkAt,
  MISSING_UUID_RULE,
  QUICK_FIX_RULES,
  quickFixFor,
  requirementVersion,
} from "./diagnosticsCore";
import { diagramIndexEntry, indexedNameOf, listViewsRoot } from "./diagramsPress";
import { guideLens, guideLensCommand } from "./guideLens";
import { diagnosticRule } from "./helpLinks";
import { layerOf } from "./layerFile";
import {
  type DefinitionTarget,
  decodeModelText,
  definitionTarget,
  hoverCard,
  hoverMarkdown,
  identityAt,
  type LensIndex,
  type LensItem,
  type LensPlan,
  type Location,
  lensPlan,
  type Reader,
  type References,
  type ReferencesAnswer,
  referencesAnswer,
  requestReader,
  unsavedIdentityAnswer,
} from "./navigationCore";
import { findManifest, resolveModelRoot, resolveViewsRoot } from "./project";
import {
  ASSIGN_ELEMENT_UUIDS_COMMAND,
  ASSIGN_UUIDS_FIX_TITLE,
  ASSIGN_UUIDS_LENS_TITLE,
  bufferElement,
  RENEW_ELEMENT_UUIDS_COMMAND,
  RENEW_UUIDS_FIX_TITLE,
  uuidLensElement,
} from "./uuidHelp";
import type { EditorFacts, NodeCommand } from "./viewRunHost";

/** A document as the providers read it: the editor's facts but the cursor; `uri` is opaque here and only handed back. */
export type DocumentFacts<U> = Omit<EditorFacts, "line"> & { uri: U };

/** A request's cancellation, which `vscode.CancellationToken` satisfies. */
export interface Cancellation {
  readonly isCancellationRequested: boolean;
  onCancellationRequested(listener: () => void): { dispose(): void };
}

/** A diagnostic as the quick fixes read it, which `vscode.Diagnostic` satisfies. */
export interface DiagnosticFacts {
  readonly source?: string;
  readonly code?: string | number | { value: string | number; target?: unknown };
  readonly message: string;
  readonly range: { readonly start: { readonly line: number } };
}

/** What navigation needs from VS Code and the window. */
export interface NavigationHost<U> {
  /** The first workspace folder's path, `undefined` with no folder open. */
  workspaceRoot(): string | undefined;
  /** The open project's model root, `undefined` without one. */
  modelRoot(): string | undefined;
  /** The `swcraft` executable to spawn. */
  executable(): string;
  /** A bounded, abortable run whose output is captured. */
  spawnCaptured(
    executable: string,
    argv: string[],
    cwd: string,
    timeoutMs: number,
    signal: AbortSignal,
  ): Promise<ChildCapture>;
  /** An information notification; not awaited. */
  inform(message: string): void;
  /** A warning notification; not awaited. */
  warn(message: string): void;
  /** The requirement the Problems panel's entry of *rule* on *uri* points at, if any. */
  findingTarget(uri: U, rule: string, message: string): string | undefined;
}

/** One lens: its line, and what its click runs. */
export interface LensRecord {
  line: number;
  command: NodeCommand;
}

/** One quick fix that edits the buffer: its title, the columns it replaces on *line*, and the entry it answers. */
export interface EditFixRecord<D> {
  title: string;
  line: number;
  start: number;
  end: number;
  replacement: string;
  diagnostic: D;
}

/** One quick fix that runs a command and edits nothing: its title, the command, and the entry it answers. */
export interface CommandFixRecord<D> {
  title: string;
  command: NodeCommand;
  diagnostic: D;
}

/** One quick fix: an edit of the buffer, or a command run. */
export type QuickFixRecord<D> = EditFixRecord<D> | CommandFixRecord<D>;

/** The UUID rules' fixes, each a command run for the element the buffer's identity line names. */
const UUID_FIXES: ReadonlyMap<string, { title: string; command: string }> = new Map([
  [DUPLICATE_UUID_RULE, { title: RENEW_UUIDS_FIX_TITLE, command: RENEW_ELEMENT_UUIDS_COMMAND }],
  [MISSING_UUID_RULE, { title: ASSIGN_UUIDS_FIX_TITLE, command: ASSIGN_ELEMENT_UUIDS_COMMAND }],
]);

/**
 * The project's `model_root` and *document*'s layer under it, or `undefined` when the
 * document is no saved file, there is no model root, or the file is in no layer: the gate
 * every navigation provider on a model file shares.
 */
export function modelFileOf(
  host: Pick<NavigationHost<unknown>, "modelRoot">,
  refs: References,
  document: { scheme: string; file: string },
): { modelRoot: string; layer: string } | undefined {
  if (document.scheme !== "file") {
    return undefined;
  }
  const modelRoot = host.modelRoot();
  const layer =
    modelRoot === undefined ? undefined : layerOf(document.file, modelRoot, refs.layers);
  return modelRoot === undefined || layer === undefined ? undefined : { modelRoot, layer };
}

/**
 * navigationCore's `Reader` over the real file system: synchronous, read-only and silent:
 * an unreadable or non-UTF-8 file ({@link decodeModelText}) is `undefined`, never a throw.
 */
export const fsReader: Reader = {
  readText: (filePath) => {
    try {
      return decodeModelText(fs.readFileSync(filePath));
    } catch {
      return undefined;
    }
  },
  listDir: listViewsRoot,
};

/** navigationCore's {@link requestReader} over {@link fsReader}: one snapshot of the files per request. */
export function fsRequestReader(): Reader {
  return requestReader(fsReader);
}

/**
 * The reference, relation or member reference on *line* of *document* and where it
 * resolves, or `undefined`. The document must be a file of a layer under the project's
 * `model_root`, read from the manifest at every request; nothing is kept between requests.
 * The line is read from the live buffer, as is a `port:` member reference's target; every
 * other target from disk, through *reader*.
 */
export function definitionAt(
  host: Pick<NavigationHost<unknown>, "modelRoot">,
  refs: References,
  document: DocumentFacts<unknown>,
  line: number,
  reader: Reader = fsReader,
): DefinitionTarget | undefined {
  const at = modelFileOf(host, refs, document);
  return at === undefined
    ? undefined
    : definitionTarget(refs, document.text(), at.layer, line, document.file, at.modelRoot, reader);
}

/**
 * The hover's card on *line* of *document*, as Markdown, or `undefined`. The resolver's
 * confirmation already read the target; the card reuses that read. A member reference's
 * target is a line inside an element: no card.
 */
export function hoverMarkdownAt(
  host: Pick<NavigationHost<unknown>, "modelRoot">,
  refs: References,
  document: DocumentFacts<unknown>,
  line: number,
): string | undefined {
  const reader = fsRequestReader();
  const resolved = definitionAt(host, refs, document, line, reader);
  const found = resolved?.edgeKind === "memberReference" ? undefined : resolved;
  const facts = found === undefined ? undefined : refs.layers.get(found.targetLayer);
  const text = found === undefined ? undefined : reader.readText(found.target.file);
  const card = facts === undefined || text === undefined ? undefined : hoverCard(text, facts);
  return card === undefined ? undefined : hoverMarkdown(card);
}

/** Show a Find All References answer's one message, if it has one, at its severity. */
function showReferencesMessage(
  host: Pick<NavigationHost<unknown>, "inform" | "warn">,
  answer: ReferencesAnswer,
): void {
  if (answer.message?.severity === "information") {
    host.inform(answer.message.text);
  } else if (answer.message !== undefined) {
    host.warn(answer.message.text);
  }
}

/**
 * Find All References on an element's identity line: who refers to the element, answered
 * by one `swcraft impact --format json --depth 1` run per request, with no index and no
 * answer kept. The line must be the file's only column-0 identity line, or no CLI runs. The
 * run is bounded by `LIST_PROBE_TIMEOUT_MS` (a whole-model read) and stopped when VS Code
 * cancels the request. A document with unsaved changes asks the CLI only when its saved
 * text declares the same identity. Not a registered command, so no running indicator.
 */
export async function provideReferencesAt(
  host: NavigationHost<unknown>,
  refs: References,
  document: DocumentFacts<unknown>,
  line: number,
  includeDeclaration: boolean,
  token: Cancellation,
): Promise<Location[] | undefined> {
  if (document.scheme !== "file") {
    return undefined;
  }
  const workspaceRoot = host.workspaceRoot();
  const resolution = workspaceRoot === undefined ? undefined : resolveManifest(workspaceRoot);
  if (workspaceRoot === undefined || resolution === undefined || !resolution.ok) {
    return undefined;
  }
  const modelRoot = resolveModelRoot(resolution.manifestPath);
  const layer =
    modelRoot === undefined ? undefined : layerOf(document.file, modelRoot, refs.layers);
  if (modelRoot === undefined || layer === undefined) {
    return undefined;
  }
  const name = identityAt(refs, document.text(), layer, line);
  if (name === undefined) {
    return undefined;
  }
  // The CLI reads the saved file: an unsaved identity edit gets a "save first" message,
  // never the dependents of a name not on disk.
  const unsaved = document.isDirty
    ? unsavedIdentityAnswer(refs, fsReader.readText(document.file), layer, name)
    : undefined;
  if (unsaved !== undefined) {
    showReferencesMessage(host, unsaved);
    return [];
  }
  const executable = host.executable();
  const argv = buildImpactJsonArgv(resolution.manifestRelPath, name);
  const controller = new AbortController();
  const cancellation = token.onCancellationRequested(() => controller.abort());
  try {
    const capture = await host.spawnCaptured(
      executable,
      argv,
      workspaceRoot,
      LIST_PROBE_TIMEOUT_MS,
      controller.signal,
    );
    const answer = referencesAnswer(refs, capture, layer, modelRoot, fsReader, {
      cancelled: token.isCancellationRequested,
      executable,
      declaration: includeDeclaration ? { file: document.file, line } : undefined,
    });
    showReferencesMessage(host, answer);
    return answer.locations;
  } finally {
    cancellation.dispose();
  }
}

// --- CodeLens --------------------------------------------------------------------

/** The lenses' titles, as the editor shows them above an element. */
export const LENS_TITLES = {
  references: "references",
  impact: "impact",
  diagram: "diagram",
} as const;

/**
 * The click of the *references* lens: Find All References at the identity line, as
 * Shift+F12 does. The lens carries no count, so it is complete when provided and runs no
 * CLI until clicked. *position* makes the editor's position of a line.
 */
function referencesLensCommand<U, P>(
  uri: U,
  line: number,
  title: string,
  position: (line: number) => P,
): NodeCommand {
  return {
    title,
    command: "editor.action.findReferences",
    arguments: [uri, position(line)],
  };
}

/** One lens of navigationCore's plan as a record. */
function codeLensOf<U, P>(
  item: LensItem,
  document: DocumentFacts<U>,
  plan: LensPlan,
  position: (line: number) => P,
): LensRecord {
  const line = plan.line;
  switch (item.kind) {
    case "references":
      // Dirty or saved alike: the click's Find All References answers either.
      return {
        line,
        command: referencesLensCommand(document.uri, line, LENS_TITLES.references, position),
      };
    case "impact":
      return {
        line,
        command: {
          title: LENS_TITLES.impact,
          command: "swcraft.impact",
          // The document's Uri beside the name: the click asks to save first when the saved
          // file does not declare the name the live buffer's lens shows.
          arguments: [item.name, document.uri],
        },
      };
    case "diagram":
      return {
        line,
        command: {
          title: LENS_TITLES.diagram,
          command: "swcraft.diagrams",
          arguments: [{ view: item.view }],
        },
      };
    case "show-in-diagram":
      // Show in Diagram on the element (no member: the lens is on the identity line).
      return {
        line,
        command: {
          title: LENS_TITLES.diagram,
          command: "swcraft.showInDiagram",
          arguments: [{ file: item.file, name: plan.name }],
        },
      };
  }
}

/**
 * The lenses of *document*: navigationCore's `lensPlan` on the live buffer of a model file,
 * the *diagram* lens for a composition's or sequence's page listed in `views_root` now, else
 * for an element the diagrams' index lists, then the *guide* lens (`guideLens()`), and last
 * *assign UUIDs* when the buffer lacks a UUID (`uuidLensElement()`, lexical, naming the
 * element by its identity line). No CLI runs here, and there is no `resolveCodeLens`, so VS
 * Code waits for nothing before it draws the row.
 */
export function codeLensRecords<U, P>(
  host: Pick<NavigationHost<U>, "modelRoot" | "workspaceRoot">,
  refs: References,
  document: DocumentFacts<U>,
  position: (line: number) => P,
): LensRecord[] {
  const at = modelFileOf(host, refs, document);
  const workspaceRoot = host.workspaceRoot();
  const manifest = workspaceRoot === undefined ? undefined : findManifest(workspaceRoot);
  if (at === undefined || manifest === undefined) {
    return [];
  }
  const { layer, modelRoot } = at;
  const views = resolveViewsRoot(manifest);
  const entry = views.ok ? diagramIndexEntry(views.path) : undefined;
  const index: LensIndex = {
    file: entry === undefined ? undefined : indexedNameOf(entry, modelRoot, document.file),
    elements: entry?.index.elements,
  };
  const text = document.text();
  const plan = lensPlan(refs, text, layer, views.ok ? listViewsRoot(views.path) : undefined, index);
  if (plan === undefined) {
    return [];
  }
  const lenses = plan.lenses.map((item) => codeLensOf(item, document, plan, position));
  const guide = guideLens(refs, text, layer);
  if (guide !== undefined) {
    lenses.push({ line: plan.line, command: guideLensCommand(guide) });
  }
  const missing = uuidLensElement(refs, text, layer);
  if (missing !== undefined) {
    lenses.push({
      line: plan.line,
      command: {
        title: ASSIGN_UUIDS_LENS_TITLE,
        command: ASSIGN_ELEMENT_UUIDS_COMMAND,
        arguments: [missing],
      },
    });
  }
  return lenses;
}

// --- quick fixes -----------------------------------------------------------------

/**
 * The quick fixes of *document*'s SWCraft entries: for each entry of the two link warnings
 * whose line still holds a link to the finding's requirement (checked against the host's
 * `findingTarget`), the requirement's version is read from its **saved** file and
 * `quickFixFor` decides the one fix, if any; for each duplicate-UUID entry, the command fix
 * *Give this element new UUIDs*, and for each missing-UUID entry *Assign UUIDs*, for the
 * element the buffer's identity line names. VS Code asks on every selection change, so the
 * entries are filtered before anything is read.
 *
 * A link fix is a replacement in the open buffer alone: it saves and runs nothing, and the
 * next Check Model clears the entry. A UUID fix edits nothing: its command runs `swcraft uuid
 * renew` or `assign` (uuidHelp.ts), which refuses while a model file is unsaved. None is
 * marked preferred, so Auto Fix does not apply one unpicked.
 *
 * Only an **explicit** request (*invoked*: Ctrl+./Cmd+., the hover's or the Problems
 * panel's Quick Fix) gets a fix: VS Code asks with `Automatic` for the light bulb and for
 * `editor.codeActionsOnSave`, whose save participant applies what it gets. So a save never
 * applies a fix; the price is no proactive light bulb.
 */
export function quickFixRecords<U, D extends DiagnosticFacts>(
  host: Pick<NavigationHost<U>, "modelRoot" | "findingTarget">,
  refs: References,
  document: DocumentFacts<U>,
  diagnostics: readonly D[],
  invoked: boolean,
): QuickFixRecord<D>[] {
  if (!invoked) {
    return [];
  }
  const ours: { diagnostic: D; code: string }[] = [];
  for (const diagnostic of diagnostics) {
    const code = diagnosticRule(diagnostic.code);
    if (
      diagnostic.source === DIAGNOSTIC_SOURCE &&
      code !== undefined &&
      QUICK_FIX_RULES.has(code)
    ) {
      ours.push({ diagnostic, code });
    }
  }
  if (ours.length === 0) {
    return [];
  }
  const at = modelFileOf(host, refs, document);
  if (at === undefined) {
    return [];
  }
  const text = document.text();
  const reader = fsRequestReader();
  const fixes: QuickFixRecord<D>[] = [];
  for (const { diagnostic, code } of ours) {
    const uuidFix = UUID_FIXES.get(code);
    if (uuidFix !== undefined) {
      const element = bufferElement(refs, text, at.layer);
      if (element !== undefined) {
        fixes.push({
          title: uuidFix.title,
          command: { title: uuidFix.title, command: uuidFix.command, arguments: [element] },
          diagnostic,
        });
      }
      continue;
    }
    const line = diagnostic.range.start.line;
    const target = host.findingTarget(document.uri, code, diagnostic.message);
    const fix = quickFixFor(code, target, linkAt(text, line), (id) =>
      requirementVersion(refs, id, at.modelRoot, reader),
    );
    if (fix === undefined) {
      continue;
    }
    fixes.push({
      title: fix.title,
      line,
      start: fix.start,
      end: fix.end,
      replacement: fix.replacement,
      diagnostic,
    });
  }
  return fixes;
}
