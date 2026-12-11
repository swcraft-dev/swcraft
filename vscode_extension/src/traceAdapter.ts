// VS Code adapter for the Trace Links view: the tree's items and its data provider, the
// checkboxes' states, the proposals file's watcher, the file comparison and the preview tab.
// Every decision, a row's click included, is traceLinks.ts's or traceCore.ts's; commands.ts
// registers the view.

import * as fs from "node:fs";
import * as path from "node:path";
import * as vscode from "vscode";
import { previewTabOptions, type TraceElement, traceNodeCommand } from "./traceLinks";

/** What the Trace Links view's tree reads: the root and one element's children. */
export interface TraceTreeSource {
  traceViewChildren(): TraceElement[];
  traceElementChildren(element: TraceElement): TraceElement[];
}

/**
 * Whether two paths name one file: by their real paths when both exist (a
 * workspace opened through a symlink, the CLI's resolved path), else by their
 * `file:` URIs, which VS Code normalises (a Windows drive letter's case).
 */
export function sameFile(left: string, right: string): boolean {
  try {
    return fs.realpathSync.native(left) === fs.realpathSync.native(right);
  } catch {
    return vscode.Uri.file(left).toString() === vscode.Uri.file(right).toString();
  }
}

/** Watch *file*: *changed* on each change, creation or deletion. */
export function watchTraceFile(file: string, changed: () => void): vscode.Disposable {
  const watcher = vscode.workspace.createFileSystemWatcher(
    new vscode.RelativePattern(vscode.Uri.file(path.dirname(file)), path.basename(file)),
  );
  watcher.onDidChange(changed);
  watcher.onDidCreate(changed);
  watcher.onDidDelete(changed);
  return watcher;
}

/** The checkboxes flipped, each with whether it is now checked. */
export function checkedItems(
  items: ReadonlyArray<[TraceElement, vscode.TreeItemCheckboxState]>,
): Array<[TraceElement, boolean]> {
  return items.map(([element, state]) => [element, state === vscode.TreeItemCheckboxState.Checked]);
}

/** {@link previewTabOptions}'s columns as VS Code's. */
const PREVIEW_COLUMNS = { active: vscode.ViewColumn.Active } as const;

/**
 * Every file the Trace Links view and the Resources view open: one preview tab in the
 * active editor group, the focus kept in the view, so the next click replaces it. Never a
 * split.
 */
export async function showPreviewTab(file: string, line: number): Promise<void> {
  const options = previewTabOptions(line);
  await vscode.window.showTextDocument(vscode.Uri.file(file), {
    preview: options.preview,
    preserveFocus: options.preserveFocus,
    selection: new vscode.Range(options.line, 0, options.line, 0),
    viewColumn: PREVIEW_COLUMNS[options.column],
  });
}

/** The `TreeItem` of one trace element: every decision of its look is the node's (traceCore.ts). */
export function traceTreeItem(element: TraceElement): vscode.TreeItem {
  if (element.kind === "message") {
    const item = new vscode.TreeItem(element.text, vscode.TreeItemCollapsibleState.None);
    item.iconPath = new vscode.ThemeIcon("warning");
    return item;
  }
  if (element.kind === "apply") {
    // Always visible, unlike the title bar's icons.
    const item = new vscode.TreeItem(element.text, vscode.TreeItemCollapsibleState.None);
    item.id = "trace:apply";
    item.iconPath = new vscode.ThemeIcon("check", new vscode.ThemeColor("charts.green"));
    item.tooltip = "Write the decisions into the model: a dry run first, then one question.";
    item.command = traceNodeCommand(element);
    return item;
  }
  const collapsible = {
    none: vscode.TreeItemCollapsibleState.None,
    collapsed: vscode.TreeItemCollapsibleState.Collapsed,
    expanded: vscode.TreeItemCollapsibleState.Expanded,
  }[element.collapsible];
  const item = new vscode.TreeItem(
    element.highlights === undefined
      ? element.label
      : { label: element.label, highlights: element.highlights },
    collapsible,
  );
  item.id = element.id;
  item.description = element.description;
  item.tooltip = new vscode.MarkdownString(element.tooltip);
  item.contextValue = element.contextValue;
  if (element.icon !== undefined) {
    item.iconPath = new vscode.ThemeIcon(
      element.icon.id,
      element.icon.color === undefined ? undefined : new vscode.ThemeColor(element.icon.color),
    );
  }
  if (element.checkbox !== undefined) {
    item.checkboxState =
      element.checkbox === "checked"
        ? vscode.TreeItemCheckboxState.Checked
        : vscode.TreeItemCheckboxState.Unchecked;
  }
  item.command = traceNodeCommand(element);
  return item;
}

/** The Trace Links view's tree: the documents of the mode clicked last, then down to the items. */
export class TraceTreeDataProvider implements vscode.TreeDataProvider<TraceElement> {
  constructor(
    private readonly source: TraceTreeSource,
    readonly onDidChangeTreeData: vscode.Event<TraceElement | undefined>,
  ) {}

  getTreeItem(element: TraceElement): vscode.TreeItem {
    return traceTreeItem(element);
  }

  getChildren(element?: TraceElement): TraceElement[] {
    if (element === undefined) {
      return this.source.traceViewChildren();
    }
    return this.source.traceElementChildren(element);
  }
}
