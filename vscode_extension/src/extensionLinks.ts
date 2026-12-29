// The extension's links: Open Guide and the guide page every guide link opens, the
// `UriHandler`'s two routes (a guide link and a model link) and the Problems panel's rule
// links, behind `ExtensionLinksHost`.

import { spawn } from "node:child_process";
import { cliEnv } from "./cliRun";
import type { ModelFileTarget } from "./diagramsPress";
import {
  type GuideChannel,
  type GuideSession,
  type GuideSpawnContext,
  serveGuideTo,
} from "./guideServer";
import {
  guideCommandArg,
  guidePageUrl,
  guideTabOpen,
  helpUri,
  type MappedLink,
  modelLinkAction,
  parseHelpUri,
  RULES_PAGE,
  type RuleLinkResolver,
  traceLinkAction,
  type UriParts,
  uriRoute,
} from "./helpLinks";
import { TRACE_TAB_COMMAND } from "./tracePageTab";
import type { ViewMethodReach } from "./viewRunHost";

/** The guide's own output channel: the server's log, and a refused link's line. */
export interface LinksGuideChannel extends GuideChannel {
  appendLine(line: string): void;
}

/** The window's guide server and its channel. */
export interface HelpGuide {
  session: GuideSession;
  channel: LinksGuideChannel;
}

/** The information shown when the guide is served and no browser could be opened for it. */
export function guideNotOpenedLine(address: string): string {
  return `SWCraft: the guide is being served at ${address} — this window could not open a browser for it.`;
}

/** The guide channel's line for a guide link `parseHelpUri()` refused. */
export function refusedGuideLinkLine(reason: string): string {
  return `SWCraft: a guide link was not opened: ${reason}.`;
}

/** What the extension's links need from VS Code and the window. */
export interface ExtensionLinksHost<U extends MappedLink> {
  /** This extension's id, the authority its links carry. */
  readonly extensionId: string;
  /** The first workspace folder's path, `undefined` with no folder open. */
  workspaceRoot(): string | undefined;
  /** The `swcraft` executable to spawn. */
  executable(): string;
  /** The user's home directory. */
  homedir(): string;
  /** The window's guide server and channel, once `registerCommands()` made them. */
  helpGuide(): HelpGuide | undefined;
  /** The open project's model root, `undefined` without one. */
  modelRoot(): string | undefined;
  /** *address* through `vscode.env.asExternalUri`, as its string. */
  asExternalUri(address: string): Promise<string>;
  /** Every command this VS Code has. */
  commands(): Promise<readonly string[]>;
  /** Run *command* with *args*. */
  executeCommand(command: string, args: readonly unknown[]): Promise<unknown>;
  /** *address* in the user's own browser; whether one opened. */
  openExternal(address: string): Promise<boolean>;
  /** An error notification; not awaited. */
  showError(message: string): void;
  /** An information notification; not awaited. */
  inform(message: string): void;
  /** A warning notification; not awaited. */
  warn(message: string): void;
  /** One line in the SWCraft output channel: a refused model link, a rule link's failed call. */
  sharedChannelLine(line: string): void;
  /** Open a model file in *column* at its member's line. */
  openModelFile(target: ModelFileTarget, column: number): Promise<unknown>;
  /** VS Code's `ViewColumn.Active`. */
  readonly activeColumn: number;
  /** The Problems panel's rule links, once `registerCommands()` made the resolver. */
  ruleLinkResolver(): RuleLinkResolver<U> | undefined;
}

/** What each public method of {@link ExtensionLinks} reaches through its host. */
export const EXTENSION_LINKS_REACH: Readonly<
  Record<keyof ExtensionLinks<MappedLink>, ViewMethodReach>
> = {
  openGuide: { spawns: true, needsProject: false, showsIndicator: false },
  openGuidePage: { spawns: true, needsProject: false, showsIndicator: false },
  handleUri: { spawns: true, needsProject: false, showsIndicator: false },
  resolveRuleLinks: { spawns: false, needsProject: false, showsIndicator: false },
};

/**
 * The spawner behind `SWCraft: Open Guide`: `spawnCli()`'s executable and environment, but
 * no `close` handling: `swcraft docs` serves until stopped, and the child's life is
 * `GuideSession`'s.
 */
export function spawnGuideChild(context: GuideSpawnContext, argv: readonly string[]) {
  return spawn(context.executable, [...argv], { cwd: context.cwd, env: cliEnv() });
}

/**
 * How long a `check-model` run waits for its rules' links before it publishes; it bounds a
 * host whose mapping is slow, so the Problems entries are never held for it.
 */
export const RULE_LINK_WAIT_MS = 1_000;

/**
 * The rule-link resolver's map: each rule's whole guide link
 * (`<scheme>://<extension id>/guide?page=reference/rules/&anchor=<rule>`) handed to
 * *mapExternal* (the adapter's `asExternalUri`) and its answer used unaltered; `undefined`
 * for a rule no link can name. *scheme* is the editor's own product scheme.
 */
export function ruleLinkMapper<U>(
  scheme: string,
  extensionId: string,
  mapExternal: (link: UriParts) => PromiseLike<U>,
): (rule: string) => PromiseLike<U> | undefined {
  return (rule) => {
    const link = helpUri(scheme, extensionId, RULES_PAGE, rule);
    return link === undefined ? undefined : mapExternal(link);
  };
}

/**
 * The extension's links, of one window.
 */
export class ExtensionLinks<U extends MappedLink> {
  constructor(private readonly host: ExtensionLinksHost<U>) {}

  /**
   * `SWCraft: Open Guide`: serve the user guide that shipped with this install and show it in
   * an editor tab beside the work (`openGuidePage()`).
   *
   * The CLI serves (`swcraft docs --no-browser`, so it opens nothing) and VS Code opens. The
   * URL is mapped through `vscode.env.asExternalUri`, which forwards the loopback port to the
   * user's machine in a Remote SSH, WSL or Codespaces window. When the open or the mapping
   * throws, the raw address goes to `vscode.env.openExternal`.
   *
   * **Needs no project**: `swcraft docs` takes no `--project`, so a reader with no folder
   * open gets the guide.
   */
  readonly openGuide = async (
    session: GuideSession,
    guideChannel: LinksGuideChannel,
    arg?: unknown,
  ): Promise<void> => {
    // The `guide` lens passes `{page, anchor}`; anything else opens the front page.
    const target = guideCommandArg(arg);
    await this.openGuidePage(session, guideChannel, target?.page ?? "", target?.anchor);
  };

  /**
   * Serve the guide (the running one, or `swcraft docs --no-browser` started now) and show
   * *page* (a path under the served root, `""` for the root) at *anchor* in the window's one
   * guide tab. Open Guide, a rule link and *Learn more* all open the guide here. When it
   * cannot be served, an error notification says why and nothing opens.
   *
   * **One guide tab per window** (`guideTabOpen()`). Where VS Code has its integrated browser
   * (1.143.1 does, and there `simpleBrowser.show` opens a new tab per call), its own open
   * command runs with `reuseUrlFilter` set to the served guide's root (`guideTabFilter()`), so
   * a tab already on THIS guide server is navigated and revealed. Elsewhere
   * `simpleBrowser.show` reuses its one view. No tab is ever closed. Does not reach:
   * - a guide tab moved to another window (a new one opens here);
   * - a second guide tab the user opened by hand (VS Code reuses the first match);
   * - a tab on another site or an earlier port is never matched (on the Simple Browser path
   *   its one view is reused whatever it shows); `guideTabFilter()` names the addresses its
   *   filter does not reach;
   * - the filter is an option of an internal workbench command read from VS Code 1.143.1's
   *   code, not a documented API: a VS Code that drops it opens a new tab per call;
   * - the `openExternal` fallback opens a browser tab each time;
   * - the tab outlives the server and is restored pointing at a dead port: it cannot be
   *   closed, since `vscode.window.tabGroups` gives an integrated browser tab no `input`.
   */
  readonly openGuidePage = async (
    session: GuideSession,
    guideChannel: LinksGuideChannel,
    page: string,
    anchor?: string,
  ): Promise<void> => {
    const workspaceRoot = this.host.workspaceRoot();
    const executable = this.host.executable();
    // The workspace folder when there is one: `cli.main()` loads a `.env` from the working
    // directory, and a project's `SWCRAFT_GUIDE_SITE` there is meant for this command. Never
    // the extension host's own cwd.
    const cwd = workspaceRoot ?? this.host.homedir();

    // Everything this run writes goes to the GUIDE channel alone (`serveGuideTo()`), appended
    // and not shown on success: the run ends in the guide's page.
    const outcome = await serveGuideTo(session, { executable, cwd }, guideChannel);
    // No status is recorded: Open Guide has no tree item. The notification is the answer.
    if (outcome.kind !== "serving") {
      // Only the invocation that ran the start notifies: a waiter on it (`shared`) would
      // repeat it, and a `stopped` session belongs to a window going away.
      if (outcome.kind !== "stopped" && outcome.shared !== true) {
        this.host.showError(outcome.message);
      }
      return;
    }
    const address = guidePageUrl(outcome.url, page, anchor);

    try {
      // Inside the `try`: an unmappable address takes the same fallback, never an unhandled
      // rejection.
      const external = await this.host.asExternalUri(address);
      const open = guideTabOpen(await this.host.commands(), external, page);
      await this.host.executeCommand(open.command, open.args);
      return;
    } catch {
      // No integrated browser and the Simple Browser disabled, the open command threw, or the
      // address could not be mapped: fall back to the user's own browser.
    }
    // The fallback: `openExternal` forwards the loopback port itself.
    const opened = await this.host.openExternal(address);
    if (!opened) {
      // Advisory, as in the CLI: a host with no registered handler reports failure while the
      // address works, so the run is a success and the user is handed the address.
      this.host.inform(guideNotOpenedLine(address));
    }
  };

  /**
   * The extension's `UriHandler`: VS Code hands it a URI of its own scheme naming this
   * extension (a rule link, a guide section link from the assistant, a model link, the trace
   * link). The link's path picks the route first, so a model or trace link opens with no guide
   * session.
   */
  readonly handleUri = (uri: UriParts): Promise<void> => {
    switch (uriRoute(uri)) {
      case "model":
        return this.handleModelUri(uri);
      case "trace":
        return this.handleTraceUri(uri);
      default:
        return this.handleHelpUri(uri);
    }
  };

  /**
   * The links of *rules* for one run: each rule's link through `ruleLinkMapper()`. On the
   * desktop the result is kept for the window; otherwise it serves this run only
   * (`RuleLinkResolver`, which states what that does not reach). The run waits at most
   * {@link RULE_LINK_WAIT_MS}; a rule unresolved then is its plain name. A call past
   * `RULE_LINK_CALL_LIMIT_MS`, or a rejected one, is one line in the shared channel and is
   * asked again by the next run.
   */
  readonly resolveRuleLinks = async (rules: readonly string[]): Promise<ReadonlyMap<string, U>> => {
    const ruleLinkResolver = this.host.ruleLinkResolver();
    if (ruleLinkResolver === undefined) {
      return new Map();
    }
    return ruleLinkResolver.resolve(rules, RULE_LINK_WAIT_MS, (line) =>
      this.host.sharedChannelLine(line),
    );
  };

  /**
   * The model route: `vscode://<extension id>/model?path=<storage name>` opens that file of
   * the project open in this window at its identity line. A refused link or unresolved file is
   * one channel line; a window with no project gets one notification, which quotes nothing
   * from the link.
   */
  private async handleModelUri(uri: UriParts): Promise<void> {
    const modelRoot = this.host.modelRoot();
    const action = modelLinkAction(uri, this.host.extensionId, modelRoot);
    switch (action.kind) {
      case "notify":
        this.host.warn(action.message);
        return;
      case "log":
        this.host.sharedChannelLine(action.line);
        return;
      case "open":
        if (modelRoot !== undefined) {
          await this.host.openModelFile(
            { realPath: action.path, storageName: action.name, modelRoot, member: null },
            this.host.activeColumn,
          );
        }
        return;
    }
  }

  /**
   * The trace route: `vscode://<extension id>/trace` runs *SWCraft: Show Traceability*, which
   * opens the tab on the page last written and spawns nothing. A link naming another extension
   * is one channel line.
   */
  private async handleTraceUri(uri: UriParts): Promise<void> {
    const action = traceLinkAction(uri, this.host.extensionId);
    if (action.kind === "log") {
      this.host.sharedChannelLine(action.line);
      return;
    }
    await this.host.executeCommand(TRACE_TAB_COMMAND, []);
  }

  /**
   * The guide route: a rule link in the Problems panel, or a guide section's link in the
   * assistant's chat answer. A link of this scheme can be raised by any web page, so the URI
   * is validated first (`parseHelpUri()`), and a refused one is one line in the guide channel
   * and opens nothing.
   */
  private async handleHelpUri(uri: UriParts): Promise<void> {
    const guide = this.host.helpGuide();
    if (guide === undefined) {
      return;
    }
    const request = parseHelpUri(uri, this.host.extensionId);
    if (request.kind === "refused") {
      guide.channel.appendLine(refusedGuideLinkLine(request.reason));
      return;
    }
    await this.openGuidePage(guide.session, guide.channel, request.page, request.anchor);
  }
}
