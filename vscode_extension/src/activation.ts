// The extension's activation sequence over a host: `activate()`'s order, its two guards and its two
// unawaited calls. `vscode`-free; extension.ts is its adapter, one expression per host member.
//
// The MCP provider is registered first: it is `registerCommands()`'s argument, and VS Code
// consults providers when a chat message is submitted, so a later registration publishes nothing
// on that turn. The views register after the commands their items invoke. Navigation registers
// last and guarded: a missing or malformed `schemas/references.json` turns navigation off and
// takes nothing else with it.
import { logClientSwcraftFailure } from "./editorHealth";
import { SwcraftMcpServerProvider } from "./mcpProvider";

/** The warning shown when the MCP server provider could not be registered. */
export const MCP_REGISTRATION_WARNING =
  "SWCraft: this VS Code could not register the SWCraft MCP server, so Agent mode will not " +
  "see it. Every SWCraft command still works.";

/** The warning shown when navigation could not be registered. */
export const NAVIGATION_WARNING =
  "SWCraft: navigation on model elements (definitions, hover, references, outline, symbols, " +
  "CodeLens, links) is off in this window — the extension's reference table could not be read. " +
  "Every SWCraft command still works.";

/** *error*'s message, or its text when it is not an `Error`. */
function errorText(error: unknown): string {
  return error instanceof Error ? error.message : String(error);
}

/** The log line of an activation in *workspaceRoot*. */
export function activatedLine(workspaceRoot: string | undefined): string {
  return `SWCraft extension activated. workspaceRoot=${workspaceRoot ?? "<none>"}`;
}

/** The error line of a failed MCP registration. */
export function mcpRegistrationFailedLine(error: unknown): string {
  return `SWCraft: the MCP server provider could not be registered (${errorText(
    error,
  )}). The SWCraft commands are registered; Agent mode will not see a SWCraft server.`;
}

/** The error line of a failed agent profile notice. */
export function agentProfileFailedLine(error: unknown): string {
  return `SWCraft: the agent profile notice failed (${errorText(error)}).`;
}

/** The error line of a failed navigation registration. */
export function navigationFailedLine(error: unknown): string {
  return `SWCraft: navigation could not be registered (${errorText(
    error,
  )}). Every SWCraft command is registered.`;
}

/**
 * A provider that registers nothing and whose `refresh()` is a no-op.
 *
 * `registerCommands()` needs a provider for the two toolchain commands, and those commands
 * are what a reader reaches for when the editor integration is broken, so a failed MCP
 * registration must not take them with it.
 */
export function inertMcpProvider(): SwcraftMcpServerProvider {
  return new SwcraftMcpServerProvider(
    { fire: () => undefined },
    () => ({ folders: [], executable: "", version: "", toolchainPresent: false }),
    () => false,
  );
}

/** What activation does in the window; *P* is the MCP provider handed to the commands. */
export interface ActivationHost<P> {
  workspaceRoot(): string | undefined;
  log(line: string): void;
  logError(line: string): void;
  warn(message: string): void;
  registerMcpServerProvider(): P;
  inertMcpProvider(): P;
  registerCommands(provider: P): void;
  registerTreeView(): void;
  registerTraceView(): void;
  registerResourceView(): void;
  registerImpactView(): void;
  registerReviewView(): void;
  registerLayerFileContext(): void;
  offerAgentProfile(): Promise<void>;
  checkClientSwcraftOnPath(): Promise<void>;
  registerNavigation(): void;
}

/** Activate the extension through *host*: every registration, in order. */
export function activateWith<P>(host: ActivationHost<P>): void {
  const workspaceRoot = host.workspaceRoot();
  host.log(activatedLine(workspaceRoot));
  // Guarded: a throw here would register no commands at all, and
  // `vscode.lm.registerMcpServerDefinitionProvider` is the one API a host may not implement.
  let mcpProvider: P;
  try {
    mcpProvider = host.registerMcpServerProvider();
  } catch (error) {
    mcpProvider = host.inertMcpProvider();
    host.logError(mcpRegistrationFailedLine(error));
    host.warn(MCP_REGISTRATION_WARNING);
  }
  host.registerCommands(mcpProvider);
  host.registerTreeView();
  host.registerTraceView();
  host.registerResourceView();
  host.registerImpactView();
  host.registerReviewView();
  host.registerLayerFileContext();
  // Not awaited: the notice waits on the user, and activation must not.
  void host.offerAgentProfile().catch((error: unknown) => {
    host.logError(agentProfileFailedLine(error));
  });
  // Not awaited either: it may spawn two `swcraft --version` probes.
  void host.checkClientSwcraftOnPath().catch(logClientSwcraftFailure);
  // Guarded: navigation reads a bundled artifact, and its failure must not take the
  // commands, the tree or the layer-file context key with it.
  try {
    host.registerNavigation();
  } catch (error) {
    host.logError(navigationFailedLine(error));
    host.warn(NAVIGATION_WARNING);
  }
}

/**
 * Deactivate through *host*: VS Code awaits `deactivate()` and not an asynchronous disposal, so
 * the Trace Links view's queued decision is written here: the flush cancels the queue's timer and
 * writes the edit it held.
 */
export function deactivateWith(host: { flushTraceWrites(): Promise<void> }): Promise<void> {
  return host.flushTraceWrites();
}
