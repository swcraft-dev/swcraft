// VS Code adapter for the Pending Change Sets view: its data provider and tree items. Every
// decision is reviewTabs.ts's or reviewCore.ts's; commands.ts registers the view.

import * as vscode from "vscode";
import type { ReviewNode } from "./reviewCore";
import { reviewNodeCommand, reviewNodeIcon } from "./reviewTabs";

/** What the Pending Change Sets view's tree reads: its rows. */
export interface ReviewTreeSource {
  reviewViewChildren(node?: ReviewNode): ReviewNode[];
}

export class ReviewTreeDataProvider implements vscode.TreeDataProvider<ReviewNode> {
  constructor(
    private readonly source: ReviewTreeSource,
    readonly onDidChangeTreeData: vscode.Event<ReviewNode | undefined>,
  ) {}

  getTreeItem(node: ReviewNode): vscode.TreeItem {
    const item = new vscode.TreeItem(node.label, vscode.TreeItemCollapsibleState.None);
    item.id = node.key;
    item.description = node.description;
    item.tooltip = node.tooltip;
    item.iconPath = new vscode.ThemeIcon(reviewNodeIcon(node));
    item.contextValue = "review.row";
    item.command = reviewNodeCommand(node);
    return item;
  }

  getChildren(node?: ReviewNode): ReviewNode[] {
    return this.source.reviewViewChildren(node);
  }
}
