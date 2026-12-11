// The MCP server publication's decisions: each descriptor turned into the definition VS Code
// takes, the provider's id and definition list, and which configuration change refreshes the
// set. vscode-free: the definition's class and `Uri.file` come in as arguments, which
// mcpAdapter.ts passes; every decision about the servers themselves is mcpProvider.ts's.

import { MCP_PROVIDER_ID, type McpServerDescriptor } from "./mcpProvider";
import { EXECUTABLE_SETTING } from "./toolchain";

/** A stdio server definition's constructor: `new vscode.McpStdioServerDefinition(…)`. */
export type ConstructStdioDefinition<D> = (
  label: string,
  command: string,
  args: string[],
  env: Record<string, string>,
  version: string,
) => D;

/**
 * Turn one descriptor into the API's own class. `cwd` is the one field the constructor
 * does not take, so it is assigned after, through *file* (`vscode.Uri.file`).
 */
export function toStdioDefinition<U, D extends { cwd?: U }>(
  descriptor: McpServerDescriptor,
  construct: ConstructStdioDefinition<D>,
  file: (path: string) => U,
): D {
  const definition = construct(
    descriptor.label,
    descriptor.command,
    descriptor.args,
    descriptor.env,
    descriptor.version,
  );
  definition.cwd = file(descriptor.cwd);
  return definition;
}

/** What the published provider answers: its descriptors, computed at the call. */
export interface McpDescriptorSource {
  definitions(): McpServerDescriptor[];
}

/**
 * The provider VS Code registers: the id `package.json` declares (on a mismatch the provider is
 * silently never consulted) and the definitions, each built by {@link toStdioDefinition}.
 */
export function mcpDefinitionProvider<U, D extends { cwd?: U }>(
  provider: McpDescriptorSource,
  construct: ConstructStdioDefinition<D>,
  file: (path: string) => U,
): { id: string; definitions: () => D[] } {
  return {
    id: MCP_PROVIDER_ID,
    definitions: () =>
      provider.definitions().map((descriptor) => toStdioDefinition(descriptor, construct, file)),
  };
}

/**
 * A configuration change's effect: `swcraft.executable` names the command every published
 * definition spawns, so a change that *affects* it refreshes the set and any other does not.
 */
export function refreshOnConfiguration(
  provider: { refresh(): void },
  affects: (section: string) => boolean,
): void {
  if (affects(EXECUTABLE_SETTING)) {
    provider.refresh();
  }
}
