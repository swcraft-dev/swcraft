// UUID help: which element of a model file lacks a UUID, read lexically from the live buffer;
// the element a file declares, by its identity line; the argv of `swcraft uuid assign` and
// `swcraft uuid renew`; the refusal while a model file has unsaved changes; and the three
// commands' runs behind `UuidHelpHost`. vscode-free, so it runs under plain `node --test`;
// navigationFlow.ts draws the lens and the quick fix from these decisions, commands.ts builds
// the host. The values are the CLI's: the extension mints nothing and edits no file.

import * as fs from "node:fs";
import * as path from "node:path";

import { describeRunning, SPAWNING_COMMAND_LABELS } from "./commandCore";
import {
  itemExtent,
  keyPathAt,
  type LineShape,
  lineShapes,
  MEMBER_STEP,
  type References,
  sameKeyPath,
  topLevelKindOf,
  topLevelScalar,
} from "./navigationCore";
import type { ResolvedProject, SpawnCliResult, ViewMethodReach } from "./viewRunHost";

/** The SWCraft panel's command: `swcraft uuid assign` over the whole model, after one question. */
export const ASSIGN_UUIDS_COMMAND = "swcraft.assignUuids";

/** The lens's command: `swcraft uuid assign --element` for the element it is drawn on. */
export const ASSIGN_ELEMENT_UUIDS_COMMAND = "swcraft.assignElementUuids";

/** The quick fix's command: `swcraft uuid renew --element` for the element of the fixed file. */
export const RENEW_ELEMENT_UUIDS_COMMAND = "swcraft.renewElementUuids";

/**
 * The commands reached from a model file's editor alone, by the lens and the quick fix: each
 * needs an element, which the panel cannot supply, so both are hidden from the palette.
 */
export const UUID_EDITOR_COMMANDS: readonly string[] = [
  ASSIGN_ELEMENT_UUIDS_COMMAND,
  RENEW_ELEMENT_UUIDS_COMMAND,
];

/** The lens's title above an element missing a UUID: lowercase, as the lenses beside it. */
export const ASSIGN_UUIDS_LENS_TITLE = "assign UUIDs";

/** The quick fix's title on a duplicate-UUID entry. */
export const RENEW_UUIDS_FIX_TITLE = "Give this element new UUIDs";

/** The quick fix on a missing-UUID warning: the lens's command, for the warned file's element. */
export const ASSIGN_UUIDS_FIX_TITLE = "Assign UUIDs";

/** The confirmation's one button. */
export const ASSIGN_UUIDS_BUTTON = "Assign";

/** The key every UUID-carrying kind declares (`element_identity.UUID_FIELD`). */
const UUID_KEY = "uuid";

/** One element, as `--element <layer>:<identity>` names it. */
export interface UuidElement {
  layer: string;
  identity: string;
}

/** The value of `--element`: `<layer>:<identity>`. */
export function elementArgument(element: UuidElement): string {
  return `${element.layer}:${element.identity}`;
}

/**
 * The element the buffer *text*, a file of *layer*, declares: its layer and the value of its
 * single column-0 identity line, never the file name (which differs under a `~N` suffix), or
 * `undefined` when the line is absent, repeated or refused.
 */
export function bufferElement(
  refs: References,
  text: string,
  layer: string,
): UuidElement | undefined {
  const facts = refs.layers.get(layer);
  const identity = facts === undefined ? undefined : topLevelScalar(text, facts.identityField);
  return identity?.status === "one" ? { layer, identity: identity.value } : undefined;
}

/**
 * The key paths of the list items of *kind* (a top-level kind of *layer*) whose member kinds
 * all declare `uuid`: each collection path with the item step. A map collection, and a list
 * whose member kinds differ on `uuid`, are not reached (none does at the current contract).
 */
function carryingItemPaths(refs: References, layer: string, kind: string): string[][] {
  return refs.collections
    .filter(
      (row) =>
        row.layer === layer &&
        row.collectionKind === "list" &&
        row.uuidMemberKinds.length > 0 &&
        row.uuidMemberKinds.length === row.memberKinds.length,
    )
    .flatMap((row) => row.paths.filter((entry) => entry.topKind === kind))
    .map((entry) => [...entry.path, MEMBER_STEP]);
}

/** Whether the list item opened on *line* has no `uuid` key of its own. */
function itemLacksUuid(shapes: ReadonlyArray<Readonly<LineShape>>, line: number): boolean {
  const extent = itemExtent(shapes, line);
  if (extent === undefined) {
    return false;
  }
  const keyCol = shapes[line].keyCol;
  for (let at = extent.first; at <= extent.last; at += 1) {
    const shape = shapes[at];
    if (
      shape.kind === "key" &&
      shape.key === UUID_KEY &&
      shape.keyCol === keyCol &&
      (at === line || shape.dashes.length === 0)
    ) {
      return false;
    }
  }
  return true;
}

/**
 * Whether the buffer *text*, a file of *layer*, lacks a UUID: its top-level kind declares
 * `uuid` and the file has no column-0 `uuid:` key, or a list item of a collection whose member
 * kinds declare `uuid` has no `uuid:` key of its own.
 *
 * Lexical, on navigation's line scanner. **Not reached:** flow-style mappings, anchors and
 * aliases, keys split over lines, an item whose first line holds no key (`-` alone), and a key
 * path the scanner refuses (a repeated key). There the answer can be wrong both ways; a run
 * then changes nothing and says so. It decides nothing about validity.
 */
export function lacksUuid(refs: References, text: string, layer: string): boolean {
  const facts = refs.layers.get(layer);
  const kind = facts === undefined ? undefined : topLevelKindOf(text, facts);
  if (facts === undefined || kind === undefined) {
    return false;
  }
  const top = facts.topLevelKinds.find((entry) => entry.kind === kind);
  if (top?.carriesUuid === true && topLevelScalar(text, UUID_KEY).status === "absent") {
    return true;
  }
  const itemPaths = carryingItemPaths(refs, layer, kind);
  if (itemPaths.length === 0) {
    return false;
  }
  const shapes = lineShapes(text);
  for (let line = 0; line < shapes.length; line += 1) {
    const shape = shapes[line];
    if (shape.kind !== "key" || shape.dashes.length !== 1) {
      continue;
    }
    const keyPath = keyPathAt(text, line);
    if (
      keyPath !== undefined &&
      itemPaths.some((itemPath) => sameKeyPath(itemPath, keyPath.slice(0, -1))) &&
      itemLacksUuid(shapes, line)
    ) {
      return true;
    }
  }
  return false;
}

/** The element the lens names: the buffer's element when it lacks a UUID, else `undefined`. */
export function uuidLensElement(
  refs: References,
  text: string,
  layer: string,
): UuidElement | undefined {
  const element = bufferElement(refs, text, layer);
  return element !== undefined && lacksUuid(refs, text, layer) ? element : undefined;
}

/** `swcraft uuid assign [--element <layer>:<identity>] [--dry-run] --project <manifest>`. */
export function uuidAssignArgv(
  manifestRelPath: string,
  options: { element?: UuidElement; dryRun?: boolean } = {},
): string[] {
  return [
    "uuid",
    "assign",
    ...(options.element === undefined ? [] : ["--element", elementArgument(options.element)]),
    ...(options.dryRun === true ? ["--dry-run"] : []),
    "--project",
    manifestRelPath,
  ];
}

/** `swcraft uuid renew --element <layer>:<identity> --project <manifest>`. */
export function uuidRenewArgv(manifestRelPath: string, element: UuidElement): string[] {
  return ["uuid", "renew", "--element", elementArgument(element), "--project", manifestRelPath];
}

/** How the file system spells one file: its links resolved, and whether it folds case. */
export interface PathSpelling {
  /** Resolves links (`fs.realpathSync.native`); may throw, and then the path is taken as given. */
  realpath(candidate: string): string;
  /** Whether the file system holding *directory* treats two spellings differing in case as one. */
  foldsCase(directory: string): boolean;
}

/**
 * Whether the file system holding *directory* folds case, probed rather than assumed from the
 * platform (a Mac volume may be case-sensitive, a Linux mount may fold): the same directory is
 * reached through its spelling with every letter's case swapped. A path with no letter to swap,
 * or one that cannot be read, answers `false`.
 */
export function probeFoldsCase(directory: string): boolean {
  const swapped = [...directory]
    .map((char) => (char === char.toLowerCase() ? char.toUpperCase() : char.toLowerCase()))
    .join("");
  if (swapped === directory) {
    return false;
  }
  try {
    const own = fs.statSync(directory);
    const other = fs.statSync(swapped);
    return own.dev === other.dev && own.ino === other.ino;
  } catch {
    return false;
  }
}

/** The file system's own spelling: `fs.realpathSync.native`, and the case probe per directory. */
export function fileSystemSpelling(): PathSpelling {
  const folds = new Map<string, boolean>();
  return {
    realpath: (candidate) => fs.realpathSync.native(candidate),
    foldsCase: (directory) => {
      let answer = folds.get(directory);
      if (answer === undefined) {
        answer = probeFoldsCase(directory);
        folds.set(directory, answer);
      }
      return answer;
    },
  };
}

/** The model-root-relative name of *file*, or `undefined` when *file* is not under *modelRoot*. */
function modelRelative(
  file: string,
  modelRoot: string,
  spelling: PathSpelling,
): string | undefined {
  const resolve = (candidate: string) => {
    try {
      return spelling.realpath(candidate);
    } catch {
      return candidate;
    }
  };
  const root = resolve(modelRoot);
  const real = resolve(file);
  const inside = (relative: string) =>
    relative !== "" && !relative.startsWith("..") && !path.isAbsolute(relative);
  const exact = path.relative(root, real);
  if (inside(exact)) {
    return exact;
  }
  if (!spelling.foldsCase(root)) {
    return undefined;
  }
  const folded = path.relative(root.toLowerCase(), real.toLowerCase());
  return inside(folded) ? folded : undefined;
}

/**
 * The refusal while a file under *modelRoot* has unsaved changes, naming the first by its
 * model-root-relative name, or `undefined`. The CLI reads and writes the saved files, so a run
 * would either miss the edit or be overwritten by the next save. A file reached through a link,
 * or through another spelling of its case where the file system folds case, is under the root.
 */
export function unsavedRefusal(
  dirtyFiles: readonly string[],
  modelRoot: string,
  spelling: PathSpelling,
): string | undefined {
  const inModel = dirtyFiles
    .map((file) => modelRelative(file, modelRoot, spelling))
    .filter((relative): relative is string => relative !== undefined)
    .map((relative) => relative.split(path.sep).join("/"))
    .sort();
  return inModel.length === 0
    ? undefined
    : `SWCraft: save or revert ${inModel[0]} first; it has unsaved changes, and swcraft uuid ` +
        "reads and writes the saved model files.";
}

/** What `swcraft uuid assign --dry-run` would do: its counts, from its first stdout line. */
export interface AssignCount {
  values: number;
  elements: number;
}

/** The dry run's sentence (`uuid_command.cmd_uuid`), held to the parity vector. */
const WOULD_ASSIGN = /^Would assign (\d+) UUID\(s\) in (\d+) element\(s\)/m;

/** The counts of a dry run's *stdout*, or `undefined` when it would assign nothing. */
export function assignDryRunCount(stdout: string): AssignCount | undefined {
  const match = WOULD_ASSIGN.exec(stdout);
  return match === null
    ? undefined
    : { values: Number.parseInt(match[1], 10), elements: Number.parseInt(match[2], 10) };
}

/** The one question before Assign UUIDs writes: the count, and that no value is replaced. */
export function assignConfirmation(count: AssignCount): string {
  return (
    `SWCraft: assign ${count.values} UUID(s) in ${count.elements} element(s)? ` +
    "No existing UUID is replaced."
  );
}

/** The decoded argument of the lens's and the quick fix's command, or `undefined`. */
export function decodeElement(arg: unknown): UuidElement | undefined {
  if (typeof arg !== "object" || arg === null) {
    return undefined;
  }
  const { layer, identity } = arg as Record<string, unknown>;
  return typeof layer === "string" &&
    layer !== "" &&
    typeof identity === "string" &&
    identity !== ""
    ? { layer, identity }
    : undefined;
}

/** What the UUID commands need from VS Code and the window. */
export interface UuidHelpHost {
  /** The open project, or `undefined` once the refusal is shown. */
  resolveManifestOrNotify(): ResolvedProject | undefined;
  /** The model root the manifest at *manifestPath* names, `undefined` when it cannot be read. */
  resolveModelRoot(manifestPath: string): string | undefined;
  /** Every open document with unsaved changes, as file paths. */
  dirtyFiles(): string[];
  /** How the file system spells a file, to judge whether an unsaved file is under the model root. */
  readonly spelling: PathSpelling;
  /** The `swcraft` executable to spawn. */
  executable(): string;
  /** Reveal the SWCraft output channel, keeping the editor's focus. */
  showChannel(): void;
  /** Run *task* under the run indicator of *commandId*, showing *text*. */
  withRunIndicator<T>(commandId: string, text: string, task: () => Promise<T>): Promise<T>;
  /** Spawn *executable* with *argv* in *cwd*, its command line and output echoed. */
  spawn(executable: string, argv: string[], cwd: string): Promise<SpawnCliResult>;
  /** *run*'s outcome on *commandId*; whether it succeeded. */
  recordCliOutcome(commandId: string, label: string, run: SpawnCliResult): boolean;
  /** An information notification; not awaited. */
  inform(message: string): void;
  /** A warning notification; not awaited. */
  warn(message: string): void;
  /** A modal question with one button; whether the button was pressed. */
  confirm(message: string, button: string): Promise<boolean>;
  /** The model check's run after a write: the Problems entries and the lenses read again. */
  recheck(executable: string, workspaceRoot: string, manifestRelPath: string): Promise<void>;
}

/** What each public method of {@link UuidHelp} reaches through its host. */
export const UUID_HELP_REACH: Readonly<Record<keyof UuidHelp, ViewMethodReach>> = {
  assignAll: { spawns: true, needsProject: true, showsIndicator: true },
  assignElement: { spawns: true, needsProject: true, showsIndicator: true },
  renewElement: { spawns: true, needsProject: true, showsIndicator: true },
};

/** The project a run reads and the executable it spawns. */
interface RunPlace {
  project: ResolvedProject;
  executable: string;
}

/**
 * The three UUID commands of one window. Every method is an arrow-function field, so a method
 * taken off the instance keeps it. Each refuses while a model file has unsaved changes, and
 * re-runs the model check after a write.
 */
export class UuidHelp {
  constructor(private readonly host: UuidHelpHost) {}

  /** The project, refused while a file under its model root has unsaved changes. */
  private place(): RunPlace | undefined {
    const project = this.host.resolveManifestOrNotify();
    if (project === undefined) {
      return undefined;
    }
    const modelRoot = this.host.resolveModelRoot(project.manifestPath);
    const refusal =
      modelRoot === undefined
        ? undefined
        : unsavedRefusal(this.host.dirtyFiles(), modelRoot, this.host.spelling);
    if (refusal !== undefined) {
      this.host.warn(refusal);
      return undefined;
    }
    return { project, executable: this.host.executable() };
  }

  /**
   * One run of *argv* under *commandId*'s indicator, the channel shown; the run when it
   * succeeded, else `undefined`.
   */
  private async spawnUnderIndicator(
    place: RunPlace,
    commandId: string,
    argv: string[],
  ): Promise<SpawnCliResult | undefined> {
    const { project, executable } = place;
    this.host.showChannel();
    const run = await this.host.withRunIndicator(commandId, describeRunning(commandId), () =>
      this.host.spawn(executable, argv, project.workspaceRoot),
    );
    return this.host.recordCliOutcome(commandId, SPAWNING_COMMAND_LABELS[commandId], run)
      ? run
      : undefined;
  }

  /** One writing run of *argv* under *commandId*'s indicator, then the model check on success. */
  private async write(place: RunPlace, commandId: string, argv: string[]): Promise<void> {
    if ((await this.spawnUnderIndicator(place, commandId, argv)) !== undefined) {
      const { project, executable } = place;
      await this.host.recheck(executable, project.workspaceRoot, project.manifestRelPath);
    }
  }

  /** A run of *commandId* for the element *arg* names, its argv built by *argvOf*. */
  private async elementRun(
    arg: unknown,
    commandId: string,
    argvOf: (manifestRelPath: string, element: UuidElement) => string[],
  ): Promise<void> {
    const place = this.place();
    const element = decodeElement(arg);
    if (place === undefined || element === undefined) {
      return;
    }
    await this.write(place, commandId, argvOf(place.project.manifestRelPath, element));
  }

  /** The lens's click: `swcraft uuid assign --element` for the element *arg* names. */
  readonly assignElement = (arg: unknown): Promise<void> =>
    this.elementRun(arg, ASSIGN_ELEMENT_UUIDS_COMMAND, (manifest, element) =>
      uuidAssignArgv(manifest, { element }),
    );

  /**
   * The quick fix: `swcraft uuid renew --element` for the element *arg* names, whose duplicated
   * UUIDs yield, and every other duplicate of the model repaired in the same run.
   */
  readonly renewElement = (arg: unknown): Promise<void> =>
    this.elementRun(arg, RENEW_ELEMENT_UUIDS_COMMAND, uuidRenewArgv);

  /**
   * `SWCraft: Assign UUIDs`: a dry run names the count, one modal asks, then `swcraft uuid
   * assign` writes the whole model, the unsaved-file refusal asked again just before it. Nothing
   * to assign is said and nothing is asked.
   */
  readonly assignAll = async (): Promise<void> => {
    const place = this.place();
    if (place === undefined) {
      return;
    }
    const { project } = place;
    const commandId = ASSIGN_UUIDS_COMMAND;
    const dryRun = await this.spawnUnderIndicator(
      place,
      commandId,
      uuidAssignArgv(project.manifestRelPath, { dryRun: true }),
    );
    if (dryRun === undefined) {
      return;
    }
    const count = assignDryRunCount(dryRun.stdout);
    if (count === undefined) {
      this.host.inform(`SWCraft: ${dryRun.stdout.split(/\r?\n/)[0].trim()}`);
      return;
    }
    if (!(await this.host.confirm(assignConfirmation(count), ASSIGN_UUIDS_BUTTON))) {
      return;
    }
    // A file edited while the dry run and the question were awaited is refused like one edited before.
    const writing = this.place();
    if (writing === undefined) {
      return;
    }
    await this.write(writing, commandId, uuidAssignArgv(writing.project.manifestRelPath));
  };
}
