// The webview tab factory shared by the diagrams, Test Tables, the panel review hosts and the
// import tabs.

import * as vscode from "vscode";
import type { CreateTabPanel } from "./viewRunHost";

/** A webview tab: `vscode.window.createWebviewPanel`, its arguments as given. */
export const createTabPanel: CreateTabPanel = (viewType, title, showOptions, options) =>
  vscode.window.createWebviewPanel(viewType, title, showOptions, options);
