// The report views in VS Code's tree: each view's controller holds its state and flows; this
// module draws its nodes as `TreeItem`s, wires the tree view, the folder change and the redraw,
// and opens a row's file in the preview tab. It never imports commands.ts, which builds the
// controllers and hands them over.

import * as vscode from "vscode";
import type { ImpactNode } from "./impactCore";
import { impactNodeCommand } from "./impactView";
import type { ResourceNode } from "./resourceCore";
import { resourceNodeCommand } from "./resourceView";

/**
 * Every file the Resources view and the Impact view open: one preview tab in the active editor
 * group, the focus kept in the view, so the next click replaces it. Never a split.
 */
export async function showPreviewTab(file: string, line: number): Promise<void> {
  await vscode.window.showTextDocument(vscode.Uri.file(file), {
    preview: true,
    preserveFocus: true,
    selection: new vscode.Range(line, 0, line, 0),
    viewColumn: vscode.ViewColumn.Active,
  });
}

/** A tree node as the cores draw it: a row and its rows. */
interface ReportNode<N> {
  children: N[];
}

/** What the adapter needs of a report view's controller. */
export interface ReportView<N> {
  tree(): { description: string; nodes: N[] };
  onChanged(listener: () => void): void;
  foldersChanged(): void;
  start(): void;
}

/** One node as a `TreeItem`: resourceCore decided every part, this only maps it. */
export function resourceTreeItem(node: ResourceNode): vscode.TreeItem {
  const collapsible = {
    none: vscode.TreeItemCollapsibleState.None,
    collapsed: vscode.TreeItemCollapsibleState.Collapsed,
    expanded: vscode.TreeItemCollapsibleState.Expanded,
  }[node.collapsible];
  const item = new vscode.TreeItem(node.label, collapsible);
  item.id = node.id;
  item.description = node.description;
  item.tooltip = node.tooltip === "" ? undefined : node.tooltip;
  item.contextValue = node.contextValue;
  if (node.icon !== undefined) {
    item.iconPath = new vscode.ThemeIcon(
      node.icon.id,
      node.icon.color === undefined ? undefined : new vscode.ThemeColor(node.icon.color),
    );
  }
  item.command = resourceNodeCommand(node);
  return item;
}

/** One node as a `TreeItem`: impactCore decided every part, this only maps it. */
export function impactTreeItem(node: ImpactNode): vscode.TreeItem {
  const collapsible = {
    none: vscode.TreeItemCollapsibleState.None,
    collapsed: vscode.TreeItemCollapsibleState.Collapsed,
    expanded: vscode.TreeItemCollapsibleState.Expanded,
  }[node.collapsible];
  const item = new vscode.TreeItem(node.label, collapsible);
  item.id = node.id;
  item.description = node.description;
  item.tooltip = node.tooltip === "" ? undefined : node.tooltip;
  item.contextValue = node.contextValue;
  item.command = impactNodeCommand(node);
  return item;
}

/** A report view's tree: the nodes its controller drew last. */
class ReportTreeDataProvider<N extends ReportNode<N>> implements vscode.TreeDataProvider<N> {
  constructor(
    private readonly view: ReportView<N>,
    readonly onDidChangeTreeData: vscode.Event<N | undefined>,
    private readonly treeItem: (node: N) => vscode.TreeItem,
  ) {}

  getTreeItem(node: N): vscode.TreeItem {
    return this.treeItem(node);
  }

  getChildren(node?: N): N[] {
    return node === undefined ? this.view.tree().nodes : node.children;
  }
}

/**
 * Set up *view* as the tree view *viewId*: each redraw sets the description and refreshes the
 * tree, and a workspace-folder change reaches the controller. Nothing is run here: the view
 * shows its welcome until a run fills it.
 */
export function registerReportView<N extends ReportNode<N>>(
  context: vscode.ExtensionContext,
  view: ReportView<N>,
  viewId: string,
  treeItem: (node: N) => vscode.TreeItem,
): void {
  const changed = new vscode.EventEmitter<N | undefined>();
  const treeView = vscode.window.createTreeView(viewId, {
    treeDataProvider: new ReportTreeDataProvider(view, changed.event, treeItem),
    showCollapseAll: true,
  });
  view.onChanged(() => {
    treeView.description = view.tree().description;
    changed.fire(undefined);
  });
  context.subscriptions.push(
    treeView,
    changed,
    vscode.workspace.onDidChangeWorkspaceFolders(() => view.foldersChanged()),
  );
  view.start();
}
