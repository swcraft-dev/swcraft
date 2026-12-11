// VS Code adapter for the SWCraft Activity Bar tree: its data provider, and each node's
// `TreeItemRecord` turned into a `vscode.TreeItem`. Every decision is activityTree.ts's; a
// command item's `command` names a registered `swcraft.*` id, so a click takes the Command
// Palette's path. commands.ts registers the view.

import * as vscode from "vscode";
import type {
  ActivityTree,
  SwcraftTreeNode,
  TreeItemCollapsible,
  TreeItemRecord,
} from "./activityTree";
import { traceTreeItem } from "./traceAdapter";

const COLLAPSIBLE_STATES: Readonly<Record<TreeItemCollapsible, vscode.TreeItemCollapsibleState>> = {
  expanded: vscode.TreeItemCollapsibleState.Expanded,
  collapsed: vscode.TreeItemCollapsibleState.Collapsed,
  none: vscode.TreeItemCollapsibleState.None,
};

/** The `vscode.TreeItem` that draws *record*: a trace node through `traceTreeItem`. */
function treeItemOf(record: TreeItemRecord): vscode.TreeItem {
  if ("trace" in record) {
    return traceTreeItem(record.trace);
  }
  const item = new vscode.TreeItem(record.label, COLLAPSIBLE_STATES[record.collapsible]);
  if (record.id !== undefined) {
    item.id = record.id;
  }
  item.description = record.description;
  item.tooltip = record.tooltip;
  if (record.icon !== undefined) {
    item.iconPath = new vscode.ThemeIcon(record.icon.id, new vscode.ThemeColor(record.icon.color));
  }
  if (record.command !== undefined) {
    item.command = record.command;
  }
  item.contextValue = record.contextValue;
  return item;
}

export class SwcraftTreeDataProvider implements vscode.TreeDataProvider<SwcraftTreeNode> {
  private readonly onDidChangeTreeDataEmitter = new vscode.EventEmitter<void>();
  readonly onDidChangeTreeData = this.onDidChangeTreeDataEmitter.event;

  constructor(private readonly tree: ActivityTree) {}

  /** Fired by `recordCommandStatus()` whenever a command's last-run status changes. */
  refresh(): void {
    this.onDidChangeTreeDataEmitter.fire();
  }

  /**
   * Released on deactivate (`registerTreeView()` pushes the provider onto
   * `context.subscriptions`): every pending status-clearing timer, whose callback would fire
   * an event off a disposed emitter, and the event emitter, which VS Code does not own.
   */
  dispose(): void {
    this.tree.dispose();
    this.onDidChangeTreeDataEmitter.dispose();
  }

  getTreeItem(element: SwcraftTreeNode): vscode.TreeItem {
    return treeItemOf(this.tree.item(element));
  }

  getChildren(element?: SwcraftTreeNode): SwcraftTreeNode[] {
    return this.tree.children(element);
  }
}
