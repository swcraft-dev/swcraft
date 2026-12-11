// The diagrams' tab: one webview tab per window showing the generated pages. Every decision is
// diagramsTab.ts's; this holds the tab and a `TabState` and carries out what the pure functions
// answer, behind `DiagramsTabHost`.

import * as fs from "node:fs";
import * as path from "node:path";
import { DIAGRAMS_INDEX_FILENAME, type TabShow, viewPageName } from "./diagrams";
import { type DiagramsPress, listViewsRoot, type ModelFileTarget } from "./diagramsPress";
import {
  acceptOpen,
  besideColumn,
  DIAGRAMS_TAB_TITLE,
  DIAGRAMS_TAB_VIEW_TYPE,
  followLink,
  generateArgument,
  MISSING_PAGE_LINE,
  modelAllowlist,
  NO_SCRIPT_HASH_LINE,
  OUT_OF_DATE_MESSAGE,
  PAGE_SCRIPT_HASH_FILE,
  parseModelBlock,
  parsePageScriptHash,
  parseTabMessage,
  planShow,
  type RevealRequest,
  refusalDocument,
  refusalLine,
  resolveViewsFile,
  type TabEntry,
  TabState,
  tabTitle,
  webviewDocumentRereading,
} from "./diagramsTab";
import { newNonce } from "./reviewCore";
import { channelQuote } from "./storageName";
import type { CreateTabPanel, TabPanel } from "./viewRunHost";

/** The channel line of a page the tab refused to show; *detail* names the page and why. */
export function tabRefusalLine(detail: string): string {
  return `SWCraft: the diagrams' tab did not show a page (${channelQuote(detail)}).`;
}

/** The channel line of a link the page asked for and the tab refused, *reason* answered by `followLink()`. */
export function linkNotFollowedLine(reason: string, href: string): string {
  return `SWCraft: a diagram link was not followed: ${reason} ("${channelQuote(href)}").`;
}

/** The channel line of an element the tab refused to open, *reason* answered by `acceptOpen()`. */
export function elementNotOpenedLine(reason: string, file: string): string {
  return `SWCraft: a diagram element was not opened: ${reason} ("${channelQuote(file)}").`;
}

/** The channel line of an element asked for with no project open. */
export const NO_PROJECT_ELEMENT_LINE =
  "SWCraft: a diagram element was not opened: no SWCraft project is open in this window.";

/** What the diagrams' tab needs from the window. */
export interface DiagramsTabHost {
  /** Create the tab's webview panel. */
  createPanel: CreateTabPanel;
  /** VS Code's active column and its *beside* column: where the tab opens, where files open. */
  readonly columns: { readonly active: number; readonly beside: number };
  /** One line in the shared SWCraft channel: every refused link, open or page. */
  sharedChannelLine(line: string): void;
  /** The installed extension's directory: `schemas/` holds the page script's hash. */
  readonly extensionPath: string;
  /** This extension's release, named by the line a page the press just generated is refused with. */
  readonly extensionVersion: string;
  /** Does the artifact tracker read the views *out of date* now? */
  viewsOutOfDate(): boolean;
  /** The Diagrams press, for the tab's **Generate**. */
  press(): Pick<DiagramsPress, "press">;
  /** Redraw the diagram lenses: the index may have moved. */
  refreshLenses(): void;
  /** Open *file* in *column* (`vscode.open`). */
  openFile(file: string, column: number): Promise<void>;
  /** Open a model file at its member's line in *column*; answers the editor's column. */
  openModelFile(target: ModelFileTarget, column: number): Promise<number | undefined>;
  /** The open project's model root, `undefined` without one. */
  modelRoot(): string | undefined;
}

/**
 * The diagrams' tab: **one** webview panel per window, reused and revealed by a press, a
 * link and a reveal, closed only by the user. It carries out what `diagramsTab.ts` answers:
 *
 * - **a page** is read only as `resolveViewsFile()` resolves it (a regular file inside the
 *   real `views_root`) and set as `webviewDocument()`'s rewrite with a fresh nonce; a
 *   refused or missing page is `refusalDocument()`'s line with **Generate**, plus one channel
 *   line naming the file name only;
 * - **the order of a show** is `planShow()`'s: a reveal on the page already shown reveals
 *   the panel, then posts the reveal (no timer);
 * - **the page's messages** go through `parseTabMessage()`: `navigate` follows a link over
 *   the current listing (a page in the tab, an `.svg` or `report.txt` beside), `open` opens a
 *   model file the page's allowlist names, `reload`, `back`, `forward`, and `generate`;
 * - **the out-of-date line** follows the tracker while a page is shown.
 *
 * Does **not** reach the webview's own behaviour, or a window reload, which closes the
 * panel (no serializer). The panel is `retainContextWhenHidden`, so a post reaches a hidden
 * page.
 */
export class DiagramsTabPanel {
  private panel: TabPanel | undefined;
  private readonly state = new TabState();
  private scriptHash: string | undefined;

  constructor(private readonly host: DiagramsTabHost) {}

  /** The view the open panel shows from *viewsRoot*; `undefined` for the index or none. */
  readonly shownViewIn = (viewsRoot: string): string | undefined => {
    return this.panel === undefined ? undefined : this.state.shownViewIn(viewsRoot);
  };

  /**
   * Show *entry* of *viewsRoot* in the panel, with `options.reveal` applied, in
   * `planShow()`'s order; a page from another `views_root` is always rendered, and the
   * history starts again there. `options.justGenerated` is the press's own generation.
   * Answers shown, or the refusal line the tab shows instead.
   */
  readonly show = (
    viewsRoot: string,
    entry: TabEntry,
    options: { reveal?: RevealRequest; justGenerated?: boolean } = {},
  ): TabShow => {
    const { reveal, justGenerated = false } = options;
    const shown = this.panel === undefined ? undefined : this.state.shownIn(viewsRoot);
    let answer: TabShow = { kind: "shown" };
    for (const step of planShow(shown, { entry, reveal })) {
      switch (step.kind) {
        case "render":
          this.state.visit(viewsRoot, step.entry);
          answer = this.render(step.reveal, justGenerated);
          break;
        case "reveal-panel":
          this.panel?.reveal(undefined, false);
          break;
        case "post-reveal":
          void this.panel?.webview.postMessage({ type: "reveal", ...step.reveal });
          break;
      }
    }
    return answer;
  };

  /** Re-read the page the open panel shows: a Build regenerated the views. */
  readonly reloadShown = (): void => {
    if (this.panel !== undefined && this.state.history.current !== undefined) {
      this.render(null);
    }
  };

  /**
   * The views may have been rewritten (a Build, or outside this window): the open tab re-reads
   * its page and the diagram lenses read the index again.
   */
  readonly reloadViews = (): void => {
    this.reloadShown();
    this.host.refreshLenses();
  };

  /** Tell the page shown when the tracker's reading of the views moved; nothing when it did not. */
  readonly syncOutOfDate = (): void => {
    if (this.panel === undefined || this.state.shownOutOfDate === undefined) {
      return;
    }
    const outOfDate = this.host.viewsOutOfDate();
    if (this.state.outOfDateMoved(outOfDate)) {
      void this.panel.webview.postMessage({ type: OUT_OF_DATE_MESSAGE, outOfDate });
    }
  };

  private log(line: string): void {
    this.host.sharedChannelLine(line);
  }

  /**
   * The page script's hash this release shipped (`schemas/diagram-page-script.json`),
   * cached; re-read once on an `other-release` refusal, since a same-version .vsix
   * installed over a running copy replaces the file without restarting the host.
   */
  private pageScriptHash(): string | undefined {
    if (this.scriptHash === undefined) {
      this.scriptHash = this.readPageScriptHash();
    }
    return this.scriptHash;
  }

  /** The hash file read now, or `undefined` when it cannot be read or is not its shape. */
  private readPageScriptHash(): string | undefined {
    try {
      return parsePageScriptHash(
        fs.readFileSync(path.join(this.host.extensionPath, "schemas", PAGE_SCRIPT_HASH_FILE), {
          encoding: "utf8",
        }),
      );
    } catch {
      return undefined;
    }
  }

  private ensurePanel(): TabPanel {
    if (this.panel !== undefined) {
      return this.panel;
    }
    const panel = this.host.createPanel(
      DIAGRAMS_TAB_VIEW_TYPE,
      DIAGRAMS_TAB_TITLE,
      { viewColumn: this.host.columns.active, preserveFocus: false },
      {
        enableScripts: true,
        localResourceRoots: [],
        enableCommandUris: false,
        enableFindWidget: false,
        retainContextWhenHidden: true,
      },
    );
    panel.webview.onDidReceiveMessage((message) => this.onMessage(message));
    panel.onDidChangeViewState(() => this.state.panelMovedTo(panel.viewColumn));
    panel.onDidDispose(() => {
      this.panel = undefined;
      this.state.disposed();
    });
    this.panel = panel;
    return panel;
  }

  /**
   * Set the page of the history's current place, read afresh, with *reveal* in its state;
   * *justGenerated* when the press has just generated it.
   */
  private render(reveal: RevealRequest | null, justGenerated = false): TabShow {
    const entry = this.state.history.current;
    const viewsRoot = this.state.viewsRoot;
    const panel = this.ensurePanel();
    const nonce = newNonce();
    if (entry === undefined || viewsRoot === undefined) {
      return this.refuse(panel, nonce, MISSING_PAGE_LINE, "no page is recorded");
    }
    const name = entry.view === undefined ? DIAGRAMS_INDEX_FILENAME : viewPageName(entry.view);
    const file = resolveViewsFile(viewsRoot, name);
    let html: string | undefined;
    if (file.kind === "file") {
      try {
        html = fs.readFileSync(file.path, { encoding: "utf8" });
      } catch {
        html = undefined;
      }
    }
    if (html === undefined) {
      const reason = file.kind === "refused" ? file.reason : "the file cannot be read";
      return this.refuse(panel, nonce, MISSING_PAGE_LINE, `${name}: ${reason}`);
    }
    const noScriptHash = (): TabShow =>
      this.refuse(panel, nonce, NO_SCRIPT_HASH_LINE, `${name}: no page script hash`);
    const scriptHash = this.pageScriptHash();
    if (scriptHash === undefined) {
      return noScriptHash();
    }
    const outOfDate = this.host.viewsOutOfDate();
    const rendered = webviewDocumentRereading(
      html,
      {
        nonce,
        scriptHash,
        state: {
          fragment: entry.fragment,
          reveal,
          canBack: this.state.history.canBack,
          canForward: this.state.history.canForward,
          outOfDate,
        },
      },
      () => this.readPageScriptHash(),
    );
    this.scriptHash = rendered.scriptHash;
    const document = rendered.document;
    if (document === undefined) {
      return noScriptHash();
    }
    if (document.kind === "refused") {
      const line = refusalLine(document, justGenerated, this.host.extensionVersion);
      return this.refuse(panel, nonce, line, `${name}: ${document.reason}`);
    }
    this.state.showedPage(modelAllowlist(parseModelBlock(html)), outOfDate);
    panel.title = tabTitle(html, entry.view);
    panel.webview.html = document.html;
    return { kind: "shown" };
  }

  /** Show the tab's own one-line page with **Generate** in place of a page, and log why. */
  private refuse(panel: TabPanel, nonce: string, line: string, detail: string): TabShow {
    this.state.showedRefusal();
    panel.title = DIAGRAMS_TAB_TITLE;
    panel.webview.html = refusalDocument(nonce, line);
    this.log(tabRefusalLine(detail));
    return { kind: "refused", line };
  }

  private onMessage(raw: unknown): void {
    const message = parseTabMessage(raw);
    if (message === undefined) {
      return;
    }
    switch (message.type) {
      case "navigate":
        void this.navigate(message.href);
        return;
      case "open":
        void this.open(message.file, message.member);
        return;
      case "reload":
        // The index may have been rewritten outside this window: the lenses read it again.
        this.reloadViews();
        return;
      case "back":
        if (this.state.history.back() !== undefined) {
          this.render(null);
        }
        return;
      case "forward":
        if (this.state.history.forward() !== undefined) {
          this.render(null);
        }
        return;
      case "generate":
        void this.host
          .press()
          .press(generateArgument(this.state.history.current), { regenerate: true });
        return;
    }
  }

  /** A listed page in the tab, an `.svg` or `report.txt` beside; anything else one line. */
  private async navigate(href: string): Promise<void> {
    const viewsRoot = this.state.viewsRoot;
    if (viewsRoot === undefined) {
      return;
    }
    // Only a listed regular file inside the real views_root; anything else is ignored with
    // one line and the page stays.
    const target = followLink(href, viewsRoot, listViewsRoot(viewsRoot));
    if (target.kind === "refused") {
      this.log(linkNotFollowedLine(target.reason, href));
      return;
    }
    if (target.kind === "page") {
      this.show(viewsRoot, { view: target.view, fragment: target.fragment });
      return;
    }
    await this.host.openFile(target.path, this.openColumn());
  }

  /** An element the page's own block lists, under the real `model_root`, opened beside. */
  private async open(file: string, member: string | null): Promise<void> {
    const modelRoot = this.host.modelRoot();
    if (modelRoot === undefined) {
      this.log(NO_PROJECT_ELEMENT_LINE);
      return;
    }
    const accepted = acceptOpen(file, member, this.state.allowlist, modelRoot);
    if (accepted.kind === "refused") {
      this.log(elementNotOpenedLine(accepted.reason, file));
      return;
    }
    const column = await this.host.openModelFile(
      { realPath: accepted.path, storageName: file, modelRoot, member },
      this.openColumn(),
    );
    if (column !== undefined) {
      this.state.editorColumn = column;
    }
  }

  /** Beside the panel where it stands now, never over it. */
  private openColumn(): number {
    const column = besideColumn(this.state.editorColumn, this.panel?.viewColumn);
    return column === "beside" ? this.host.columns.beside : column;
  }
}
