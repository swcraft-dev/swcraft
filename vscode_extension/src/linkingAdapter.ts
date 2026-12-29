// VS Code adapter of the Link Requirements tab: the links store folder's watcher. Every decision
// is linkingTab.ts's; commands.ts hands the watcher to the tab's host.

import * as vscode from "vscode";
import { LINKS_STORE_DIRECTORY } from "./linkingCore";

/**
 * Watch every file directly in *projectDir*'s links store: *changed* on each change, creation or
 * deletion. The pattern is rooted at the project, so a store created later is watched too.
 */
export function watchLinksStore(projectDir: string, changed: () => void): vscode.Disposable {
  const watcher = vscode.workspace.createFileSystemWatcher(
    new vscode.RelativePattern(vscode.Uri.file(projectDir), `${LINKS_STORE_DIRECTORY}/*`),
  );
  watcher.onDidChange(changed);
  watcher.onDidCreate(changed);
  watcher.onDidDelete(changed);
  return watcher;
}
