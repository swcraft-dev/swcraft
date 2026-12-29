// The traceability tab: one webview tab per window showing `<dist_root>/trace.html`, the page
// `swcraft generate trace` writes. The page is rewritten as a diagram page is
// (`diagramsTab.ts::rewriteGeneratedPage`); this module holds the bridge, the tab's own pages,
// the message rules and the tab, behind `TracePageTabHost`.

import * as fs from "node:fs";
import * as path from "node:path";
import type { RunOutput } from "./commandCore";
import type { ModelFileTarget } from "./diagramsPress";
import {
  assertNonce,
  boundedString,
  jsonBlockTag,
  PAGE_SCRIPT_TAG,
  parsePageScriptHash,
  rewriteGeneratedPage,
  STYLE_TAG,
  scriptJson,
  type TabDocument,
  tabCsp,
} from "./diagramsTab";
import { type ManifestPaths, TRACE_PAGE_FILE } from "./project";
import { escapeHtml, newNonce } from "./reviewCore";
import {
  channelQuote,
  type Refused,
  resolveModelFile,
  resolveRegularFileUnder,
} from "./storageName";
import type {
  CreateTabPanel,
  ResolvedProject,
  SpawnCliResult,
  TabPanel,
  ViewMethodReach,
} from "./viewRunHost";

/** The command that opens the tab: the panel's *Traceability* item and the `/trace` link. */
export const TRACE_TAB_COMMAND = "swcraft.showTraceability";

/** The commands that reach no spawn themselves: the tab's buttons spawn, from the tab. */
export const TRACE_TAB_COMMANDS: readonly string[] = [TRACE_TAB_COMMAND];

export const TRACE_TAB_VIEW_TYPE = "swcraft.traceability";

export const TRACE_TAB_TITLE = "Traceability";

export { TRACE_PAGE_FILE };

/** The generated file, under the extension's `schemas/`, holding the page script's `{"sha256": <P>}`. */
export const TRACE_PAGE_SCRIPT_HASH_FILE = "trace-page-script.json";

/** The page's data block (`trace_page.DATA_SCRIPT_ID`). */
export const TRACE_DATA_BLOCK_ID = "swcraft-trace";

/** Every `<script`/`<style` start tag the trace page holds, byte for byte. */
export const TRACE_GENERATED_TAGS: readonly string[] = [
  PAGE_SCRIPT_TAG,
  STYLE_TAG,
  jsonBlockTag(TRACE_DATA_BLOCK_ID),
];

/** The status-bar text while `generate trace` runs from the tab. */
export const TRACE_RUNNING_TEXT = "Traceability — running…";

/** The name the run's outcome is recorded and warned under. */
export const TRACE_RUN_LABEL = "Traceability";

/** The button that runs `generate trace` when no page is there. */
export const DRAW_BUTTON = "Draw the traceability";

/** The button that runs `generate trace` again. */
export const RELOAD_BUTTON = "Reload";

/** The tab's line when the project has no page yet. */
export const NO_PAGE_LINE = "This project has no traceability page yet.";

/** The bar's line once the model changed after the page was drawn. */
export const TRACE_OUT_OF_DATE_LINE =
  "The model changed after this page was drawn. Reload to draw the model as it is now.";

/** The bar's line while **Reload** draws the page again. */
export const TRACE_DRAWING_LINE = "Drawing the traceability…";

/** The message that brings the bar, with the *out of date* line and **Reload**, onto the page shown. */
export const TRACE_OUT_OF_DATE_MESSAGE = "out-of-date";

/** The line of a page the rewrite cannot take apart. */
export const TRACE_UNREADABLE_LINE = "This page is not one SWCraft drew — press Reload";

/** The line of a page drawn by another release's script. */
export const TRACE_OTHER_RELEASE_LINE =
  "This page was drawn by another SWCraft release — press Reload";

/** The line of a run that failed with no `Error:` line of its own (it could not start, say). */
export const TRACE_NOT_DRAWN_LINE =
  "The traceability was not drawn — the SWCraft output channel says why.";

/** The line when the extension's own page-script hash cannot be read (an install defect). */
export const TRACE_NO_SCRIPT_HASH_LINE =
  "This SWCraft extension cannot read its trace-page-script.json — reinstall it, then press Reload";

/** The line when the project's manifest names output paths the toolchain refuses. */
export const TRACE_MANIFEST_REFUSED_LINE =
  "The manifest's output paths are refused, so no traceability page can be read — check swcraft.yaml";

/** The channel line of an element the tab refused to open, *reason* answered by `acceptTraceOpen()`. */
export function traceElementNotOpenedLine(reason: string, file: string): string {
  return `SWCraft: a traceability element was not opened: ${reason} ("${channelQuote(file)}").`;
}

/** `swcraft generate trace --project <manifest>`. */
export function traceArgv(manifestRelPath: string): string[] {
  return ["generate", "trace", "--project", manifestRelPath];
}

/** The first `Error:` line of a run's *stderr*, or `undefined` when it holds none. */
export function errorLineOf(stderr: string): string | undefined {
  return stderr
    .split(/\r?\n/)
    .map((line) => line.trim())
    .find((line) => line.startsWith("Error:"));
}

/**
 * The storage names the page's data block lists for its elements, the only names an `open`
 * may name; `undefined` when the block is missing or not the generator's shape.
 */
export function traceStorages(html: string): ReadonlySet<string> | undefined {
  const tag = jsonBlockTag(TRACE_DATA_BLOCK_ID);
  const start = html.indexOf(tag);
  if (start === -1) {
    return undefined;
  }
  const textStart = start + tag.length;
  const end = html.indexOf("</script>", textStart);
  if (end === -1) {
    return undefined;
  }
  let data: unknown;
  try {
    data = JSON.parse(html.slice(textStart, end));
  } catch {
    return undefined;
  }
  const elements = (data as { elements?: unknown } | null)?.elements;
  if (!Array.isArray(elements)) {
    return undefined;
  }
  const storages = new Set<string>();
  for (const element of elements) {
    const storage = (element as { storage?: unknown } | null)?.storage;
    if (typeof storage !== "string") {
      return undefined;
    }
    storages.add(storage);
  }
  return storages;
}

/**
 * An `open` from the page is followed only when *file* is one of *storages* (the page's own
 * data block) and resolves under the real *modelRoot* (`resolveModelFile()`).
 */
export function acceptTraceOpen(
  file: string,
  storages: ReadonlySet<string>,
  modelRoot: string,
): { kind: "file"; path: string } | Refused {
  if (!storages.has(file)) {
    return { kind: "refused", reason: "the element is not one the page lists" };
  }
  return resolveModelFile(modelRoot, file);
}

/** A message the tab takes from its page: an element to open, or a run of `generate trace`. */
export type TraceTabMessage = { type: "open"; file: string } | { type: "reload" };

/** The message *raw* when it is one the tab takes, else `undefined`. */
export function parseTraceTabMessage(raw: unknown): TraceTabMessage | undefined {
  if (typeof raw !== "object" || raw === null) {
    return undefined;
  }
  const message = raw as { type?: unknown; file?: unknown };
  if (message.type === "reload") {
    return { type: "reload" };
  }
  if (message.type === "open" && boundedString(message.file)) {
    return { type: "open", file: message.file };
  }
  return undefined;
}

// --- the bridge and the tab's style ------------------------------------------------

/**
 * The trace page's bridge, called with `{outOfDate}`: `window.swcraftHost.open(storage)` posts
 * `open`. A current page has no bar; the bar above the page, with the *out of date* line and
 * **Reload**, is built at load when the page is drawn out of date, or on
 * `TRACE_OUT_OF_DATE_MESSAGE`. **Reload** posts `reload`, once: it disables itself and its line
 * says the page is being drawn, until the tab replaces the page. The page's theme follows VS
 * Code's (`data-theme` on the root, from the body's class). Every click on an `<a>` or `<area>`
 * is consumed, so the webview follows no link.
 */
export const TRACE_BRIDGE_SCRIPT = `(function (initial) {
  "use strict";
  var vscode = acquireVsCodeApi();
  function post(message) { vscode.postMessage(message); }
  window.swcraftHost = {
    open: function (storage) { post({ type: "open", file: String(storage) }); }
  };
  function theme() {
    var light = document.body && (document.body.classList.contains("vscode-light") ||
      document.body.classList.contains("vscode-high-contrast-light"));
    document.documentElement.setAttribute("data-theme", light ? "light" : "dark");
  }
  theme();
  if (document.body && window.MutationObserver) {
    new MutationObserver(theme).observe(document.body, { attributes: true, attributeFilter: ["class"] });
  }
  function swallow(event) {
    var target = event.target;
    if (target && target.closest && target.closest("a, area")) {
      event.preventDefault();
      event.stopPropagation();
    }
  }
  document.addEventListener("click", swallow, true);
  document.addEventListener("auxclick", swallow, true);
  var bar = null;
  function showBar() {
    if (bar || !document.body) {
      return;
    }
    bar = document.createElement("div");
    bar.id = "swcraft-bar";
    var line = document.createElement("span");
    line.id = "swcraft-stale";
    line.setAttribute("role", "status");
    line.textContent = ${JSON.stringify(TRACE_OUT_OF_DATE_LINE)};
    var reload = document.createElement("button");
    reload.type = "button";
    reload.id = "swcraft-reload";
    reload.textContent = ${JSON.stringify(RELOAD_BUTTON)};
    reload.title = "Draw the traceability of the model as it is now";
    reload.addEventListener("click", function () {
      if (reload.disabled) {
        return;
      }
      reload.disabled = true;
      line.className = "drawing";
      line.textContent = ${JSON.stringify(TRACE_DRAWING_LINE)};
      post({ type: "reload" });
    });
    bar.appendChild(reload);
    bar.appendChild(line);
    document.body.insertBefore(bar, document.body.firstChild);
  }
  if (initial.outOfDate) {
    showBar();
  }
  window.addEventListener("message", function (event) {
    var message = event.data;
    if (message && message.type === ${JSON.stringify(TRACE_OUT_OF_DATE_MESSAGE)}) {
      showBar();
    }
  });
})`;

/** The tab's style over the page: VS Code's default webview padding (20 px each side of the body) reset, so the page
 *  keeps only its own margins, as in a browser, and its picture the width a browser gives it; then the bar, in VS
 *  Code's colours. Its button never shrinks: in a narrow tab the line beside it wraps instead. */
export const TRACE_TAB_STYLE = `body { padding: 0; }
#swcraft-bar { display: flex; gap: 8px; align-items: center; padding: 4px 12px;
  background: var(--vscode-editorWidget-background); color: var(--vscode-editorWidget-foreground);
  border-bottom: 1px solid var(--vscode-editorWidget-border, var(--vscode-widget-border, transparent));
  font: 13px var(--vscode-font-family, sans-serif); }
#swcraft-stale { border-left: 4px solid var(--vscode-editorWarning-foreground); padding-left: 8px; }
#swcraft-stale.drawing { border-left-color: var(--vscode-progressBar-background, var(--vscode-focusBorder)); }
#swcraft-bar button, #swcraft-own button { background: var(--vscode-button-background);
  color: var(--vscode-button-foreground); border: 1px solid var(--vscode-button-border, transparent);
  border-radius: 2px; padding: 2px 8px; font: inherit; cursor: pointer; flex: none; }
#swcraft-bar button:hover:not(:disabled), #swcraft-own button:hover:not(:disabled) {
  background: var(--vscode-button-hoverBackground); }
#swcraft-bar button:disabled, #swcraft-own button:disabled { opacity: 0.5; }
#swcraft-bar button:focus-visible, #swcraft-own button:focus-visible {
  outline: 1px solid var(--vscode-focusBorder); outline-offset: 1px; }
`;

/** The trace page's rewrite for the webview, *outOfDate* building the bar at load. */
export function traceWebviewDocument(
  html: string,
  options: { nonce: string; scriptHash: string; outOfDate: boolean },
): TabDocument {
  return rewriteGeneratedPage(html, {
    nonce: options.nonce,
    scriptHash: options.scriptHash,
    tags: TRACE_GENERATED_TAGS,
    bridge: `${TRACE_BRIDGE_SCRIPT}(${scriptJson({ outOfDate: options.outOfDate })});`,
    style: TRACE_TAB_STYLE,
    unreadableLine: TRACE_UNREADABLE_LINE,
    otherReleaseLine: TRACE_OTHER_RELEASE_LINE,
  });
}

/**
 * The tab's own page in place of the trace page: one *line* and one *button*, which posts
 * `reload`. Its own nonced style and script.
 */
export function traceOwnPage(nonce: string, line: string, button: string): string {
  assertNonce(nonce);
  return [
    "<!DOCTYPE html>",
    '<html lang="en">',
    "<head>",
    '<meta charset="utf-8">',
    `<meta http-equiv="Content-Security-Policy" content="${tabCsp(nonce)}">`,
    `<style nonce="${nonce}">\nbody { background: var(--vscode-editor-background); color: var(--vscode-editor-foreground); font-family: var(--vscode-font-family, sans-serif); }\n#swcraft-own { margin: 16px; display: flex; gap: 8px; align-items: center; flex-wrap: wrap; }\n${TRACE_TAB_STYLE}</style>`,
    "</head>",
    "<body>",
    `<p id="swcraft-own"><span id="swcraft-line">${escapeHtml(line)}</span> <button type="button" id="swcraft-reload">${escapeHtml(button)}</button></p>`,
    `<script nonce="${nonce}">(function () { var vscode = acquireVsCodeApi(); var button = document.getElementById("swcraft-reload"); button.addEventListener("click", function () { button.disabled = true; vscode.postMessage({ type: "reload" }); }); })();</script>`,
    "</body>",
    "</html>",
    "",
  ].join("\n");
}

// --- the tab --------------------------------------------------------------------------

/** What the traceability tab needs from the window. */
export interface TracePageTabHost {
  /** Create the tab's webview panel. */
  createPanel: CreateTabPanel;
  /** VS Code's `ViewColumn.Active`, where the tab opens. */
  readonly activeColumn: number;
  /** VS Code's `ViewColumn.Beside`, where a model file opens. */
  readonly besideColumn: number;
  /** The installed extension's directory: `schemas/` holds the page script's hash. */
  readonly extensionPath: string;
  /** The open project, or `undefined` once the refusal is shown. */
  resolveManifestOrNotify(): ResolvedProject | undefined;
  /** *manifest*'s path fields, resolved, and the refusal of a path the CLI refuses. */
  readManifestPaths(manifest: string): Pick<ManifestPaths, "refusal" | "resolved">;
  /** The newest modification time under the project's model root and of its manifest. */
  newestModelChange(manifestPath: string): Promise<number | undefined>;
  /** The `swcraft` executable to spawn. */
  executable(): string;
  /** Reveal the SWCraft output channel, keeping the editor's focus. */
  showChannel(): void;
  /** Run *task* under the run indicator of *commandId*, showing *text*. */
  withRunIndicator<T>(commandId: string, text: string, task: () => Promise<T>): Promise<T>;
  /** Run *task* in the window's queue of output writes, after a Build or diagrams run before it. */
  queueOutputWrite<T>(task: () => Promise<T>): Promise<T>;
  /** Spawn *executable* with *argv* in *cwd*, its command line and output echoed. */
  spawn(executable: string, argv: string[], cwd: string): Promise<SpawnCliResult>;
  /** *run*'s outcome on *commandId*'s panel item; whether it succeeded. */
  recordCliOutcome(commandId: string, label: string, run: RunOutput): boolean;
  /** One line in the SWCraft output channel. */
  sharedChannelLine(line: string): void;
  /** Open a model file at its identity line in *column*. */
  openModelFile(target: ModelFileTarget, column: number): Promise<unknown>;
}

/** What each public method of {@link TracePageTab} reaches through its host. */
export const TRACE_PAGE_TAB_REACH: Readonly<Record<keyof TracePageTab, ViewMethodReach>> = {
  open: { spawns: false, needsProject: true, showsIndicator: false },
  reloadShown: { spawns: false, needsProject: false, showsIndicator: false },
  markOutOfDate: { spawns: false, needsProject: false, showsIndicator: false },
};

/** The page file the tab last read, by its modification time and size, and its `drawnAt`. */
interface ReadPage {
  file: string;
  writtenAt: number;
  size: number;
  drawnAt: number;
}

/** What the tab shows: the trace page with what it may open, or its own page. */
interface Shown {
  project: ResolvedProject;
  /** The page's element storages; `undefined` while the tab shows its own page. */
  storages: ReadonlySet<string> | undefined;
  /**
   * The instant the page shown is current from: its file's modification time, or the start of
   * the run that wrote it when that is earlier and known; `undefined` with no page.
   */
  drawnAt: number | undefined;
  /** Whether the bar, with the *out of date* line, is on the page. */
  outOfDate: boolean;
}

/**
 * The traceability tab: **one** webview panel per window, opened and revealed by
 * *SWCraft: Show Traceability*, closed by the user.
 *
 * - **Opening** shows the last written `<dist_root>/trace.html` and runs nothing; with none, the
 *   tab's own page offers **Draw the traceability**.
 * - **Draw the traceability** and **Reload** run `swcraft generate trace` once, then show the
 *   page; a failed run reveals the output channel and shows its `Error:` line in place of the
 *   page, never the old file. A successful run's lines go to the channel, which stays closed.
 * - **The page** is `traceWebviewDocument()`'s rewrite; an `open` is followed only for a storage
 *   name the page's data block lists, through `resolveModelFile()`.
 * - **A change of the model** regenerates nothing: a current page shows no bar, and a change after
 *   the page was drawn, or while the tab's run drew it, brings the bar with the *out of date* line
 *   and **Reload**, which a re-read of the same unchanged file keeps.
 *
 * Does **not** reach the webview's own rendering, or a window reload, which closes the panel.
 */
export class TracePageTab {
  private panel: TabPanel | undefined;
  private shown: Shown | undefined;
  /** The project the tab last began to read, also while its first page is still being read. */
  private project: ResolvedProject | undefined;
  private busy = false;
  private scriptHash: string | undefined;
  /** The newest model change noted since the last re-read began, which its scan may not see. */
  private notedWhileReading: number | undefined;
  /** Counts the re-reads begun and own pages shown: a re-read shows its page only if last. */
  private renders = 0;
  /** A re-read of this same unchanged file keeps the run's start time it was drawn from. */
  private lastRead: ReadPage | undefined;

  constructor(private readonly host: TracePageTabHost) {}

  /** *SWCraft: Show Traceability*: the tab on the last written page, opened or revealed. */
  readonly open = async (): Promise<void> => {
    const project = this.host.resolveManifestOrNotify();
    if (project === undefined) {
      return;
    }
    const panel = this.ensurePanel();
    panel.reveal(undefined, false);
    await this.render(project);
  };

  /** Re-read the page the open tab shows: a Build started at *startedAt* removed or rewrote it. */
  readonly reloadShown = (startedAt?: number): void => {
    // Not `shown`: a first read still under way would show the page Build replaced.
    if (this.panel !== undefined && this.project !== undefined) {
      void this.render(this.project, startedAt);
    }
  };

  /** A change under the model root or to the manifest at *changedAt*: the page shown says it is out of date. */
  readonly markOutOfDate = (changedAt: number): void => {
    this.notedWhileReading = Math.max(this.notedWhileReading ?? changedAt, changedAt);
    const shown = this.shown;
    if (
      this.panel === undefined ||
      shown === undefined ||
      shown.drawnAt === undefined ||
      shown.outOfDate ||
      changedAt <= shown.drawnAt
    ) {
      return;
    }
    shown.outOfDate = true;
    void this.panel.webview.postMessage({ type: TRACE_OUT_OF_DATE_MESSAGE });
  };

  /** One run of `generate trace` for the project shown, then its page or its `Error:` line. */
  private async draw(): Promise<void> {
    const project = this.shown?.project;
    if (this.busy || project === undefined) {
      return;
    }
    this.busy = true;
    // A change made while the run reads the model is not on the page it writes.
    let startedAt = Date.now();
    try {
      const executable = this.host.executable();
      const run = await this.host.withRunIndicator(TRACE_TAB_COMMAND, TRACE_RUNNING_TEXT, () =>
        // Queued, so a Build's clean-outputs never empties dist_root under the run.
        this.host.queueOutputWrite(() => {
          startedAt = Date.now();
          return this.host.spawn(
            executable,
            traceArgv(project.manifestRelPath),
            project.workspaceRoot,
          );
        }),
      );
      if (!this.host.recordCliOutcome(TRACE_TAB_COMMAND, TRACE_RUN_LABEL, run)) {
        // The run's lines are in the channel either way; only a failure opens it.
        this.host.showChannel();
        this.showOwn(project, errorLineOf(run.stderr) ?? TRACE_NOT_DRAWN_LINE, RELOAD_BUTTON);
        return;
      }
      await this.render(project, startedAt);
    } finally {
      this.busy = false;
    }
  }

  private ensurePanel(): TabPanel {
    if (this.panel !== undefined) {
      return this.panel;
    }
    const panel = this.host.createPanel(
      TRACE_TAB_VIEW_TYPE,
      TRACE_TAB_TITLE,
      { viewColumn: this.host.activeColumn, preserveFocus: false },
      {
        enableScripts: true,
        localResourceRoots: [],
        enableCommandUris: false,
        enableFindWidget: false,
        retainContextWhenHidden: true,
      },
    );
    panel.webview.onDidReceiveMessage((message) => this.onMessage(message));
    panel.onDidDispose(() => {
      if (this.panel === panel) {
        this.panel = undefined;
        this.shown = undefined;
        this.project = undefined;
      }
    });
    this.panel = panel;
    return panel;
  }

  /**
   * Show *project*'s last written page, read afresh, or the tab's own page saying why not; after
   * the tab's own run, *startedAt* is when it started.
   */
  private async render(project: ResolvedProject, startedAt?: number): Promise<void> {
    const render = ++this.renders;
    this.project = project;
    this.notedWhileReading = undefined;
    const paths = this.host.readManifestPaths(project.manifestPath);
    if (paths.refusal !== undefined) {
      this.showOwn(project, TRACE_MANIFEST_REFUSED_LINE, RELOAD_BUTTON);
      return;
    }
    const file = resolveRegularFileUnder(
      paths.resolved.dist_root,
      [TRACE_PAGE_FILE],
      "the page lies outside the output folder",
    );
    let html: string | undefined;
    let drawnAt: number | undefined;
    if (file.kind === "file") {
      try {
        html = fs.readFileSync(file.path, { encoding: "utf8" });
        const { mtimeMs: writtenAt, size } = fs.statSync(file.path);
        drawnAt = startedAt === undefined ? writtenAt : Math.min(writtenAt, startedAt);
        const last = this.lastRead;
        if (
          last !== undefined &&
          last.file === file.path &&
          last.writtenAt === writtenAt &&
          last.size === size
        ) {
          drawnAt = Math.min(drawnAt, last.drawnAt);
        }
        this.lastRead = { file: file.path, writtenAt, size, drawnAt };
      } catch {
        html = undefined;
      }
    }
    if (html === undefined || drawnAt === undefined) {
      this.showOwn(project, NO_PAGE_LINE, DRAW_BUTTON);
      return;
    }
    const scriptHash = this.pageScriptHash();
    if (scriptHash === undefined) {
      this.showOwn(project, TRACE_NO_SCRIPT_HASH_LINE, RELOAD_BUTTON);
      return;
    }
    const newest = await this.host.newestModelChange(project.manifestPath);
    if (render !== this.renders) {
      // A later re-read began while the model was read: its page is the one to show.
      return;
    }
    // A change noted while the model was read counts too: it was judged against the page shown then.
    const noted = this.notedWhileReading;
    const outOfDate =
      (newest !== undefined && newest > drawnAt) || (noted !== undefined && noted > drawnAt);
    const panel = this.panel;
    if (panel === undefined) {
      // Closed while the model was read: nothing is shown, and nothing opens it again.
      return;
    }
    const nonce = newNonce();
    let document = traceWebviewDocument(html, { nonce, scriptHash, outOfDate });
    if (document.kind === "refused" && document.reason === "other-release") {
      // A .vsix installed over a running copy replaces the hash file without a restart.
      this.scriptHash = this.readPageScriptHash();
      if (this.scriptHash !== undefined && this.scriptHash !== scriptHash) {
        document = traceWebviewDocument(html, { nonce, scriptHash: this.scriptHash, outOfDate });
      }
    }
    const storages = traceStorages(html);
    if (document.kind === "refused" || storages === undefined) {
      const line = document.kind === "refused" ? document.line : TRACE_UNREADABLE_LINE;
      this.host.sharedChannelLine(
        `SWCraft: the traceability tab did not show ${TRACE_PAGE_FILE} (${document.kind === "refused" ? document.reason : "its data block cannot be read"}).`,
      );
      this.showOwn(project, line, RELOAD_BUTTON);
      return;
    }
    this.shown = { project, storages, drawnAt, outOfDate };
    panel.title = TRACE_TAB_TITLE;
    panel.webview.html = document.html;
  }

  /** The tab's own page: *line* and *button*, which runs `generate trace`; nothing once the tab is closed. */
  private showOwn(project: ResolvedProject, line: string, button: string): void {
    // A re-read begun before this page (Show Traceability's under a failed Reload) shows nothing.
    this.renders += 1;
    const panel = this.panel;
    if (panel === undefined) {
      return;
    }
    this.shown = { project, storages: undefined, drawnAt: undefined, outOfDate: false };
    panel.title = TRACE_TAB_TITLE;
    panel.webview.html = traceOwnPage(newNonce(), line, button);
  }

  /** The page script's hash this release shipped, cached. */
  private pageScriptHash(): string | undefined {
    if (this.scriptHash === undefined) {
      this.scriptHash = this.readPageScriptHash();
    }
    return this.scriptHash;
  }

  private readPageScriptHash(): string | undefined {
    try {
      return parsePageScriptHash(
        fs.readFileSync(
          path.join(this.host.extensionPath, "schemas", TRACE_PAGE_SCRIPT_HASH_FILE),
          {
            encoding: "utf8",
          },
        ),
      );
    } catch {
      return undefined;
    }
  }

  private onMessage(raw: unknown): void {
    const message = parseTraceTabMessage(raw);
    if (message === undefined) {
      return;
    }
    if (message.type === "reload") {
      void this.draw();
      return;
    }
    void this.openElement(message.file);
  }

  /** An element the page's own block lists, under the real `model_root`, opened beside. */
  private async openElement(file: string): Promise<void> {
    const shown = this.shown;
    if (shown === undefined || shown.storages === undefined) {
      return;
    }
    const paths = this.host.readManifestPaths(shown.project.manifestPath);
    if (paths.refusal !== undefined) {
      this.host.sharedChannelLine(
        traceElementNotOpenedLine("the manifest's paths are refused", file),
      );
      return;
    }
    const modelRoot = paths.resolved.model_root;
    const accepted = acceptTraceOpen(file, shown.storages, modelRoot);
    if (accepted.kind === "refused") {
      this.host.sharedChannelLine(traceElementNotOpenedLine(accepted.reason, file));
      return;
    }
    await this.host.openModelFile(
      { realPath: accepted.path, storageName: file, modelRoot, member: null },
      this.host.besideColumn,
    );
  }
}
