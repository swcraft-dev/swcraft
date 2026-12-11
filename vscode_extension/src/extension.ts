// SWCraft VS Code extension — activation entry point.
//
// Allowed to `import "vscode"`, as are commands.ts and every `*Adapter.ts`; all decision logic
// lives in plain modules that never import vscode, so they run under plain `node --test`.
//
// The extension never writes an architecture model file itself; a quick fix is an edit of
// the open buffer the user applies and saves. It shells out to the installed `swcraft`
// executable, publishes the MCP server, registers the read-only navigation providers, and
// places `swcraft check-model`'s findings in the Problems panel on Check Model and Build.
// The two link warnings' quick fixes apply on an explicit request alone and none is marked
// preferred, so neither a save nor Auto Fix applies one the user did not pick.
//
// The activation events are package.json's `activationEvents` (packageCommands.test.ts checks
// each against the command table): a project, a rule or guide link, and the commands that work
// with no project open. Every event runs the same `activate()`, which registers every command.
// The order of the registrations, their guards and the two unawaited calls are activation.ts's
// `activateWith`; this module builds its host, one expression per member.
import * as vscode from "vscode";

import { type ActivationHost, activateWith, deactivateWith, inertMcpProvider } from "./activation";
import {
  checkClientSwcraftOnPath,
  flushTraceWrites,
  offerAgentProfile,
  registerCommands,
  registerImpactView,
  registerLayerFileContext,
  registerMcpServerProvider,
  registerNavigation,
  registerResourceView,
  registerReviewView,
  registerTraceView,
  registerTreeView,
} from "./commands";
import type { SwcraftMcpServerProvider } from "./mcpProvider";

/** Activation's VS Code side over *context*: each member one expression. */
function createActivationHost(
  context: vscode.ExtensionContext,
): ActivationHost<SwcraftMcpServerProvider> {
  return {
    workspaceRoot: () => vscode.workspace.workspaceFolders?.[0]?.uri.fsPath,
    log: (line) => console.log(line),
    logError: (line) => console.error(line),
    warn: (message) => void vscode.window.showWarningMessage(message),
    registerMcpServerProvider: () => registerMcpServerProvider(context),
    inertMcpProvider: () => inertMcpProvider(),
    registerCommands: (provider) => registerCommands(context, provider),
    registerTreeView: () => registerTreeView(context),
    registerTraceView: () => registerTraceView(context),
    registerResourceView: () => registerResourceView(context),
    registerImpactView: () => registerImpactView(context),
    registerReviewView: () => registerReviewView(context),
    registerLayerFileContext: () => registerLayerFileContext(context),
    offerAgentProfile: () => offerAgentProfile(context),
    checkClientSwcraftOnPath: () => checkClientSwcraftOnPath(context),
    registerNavigation: () => registerNavigation(context),
  };
}

export function activate(context: vscode.ExtensionContext): void {
  activateWith(createActivationHost(context));
}

/** VS Code awaits this; activation.ts's `deactivateWith` says why the flush is here. */
export function deactivate(): Promise<void> {
  return deactivateWith({ flushTraceWrites });
}
