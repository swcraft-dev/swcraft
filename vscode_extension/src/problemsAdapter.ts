// The Problems panel's VS Code side: an entry of checkModelFlow.ts as a `vscode.Diagnostic`, the
// publish target over the diagnostic collection, the quick fixes' targets and the findings' item.

import * as vscode from "vscode";
import type { FindingsStatus, ProblemEntry, ProblemsTarget } from "./checkModelFlow";
import type { Place } from "./diagnosticsCore";

/**
 * The `target` of each published SWCraft entry that has one, keyed by {@link findingKey}: what
 * the quick fixes check the line's link against. A `vscode.Diagnostic` has no field for it, and
 * a code action receives a copy, so it is looked up by file, rule and message.
 */
export const findingTargets = new Map<string, string>();

/** The key of one entry in {@link findingTargets}: the file as a URI, so both sides spell it alike. */
export function findingKey(file: vscode.Uri, code: string, message: string): string {
  return JSON.stringify([file.toString(), code, message]);
}

/** A place's columns on its one line, as a `vscode.Range`. */
function placementRange(place: Omit<Place, "file">): vscode.Range {
  return new vscode.Range(place.line, place.start, place.line, place.end);
}

/** *entry* as a `vscode.Diagnostic`: its severity mapped, every other field assigned as it is. */
function toDiagnostic(entry: ProblemEntry<vscode.Uri>): vscode.Diagnostic {
  const diagnostic = new vscode.Diagnostic(
    placementRange(entry.range),
    entry.message,
    entry.severity === "error"
      ? vscode.DiagnosticSeverity.Error
      : vscode.DiagnosticSeverity.Warning,
  );
  diagnostic.source = entry.source;
  if (entry.code !== undefined) {
    diagnostic.code = entry.code;
  }
  if (entry.related !== undefined) {
    diagnostic.relatedInformation = entry.related.map(
      (other) =>
        new vscode.DiagnosticRelatedInformation(
          new vscode.Location(vscode.Uri.file(other.file), placementRange(other)),
          entry.message,
        ),
    );
  }
  return diagnostic;
}

/** The publish target over *collection*, {@link findingTargets} and the findings' *item*. */
export function problemsTarget(
  collection: vscode.DiagnosticCollection,
  item: vscode.StatusBarItem,
): ProblemsTarget<vscode.Uri> {
  return {
    clear: () => collection.clear(),
    clearTargets: () => findingTargets.clear(),
    setTarget: (file, rule, message, target) =>
      void findingTargets.set(findingKey(vscode.Uri.file(file), rule, message), target),
    set: (file, entries) => collection.set(vscode.Uri.file(file), entries.map(toDiagnostic)),
    showStatus: (status: FindingsStatus) => {
      item.text = status.text;
      item.tooltip = status.tooltip;
      item.show();
    },
  };
}
