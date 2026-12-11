// Check Model and the Problems panel's entries: one `swcraft check-model --format json` run, its
// findings placed and turned into plain entries, and the findings' status-bar item.
// vscode-free behind `CheckModelHost`, so it runs under plain `node --test`; commands.ts builds the
// one host, each member one existing expression, and problemsAdapter.ts turns an entry into a
// `vscode.Diagnostic`.

import * as path from "node:path";
import {
  buildCliArgv,
  COMMAND_IDS,
  checkModelJsonArgv,
  type DetailsAt,
  describeRunning,
  PROBLEMS_PANEL_DETAILS,
  type RunOutput,
} from "./commandCore";
import {
  type CheckRun,
  DIAGNOSTIC_SOURCE,
  describeFindingCounts,
  FINDING_COUNTS_TOOLTIP,
  type Place,
  type Placement,
  PROBLEMS_FOCUS_COMMAND,
  placeFinding,
  placeRefusals,
  readCheckRun,
  rehomeRefusedFile,
} from "./diagnosticsCore";
import type { Reader, References } from "./navigationCore";
import type { ResolvedProject, SpawnCliResult, ViewMethodReach } from "./viewRunHost";

/** One Problems entry, as plain data; *L* is a rule's resolved guide link. */
export interface ProblemEntry<L> {
  /** The entry's columns on its one line. */
  range: Omit<Place, "file">;
  message: string;
  severity: "error" | "warning";
  source: string;
  /** The rule: its plain name, or the name with its guide link when the link resolved. */
  code?: string | { value: string; target: L };
  /** The finding's further subjects, each shown with the entry's message. */
  related?: readonly Place[];
  /** The finding's `target`, kept for the quick fixes; only on an entry with a rule. */
  target?: string;
}

/** The findings' status-bar item's text and hover. */
export interface FindingsStatus {
  text: string;
  tooltip: string;
}

/** Where a run's entries are published: the Problems panel, the quick fixes' targets, the item. */
export interface ProblemsTarget<L> {
  /** Drop every entry. */
  clear(): void;
  /** Drop every recorded target. */
  clearTargets(): void;
  /** Record *target* for the entry of *file* with *rule* and *message*. */
  setTarget(file: string, rule: string, message: string, target: string): void;
  /** Show *entries* as *file*'s. */
  set(file: string, entries: readonly ProblemEntry<L>[]): void;
  /** Set the findings' item to *status* and show it. */
  showStatus(status: FindingsStatus): void;
}

/** The part of a status-bar item the findings' item is set up through. */
export interface FindingsItem {
  name: string | undefined;
  command: string | object | undefined;
}

/** The findings' status-bar item: its id, its name and the command a click runs. */
export const FINDINGS_ITEM = {
  id: "swcraft.findings",
  name: "SWCraft Findings",
  command: PROBLEMS_FOCUS_COMMAND,
} as const;

/**
 * *placements* as Problems entries, grouped per file in the order the files first appear: the
 * CLI's severity, source, rule and message, a finding's further subjects as related places. A
 * rule whose link is in *ruleLinks* carries it.
 */
export function problemEntries<L>(
  placements: readonly Placement[],
  ruleLinks: ReadonlyMap<string, L>,
): Map<string, ProblemEntry<L>[]> {
  const byFile = new Map<string, ProblemEntry<L>[]>();
  for (const place of placements) {
    const entry: ProblemEntry<L> = {
      range: { line: place.line, start: place.start, end: place.end },
      message: place.message,
      severity: place.severity,
      source: DIAGNOSTIC_SOURCE,
    };
    if (place.code !== undefined) {
      // The rule name, drawn as a link to its row on the guide's Checks page when the link
      // resolved; the plain name otherwise. Read back through `diagnosticRule()`.
      const link = ruleLinks.get(place.code);
      entry.code = link === undefined ? place.code : { value: place.code, target: link };
    }
    if (place.related.length > 0) {
      entry.related = place.related;
    }
    if (place.code !== undefined && place.target !== undefined) {
      entry.target = place.target;
    }
    const entries = byFile.get(place.file) ?? [];
    entries.push(entry);
    byFile.set(place.file, entries);
  }
  return byFile;
}

/** The findings' item for *placements*: the counts, so it shows what the entries show. */
export function findingsStatus(placements: readonly Placement[]): FindingsStatus {
  return { text: describeFindingCounts(placements), tooltip: FINDING_COUNTS_TOOLTIP };
}

/**
 * Replace *target*'s entries whole with *entries*: the entries and the targets cleared, every
 * target and file set, then the item set to *status* and shown.
 */
export function publishProblems<L>(
  target: ProblemsTarget<L>,
  entries: ReadonlyMap<string, readonly ProblemEntry<L>[]>,
  status: FindingsStatus,
): void {
  target.clear();
  target.clearTargets();
  for (const [file, list] of entries) {
    for (const entry of list) {
      if (entry.code !== undefined && entry.target !== undefined) {
        const rule = typeof entry.code === "string" ? entry.code : entry.code.value;
        target.setTarget(file, rule, entry.message, entry.target);
      }
    }
  }
  for (const [file, list] of entries) {
    target.set(file, list);
  }
  target.showStatus(status);
}

/**
 * The findings' status-bar item, made by *create*, named, opening Problems and pushed to
 * *subscriptions*. Hidden until the first publish shows it.
 */
export function createFindingsItem<I extends FindingsItem>(
  create: (id: string) => I,
  subscriptions: { push(item: NoInfer<I>): unknown },
): I {
  const item = create(FINDINGS_ITEM.id);
  item.name = FINDINGS_ITEM.name;
  item.command = FINDINGS_ITEM.command;
  subscriptions.push(item);
  return item;
}

/** What Check Model needs from VS Code. *L* is a rule's resolved guide link. */
export interface CheckModelHost<L> {
  /** The open project, or `undefined` once the refusal is shown. */
  resolveManifestOrNotify(): ResolvedProject | undefined;
  /** The `swcraft` executable to spawn. */
  executable(): string;
  /** Run *task* under the run indicator of *commandId*, showing *text*. */
  withRunIndicator<T>(commandId: string, text: string, task: () => Promise<T>): Promise<T>;
  /** Spawn *executable* with *argv* in *cwd*, its stdout captured and not echoed. */
  spawnCaptured(executable: string, argv: string[], cwd: string): Promise<SpawnCliResult>;
  /** One line in the SWCraft output channel. */
  channelLine(line: string): void;
  /** The extension's reference table, read now; throws when it cannot be read. */
  references(): References;
  /** The model root the manifest at *manifestFile* names, `undefined` when it cannot be read. */
  resolveModelRoot(manifestFile: string): string | undefined;
  /** *file* with every symbolic link resolved; throws when it cannot be. */
  realpath(file: string): string;
  /** A reader of the saved files, one snapshot per call. */
  createReader(): Reader;
  /** The guide links of *rules*, bounded in time; a rule with none is absent. */
  resolveRuleLinks(rules: readonly string[]): Promise<ReadonlyMap<string, L>>;
  /** Where a run's entries are published. */
  problemsTarget(): ProblemsTarget<L>;
  /** Record *run*'s outcome under *commandId* and warn on a failure; answers success. */
  recordCliOutcome(
    commandId: string,
    label: string,
    run: RunOutput,
    detailsAt?: DetailsAt,
  ): boolean;
  /** Move the focus to the Problems panel; not awaited. */
  focusProblems(): void;
}

/** What each public method of {@link CheckModelFlow} reaches through its host. */
export const CHECK_MODEL_REACH: Readonly<Record<keyof CheckModelFlow<unknown>, ViewMethodReach>> = {
  checkModelCommand: { spawns: true, needsProject: true, showsIndicator: true },
  checkModelRun: { spawns: true, needsProject: false, showsIndicator: false },
};

/**
 * Check Model and Build's `check-model` step, of one window. Every method is an arrow-function
 * field, so a method taken off the instance keeps it.
 */
export class CheckModelFlow<L> {
  /** How many `check-model` runs have started in this window: {@link checkModelRun}'s run number. */
  private checkModelRunsStarted = 0;

  constructor(private readonly host: CheckModelHost<L>) {}

  /**
   * `SWCraft: Check Model`: one `swcraft check-model --format json` run ({@link checkModelRun})
   * inside the run indicator. Its findings fill the Problems panel; nothing is written.
   *
   * The answer is the Problems view, which every finished run opens and focuses (a refused
   * run is an entry at the manifest's line), so the channel is not revealed and a failure's
   * warning points to the Problems panel ({@link PROBLEMS_PANEL_DETAILS}).
   */
  readonly checkModelCommand = async (): Promise<void> => {
    const resolved = this.host.resolveManifestOrNotify();
    if (resolved === undefined) {
      return;
    }
    const { workspaceRoot, manifestRelPath } = resolved;
    const executable = this.host.executable();
    const commandId = COMMAND_IDS["check-model"];
    const run = await this.host.withRunIndicator(commandId, describeRunning(commandId), () =>
      this.checkModelRun(
        executable,
        workspaceRoot,
        buildCliArgv("check-model", manifestRelPath),
        manifestRelPath,
      ),
    );
    this.host.recordCliOutcome(commandId, "Check Model", run, PROBLEMS_PANEL_DETAILS);
    this.host.focusProblems();
  };

  /**
   * One `check-model` run whose findings fill the Problems panel: Check Model's run and
   * Build's step. *baseArgv* gets `--format json` appended; the JSON stdout is captured, not
   * echoed, and one closing line replaces the success sentence.
   *
   * The reference table is read **per run**, never at registration, so a damaged
   * `references.json` takes no command with it; then every finding is placed at the
   * manifest's line 0. The previous run's entries are replaced whole. Answers the run's
   * result untouched. The entries are the CLI's findings over the **saved** model, not the
   * gate (`swcraft validate` is), and no save runs this.
   *
   * Check Model and Build can overlap: only the latest-started run publishes its entries. A
   * Build that stops before its `check-model` step leaves the previous entries in place.
   */
  readonly checkModelRun = async (
    executable: string,
    workspaceRoot: string,
    baseArgv: readonly string[],
    manifestRelPath: string,
  ): Promise<SpawnCliResult> => {
    this.checkModelRunsStarted += 1;
    const generation = this.checkModelRunsStarted;
    const run = await this.host.spawnCaptured(
      executable,
      checkModelJsonArgv(baseArgv),
      workspaceRoot,
    );
    const reading = readCheckRun(run satisfies CheckRun, executable);
    const manifestFile = path.resolve(workspaceRoot, manifestRelPath);
    // One snapshot per run: every finding is placed against one text of each file.
    const reader = this.host.createReader();
    const modelRoot = this.host.resolveModelRoot(manifestFile);
    let placements: Placement[];
    if (reading.kind === "refused") {
      placements = placeRefusals(manifestFile, reading.reason, reader, (file) =>
        rehomeRefusedFile(file, modelRoot, (each) => this.host.realpath(each)),
      );
    } else {
      let refs: References | undefined;
      if (reading.document.findings.length > 0) {
        if (modelRoot === undefined) {
          this.host.channelLine(
            "SWCraft: the manifest's model_root could not be read, so every finding is placed at " +
              "the manifest's first line.",
          );
        } else {
          try {
            refs = this.host.references();
          } catch (error) {
            this.host.channelLine(
              `SWCraft: the extension's reference table could not be read (${
                error instanceof Error ? error.message : String(error)
              }), so every finding is placed at the manifest's first line.`,
            );
          }
        }
      }
      placements = reading.document.findings.map((finding) =>
        placeFinding(refs, finding, modelRoot ?? workspaceRoot, manifestFile, reader),
      );
    }
    if (reading.summary !== undefined) {
      this.host.channelLine(reading.summary);
    }
    const ruleLinks = await this.host.resolveRuleLinks(
      placements.flatMap((place) => (place.code === undefined ? [] : [place.code])),
    );
    if (generation === this.checkModelRunsStarted) {
      publishProblems(
        this.host.problemsTarget(),
        problemEntries(placements, ruleLinks),
        findingsStatus(placements),
      );
    }
    return run;
  };
}
