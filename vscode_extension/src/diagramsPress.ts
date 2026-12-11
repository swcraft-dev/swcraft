// The Diagrams press and Show in Diagram: the generation, the direct open, the record, the
// diagrams' index they read and the element the active editor shows, behind `DiagramsPressHost`.

import * as fs from "node:fs";
import * as path from "node:path";
import {
  buildGenerateDiagramsArgv,
  DIAGRAMS_PROGRESS_TEXT,
  diagramsArgument,
  mapExitCodeToOutcome,
  outcomeMessage,
  type RunOutput,
  toolchainRunningRefusal,
} from "./commandCore";
import {
  DIAGRAMS_INDEX_FILENAME,
  type DiagramsPress as DiagramsPressOutcome,
  diagramsViewPath,
  pressOfShow,
  reportDiagramsPress,
} from "./diagrams";
import {
  chooseView,
  type DiagramIndex,
  indexedStorageName,
  lexicalStorageName,
  memberAtLine,
  memberLineOf,
  noDiagramsLine,
  notOnAnyDiagramLine,
  outlineRoot,
  pickItems,
  pickPlaceholder,
  readDiagramIndex,
  realPathIndex,
  resolveViewsFile,
  revealName,
  SHOW_IN_DIAGRAM_NO_ELEMENT_LINE,
  SHOW_IN_DIAGRAM_NO_MODEL_ROOT_LINE,
  showInDiagramArgument,
  viewsForElement,
} from "./diagramsTab";
import type { DiagramsTabPanel } from "./diagramsTabPanel";
import { type HelpTopic, helpTopicForRun } from "./helpLinks";
import { layerOf } from "./layerFile";
import type { References } from "./navigationCore";
import { resolveViewsRoot } from "./project";
import { outlineOf } from "./symbolCore";
import type { Artifact, ArtifactRecord, CommandOutcome } from "./treeView";
import type { EditorFacts, ResolvedProject, SpawnCliResult, ViewMethodReach } from "./viewRunHost";

/** A view a quick pick offers: its id and its index heading. */
export interface ViewPickItem {
  view: string;
  label: string;
}

/** What the Diagrams press and Show in Diagram need from VS Code and the window. */
export interface DiagramsPressHost {
  /** The open project, or `undefined` once the refusal is shown. */
  resolveManifestOrNotify(): ResolvedProject | undefined;
  /** Whether a toolchain install or update is running in this window. */
  toolchainRunning(): boolean;
  /** Whether a `views_root` writer is running or queued in this window. */
  viewsRootBusy(): boolean;
  /** Which artifacts *root*'s project has on disk, `undefined` without a readable manifest. */
  artifactsOnDisk(root: string): Record<Artifact, boolean> | undefined;
  /** The artifacts' record, once `registerCommands()` built it. */
  tracker():
    | Pick<ArtifactRecord, "opensDirectly" | "forgetWindowGeneration" | "recordGeneration">
    | undefined;
  /** Reveal the SWCraft output channel, keeping the editor's focus. */
  showChannel(): void;
  /** The time now, in milliseconds. */
  now(): number;
  /** Run *task* under the run indicator of *commandId*, showing *text*. */
  withRunIndicator<T>(
    commandId: string,
    text: string,
    task: (report: (text: string) => void) => Promise<T>,
  ): Promise<T>;
  /** Run *task* in the window's one queue of `views_root` writers. */
  queueViewsRootWrite<T>(task: () => Promise<T>): Promise<T>;
  /** Spawn *executable* with *argv* in *cwd*, its command line and output echoed. */
  spawn(executable: string, argv: string[], cwd: string): Promise<SpawnCliResult>;
  /** The `swcraft` executable to spawn. */
  executable(): string;
  /** Record *outcome* as *commandId*'s last run. */
  recordCommandStatus(commandId: string, outcome: CommandOutcome): void;
  /** Show *message* at *severity*, with *Learn more* for *topic*. */
  notifyWithHelp(
    severity: "warning" | "error",
    message: string,
    topic: HelpTopic | undefined,
  ): void;
  /** An information notification; not awaited. */
  inform(message: string): void;
  /** A warning notification; not awaited. */
  warn(message: string): void;
  /** Redraw the diagram lenses: the index may have moved. */
  refreshLenses(): void;
  /** The window's diagrams' tab. */
  tab(): Pick<DiagramsTabPanel, "show" | "shownViewIn">;
  /** The open project's model root, `undefined` without one. */
  modelRoot(): string | undefined;
  /** The reference table navigation loaded, `undefined` until it did. */
  references(): References | undefined;
  /** The active text editor's facts, `undefined` with none. */
  activeEditor(): EditorFacts | undefined;
  /** A quick pick of *items*; `undefined` when dismissed. */
  pickView(
    items: ViewPickItem[],
    options: { placeHolder: string },
  ): Promise<ViewPickItem | undefined>;
  /** A notice of *line* with **Generate Diagrams**, which runs the press. */
  offerGenerate(line: string): Promise<void>;
}

/** What each public method of {@link DiagramsPress} reaches through its host. */
export const DIAGRAMS_PRESS_REACH: Readonly<Record<keyof DiagramsPress, ViewMethodReach>> = {
  press: { spawns: true, needsProject: true, showsIndicator: true },
  showInDiagram: { spawns: false, needsProject: true, showsIndicator: false },
};

/** The entries directly under *viewsRoot*, or `undefined` when it cannot be listed. */
export function listViewsRoot(viewsRoot: string): string[] | undefined {
  try {
    return fs.readdirSync(viewsRoot);
  } catch {
    return undefined;
  }
}

/** The index last read: its file's real path and stamp, its reading, and the real paths of its names per model root. */
let diagramIndexCache:
  | {
      path: string;
      stamp: string;
      index: DiagramIndex;
      realPaths?: { modelRoot: string; byReal: Map<string, string[]> };
    }
  | undefined;

/** One reading of the diagrams' index, as {@link diagramIndexEntry} answers it. */
type DiagramIndexEntry = NonNullable<typeof diagramIndexCache>;

/**
 * The diagrams' index of *viewsRoot*, read only through `resolveViewsFile()` and cached by
 * mtime and size; `undefined` when there is no index file to read.
 */
export function diagramIndexEntry(viewsRoot: string): DiagramIndexEntry | undefined {
  const file = resolveViewsFile(viewsRoot, DIAGRAMS_INDEX_FILENAME);
  if (file.kind === "refused") {
    return undefined;
  }
  let stamp: string;
  try {
    const stat = fs.statSync(file.path);
    stamp = `${stat.mtimeMs}:${stat.size}`;
  } catch {
    return undefined;
  }
  if (diagramIndexCache?.path === file.path && diagramIndexCache.stamp === stamp) {
    return diagramIndexCache;
  }
  let html: string;
  try {
    html = fs.readFileSync(file.path, { encoding: "utf8" });
  } catch {
    return undefined;
  }
  diagramIndexCache = { path: file.path, stamp, index: readDiagramIndex(html) };
  return diagramIndexCache;
}

/**
 * The storage name the index lists for the file at *documentPath*: lexically first, then by
 * real path (computed once per index and model root, only when needed).
 */
export function indexedNameOf(
  entry: DiagramIndexEntry,
  modelRoot: string,
  documentPath: string,
): string | undefined {
  const elements = entry.index.elements;
  if (elements.kind !== "ok") {
    return undefined;
  }
  let documentReal: string | undefined;
  try {
    documentReal = fs.realpathSync.native(documentPath);
  } catch {
    documentReal = undefined;
  }
  return indexedStorageName(
    elements.value,
    lexicalStorageName(modelRoot, documentPath),
    documentReal,
    () => {
      if (entry.realPaths?.modelRoot !== modelRoot) {
        entry.realPaths = { modelRoot, byReal: realPathIndex(modelRoot, elements.value.keys()) };
      }
      return entry.realPaths.byReal;
    },
  );
}

/**
 * The element *editor* shows, for Show in Diagram: its file, its name (the outline's root,
 * else the file's stem) and the member at the cursor. `undefined` when there is no editor or
 * it shows no model file of a layer under *modelRoot*, or without a reference table.
 */
export function diagramElementOf(
  editor: EditorFacts | undefined,
  modelRoot: string,
  refs: References | undefined,
): { documentPath: string; name: string; member: string | null } | undefined {
  if (editor === undefined || editor.scheme !== "file") {
    return undefined;
  }
  const documentPath = editor.file;
  const layer = refs === undefined ? undefined : layerOf(documentPath, modelRoot, refs.layers);
  if (refs === undefined || layer === undefined) {
    return undefined;
  }
  const outline = outlineOf(refs, editor.text(), layer);
  return {
    documentPath,
    name: outlineRoot(outline)?.name ?? path.basename(documentPath, path.extname(documentPath)),
    member: memberAtLine(outline, editor.line),
  };
}

/** A model file to open: the resolved file, its storage name under *modelRoot*, the member. */
export interface ModelFileTarget {
  realPath: string;
  storageName: string;
  modelRoot: string;
  member: string | null;
}

/**
 * The line a model file opens at, from *text*'s outline: *member*'s line, the identity line
 * for a `null` or unknown member, and line 0 with no reference table or for a file in no
 * layer. The layer is read from the storage name's place under the model root.
 */
export function modelFileLine(
  refs: References | undefined,
  target: Pick<ModelFileTarget, "storageName" | "modelRoot" | "member">,
  text: string,
): number {
  const layer =
    refs === undefined
      ? undefined
      : layerOf(
          path.join(target.modelRoot, ...target.storageName.split("/")),
          target.modelRoot,
          refs.layers,
        );
  return refs === undefined || layer === undefined
    ? 0
    : memberLineOf(outlineOf(refs, text, layer), target.member);
}

/**
 * The Diagrams press and Show in Diagram, of one window.
 */
export class DiagramsPress {
  constructor(private readonly host: DiagramsPressHost) {}

  /**
   * `SWCraft: Diagrams`: generate the diagram pages into `views_root` and show `index.html`
   * in the diagrams' tab (`DiagramsTabPanel`, a webview reading those files).
   *
   * In order, each refusal returning before the next step:
   *
   * 1. **The written directory**: a `views_root` the CLI refuses is refused here, in its sentence.
   * 2. **The generation**: `swcraft generate diagrams`; a refusal opens nothing and keeps the
   *    last good pages.
   * 3. **The record**: the views' generation, stamped before it was queued; a refusal records
   *    nothing.
   * 4. **The open**: the window's one diagrams' tab; a refused page ends the press as
   *    `page-refused`. `options.regenerate` (the tab's **Generate**) skips the direct open.
   *
   * **The direct open**: after the `views_root` check, a *diagram* CodeLens press opens
   * `<id>.html` with **no generation** when the page is listed now, no `views_root` run is in
   * flight, the views read `current`, and they were generated **in this window** with no
   * watched event since (`ArtifactRecord.opensDirectly()`, an in-memory fact, since the
   * persisted `current` comes from mtimes). It runs no CLI and records nothing. The panel's
   * item and the palette pass no `{view}`, so they always regenerate.
   *
   * What the direct open does **not** reach:
   *
   * - output written outside this window (the watch covers `model_root/**` and the manifest):
   *   after a press here, a terminal or another window may rewrite `views_root`, and the lens
   *   opens whatever page is listed now;
   * - a terminal `clean-outputs` or a deleted page (unlisted, so the full press runs);
   * - an event the watcher delivers late or never (`files.watcherExclude`, a dropped burst, a
   *   network file system, a click before a save's delivery): the lens can open an old page;
   * - a toolchain installed or updated in this window (the **Diagrams** item renews);
   * - an input the generator reads outside the two watched patterns, if any;
   * - a second window on the folder (its model edits arrive as events, its writes do not);
   * - an unsaved buffer, which the generation does not read either.
   *
   * The press does **not** reach a Remote SSH, WSL or Codespaces window (unmeasured, like the
   * whole press on Windows).
   *
   * Every path past the manifest ends in `finishDiagramsPress()` and records a status (an
   * item with none reads as broken); `reportDiagramsPress()` decides status and notification.
   */
  readonly press = async (arg?: unknown, options: { regenerate?: boolean } = {}): Promise<void> => {
    const regenerate = options.regenerate === true;
    const resolved = this.host.resolveManifestOrNotify();
    if (resolved === undefined) {
      return;
    }
    const { workspaceRoot, manifestPath, manifestRelPath } = resolved;
    if (this.host.toolchainRunning()) {
      this.finishDiagramsPress({ kind: "refused", message: toolchainRunningRefusal("Diagrams") });
      return;
    }

    const views = resolveViewsRoot(manifestPath);
    if (!views.ok) {
      this.finishDiagramsPress({ kind: "refused", message: views.reason });
      return;
    }

    // A *diagram* CodeLens names one element's page, accepted only when the page is listed
    // now; otherwise the press opens the index. The tab's Generate asks by shape alone, so a
    // page removed under the tab is shown again once generated.
    const requested = diagramsArgument(arg, listViewsRoot(views.path), { regenerate });
    // The direct open: no CLI, no channel, no indicator, no record.
    const onDisk = requested === undefined ? undefined : this.host.artifactsOnDisk(workspaceRoot);
    if (
      !regenerate &&
      requested !== undefined &&
      onDisk !== undefined &&
      !this.host.viewsRootBusy() &&
      this.host.tracker()?.opensDirectly("views", workspaceRoot, onDisk) === true
    ) {
      const view = { id: requested, found: true };
      const shown = this.host.tab().show(views.path, { view: requested, fragment: "" });
      this.finishDiagramsPress(pressOfShow(shown, view));
      return;
    }
    this.host.showChannel();
    const startedAt = this.host.now();
    const generated = await this.host.withRunIndicator(
      "swcraft.diagrams",
      DIAGRAMS_PROGRESS_TEXT,
      () => this.runGenerateDiagrams(workspaceRoot, manifestRelPath),
    );
    const message = outcomeMessage("Diagrams", mapExitCodeToOutcome(generated.exitCode));
    if (message !== undefined) {
      // A failed run may have left `views_root` partly rewritten: the next lens click
      // regenerates rather than opening it.
      this.host.tracker()?.forgetWindowGeneration("views", workspaceRoot);
      this.finishDiagramsPress({ kind: "generation-refused", message }, generated);
      return;
    }

    this.host.tracker()?.recordGeneration("views", workspaceRoot, startedAt);
    // The requested page if the generation still wrote it, else the index — one open either way.
    const view =
      requested === undefined
        ? undefined
        : { id: requested, found: fs.existsSync(diagramsViewPath(views.path, requested)) };
    // A page this generation wrote that the tab still refuses as another release's is the
    // toolchain's release, not a stale page: `refusalLine()` says so.
    const shown = this.host
      .tab()
      .show(
        views.path,
        { view: view?.found === true ? view.id : undefined, fragment: "" },
        { justGenerated: true },
      );
    this.finishDiagramsPress(pressOfShow(shown, view));
  };

  /**
   * `swcraft generate diagrams` for *manifestRelPath*, into the shared channel, waiting its
   * turn in the `views_root` queue. The one spelling of the run a `Diagrams` press makes.
   */
  private async runGenerateDiagrams(
    workspaceRoot: string,
    manifestRelPath: string,
  ): Promise<SpawnCliResult> {
    return this.host.queueViewsRootWrite(() =>
      this.host.spawn(
        this.host.executable(),
        buildGenerateDiagramsArgv(manifestRelPath),
        workspaceRoot,
      ),
    );
  }

  /**
   * Record `reportDiagramsPress()`'s status under `swcraft.diagrams` and raise its
   * notification. *generation* is the `generate diagrams` run a refused generation came
   * from, for the help topic.
   */
  private finishDiagramsPress(press: DiagramsPressOutcome, generation?: RunOutput): void {
    // Every press may have rewritten the index the diagram lenses read.
    this.host.refreshLenses();
    const report = reportDiagramsPress(press);
    this.host.recordCommandStatus("swcraft.diagrams", report.status);
    const notification = report.notification;
    if (notification === undefined) {
      return;
    }
    if (notification.severity === "information") {
      this.host.inform(notification.message);
      return;
    }
    this.host.notifyWithHelp(
      notification.severity,
      notification.message,
      generation === undefined ? undefined : helpTopicForRun(generation),
    );
  }

  /**
   * `SWCraft: Show in Diagram`: select and centre the element (the active editor's, with the
   * member at the cursor, or the lens's `{file, name}`) on a view of the diagrams' index that
   * draws it: a jump, never a search.
   *
   * The view is `chooseView()`'s: the one the tab shows when it draws the element, else the
   * only one, else a quick pick. An element no view draws, and a missing or empty index, each
   * get a notice offering **Generate Diagrams**.
   *
   * It runs no CLI and generates nothing: it reads `index.html` as last generated, out of
   * date or not. Does not reach an unsaved buffer's new member, or views a terminal
   * generation wrote while the tab showed an older page.
   */
  readonly showInDiagram = async (arg?: unknown): Promise<void> => {
    const resolved = this.host.resolveManifestOrNotify();
    if (resolved === undefined) {
      return;
    }
    const views = resolveViewsRoot(resolved.manifestPath);
    if (!views.ok) {
      this.host.warn(views.reason);
      return;
    }
    const modelRoot = this.host.modelRoot();
    if (modelRoot === undefined) {
      this.host.warn(SHOW_IN_DIAGRAM_NO_MODEL_ROOT_LINE);
      return;
    }
    const fromLens = showInDiagramArgument(arg);
    const active =
      fromLens === undefined
        ? diagramElementOf(this.host.activeEditor(), modelRoot, this.host.references())
        : undefined;
    if (fromLens === undefined && active === undefined) {
      this.host.inform(SHOW_IN_DIAGRAM_NO_ELEMENT_LINE);
      return;
    }
    const name = fromLens?.name ?? active?.name ?? "";
    const member = active?.member ?? null;
    const entry = diagramIndexEntry(views.path);
    if (entry === undefined || entry.index.elements.kind !== "ok") {
      await this.host.offerGenerate(noDiagramsLine(name));
      return;
    }
    const file =
      fromLens?.file ??
      (active === undefined ? undefined : indexedNameOf(entry, modelRoot, active.documentPath));
    const drawing =
      file === undefined ? [] : viewsForElement(entry.index.elements.value, file, member);
    const choice = chooseView(drawing, this.host.tab().shownViewIn(views.path));
    if (choice.kind === "none" || file === undefined) {
      await this.host.offerGenerate(notOnAnyDiagramLine(name));
      return;
    }
    let view: string | undefined;
    if (choice.kind === "view") {
      view = choice.view;
    } else {
      const picked = await this.host.pickView(pickItems(choice.views, entry.index.headings), {
        placeHolder: pickPlaceholder(name, choice.views.length),
      });
      view = picked?.view;
    }
    if (view === undefined) {
      return;
    }
    this.host
      .tab()
      .show(
        views.path,
        { view, fragment: "" },
        { reveal: { file, member, name: revealName(name, member) } },
      );
  };
}
