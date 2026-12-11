// VS Code adapter for the SWCraft MCP server publication: the change emitter, the provider, its
// registration and the two subscriptions that refresh it. Every decision is mcpPublication.ts's
// or mcpProvider.ts's; commands.ts supplies the inputs.

import * as vscode from "vscode";
import { type McpProviderInputs, SwcraftMcpServerProvider } from "./mcpProvider";
import { mcpDefinitionProvider, refreshOnConfiguration } from "./mcpPublication";
import { isFile } from "./project";

/**
 * Publish the SWCraft MCP server to VS Code over *inputs*, read at each request, and answer the
 * provider so a later caller can fire its change event. Its disposables go onto *context*.
 */
export function registerMcpPublication(
  context: vscode.ExtensionContext,
  inputs: () => McpProviderInputs,
): SwcraftMcpServerProvider {
  const emitter = new vscode.EventEmitter<void>();
  context.subscriptions.push(emitter);
  const provider = new SwcraftMcpServerProvider(
    emitter,
    inputs,
    // `statSync().isFile()`, not `existsSync`: a *directory* named `swcraft.yaml` publishes
    // nothing, as `project.ts`'s `findManifest()` finds nothing there.
    isFile,
  );
  const published = mcpDefinitionProvider(
    provider,
    (...args) => new vscode.McpStdioServerDefinition(...args),
    (file) => vscode.Uri.file(file),
  );
  context.subscriptions.push(
    vscode.lm.registerMcpServerDefinitionProvider(published.id, {
      onDidChangeMcpServerDefinitions: emitter.event,
      provideMcpServerDefinitions: published.definitions,
    }),
  );
  // A folder added to or removed from a multi-root window changes the set and every label,
  // and `swcraft.executable` names the command every definition spawns. *Onboard Project*
  // fires the event itself after it writes a `swcraft.yaml`.
  context.subscriptions.push(
    vscode.workspace.onDidChangeWorkspaceFolders(() => provider.refresh()),
    vscode.workspace.onDidChangeConfiguration((event) =>
      refreshOnConfiguration(provider, (section) => event.affectsConfiguration(section)),
    ),
  );
  return provider;
}
