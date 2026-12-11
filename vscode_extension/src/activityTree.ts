// The SWCraft Activity Bar tree's decisions: which nodes a node unfolds into and how each is
// drawn, as a `TreeItemRecord`. Every decision of the items, grouping, labels and status text is
// treeView.ts's; this module reads the state they are decided on. vscode-free behind
// `ActivityTreeHost`, so it runs under plain `node --test`; treeAdapter.ts turns a record into a
// `vscode.TreeItem`, and commands.ts builds the one host, each member one expression.
//
// Three levels: the project node, the sections ("Model", "Experiments", "Setup"), and the
// command items. Model and Experiments are expanded by default (VS Code has no separator
// item, so a grouping must be visible without a click); Setup is expanded until the project
// is set up (toolchain installed, root `swcraft.yaml`, agent profile onboarded). A section
// node has no `command`. The setup facts are read once per refresh in the project node's
// `children()` (skipped while a toolchain install runs), with no file watcher: a profile
// deleted by hand is seen at the next refresh.

import * as path from "node:path";
import { EXPERIMENT_KINDS } from "./commandCore";
import { AGENT_PROFILE_RELATIVE_PATH } from "./healthCheck";
import { isFile } from "./project";
import { type ProposalsFile, pendingLine } from "./traceCore";
import type { TraceElement } from "./traceLinks";
import {
  type ArtifactIcon,
  type ArtifactStates,
  buildProjectNode,
  buildTree,
  type CommandItemDescriptor,
  type CommandStatus,
  type RunningSet,
  type SectionDescriptor,
  type SetupFacts,
  type SetupSectionRecord,
  setupSectionCollapsed,
} from "./treeView";

export type SwcraftTreeNode =
  | { kind: "project" }
  | { kind: "section"; descriptor: SectionDescriptor }
  | { kind: "command"; descriptor: CommandItemDescriptor }
  | { kind: "trace"; element: TraceElement };

/**
 * The SWCraft Activity Bar view's id, `package.json`'s `contributes.views.swcraft[0].id`: the
 * view this tree is drawn in, created under it by commands.ts.
 */
export const TREE_VIEW_ID = "swcraftView";

/** The *Trace Links* command item, which holds the two mode nodes rather than running a command. */
export const TRACE_ROOT_COMMAND = EXPERIMENT_KINDS.trace.commandId;

/** A tree item's expansion: `vscode.TreeItemCollapsibleState`'s three values by name. */
export type TreeItemCollapsible = "expanded" | "collapsed" | "none";

/**
 * How one node is drawn: the fields of its `vscode.TreeItem`, or the trace element whose item
 * treeAdapter.ts draws through `traceTreeItem`.
 */
export type TreeItemRecord =
  | {
      label: string;
      collapsible: TreeItemCollapsible;
      id?: string;
      description?: string;
      tooltip?: string;
      /** An out-of-date artifact's mark, drawn as a `ThemeIcon` in a `ThemeColor`. */
      icon?: ArtifactIcon;
      command?: { command: string; title: string };
      contextValue: string;
    }
  | { trace: TraceElement };

/** The tree's view of the window: each member one expression of commands.ts. */
export interface ActivityTreeHost {
  /** The first workspace folder's path, or `undefined` with none open. */
  workspaceRoot(): string | undefined;
  /** Whether *root* holds a manifest `resolveManifest` accepts. */
  hasManifestAt(root: string): boolean;
  /** Each command's last-run status, by command id. */
  statuses(): Readonly<Partial<Record<string, CommandStatus>>>;
  /** The commands running now. */
  running(): RunningSet;
  /** The artifacts' state for *root*. */
  artifacts(root: string | undefined): ArtifactStates;
  /** The `swcraft` executable this window spawns. */
  toolchainExecutable(): string;
  /** The Trace Links proposals file, if one is loaded. */
  traceProposals(): ProposalsFile | undefined;
  /** The *Trace Links* item's children: the mode nodes. */
  traceRootChildren(): TraceElement[];
  /** Drop every pending status-clearing timer. */
  clearStatusTimers(): void;
  /** The clock the status lines are rendered against. */
  now(): Date;
}

/**
 * The SWCraft Activity Bar tree of one window. Every public method is an arrow-function field, so
 * it keeps its instance when taken off it.
 */
export class ActivityTree {
  /**
   * *setupSection* is Setup's default and generation, kept in `workspaceState` so a reload
   * draws the same id while the default holds; the default is spelled in the id, so a state VS
   * Code restores for it was the user's own toggle of that default.
   */
  constructor(
    private readonly host: ActivityTreeHost,
    private readonly setupSection: SetupSectionRecord,
  ) {}

  /** How *element* is drawn. */
  readonly item = (element: SwcraftTreeNode): TreeItemRecord => {
    if (element.kind === "project") {
      const state = { workspaceRoot: this.host.workspaceRoot(), hasManifest: this.hasManifest() };
      const node = buildProjectNode(state);
      return {
        label: node.label,
        collapsible: "expanded",
        description: node.description,
        contextValue: "swcraftProjectNode",
      };
    }
    if (element.kind === "section") {
      // VS Code applies a changed default only under a new id, so both come from the pure side.
      return {
        label: element.descriptor.label,
        collapsible: element.descriptor.collapsedByDefault ? "collapsed" : "expanded",
        id: element.descriptor.id,
        contextValue: "swcraftSectionNode",
      };
    }
    if (element.kind === "trace") {
      return { trace: element.element };
    }
    const descriptor = element.descriptor;
    if (descriptor.commandId === TRACE_ROOT_COMMAND) {
      // *Trace Links* holds Labelling and Review; the work is the Trace Links view's.
      return {
        label: descriptor.label,
        collapsible: "expanded",
        id: descriptor.id,
        description: pendingLine(this.host.traceProposals()) ?? descriptor.description,
        tooltip: descriptor.tooltip,
        contextValue: "trace.root",
      };
    }
    // An outcome's status line is not coloured (`TreeItem.description` takes no colour); an
    // artifact's out-of-date state is marked with the descriptor's icon (`OUT_OF_DATE_ICON`).
    return {
      label: descriptor.label,
      collapsible: "none",
      id: descriptor.id,
      description: descriptor.description,
      tooltip: descriptor.tooltip,
      icon: descriptor.icon,
      command: { command: descriptor.commandId, title: descriptor.label },
      contextValue: "swcraftCommandItem",
    };
  };

  /** The nodes *element* unfolds into; the project node for the root. */
  readonly children = (element?: SwcraftTreeNode): SwcraftTreeNode[] => {
    if (element === undefined) {
      return [{ kind: "project" }];
    }
    if (element.kind === "project") {
      const statuses = this.host.statuses();
      const artifacts = this.host.artifacts(this.host.workspaceRoot());
      const setup = this.setupSection.advance(
        () => setupSectionCollapsed(this.setupFacts()),
        this.host.running(),
      );
      return buildTree(statuses, this.host.now(), artifacts, this.host.running(), setup).map(
        (descriptor) => ({ kind: "section", descriptor }) as const,
      );
    }
    if (element.kind === "section") {
      return element.descriptor.items.map(
        (descriptor) => ({ kind: "command", descriptor }) as const,
      );
    }
    if (element.kind === "command" && element.descriptor.commandId === TRACE_ROOT_COMMAND) {
      return this.host
        .traceRootChildren()
        .map((child) => ({ kind: "trace", element: child }) as const);
    }
    // A mode node unfolds nothing here: the work is the Trace Links view's.
    return [];
  };

  /** Drop every pending status-clearing timer, whose callback would refresh a disposed tree. */
  readonly dispose = (): void => {
    this.host.clearStatusTimers();
  };

  private hasManifest(): boolean {
    const root = this.host.workspaceRoot();
    if (root === undefined) {
      return false;
    }
    return this.host.hasManifestAt(root);
  }

  /**
   * The three facts `setupSectionCollapsed()` decides on, read from the disk; `isFile()`
   * throughout, since a directory is not the file setup writes. Does not reach a
   * `swcraft.executable` holding a bare command name (not a file at that path, so Setup
   * stays expanded). Not called while a toolchain command runs.
   */
  private setupFacts(): SetupFacts {
    const root = this.host.workspaceRoot();
    return {
      toolchainInstalled: isFile(this.host.toolchainExecutable()),
      hasManifest: this.hasManifest(),
      hasAgentProfile: root !== undefined && isFile(path.join(root, AGENT_PROFILE_RELATIVE_PATH)),
    };
  }
}
