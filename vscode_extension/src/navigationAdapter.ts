// Navigation's VS Code side: the providers' registration, the outline's and the workspace
// symbols' objects, the document links, and the conversion of navigationFlow.ts's records into
// `vscode.Location`, `vscode.CodeLens` and `vscode.CodeAction`. Every decision is
// navigationFlow.ts's and the cores'; this turns their answers into VS Code objects.

import * as vscode from "vscode";
import {
  type DiscoveredLink,
  descriptionLinks,
  type LinkCandidate,
  reportKind,
  reportLinks,
  resolveCandidate,
  scanModel,
} from "./linkCore";
import type { Location, References } from "./navigationCore";
import {
  codeLensRecords,
  type DocumentFacts,
  definitionAt,
  fsReader,
  hoverMarkdownAt,
  type LensRecord,
  modelFileOf,
  type NavigationHost,
  provideReferencesAt,
  type QuickFixRecord,
  quickFixRecords,
} from "./navigationFlow";
import {
  type OutlineSymbol,
  outlineOf,
  resolveSymbolLine,
  type Span,
  workspaceSymbols,
} from "./symbolCore";

/** *document* as navigationFlow.ts reads it. */
function documentFacts(document: vscode.TextDocument): DocumentFacts<vscode.Uri> {
  return {
    scheme: document.uri.scheme,
    file: document.uri.fsPath,
    text: () => document.getText(),
    isDirty: document.isDirty,
    uri: document.uri,
  };
}

/** A line's start as the editor's position. */
function lineStart(line: number): vscode.Position {
  return new vscode.Position(line, 0);
}

/** A Find All References location: a member line's columns as a range, any other its line. */
function locationOf(found: Location): vscode.Location {
  return new vscode.Location(
    vscode.Uri.file(found.file),
    found.start === undefined || found.end === undefined
      ? lineStart(found.line)
      : new vscode.Range(found.line, found.start, found.line, found.end),
  );
}

/** A lens record at its line's start. */
function codeLensOf(record: LensRecord): vscode.CodeLens {
  return new vscode.CodeLens(new vscode.Range(record.line, 0, record.line, 0), record.command);
}

/**
 * A quick fix as a `QuickFix` action: a command record runs its command and carries no edit;
 * an edit record's one edit replaces the record's columns.
 */
function codeActionOf(
  document: vscode.TextDocument,
  fix: QuickFixRecord<vscode.Diagnostic>,
): vscode.CodeAction {
  const action = new vscode.CodeAction(fix.title, vscode.CodeActionKind.QuickFix);
  action.diagnostics = [fix.diagnostic];
  if ("command" in fix) {
    action.command = fix.command;
    return action;
  }
  action.edit = new vscode.WorkspaceEdit();
  action.edit.replace(
    document.uri,
    new vscode.Range(fix.line, fix.start, fix.line, fix.end),
    fix.replacement,
  );
  return action;
}

/** A symbol kind's name from symbolCore as `vscode.SymbolKind`; an unknown name falls back. */
function symbolKind(name: string, fallback: vscode.SymbolKind): vscode.SymbolKind {
  const kind = (vscode.SymbolKind as unknown as Record<string, vscode.SymbolKind | undefined>)[
    name
  ];
  return typeof kind === "number" ? kind : fallback;
}

function rangeOf(span: Span): vscode.Range {
  return new vscode.Range(span.startLine, span.startCharacter, span.endLine, span.endCharacter);
}

function documentSymbolOf(symbol: OutlineSymbol): vscode.DocumentSymbol {
  const found = new vscode.DocumentSymbol(
    symbol.name,
    symbol.detail,
    symbolKind(symbol.kind, vscode.SymbolKind.Field),
    rangeOf(symbol.range),
    rangeOf(symbol.selection),
  );
  found.children = symbol.children.map(documentSymbolOf);
  return found;
}

/**
 * A Go to Symbol in Workspace answer: the file alone, no range, so VS Code calls
 * `resolveWorkspaceSymbol` for the symbol the user picks. The layer is kept for that.
 */
class FileSymbol extends vscode.SymbolInformation {
  constructor(
    name: string,
    kind: vscode.SymbolKind,
    container: string,
    readonly layer: string,
    readonly file: string,
  ) {
    // A `uri` with no `range` is the API's documented partial location; it is set after
    // `super`, whose constructor takes only a `vscode.Location`.
    super(
      name,
      kind,
      container,
      new vscode.Location(vscode.Uri.file(file), new vscode.Position(0, 0)),
    );
    this.location = { uri: vscode.Uri.file(file) } as vscode.Location;
  }
}

/**
 * The CodeLens provider. Its one refresh is the diagrams' index, which changes outside the
 * model watch: a press and a tab reload fire *changes*; a save refreshes nothing.
 */
function codeLensProvider(
  refs: References,
  changes: vscode.Event<void>,
  host: NavigationHost<vscode.Uri>,
): vscode.CodeLensProvider {
  return {
    onDidChangeCodeLenses: changes,
    provideCodeLenses: (document) =>
      codeLensRecords(host, refs, documentFacts(document), lineStart).map(codeLensOf),
  };
}

// --- document links --------------------------------------------------------------

/**
 * A link as discovery answers it: no `target`, so VS Code calls `resolveDocumentLink`, and
 * linkCore's candidate (chosen from the directory scan, no file read) kept for it.
 */
class CandidateLink extends vscode.DocumentLink {
  constructor(
    range: vscode.Range,
    private readonly candidate: LinkCandidate,
  ) {
    super(range);
  }

  /**
   * Confirm the candidate and set the target at its identity line (`#L<n>`), or at the
   * listed file's top when the confirmation refuses.
   */
  resolve(refs: References, host: NavigationHost<vscode.Uri>): CandidateLink {
    const found = resolveCandidate(this.candidate, refs, host.modelRoot(), fsReader);
    this.target = vscode.Uri.file(found.file).with({ fragment: `L${found.line}` });
    return this;
  }
}

/** The two link providers: `description` values of model files, and the import reports. */
function documentLinkProviders(
  refs: References,
  host: NavigationHost<vscode.Uri>,
): [vscode.DocumentLinkProvider<CandidateLink>, vscode.DocumentLinkProvider<CandidateLink>] {
  const linksOf = (found: readonly DiscoveredLink[]): CandidateLink[] =>
    found.map(
      (link) =>
        new CandidateLink(
          new vscode.Range(link.line, link.start, link.line, link.end),
          link.candidate,
        ),
    );
  const descriptions: vscode.DocumentLinkProvider<CandidateLink> = {
    provideDocumentLinks(document) {
      const at = modelFileOf(host, refs, documentFacts(document));
      return at === undefined
        ? []
        : linksOf(
            descriptionLinks(
              refs,
              document.getText(),
              at.layer,
              scanModel(refs, at.modelRoot, fsReader),
            ),
          );
    },
    resolveDocumentLink: (link) => link.resolve(refs, host),
  };
  const reports: vscode.DocumentLinkProvider<CandidateLink> = {
    provideDocumentLinks(document) {
      // The first line decides: any other document costs this one line.
      if (document.lineCount === 0 || reportKind(document.lineAt(0).text) === undefined) {
        return [];
      }
      const modelRoot = host.modelRoot();
      if (modelRoot === undefined) {
        return [];
      }
      return linksOf(reportLinks(refs, document.getText(), scanModel(refs, modelRoot, fsReader)));
    },
    resolveDocumentLink: (link) => link.resolve(refs, host),
  };
  return [descriptions, reports];
}

/**
 * Register the navigation providers over *refs*: Go to Definition (a reference, a relation, a
 * member reference), the hover, Find All References, the outline, Go to Symbol in Workspace,
 * the CodeLens of an element's identity line, the document links in `description` values and
 * import reports, and the quick fixes of the two link warnings and the duplicate UUID. Firing
 * *lensChanges* redraws the lenses; the caller holds it before any provider is registered, so
 * a registration that throws part-way leaves the registered lenses refreshable.
 *
 * The providers read model files **read-only and lexically**, decide nothing about
 * validity and add no diagnostic. Definition, hover, the outline, the symbol scan and the
 * links run no CLI; Find All References and the *references* lens ask the read-only
 * `swcraft impact`. A document outside a layer of `model_root` gets
 * nothing, except an import report, decided by its first line alone.
 */
export function registerNavigationProviders(
  context: vscode.ExtensionContext,
  refs: References,
  lensChanges: vscode.EventEmitter<void>,
  host: NavigationHost<vscode.Uri>,
): void {
  const selector: vscode.DocumentSelector = { language: "yaml", scheme: "file" };
  context.subscriptions.push(lensChanges);

  const definitionProvider: vscode.DefinitionProvider = {
    provideDefinition(document, position) {
      const found = definitionAt(host, refs, documentFacts(document), position.line);
      return found === undefined
        ? undefined
        : new vscode.Location(
            vscode.Uri.file(found.target.file),
            new vscode.Position(found.target.line, 0),
          );
    },
  };

  const hoverProvider: vscode.HoverProvider = {
    provideHover(document, position) {
      const markdown = hoverMarkdownAt(host, refs, documentFacts(document), position.line);
      return markdown === undefined
        ? undefined
        : new vscode.Hover(new vscode.MarkdownString(markdown));
    },
  };

  const documentSymbolProvider: vscode.DocumentSymbolProvider = {
    provideDocumentSymbols(document) {
      const at = modelFileOf(host, refs, documentFacts(document));
      return at === undefined
        ? undefined
        : outlineOf(refs, document.getText(), at.layer).map(documentSymbolOf);
    },
  };

  const workspaceSymbolProvider: vscode.WorkspaceSymbolProvider<FileSymbol> = {
    provideWorkspaceSymbols(query) {
      const modelRoot = host.modelRoot();
      if (modelRoot === undefined) {
        return [];
      }
      return workspaceSymbols(refs, modelRoot, fsReader, query).map(
        (found) =>
          new FileSymbol(
            found.name,
            symbolKind(found.kind, vscode.SymbolKind.Object),
            found.container,
            found.layer,
            found.file,
          ),
      );
    },
    resolveWorkspaceSymbol(symbol) {
      const facts = refs.layers.get(symbol.layer);
      const line = facts === undefined ? 0 : resolveSymbolLine(facts, symbol.file, fsReader);
      symbol.location = new vscode.Location(
        vscode.Uri.file(symbol.file),
        new vscode.Position(line, 0),
      );
      return symbol;
    },
  };

  const [descriptionLinkProvider, reportLinkProvider] = documentLinkProviders(refs, host);

  context.subscriptions.push(
    vscode.languages.registerDefinitionProvider(selector, definitionProvider),
    vscode.languages.registerHoverProvider(selector, hoverProvider),
    vscode.languages.registerReferenceProvider(selector, {
      provideReferences: async (document, position, referenceContext, token) =>
        (
          await provideReferencesAt(
            host,
            refs,
            documentFacts(document),
            position.line,
            referenceContext.includeDeclaration,
            token,
          )
        )?.map(locationOf),
    }),
    vscode.languages.registerDocumentSymbolProvider(selector, documentSymbolProvider),
    vscode.languages.registerWorkspaceSymbolProvider(workspaceSymbolProvider),
    vscode.languages.registerCodeLensProvider(
      selector,
      codeLensProvider(refs, lensChanges.event, host),
    ),
    vscode.languages.registerDocumentLinkProvider(selector, descriptionLinkProvider),
    vscode.languages.registerDocumentLinkProvider({ scheme: "file" }, reportLinkProvider),
    vscode.languages.registerCodeActionsProvider(
      selector,
      {
        provideCodeActions: (document, _range, codeActionContext) =>
          quickFixRecords(
            host,
            refs,
            documentFacts(document),
            codeActionContext.diagnostics,
            codeActionContext.triggerKind === vscode.CodeActionTriggerKind.Invoke,
          ).map((fix) => codeActionOf(document, fix)),
      },
      { providedCodeActionKinds: [vscode.CodeActionKind.QuickFix] },
    ),
  );
}
