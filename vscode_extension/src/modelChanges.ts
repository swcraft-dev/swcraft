// The window's model watch and the artifacts' record: the record and the watch started at
// activation, the watcher events that mark the artifacts out of date, the newest change read when
// the watch is armed, which artifacts' files exist, and the redraw after a change. A save
// regenerates nothing; the decisions are treeView.ts's. vscode-free behind `ModelChangesHost`, so
// it runs under plain `node --test`; commands.ts builds the one host, each member one existing
// expression.

import type { ManifestResolution } from "./commandCore";
import {
  diagramsIndexPath,
  ModelWatch,
  ModelWatchSession,
  type WatchDisposable,
  type WatchPattern,
} from "./diagrams";
import type { ManifestPaths } from "./project";
import {
  type Artifact,
  type ArtifactMemento,
  ArtifactRecord,
  type ArtifactState,
  type ArtifactStates,
  describeBadge,
} from "./treeView";

/** A file's modification time, as `fs.promises.stat` answers it. */
export interface FileTimes {
  mtimeMs: number;
}

/** A view that marks its answer out of date after a model change. */
export interface ChangeMarked {
  markOutOfDate(changedAt: number): void;
}

/** The Resources view, as the artifacts' states read it. */
export interface ReportMarked extends ChangeMarked {
  reportState(): ArtifactState | undefined;
}

/** One event of a file watcher: a listener for the changed file, disposed as one. */
export type WatcherEvent = (listener: (file: { fsPath: string }) => void) => WatchDisposable;

/** `vscode.FileSystemWatcher`'s shape, without importing `vscode`. */
export interface PatternWatcher extends WatchDisposable {
  onDidCreate: WatcherEvent;
  onDidChange: WatcherEvent;
  onDidDelete: WatcherEvent;
}

/** The SWCraft view's badge, as `describeBadge()` answers it: `undefined` hides it. */
export type ViewBadge = ReturnType<typeof describeBadge>;

/** What the model watch and the artifacts' record need from VS Code and the disk. */
export interface ModelChangesHost {
  /** The Resources view. */
  resourceView(): ReportMarked;
  /** The Impact view. */
  impactView(): ChangeMarked;
  /** *file*'s modification time; rejects when it cannot be read. */
  stat(file: string): Promise<FileTimes>;
  /** The time now, in milliseconds. */
  now(): number;
  /** The manifest of *folder*, or why there is none. */
  resolveManifest(folder: string): ManifestResolution;
  /** The model root *manifest* names, `undefined` for a manifest the loader refuses. */
  resolveModelRoot(manifest: string): string | undefined;
  /** The newest modification time under *modelRoot* and of *manifest*. */
  newestSourceChange(modelRoot: string | undefined, manifest: string): Promise<number | undefined>;
  /** *manifest*'s path fields, resolved, and the refusal of a path the CLI refuses. */
  readManifestPaths(manifest: string): Pick<ManifestPaths, "refusal" | "resolved">;
  /** Whether *file* exists. */
  exists(file: string): boolean;
  /** The first workspace folder's path, `undefined` with no folder open. */
  workspaceRoot(): string | undefined;
  /** A file watcher over *glob* under *base*. */
  createFsWatcher(base: string, glob: string): PatternWatcher;
  /** Redraw the SWCraft view's tree. */
  refreshTree(): void;
  /** Set the SWCraft view's badge, if the view is registered. */
  showBadge(badge: ViewBadge): void;
  /** Let the diagrams' tab sync its shown page's out-of-date reading. */
  syncDiagramsTab(): void;
  /** The traceability tab, `undefined` before it is built. */
  traceTab(): ChangeMarked | undefined;
}

/**
 * One watcher over *pattern*, built by *createWatcher*, every create, change and delete under it
 * reported with its path, disposed as one: the listeners, then the watcher itself.
 */
export function createPatternWatcher(
  createWatcher: (base: string, glob: string) => PatternWatcher,
  pattern: WatchPattern,
  onEvent: (changedPath: string) => void,
): WatchDisposable {
  const watcher = createWatcher(pattern.base, pattern.glob);
  const parts: WatchDisposable[] = [
    watcher.onDidCreate((uri) => onEvent(uri.fsPath)),
    watcher.onDidChange((uri) => onEvent(uri.fsPath)),
    watcher.onDidDelete((uri) => onEvent(uri.fsPath)),
    watcher,
  ];
  return {
    dispose: () => {
      for (const part of parts) {
        part.dispose();
      }
    },
  };
}

/**
 * The model watch of one window and the disk half of the artifacts' record (`ArtifactRecord`):
 *
 * - **The last successful generation**, per artifact and folder, lives in `workspaceState`
 *   (the files cannot serve: `generate diagrams` keeps a file it would rewrite unchanged). It
 *   is the instant the generation *started*, so a change made while it waited or ran marks
 *   its output.
 * - **The newest change** is read from disk when the watch is armed (so a change made while
 *   the window was closed marks the artifacts) and moved by each watcher event to the file's
 *   mtime (`noteModelChange()`).
 *
 * Does **not** reach: a terminal write or build (a terminal build records no success, so
 * its output reads *out of date*, the safe side), or a file whose mtime predates the last
 * success (`mv`, `cp -p`, an unpacked archive, FAT's two-second mtime), which leaves the
 * artifacts *current*. The mtime is used over the delivery time because a save just
 * before a press is often delivered after it started.
 *
 * `startWindow()` builds the record and the watch once per window; before it, nothing is armed
 * and there is no record. Every method is an arrow-function field, so a method taken off the
 * instance keeps it.
 */
export class ModelChanges {
  /** Moved by every `armModelWatch()`: a change stamp taken before it is dropped (`noteModelChange()`). */
  private modelWatchGeneration = 0;

  /** The artifacts' record, built by `startWindow()`. */
  private record: ArtifactRecord | undefined;

  /** The window's one model watch, built by `startWindow()`. */
  private session: ModelWatchSession | undefined;

  constructor(private readonly host: ModelChangesHost) {}

  /** The artifacts' record, `undefined` before `startWindow()`; Build and Diagrams write it. */
  get tracker(): ArtifactRecord | undefined {
    return this.record;
  }

  /**
   * Start the window's record on *state* and its model watch: arm the watch for the open folder
   * (so a window where Diagrams was never pressed still marks the ARXML), and, on each
   * *foldersChanged* event, dispose the old folder's watch and arm again. Answers the watch and
   * the subscription, for the window to dispose.
   */
  readonly startWindow = (
    state: ArtifactMemento,
    foldersChanged: (listener: () => void) => WatchDisposable,
  ): WatchDisposable[] => {
    this.record = new ArtifactRecord(state, this.scanNewestChangeForBoth, this.artifactsChanged);
    const session = new ModelWatchSession((folder) => this.watchModelFolder(folder));
    this.session = session;
    this.armModelWatch();
    const subscription = foldersChanged(() => {
      session.dispose();
      this.armModelWatch();
    });
    return [session, subscription];
  };

  /** Redraw the tree, the badge and the diagrams' tab after an artifact's state moved. */
  readonly artifactsChanged = (): void => {
    this.host.refreshTree();
    this.host.showBadge(describeBadge(this.artifactStates(this.host.workspaceRoot())));
    this.host.syncDiagramsTab();
  };

  /** The newest change of the project in *folder*, or `undefined` with no manifest. */
  readonly scanNewestChange = async (folder: string): Promise<number | undefined> => {
    const resolution = this.host.resolveManifest(folder);
    if (!resolution.ok) {
      return undefined;
    }
    return this.host.newestSourceChange(
      this.host.resolveModelRoot(resolution.manifestPath),
      resolution.manifestPath,
    );
  };

  /**
   * `scanNewestChange()` for the tracker's rescan, its answer handed to the Resources view's
   * report too: an arming drops the stamps of events still waiting on their `stat()`, and
   * without this the report would stay *current* after such a change. A scan answered after
   * a newer arming marks nothing.
   */
  readonly scanNewestChangeForBoth = async (folder: string): Promise<number | undefined> => {
    const generation = this.modelWatchGeneration;
    const newest = await this.scanNewestChange(folder);
    if (newest !== undefined && generation === this.modelWatchGeneration) {
      this.host.resourceView().markOutOfDate(newest);
    }
    return newest;
  };

  /**
   * A watcher event: record its arrival now (what the diagram lens's direct open reads), then
   * stamp it with the file's mtime, or now for a deletion. The Resources and Impact views and
   * the traceability tab take the same stamp unless the watch was armed again first.
   */
  readonly noteModelChange = (changedPath: string): void => {
    const stamp = this.record?.changeStamp(this.host.now());
    // The stat is asynchronous: an answer after the watch was armed again belongs to the old
    // folder and is dropped.
    const generation = this.modelWatchGeneration;
    const noted = (changedAt: number): void => {
      if (generation !== this.modelWatchGeneration) {
        return;
      }
      this.host.resourceView().markOutOfDate(changedAt);
      this.host.impactView().markOutOfDate(changedAt);
      this.host.traceTab()?.markOutOfDate(changedAt);
      stamp?.(changedAt);
    };
    void this.host.stat(changedPath).then(
      (stat) => noted(stat.mtimeMs),
      () => noted(this.host.now()),
    );
  };

  /** Which artifacts' files exist for the project in *folder*, or undefined with no manifest. */
  readonly artifactsOnDisk = (folder: string): Record<Artifact, boolean> | undefined => {
    const resolution = this.host.resolveManifest(folder);
    if (!resolution.ok) {
      return undefined;
    }
    // A manifest whose paths the CLI refuses: both items read *absent*, and a press answers
    // with the refusal.
    const paths = this.host.readManifestPaths(resolution.manifestPath);
    const accepted = paths.refusal === undefined;
    return {
      arxml: accepted && this.host.exists(paths.resolved["outputs.arxml"]),
      views: accepted && this.host.exists(diagramsIndexPath(paths.resolved.views_root)),
    };
  };

  /**
   * Each marked output's state: the artifacts' for the project in *folder*, and the
   * Resources view's report, so the Model item, the badge and the view agree.
   */
  readonly artifactStates = (folder: string | undefined): ArtifactStates => {
    const resources = this.host.resourceView().reportState();
    const report: ArtifactStates = resources === undefined ? {} : { resources };
    const tracker = this.record;
    if (folder === undefined || tracker === undefined) {
      return report;
    }
    const onDisk = this.artifactsOnDisk(folder);
    if (onDisk === undefined) {
      return report;
    }
    return { ...tracker.states(folder, onDisk), ...report };
  };

  /**
   * Arm the window's watch for the folder open in it, if any, and read that folder's newest
   * change afresh. Activation, a workspace-folder change and a successful *Onboard Project*
   * call it (writing `swcraft.yaml` in place is no workspace-folder change).
   */
  readonly armModelWatch = (): void => {
    this.modelWatchGeneration += 1;
    const folder = this.host.workspaceRoot();
    const session = this.session;
    if (session !== undefined && folder !== undefined) {
      session.armFor(folder);
      void this.record?.rescan(folder);
    }
    this.artifactsChanged();
  };

  /**
   * The watch over a folder's model: `<model_root>/**` and `swcraft.yaml`, each event noted by
   * the artifact tracker and nothing else; **no process is started**, however often. The
   * patterns and their rebuilding when a manifest save moves `model_root` are `ModelWatch`'s.
   * A folder with no manifest watches nothing until it is armed again.
   */
  readonly watchModelFolder = (folder: string): WatchDisposable => {
    const resolution = this.host.resolveManifest(folder);
    if (!resolution.ok) {
      return { dispose: () => {} };
    }
    return new ModelWatch(
      resolution.manifestPath,
      (manifest) => this.host.resolveModelRoot(manifest),
      (pattern, onEvent) =>
        createPatternWatcher(
          (base, glob) => this.host.createFsWatcher(base, glob),
          pattern,
          onEvent,
        ),
      (changedPath) => this.noteModelChange(changedPath),
    );
  };
}
