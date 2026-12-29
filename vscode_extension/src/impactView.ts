// The Impact view's state and flows: `swcraft impact --format json` drawn as a tree, in the
// Resources view's manner: one question at a time, asked from the element's file (the context
// menu, the palette, the *impact* CodeLens, a dependent row's action), one preview tab per
// click, nothing re-run on its own. Every label, id and click target is impactCore.ts's; this
// half asks, runs the walk through its host and keeps the last answer.
// vscode-free: reportViewsAdapter.ts draws the tree, commands.ts builds the host.

import { BUSY_REFUSAL } from "./busyRefusal";
import { buildImpactTreeArgv, COMMAND_IDS } from "./commandCore";
import {
  type ImpactAnswer,
  type ImpactEditor,
  type ImpactNode,
  type ImpactTree,
  impactAfterFolderChange,
  impactAfterRun,
  impactFileNotFoundMessage,
  impactLayerLabel,
  impactNodeOf,
  impactNodes,
  impactQuestion,
  impactRunLine,
  readImpactDocument,
} from "./impactCore";
import { dependentLocations, type References } from "./navigationCore";
import { type ArtifactState, decideResourceReportState, isOutOfDate } from "./treeView";
import type {
  EditorFacts,
  ImpactViewHost,
  NodeCommand,
  ResolvedProject,
  RunProject,
  ViewMethodReach,
} from "./viewRunHost";

export const IMPACT_VIEW_ID = "swcraftImpact";

/** The click of a root or a dependent row; a layer node and a message row open nothing. */
export function impactNodeCommand(node: ImpactNode): NodeCommand | undefined {
  return node.element === undefined
    ? undefined
    : { command: "swcraft.impactOpen", title: "Open Element", arguments: [node] };
}

/**
 * The active editor as `impactQuestion` reads it (path, live text, cursor line, dirty flag), or
 * `undefined` for none (a webview, a diff) or a document that is no file (an unsaved buffer).
 */
export function impactEditorOf(facts: EditorFacts | undefined): ImpactEditor | undefined {
  if (facts === undefined || facts.scheme !== "file") {
    return undefined;
  }
  return { file: facts.file, text: facts.text(), line: facts.line, isDirty: facts.isDirty };
}

/**
 * impactCore's `ImpactAnswer` (moved only by `impactAfterRun()` and
 * `impactAfterFolderChange()`) beside what only this half writes.
 */
interface ImpactState extends ImpactAnswer {
  /** The newest model change the watch stamped, whatever is shown. */
  newestChangeAt?: number;
  /** A question is being answered. */
  busy: boolean;
}

/** What each public method of {@link ImpactView} reaches through its host. */
export const IMPACT_VIEW_REACH: Readonly<Record<keyof ImpactView, ViewMethodReach>> = {
  tree: { spawns: false, needsProject: false, showsIndicator: false },
  onChanged: { spawns: false, needsProject: false, showsIndicator: false },
  start: { spawns: false, needsProject: false, showsIndicator: false },
  markOutOfDate: { spawns: false, needsProject: false, showsIndicator: false },
  updateAvailable: { spawns: false, needsProject: false, showsIndicator: false },
  foldersChanged: { spawns: false, needsProject: false, showsIndicator: false },
  ask: { spawns: true, needsProject: true, showsIndicator: true },
  refresh: { spawns: true, needsProject: true, showsIndicator: true },
  open: { spawns: false, needsProject: true, showsIndicator: false },
};

export class ImpactView {
  private state: ImpactState = { failed: false, busy: false };
  /** The tree as last drawn. */
  private shown: ImpactTree = { description: "", nodes: [] };
  private readonly listeners: (() => void)[] = [];

  constructor(private readonly host: ImpactViewHost) {}

  /** The tree as last drawn. */
  tree(): ImpactTree {
    return this.shown;
  }

  /** Call *listener* after each redraw. */
  onChanged(listener: () => void): void {
    this.listeners.push(listener);
  }

  /** The view's first state, once its tree exists: not busy, its `when` set, the tree drawn. */
  start(): void {
    this.setBusy(false);
    void this.updateAvailable();
    this.redraw();
  }

  /**
   * A change under the model root or to the manifest, by `ResourceView.markOutOfDate()`'s rule;
   * the view is redrawn only when its mark moves. Nothing re-runs.
   */
  markOutOfDate(changedAt: number): void {
    const before = this.answerState();
    if (this.state.newestChangeAt === undefined || changedAt > this.state.newestChangeAt) {
      this.state.newestChangeAt = changedAt;
    }
    if (this.answerState() !== before) {
      this.redraw();
    }
  }

  /** `swcraft.impact.available`: whether the window holds a project, the view's `when`. */
  async updateAvailable(): Promise<void> {
    await this.host.setContext("swcraft.impact.available", this.host.projectDetected());
  }

  /**
   * A workspace-folder change, by `ResourceView.foldersChanged()`'s rules: an answer or failed
   * first question from a folder no longer open first is dropped with its stamp
   * (`impactAfterFolderChange()`), so the view shows its welcome again.
   */
  foldersChanged(): void {
    void this.updateAvailable();
    const next = impactAfterFolderChange(this.state, this.host.workspaceRoot());
    if (next !== this.state) {
      this.state = next;
      this.redraw();
    }
  }

  /**
   * `swcraft.impact`, *SWCraft: Impact of This Element*: from the editor's context menu and
   * the palette (the active editor's element, or the one named under its cursor), the
   * *impact* CodeLens or a dependent row's action (their name). `impactQuestion` decides
   * which element, through Go to Definition's resolver, or answers with a message and no run.
   * The project is resolved once, so the question and the run read the same model root.
   */
  async ask(arg?: unknown, lensUri?: unknown): Promise<void> {
    const resolved = this.host.resolveProject();
    if (resolved === undefined) {
      return;
    }
    await this.askAgainst(resolved, arg, lensUri);
  }

  /** `swcraft.impactRefresh`, the view's ↻: the shown question asked again. */
  async refresh(): Promise<void> {
    const resolved = this.host.resolveProject();
    const question = this.state.question;
    if (resolved === undefined || question === undefined) {
      return;
    }
    await this.askAgainst(resolved, question);
  }

  /**
   * `swcraft.impactOpen`, a root's or a dependent row's click: the node's element file, placed
   * as Find All References places it (its identity line or, under a requirement root, the
   * first member line naming it), in the one preview tab with the focus kept in the view. A
   * file not found is a warning naming the element.
   */
  async open(node: unknown): Promise<void> {
    const impact = impactNodeOf(node);
    const element = impact?.element;
    const resolved = this.host.resolveProject();
    const modelRoot = this.host.modelRoot();
    if (
      impact === undefined ||
      element === undefined ||
      resolved === undefined ||
      modelRoot === undefined
    ) {
      return;
    }
    // The table the tree was drawn with; the shipped file only if none is held.
    const refs = this.state.refs ?? this.host.references();
    // A root carries no root layer: no relation targets "", so it opens at its identity line.
    // The asked name is the drawn node's own (`impactNodes()` sets it), never re-derived here.
    const [place] = dependentLocations(
      refs,
      { layer: element.token, name: element.name },
      impact.rootLayer ?? "",
      impact.rootName,
      modelRoot,
      this.host.createReader(),
    );
    if (place === undefined) {
      this.host.warn(
        impactFileNotFoundMessage(impactLayerLabel(refs, element.token), element.name),
      );
      return;
    }
    await this.host.openPreviewTab(place.file, place.line);
  }

  /**
   * The shown answer's state, by the Resources report's rule: none before the first answer,
   * else *out of date* once a change is stamped after the run that read it started.
   */
  private answerState(): ArtifactState | undefined {
    return decideResourceReportState({
      readAt: this.state.readAt,
      newestChangeAt: this.state.newestChangeAt,
    });
  }

  /**
   * Redraw the view from the state, and set the context keys its menus read. The answer has
   * no Model item and is not counted in the badge, so nothing else is redrawn.
   */
  private redraw(): void {
    this.shown =
      this.state.refs === undefined
        ? { description: "", nodes: [] }
        : impactNodes(this.state.document, this.state.refs, {
            question: this.state.question,
            outOfDate: isOutOfDate(this.answerState()),
            failed: this.state.failed,
          });
    void this.host.setContext("swcraft.impact.loaded", this.state.question !== undefined);
    for (const listener of this.listeners) {
      listener();
    }
  }

  private setBusy(busy: boolean): void {
    this.state.busy = busy;
    void this.host.setContext("swcraft.impact.busy", busy);
  }

  /** Run *flow* holding busy for its whole length, as the Resources view does. */
  private async withBusy(flow: () => Promise<void>): Promise<void> {
    if (this.state.busy) {
      this.host.warn(BUSY_REFUSAL);
      return;
    }
    this.setBusy(true);
    try {
      await flow();
    } finally {
      this.setBusy(false);
    }
  }

  /**
   * The question *arg* asks and its run, against *resolved*, the project the command resolved
   * once, holding busy for both.
   */
  private async askAgainst(
    resolved: ResolvedProject,
    arg: unknown,
    lensUri?: unknown,
  ): Promise<void> {
    await this.withBusy(async () => {
      const refs = this.host.references();
      const question = impactQuestion(
        arg,
        {
          refs,
          modelRoot: this.host.resolveModelRoot(resolved.manifestPath),
          reader: this.host.createReader(),
          editor: impactEditorOf(this.host.activeEditor()),
        },
        lensUri,
      );
      if ("message" in question) {
        this.host.inform(question.message);
        return;
      }
      // A run whose folder changed under it is shown nowhere, so the view is not focused.
      if (await this.run(resolved, question.name, refs)) {
        await this.reveal();
      }
    });
  }

  /** Reveal the view and focus it, its `when` set first. */
  private async reveal(): Promise<void> {
    // The view's `when` is set, and awaited, before the focus, which a still-hidden view
    // would refuse (a project onboarded after activation).
    await this.updateAvailable();
    await this.host.focusView(IMPACT_VIEW_ID);
  }

  /**
   * One run of `swcraft impact --format json -- <name>`, the whole walk, recorded under
   * `swcraft.impact` whichever command started it, in the Resources view's run's shape: the
   * stdout is never echoed, a failure keeps the last good tree, and a shown answer is stamped
   * with the run's start. A run that ends after the first folder changed is shown nowhere.
   * *resolved* is the project the question was read against. Answers whether the outcome was
   * recorded in the view. The caller holds busy.
   */
  private async run(resolved: RunProject, name: string, refs: References): Promise<boolean> {
    const commandId = COMMAND_IDS.impact;
    const argv = buildImpactTreeArgv(resolved.manifestRelPath, name);
    const startedAt = this.host.now();
    const run = await this.host.runCaptured(commandId, argv, resolved.workspaceRoot);
    const read = run.exitCode === 0 ? readImpactDocument(run.stdout) : undefined;
    this.host.channelLine(impactRunLine(run.exitCode, read));
    if (resolved.workspaceRoot !== this.host.workspaceRoot()) {
      // The first folder changed during the run: its answer is the project
      // `foldersChanged()` dropped, so the view keeps the state that change left.
      this.host.recordOutcome(commandId, run);
      return false;
    }
    if (read !== undefined && "error" in read) {
      this.host.recordFailure(commandId, `SWCraft: ${read.error}`);
      this.host.warn(`SWCraft: ${read.error}`);
    } else {
      this.host.recordOutcome(commandId, run);
    }
    this.state = impactAfterRun(this.state, {
      root: resolved.workspaceRoot,
      name,
      refs,
      startedAt,
      read,
    });
    this.redraw();
    return true;
  }
}
