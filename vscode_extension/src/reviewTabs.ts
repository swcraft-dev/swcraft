// The panel review's state and flows: the review tabs, the records this window last opened a tab
// for, the Pending Change Sets view's records, the re-read and the tab's answer, behind
// `ReviewTabsHost`; reviewAdapter.ts holds the tree.
//
// A server started with `SWCRAFT_REVIEW=panel` writes each question it waits on into
// `<SWCraft home>/reviews/`; this window shows the live ones of its own project in the view and
// opens one review tab per question, without taking the focus or notifying. The tab's buttons
// (Approve, Reject, Stop the plan, Keep the plan) are the only way to answer: no command does,
// and a click answers the tab's own question, never the message's. Every decision of the records,
// the page and the write is reviewCore.ts's.

import * as fs from "node:fs";
import * as path from "node:path";
import { currentPlatform } from "./commandCore";
import {
  answerPlan,
  isPendingFileName,
  isPlanQuestion,
  listedReviewKeys,
  localUtcOffsetMinutes,
  NO_LONGER_WAITING,
  newNonce,
  PANEL_FILE,
  type PendingRecord,
  parseTabAnswer,
  pendingFileName,
  REVIEW_AVAILABLE_KEY,
  REVIEW_OPEN_COMMAND,
  REVIEW_TAB_VIEW_TYPE,
  type ReviewEntry,
  type ReviewNode,
  readReviewEntry,
  reviewBadgeTooltip,
  reviewHtml,
  reviewIdentity,
  reviewKey,
  reviewNodes,
  reviewTabTitle,
  reviewTransitions,
  sameReview,
  unreadableNodes,
  type WindowReviews,
  windowReviews,
  writeDecision,
  writePanelRecord,
} from "./reviewCore";
import type {
  CreateTabPanel,
  NodeCommand,
  ResolvedProject,
  TabPanel,
  ViewMethodReach,
} from "./viewRunHost";

/** The view's badge: the count of waiting questions and its tooltip. */
export interface ReviewBadge {
  value: number;
  tooltip: string;
}

/** What the panel review needs from VS Code and the window. */
export interface ReviewTabsHost {
  /** `<SWCraft home>/reviews` on this machine. */
  reviewsDir(): string;
  /** The real paths of this window's manifests, one per folder whose root holds one. */
  manifestRealPaths(): string[];
  /** The usual notification that no project is open. */
  resolveManifestOrNotify(): ResolvedProject | undefined;
  /** Set the context key *key*, which `when` clauses read. */
  setContext(key: string, value: unknown): void;
  /** A webview tab: `vscode.window.createWebviewPanel`'s four arguments. */
  createPanel: CreateTabPanel;
  /** VS Code's `ViewColumn.Active`. */
  readonly activeColumn: number;
  /** Redraw the Pending Change Sets view. */
  treeChanged(): void;
  /** The view's badge, or none. */
  setBadge(badge: ReviewBadge | undefined): void;
  /** The clock, in milliseconds since the epoch. */
  now(): number;
  /** One line for the extension host's log, which no user is shown. */
  logError(line: string): void;
}

/** One open review tab: the question it was opened for and the text the host put into it. */
interface ReviewTab {
  panel: TabPanel;
  record: PendingRecord;
  /** The line its buttons were disabled with, re-sent when a hidden tab is shown again. */
  disabled?: string;
}

/** The title of a review row's click. */
export const REVIEW_OPEN_TITLE = "Open Review";

/**
 * A row's click: opens or reveals the row's tab, by the core's open command. `undefined` on the row
 * of a question this extension cannot read, which has no tab.
 */
export function reviewNodeCommand(node: ReviewNode): NodeCommand | undefined {
  if (node.question === undefined) {
    return undefined;
  }
  return {
    command: REVIEW_OPEN_COMMAND,
    title: REVIEW_OPEN_TITLE,
    arguments: [{ changeSetId: node.changeSetId, question: node.question }],
  };
}

/** A row's theme icon, by its question; `warning` when there is none to open. */
export function reviewNodeIcon(node: ReviewNode): string {
  switch (node.question) {
    case undefined:
      return "warning";
    case "plan":
      return "checklist";
    case "plan-stop":
      return "stop-circle";
    default:
      return "git-pull-request";
  }
}

/** What each public method of {@link ReviewTabs} reaches through its host. */
export const REVIEW_TABS_REACH: Readonly<Record<keyof ReviewTabs, ViewMethodReach>> = {
  rereadReviews: { spawns: false, needsProject: false, showsIndicator: false },
  reviewViewChildren: { spawns: false, needsProject: false, showsIndicator: false },
  reviewOpenCommand: { spawns: false, needsProject: true, showsIndicator: false },
  reviewRefreshCommand: { spawns: false, needsProject: true, showsIndicator: false },
};

/** A record's `manifest` with the letter case on disk, or the value itself when it does not resolve. */
function recordManifestRealPath(manifest: string): string {
  try {
    return fs.realpathSync.native(manifest);
  } catch {
    return manifest;
  }
}

/**
 * The reviews directory's pending records and the keys its listing named; an
 * absent or unreadable directory holds none and lists `undefined`. Only `*.pending.json` names are
 * read: the directory is shared by every project's server.
 */
function readReviewEntries(dir: string): {
  entries: ReviewEntry[];
  listed: Set<string> | undefined;
} {
  let names: string[];
  try {
    names = fs.readdirSync(dir);
  } catch {
    return { entries: [], listed: undefined };
  }
  return {
    entries: names
      .filter(isPendingFileName)
      .map((name) => readReviewEntry(fs, dir, name))
      .filter((entry) => entry !== undefined),
    listed: listedReviewKeys(names),
  };
}

/**
 * The panel review of one window.
 */
export class ReviewTabs {
  private readonly reviewTabs = new Map<string, ReviewTab>();
  /**
   * The record this window last opened a tab for at each key, by `reviewIdentity`: a re-read
   * never reopens it, and a record of another identity at the same key is new.
   */
  private readonly reviewOpened = new Map<string, string>();
  /** What the last re-read found. */
  private waiting: WindowReviews = { records: [], unreadable: [] };
  /** Whether this window wrote its `panel.json`, which replaces one of another release. */
  private isAnnounced = false;
  /** Why the last write of `panel.json` failed: the same failure is logged once. */
  private announceFailure: string | undefined;

  constructor(private readonly host: ReviewTabsHost) {}

  /** What this window shows of *entries*, as `windowReviews` decides. */
  private windowReviews(
    entries: readonly ReviewEntry[],
    manifests: readonly string[],
  ): WindowReviews {
    return windowReviews(
      entries,
      manifests,
      currentPlatform(),
      this.host.now(),
      recordManifestRealPath,
    );
  }

  /** Disable *tab*'s buttons with *line*. */
  private disableReviewTab(tab: ReviewTab, line: string): void {
    tab.disabled = line;
    void tab.panel.webview.postMessage({ type: "disable", line });
  }

  /** Render *tab*'s page afresh, which enables its buttons, and forget its disabled line. */
  private renderReviewTab(tab: ReviewTab): void {
    tab.disabled = undefined;
    tab.panel.webview.html = reviewHtml(tab.record, {
      nonce: newNonce(),
      utcOffsetMinutes: localUtcOffsetMinutes(tab.record.created),
    });
  }

  /**
   * Keep `panel.json` in *dir*, which tells a server what this extension can ask the user: written by
   * the first re-read and again whenever it is missing, since the user may empty the directory. A
   * failure is tried again by the next re-read and costs change plans alone.
   */
  private announce(dir: string): void {
    if (this.isAnnounced && fs.existsSync(path.join(dir, PANEL_FILE))) {
      return;
    }
    const failed = writePanelRecord(fs, dir);
    this.isAnnounced = failed === undefined;
    if (failed !== undefined && failed !== this.announceFailure) {
      this.host.logError(`SWCraft: panel.json could not be written (${failed}).`);
    }
    this.announceFailure = failed;
  }

  /**
   * Write `panel.json` where it is needed and re-read the directory: redraw the view and its badge,
   * then apply `reviewTransitions`:
   * dispose a tab whose key now holds another record, open a record new to this window,
   * disable the tab of one that vanished and enable one whose own record is back.
   */
  readonly rereadReviews = (manifests: readonly string[] = this.host.manifestRealPaths()): void => {
    this.host.setContext(REVIEW_AVAILABLE_KEY, manifests.length > 0);
    // No project: the directory is neither written nor listed, so nothing is forgotten either.
    const dir = manifests.length === 0 ? undefined : this.host.reviewsDir();
    if (dir !== undefined) {
      this.announce(dir);
    }
    const read = dir === undefined ? undefined : readReviewEntries(dir);
    this.waiting = this.windowReviews(read?.entries ?? [], manifests);
    const { records, unreadable } = this.waiting;
    const waiting = records.length + unreadable.length;
    const mixed =
      unreadable.length > 0 || records.some((record) => isPlanQuestion(record.question));
    const tooltip = reviewBadgeTooltip(waiting, mixed);
    this.host.setBadge(tooltip === undefined ? undefined : { value: waiting, tooltip });
    this.host.treeChanged();
    const byKey = new Map(records.map((record) => [reviewKey(record), record]));
    const live = new Map([...byKey].map(([key, record]) => [key, reviewIdentity(record)]));
    const tabs = new Map(
      [...this.reviewTabs].map(([key, tab]) => [
        key,
        { identity: reviewIdentity(tab.record), disabled: tab.disabled },
      ]),
    );
    const transitions = reviewTransitions(live, this.reviewOpened, tabs, read?.listed);
    for (const key of transitions.dispose) {
      const tab = this.reviewTabs.get(key);
      if (tab !== undefined) {
        this.reviewTabs.delete(key);
        tab.panel.dispose();
      }
    }
    for (const key of transitions.open) {
      const record = byKey.get(key);
      if (record !== undefined) {
        this.openReviewTab(record);
      }
    }
    for (const key of transitions.disable) {
      const tab = this.reviewTabs.get(key);
      if (tab !== undefined) {
        this.disableReviewTab(tab, NO_LONGER_WAITING);
      }
    }
    for (const key of transitions.enable) {
      const tab = this.reviewTabs.get(key);
      if (tab !== undefined) {
        this.renderReviewTab(tab);
      }
    }
    for (const key of transitions.forget) {
      this.reviewOpened.delete(key);
    }
  };

  /**
   * Open *record*'s tab, or reveal this very record's open tab; a tab at the key that rendered
   * another record is disposed first. The focus stays where it is.
   */
  private openReviewTab(record: PendingRecord): void {
    const key = reviewKey(record);
    this.reviewOpened.set(key, reviewIdentity(record));
    const open = this.reviewTabs.get(key);
    if (open !== undefined && sameReview(open.record, record)) {
      open.panel.reveal(undefined, true);
      return;
    }
    if (open !== undefined) {
      this.reviewTabs.delete(key);
      open.panel.dispose();
    }
    const panel = this.host.createPanel(
      REVIEW_TAB_VIEW_TYPE,
      reviewTabTitle(record),
      { viewColumn: this.host.activeColumn, preserveFocus: true },
      { enableScripts: true, localResourceRoots: [] },
    );
    const tab: ReviewTab = { panel, record };
    this.reviewTabs.set(key, tab);
    this.renderReviewTab(tab);
    panel.webview.onDidReceiveMessage((message: unknown) => this.answerReviewTab(tab, message));
    // A hidden webview is rebuilt from its HTML when shown again, which would enable its
    // buttons once more: the disabled line is sent again.
    panel.onDidChangeViewState(() => {
      if (panel.visible && tab.disabled !== undefined) {
        this.disableReviewTab(tab, tab.disabled);
      }
    });
    panel.onDidDispose(() => {
      // A tab disposed for a newer record at its key must not remove that record's tab.
      if (this.reviewTabs.get(key) === tab) {
        this.reviewTabs.delete(key);
      }
    });
  }

  /**
   * A click on *tab*: the question is the tab's own, re-read from disk now; the decision is
   * written only as `answerPlan` says, first answer winning. The tab closes on success and
   * says why otherwise.
   */
  private answerReviewTab(tab: ReviewTab, message: unknown): void {
    const answer = parseTabAnswer(message);
    if (answer === undefined) {
      return;
    }
    if (tab.disabled !== undefined) {
      // A click on a disabled tab whose page was rebuilt before the re-sent disable line
      // reached it answers nothing.
      this.disableReviewTab(tab, tab.disabled);
      return;
    }
    const dir = this.host.reviewsDir();
    const entry = readReviewEntry(fs, dir, pendingFileName(tab.record));
    const [fresh] = this.windowReviews(
      entry === undefined ? [] : [entry],
      this.host.manifestRealPaths(),
    ).records;
    const plan = answerPlan(tab.record, fresh, answer);
    if (!plan.ok) {
      this.disableReviewTab(tab, plan.reason);
      return;
    }
    const written = writeDecision(fs, dir, plan.record, plan.decision, plan.digest);
    if (!written.ok && written.live === true) {
      // An answer to an earlier copy of the question was still at the name: this question is
      // unanswered, so the buttons stay live.
      void tab.panel.webview.postMessage({ type: "note", line: written.reason });
      return;
    }
    if (!written.ok) {
      this.disableReviewTab(tab, written.reason);
      return;
    }
    tab.panel.dispose();
    this.rereadReviews();
  }

  /**
   * The view's rows: the records of the last re-read, then the questions it could not read; a row has
   * no children.
   */
  readonly reviewViewChildren = (node?: ReviewNode): ReviewNode[] => {
    if (node !== undefined) {
      return [];
    }
    return [
      ...reviewNodes(
        this.waiting.records,
        localUtcOffsetMinutes(new Date(this.host.now()).toISOString()),
      ),
      ...unreadableNodes(this.waiting.unreadable),
    ];
  };

  /**
   * `swcraft.reviewOpen`: a row's click. Its argument only chooses which tab opens; the record
   * is resolved from disk.
   */
  readonly reviewOpenCommand = (node: unknown): void => {
    if (!this.rereadOrNotify()) {
      return;
    }
    const wanted = node as { changeSetId?: unknown; question?: unknown } | undefined;
    const record = this.waiting.records.find(
      (candidate) =>
        candidate.change_set_id === wanted?.changeSetId && candidate.question === wanted?.question,
    );
    if (record !== undefined) {
      this.openReviewTab(record);
    }
  };

  /** `swcraft.reviewRefresh`: the view's title-bar Refresh. */
  readonly reviewRefreshCommand = (): void => {
    this.rereadOrNotify();
  };

  /** Re-read this window's records; with no project, the usual notification and `false`. */
  private rereadOrNotify(): boolean {
    const manifests = this.host.manifestRealPaths();
    if (manifests.length === 0) {
      // No folder of this window is a project: the usual notification says so.
      this.host.resolveManifestOrNotify();
      return false;
    }
    this.rereadReviews(manifests);
    return true;
  }
}
