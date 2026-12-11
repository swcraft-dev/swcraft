// The diagrams' VS Code side: the two columns the tab works with, the open of a model file at
// its member's line, and the notice offering to generate the diagrams. Every decision is
// diagramsPress.ts's and diagramsTabPanel.ts's; this turns their answers into VS Code calls.

import * as vscode from "vscode";
import { type ModelFileTarget, modelFileLine } from "./diagramsPress";
import { GENERATE_DIAGRAMS_BUTTON } from "./diagramsTab";
import type { References } from "./navigationCore";
import { channelQuote } from "./storageName";

/** The diagrams' tab's two columns: where it opens, and where it opens a file beside itself. */
export const DIAGRAMS_TAB_COLUMNS = {
  active: vscode.ViewColumn.Active,
  beside: vscode.ViewColumn.Beside,
} as const;

/**
 * Open a model file in *column* at *member*'s line: *realPath* is the resolved file opened;
 * the line is `modelFileLine()`'s over the opened text and *refs*. Answers the editor's
 * column, or `undefined` when the file could not be opened (one line on *channel*).
 */
export async function openModelFileAt(
  target: ModelFileTarget,
  column: vscode.ViewColumn,
  channel: { appendLine(line: string): void } | undefined,
  refs: References | undefined,
): Promise<vscode.ViewColumn | undefined> {
  let document: vscode.TextDocument;
  try {
    document = await vscode.workspace.openTextDocument(vscode.Uri.file(target.realPath));
  } catch {
    channel?.appendLine(
      `SWCraft: ${channelQuote(target.storageName)} could not be opened in the editor.`,
    );
    return undefined;
  }
  const line = modelFileLine(refs, target, document.getText());
  const position = new vscode.Position(line, 0);
  const editor = await vscode.window.showTextDocument(document, {
    viewColumn: column,
    preserveFocus: false,
    selection: new vscode.Range(position, position),
  });
  editor.revealRange(
    new vscode.Range(position, position),
    vscode.TextEditorRevealType.InCenterIfOutsideViewport,
  );
  return editor.viewColumn;
}

/** Show in Diagram's two notices, each with **Generate Diagrams**, which runs the press. */
export async function offerGenerateDiagrams(line: string): Promise<void> {
  const choice = await vscode.window.showInformationMessage(line, GENERATE_DIAGRAMS_BUTTON);
  if (choice === GENERATE_DIAGRAMS_BUTTON) {
    await vscode.commands.executeCommand("swcraft.diagrams");
  }
}
