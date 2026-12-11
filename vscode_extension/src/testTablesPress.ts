// The Test Tables press and its read-only tab: the annotations pick, the run, the outcome on
// the panel item and the page, behind `TestTablesPressHost`. The pure half (the reader, the
// pages, the pick, the argv) is testTablesTab.ts's.

import * as path from "node:path";
import { describeRunning, type RunOutput, SPAWNING_COMMAND_LABELS } from "./commandCore";
import { readManifestPaths } from "./project";
import { newNonce } from "./reviewCore";
import {
  acceptTestTablesMessage,
  askTestTablesAnnotations,
  readTestTables,
  TEST_TABLES_READY_MESSAGE,
  TEST_TABLES_TAB_TITLE,
  TEST_TABLES_VIEW_TYPE,
  type TestTablesAnnotationsHost,
  type TestTablesRead,
  testTablesArgv,
  testTablesEmptyPage,
  testTablesPage,
  testTablesRefusalPage,
  testTablesUnreadablePage,
} from "./testTablesTab";
import type {
  CreateTabPanel,
  ResolvedProject,
  SpawnCliResult,
  TabPanel,
  ViewMethodReach,
} from "./viewRunHost";

/** The channel line of a bundle the reader refused: its *reason*. */
export function testTablesUnreadableLine(reason: string): string {
  return `SWCraft: the test tables cannot be read: ${reason}`;
}

/** What the Test Tables press needs from VS Code and the window. */
export interface TestTablesPressHost {
  /** The open project, or `undefined` once the refusal is shown. */
  resolveManifestOrNotify(): ResolvedProject | undefined;
  /** The annotations pick over VS Code: the quick pick, the folder dialog and the setting. */
  annotationsHost(workspaceRoot: string, projectDir: string): TestTablesAnnotationsHost;
  /** The `swcraft` executable to spawn. */
  executable(): string;
  /** Reveal the SWCraft output channel, keeping the editor's focus. */
  showChannel(): void;
  /** Run *task* under the run indicator of *commandId*, showing *text*. */
  withRunIndicator<T>(
    commandId: string,
    text: string,
    task: (report: (text: string) => void) => Promise<T>,
  ): Promise<T>;
  /** Spawn *executable* with *argv* in *cwd*, its command line and output echoed. */
  spawn(executable: string, argv: string[], cwd: string): Promise<SpawnCliResult>;
  /** *run*'s outcome on *commandId*'s panel item; whether it succeeded. */
  recordCliOutcome(commandId: string, label: string, run: RunOutput): boolean;
  /** One line in the SWCraft output channel. */
  sharedChannelLine(line: string): void;
  /** A webview tab: `vscode.window.createWebviewPanel`'s four arguments. */
  createPanel: CreateTabPanel;
  /** VS Code's `ViewColumn.Active`. */
  readonly activeColumn: number;
}

/** What each public method of {@link TestTablesPress} reaches through its host. */
export const TEST_TABLES_PRESS_REACH: Readonly<Record<keyof TestTablesPress, ViewMethodReach>> = {
  press: { spawns: true, needsProject: true, showsIndicator: true },
};

/**
 * The Test Tables press of one window and its one tab.
 */
export class TestTablesPress {
  /** The window's *Test Tables* tab, while it is open: one per window, revealed and re-rendered by every press. */
  private panel: TabPanel | undefined;

  /** True while a press runs, from its start to its render: a second press then runs nothing. */
  private busy = false;

  constructor(private readonly host: TestTablesPressHost) {}

  /**
   * `SWCraft: Test Tables`: one press regenerates the tables from the current model and
   * opens them in the read-only tab. In order: the annotations folder, asked when never
   * answered or when *change* (Esc ends the press before any run); `swcraft generate
   * test-tables [--annotations=<dir>]` inside the run indicator; the outcome on the tree item;
   * then the tab, the tables from `<dist_root>/test-tables/` on exit 0, the refusal page
   * otherwise. The tab's **Generate** and **Change…** run this same press.
   *
   * One press at a time: two runs would rename into one directory, and two picks would stack.
   * A press that ends without a page posts `TEST_TABLES_READY_MESSAGE` to an open tab, which
   * re-enables its buttons. Not gated against a toolchain run (it writes under `dist_root`
   * alone), and nothing watches the bundle: a terminal run shows at the next press.
   */
  readonly press = async (options: { change: boolean } = { change: false }): Promise<void> => {
    if (this.busy) {
      return;
    }
    this.busy = true;
    let rendered = false;
    try {
      const resolved = this.host.resolveManifestOrNotify();
      if (resolved === undefined) {
        return;
      }
      const { workspaceRoot, manifestPath, manifestRelPath } = resolved;
      const commandId = "swcraft.testTables";
      const host = this.host.annotationsHost(workspaceRoot, path.dirname(manifestPath));
      const chosen = await askTestTablesAnnotations(host, options);
      if (chosen === undefined) {
        return;
      }
      const executable = this.host.executable();
      this.host.showChannel();
      const run = await this.host.withRunIndicator(commandId, describeRunning(commandId), () =>
        this.host.spawn(
          executable,
          testTablesArgv(manifestRelPath, chosen.annotations),
          workspaceRoot,
        ),
      );
      const generated = this.host.recordCliOutcome(
        commandId,
        SPAWNING_COMMAND_LABELS[commandId],
        run,
      );
      const nonce = newNonce();
      if (!generated) {
        this.showTestTablesTab(testTablesRefusalPage(nonce));
        rendered = true;
        return;
      }
      // The CLI accepted the manifest, so a path refusal is unlikely; if the reader refuses
      // anyway, nothing is read from where the paths point.
      const paths = readManifestPaths(manifestPath);
      const read: TestTablesRead =
        paths.refusal === undefined
          ? readTestTables(paths.resolved.dist_root)
          : { kind: "unreadable", reason: "the manifest's paths are refused" };
      const html =
        read.kind === "tables"
          ? testTablesPage(read, { nonce, annotations: host.rememberedAnnotations() })
          : read.kind === "absent"
            ? testTablesEmptyPage(nonce)
            : testTablesUnreadablePage(nonce);
      if (read.kind === "unreadable") {
        this.host.sharedChannelLine(testTablesUnreadableLine(read.reason));
      }
      this.showTestTablesTab(html);
      rendered = true;
    } finally {
      this.busy = false;
      if (!rendered && this.panel !== undefined) {
        void this.panel.webview.postMessage(TEST_TABLES_READY_MESSAGE);
      }
    }
  };

  /**
   * Show *html* in the window's *Test Tables* tab: the open one revealed, or a new one (no
   * `retainContextWhenHidden`). Its two messages run the same press
   * (`acceptTestTablesMessage()` fails closed on anything else).
   */
  private showTestTablesTab(html: string): void {
    if (this.panel === undefined) {
      const panel = this.host.createPanel(
        TEST_TABLES_VIEW_TYPE,
        TEST_TABLES_TAB_TITLE,
        { viewColumn: this.host.activeColumn, preserveFocus: false },
        { enableScripts: true, localResourceRoots: [] },
      );
      panel.webview.onDidReceiveMessage((message: unknown) => {
        const accepted = acceptTestTablesMessage(message);
        if (accepted === undefined) {
          return;
        }
        void this.press({ change: accepted === "changeAnnotations" });
      });
      panel.onDidDispose(() => {
        if (this.panel === panel) {
          this.panel = undefined;
        }
      });
      this.panel = panel;
    } else {
      this.panel.reveal(undefined, false);
    }
    this.panel.webview.html = html;
  }
}
