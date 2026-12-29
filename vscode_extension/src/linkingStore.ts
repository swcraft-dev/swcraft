// The links store as the Link Requirements tab reads and writes it: each document's two files in
// `requirement-links/`, read into the core's state, and the approvals file written back as the
// store's Python writer writes it (`requirement_links.py`): the folder's `.gitignore` of `*` first,
// the document's lock, the bytes on disk compared with the bytes last read or written, an exclusive
// sibling, then a rename. Writes are queued and coalesced, and only a document an action changed
// since its file was last read or written is written. A write refused because the file changed on
// disk reloads the document; one that meets a held lock keeps the change and tries again.
//
// The lock is the approvals file's, `.<stem>.lock`, the one `swcraft links apply` takes
// (`trace_apply.py`'s `held_locks`), so the tab and Apply never write at once; `propose_links`
// writes the proposals file under a lock of its own and never waits on the tab.
//
// No `vscode` import: it runs under plain `node --test`.
//
// A store file the Python reader refuses and JSON.parse reads (a repeated key, `1.0` for an
// integer) is read by the core as unread, an approvals file never written: the link view's
// sentence refusing it as a whole is Python's verdict; a proposals file read again alone that holds
// either (`strictlyRead`) is left to the link view read again. A proposals file is never written
// here. A version above 2^53, which Python reads, is refused here, since it would be written back
// as another number.
//
// What it does not reach: a writer that ignores the lock, and one that holds a lock longer than
// DEAD_LOCK_SECONDS (its lock is taken over as dead, and both write); a file Python would refuse
// that changed after the link view was printed; on Windows a dangling link at the lock's name is
// followed by the exclusive create.

import { randomBytes } from "node:crypto";
import * as fs from "node:fs";
import * as path from "node:path";

import { writeFileExclusive } from "./exclusiveCreate";
import {
  APPROVALS_SUFFIX,
  type ApprovalsFile,
  approvalsFileOf,
  approvalsText,
  LINKS_STORE_DIRECTORY,
  LinkingReadError,
  type LinkingState,
  type LinkView,
  linkingState,
  PROPOSALS_SUFFIX,
  type Proposal,
  type ProposalsFile,
  parseApprovals,
  parseProposals,
  proposable,
  proposalLabels,
  reloadDocument,
  reloadProposals,
  type StoredDocument,
  type ViewDocument,
} from "./linkingCore";

/** The store folder's ignore file and that file's one line. */
export const GITIGNORE_FILE = ".gitignore";
export const GITIGNORE_TEXT = "*\n";
/** A lock or a takeover marker older than this, in seconds, was left by a run that died. */
export const DEAD_LOCK_SECONDS = 600;
/** A lock's takeover marker is the lock's name with this suffix; a marker is a lock too. */
export const TAKEOVER_SUFFIX = ".takeover";
/** The write queue's coalescing interval: a burst of actions is one write. */
export const LINKING_WRITE_DELAY_MS = 250;
/** How long a write that met a held lock waits before it tries again. */
export const LINKING_LOCK_RETRY_MS = 1000;
/** How many times a write that met a held lock tries again before the tab says it is not saved yet. */
export const LINKING_LOCK_RETRIES = 8;

/** A store file's project-relative name. */
function storeFileName(stem: string, suffix: string): string {
  return `${LINKS_STORE_DIRECTORY}/${stem}${suffix}`;
}

/** The file name of the document *stem*'s lock in the store. */
export function lockName(stem: string): string {
  return `.${stem}.lock`;
}

/** The line a write refused by a file changed on disk shows: the document is read again. */
export function notSavedLine(name: string): string {
  return `SWCraft: your last change in ${name} was not saved: another write of its approvals came first. It now shows what is on disk.`;
}

/**
 * The line when a write met a held lock at every try: the change stays in the tab, and the next
 * action, run or close tries again.
 */
export function notSavedYetLine(name: string): string {
  return `SWCraft: your last change in ${name} is not saved yet: another program is writing its approvals. The tab keeps it and saves it with your next change.`;
}

/** The line when the last write before the window closes meets a held lock: nothing tries again. */
export function lockHeldLine(name: string): string {
  return `SWCraft: your last change in ${name} was not saved: another program was writing its approvals.`;
}

/** The line a write that failed shows, with the system's error code and no location. */
export function writeFailedLine(name: string, error: unknown): string {
  const code = errorCode(error) ?? "error";
  return `SWCraft: your last change in ${name} was not saved (${code}). It now shows what is on disk.`;
}

/** A write refused by the store's rules: a held lock, or a file changed since it was read. */
export class StoreWriteRefusal extends Error {}

/**
 * A write refused because another holder has the lock: nothing was read or written, so the change
 * can be tried again as it is.
 */
export class StoreLockHeld extends StoreWriteRefusal {}

// --- The lock -----------------------------------------------------------------------

/**
 * The lock's seams: a file's age in seconds, `null` when it cannot be read; the exclusive create of
 * a lock or a marker, which returns its descriptor (Node's `openSync(file, "wx")` when absent); and
 * the token's write through that descriptor (`fs.writeFileSync` when absent).
 */
export interface LockSeams {
  age(file: string): number | null;
  create?(file: string): number;
  writeToken?(descriptor: number, token: string): void;
}

/** The seconds since *file* was modified, `null` when it cannot be read (gone, or busy on Windows). */
export function lockAge(file: string): number | null {
  try {
    return (Date.now() - fs.lstatSync(file).mtimeMs) / 1000;
  } catch {
    return null;
  }
}

const REAL_SEAMS: LockSeams = { age: lockAge };

/** The random bytes of a lock's token, written as 32 hex digits with no line end, as Python's. */
const TOKEN_BYTES = 16;
/** The random bytes of an approvals file's sibling name, written as 16 hex digits. */
const SIBLING_BYTES = 8;

function errorCode(error: unknown): string | undefined {
  return (error as NodeJS.ErrnoException | undefined)?.code;
}

/** Whether Node names *error* a permission error, as Python's `PermissionError` covers both codes. */
function isPermissionError(error: unknown): boolean {
  const code = errorCode(error);
  return code === "EPERM" || code === "EACCES";
}

/**
 * Remove the lock *file* this call has just created and closed; never masks the error that caused it.
 *
 * By name, not by identity: on Windows libuv's `fstat` of a descriptor and `lstat` of a path disagree
 * on the same file (`exclusiveCreate.ts::removeIfCreated`), which left the lock behind. The name is
 * still this call's: a lock younger than {@link DEAD_LOCK_SECONDS} is removed by no one else, unless
 * a holder alive past it lets a taker remove this one and create its own in between, the module's
 * stated limit, under which {@link release} too may remove another's lock. Python's cleanup
 * (`exclusive_create.py::_discard`) compares the identity, `fstat` with `lstat`, which CPython
 * reports alike on Windows; it differs from this one only under that limit. A failed removal is
 * silent, as the module reports nothing but the write's error: the lock goes dead and is taken over.
 */
function discard(file: string): void {
  try {
    fs.unlinkSync(file);
  } catch {
    // Left in place: the error that caused the removal is the one raised.
  }
}

/**
 * Create *file* exclusively holding a fresh random token and return it; `null` when any entry is
 * at the name. A failing token write or close removes the file it created and throws.
 */
function createLock(file: string, seams: LockSeams): string | null {
  const token = randomBytes(TOKEN_BYTES).toString("hex");
  let descriptor: number;
  try {
    descriptor = seams.create === undefined ? fs.openSync(file, "wx") : seams.create(file);
  } catch (error) {
    if (errorCode(error) === "EEXIST") {
      return null;
    }
    // Windows refuses a create over a file deleted while still open (delete pending), whose name is
    // still listed: that is a lock being freed, so held; with no entry at the name the error is a real one.
    if (
      isPermissionError(error) &&
      fs.readdirSync(path.dirname(file)).includes(path.basename(file))
    ) {
      return null;
    }
    throw error;
  }
  // Outside the handler: a failing write or close is this run's own error, never another holder's lock.
  // The descriptor is closed before every removal: Windows refuses to remove, or leaves delete pending,
  // a file whose handle is open.
  try {
    (seams.writeToken ?? writeToken)(descriptor, token);
  } catch (error) {
    try {
      fs.closeSync(descriptor);
    } finally {
      discard(file);
    }
    throw error;
  }
  try {
    fs.closeSync(descriptor);
  } catch (error) {
    discard(file);
    throw error;
  }
  return token;
}

function writeToken(descriptor: number, token: string): void {
  fs.writeFileSync(descriptor, token, { encoding: "ascii" });
}

/** The first *count* bytes of *file*, fewer at its end. */
function readHead(file: string, count: number): Buffer {
  const descriptor = fs.openSync(file, "r");
  try {
    const head = Buffer.alloc(count);
    let filled = 0;
    while (filled < count) {
      const read = fs.readSync(descriptor, head, filled, count - filled, null);
      if (read === 0) {
        break;
      }
      filled += read;
    }
    return head.subarray(0, filled);
  } finally {
    fs.closeSync(descriptor);
  }
}

/**
 * Remove the lock *file* while it still holds *token*; an unreadable or other content leaves it to
 * go dead. The token is compared, never the file's identity, because a system may give a removed
 * file's inode to the next file created. Reading and removing are two steps: a lock taken over in
 * between, which only a holder past {@link DEAD_LOCK_SECONDS} allows, is still removed.
 */
function release(file: string, token: string): void {
  const expected = Buffer.from(token, "ascii");
  try {
    if (readHead(file, expected.length + 1).equals(expected)) {
      fs.unlinkSync(file);
    }
  } catch {
    // Left in place: it goes dead and is taken over.
  }
}

/**
 * Take the lock *file* and return its token; `null` when it is held. A lock older than
 * {@link DEAD_LOCK_SECONDS} is taken over under its takeover marker (taken by this same rule): only
 * the marker's holder removes a lock it did not create, and only after finding it dead again under
 * the marker, so a lock created since is never removed by the taker, unless the dead lock's holder
 * is still alive past {@link DEAD_LOCK_SECONDS}: it may free its lock between the second look and
 * the removal, and a third writer create the one removed.
 */
function take(file: string, seams: LockSeams): string | null {
  const created = createLock(file, seams);
  if (created !== null) {
    return created;
  }
  const age = seams.age(file);
  if (age === null || age <= DEAD_LOCK_SECONDS) {
    return null;
  }
  const marker = `${file}${TAKEOVER_SUFFIX}`;
  const holding = take(marker, seams);
  if (holding === null) {
    return null;
  }
  try {
    const again = seams.age(file);
    if (again !== null) {
      if (again <= DEAD_LOCK_SECONDS) {
        return null; // taken over, or freed and taken, since the first look
      }
      try {
        fs.unlinkSync(file);
      } catch (error) {
        if (errorCode(error) !== "ENOENT") {
          return null; // busy (Windows): refused, nothing removed
        }
      }
    }
    return createLock(file, seams);
  } finally {
    release(marker, holding);
  }
}

/**
 * Run *action* holding the lock of the document *stem* in the store *directory*, then free it if it
 * is still this holder's. A held lock throws a {@link StoreWriteRefusal} and runs nothing.
 */
export function holdingLock<T>(
  directory: string,
  stem: string,
  action: () => T,
  seams: LockSeams = REAL_SEAMS,
): T {
  const lock = path.join(directory, lockName(stem));
  const created = take(lock, seams);
  if (created === null) {
    throw new StoreLockHeld(
      `another write of this document is under way (${LINKS_STORE_DIRECTORY}/${lockName(stem)} exists)`,
    );
  }
  try {
    return action();
  } finally {
    release(lock, created);
  }
}

// --- Reading ------------------------------------------------------------------------

function readBytes(file: string): Buffer | null {
  try {
    return fs.readFileSync(file);
  } catch (error) {
    if (errorCode(error) === "ENOENT") {
      return null;
    }
    throw error;
  }
}

interface ReadFile<T> {
  content: T | null;
  bytes: Buffer | null;
  /** Whether the file is absent or was read. */
  read: boolean;
}

/** Read one store file of *viewDocument*, adding a line to *lines* when it cannot be read. */
function readStoreFile<T extends { document: string | null }>(
  projectDir: string,
  viewDocument: ViewDocument,
  suffix: string,
  parse: (text: string, file: string) => T,
  lines: string[],
): ReadFile<T> {
  const file = storeFileName(viewDocument.stem, suffix);
  let bytes: Buffer | null;
  try {
    bytes = readBytes(path.join(projectDir, file));
  } catch (error) {
    lines.push(`${file}: cannot be read (${errorCode(error) ?? "error"})`);
    return { content: null, bytes: null, read: false };
  }
  if (bytes === null) {
    return { content: null, bytes: null, read: true };
  }
  let text: string;
  try {
    // A byte-order mark is kept, so JSON.parse refuses it as the Python reader does.
    text = new TextDecoder("utf-8", { fatal: true, ignoreBOM: true }).decode(bytes);
  } catch (error) {
    if (!(error instanceof TypeError)) {
      throw error;
    }
    lines.push(`${file}: not UTF-8`);
    return { content: null, bytes, read: false };
  }
  try {
    const content = parse(text, file);
    if (content.document !== viewDocument.document) {
      throw new LinkingReadError(`${file}: its document is another document's`);
    }
    return { content, bytes, read: true };
  } catch (error) {
    if (!(error instanceof LinkingReadError)) {
      throw error;
    }
    lines.push(error.message);
    return { content: null, bytes, read: false };
  }
}

/** What the tab read of one document: its two files, and each file's bytes. */
export interface ReadDocument {
  stored: StoredDocument;
  /** The approvals file's bytes as read; `null` when it is absent or cannot be read. */
  approvalsBytes: Buffer | null;
  /** The proposals file's bytes as read; `null` when it is absent or cannot be read. */
  proposalsBytes: Buffer | null;
}

/**
 * The proposals file's own modification time, in milliseconds: when the AI's last part was saved,
 * the row says; `null` when it cannot be read.
 */
function modifiedAt(projectDir: string, stem: string): number | null {
  try {
    return fs.statSync(path.join(projectDir, storeFileName(stem, PROPOSALS_SUFFIX))).mtimeMs;
  } catch {
    return null;
  }
}

/** Read the two store files of *viewDocument* in the project *projectDir*; an absent file holds nothing. */
export function readStoredDocument(projectDir: string, viewDocument: ViewDocument): ReadDocument {
  const lines: string[] = [];
  const proposals = readStoreFile<ProposalsFile>(
    projectDir,
    viewDocument,
    PROPOSALS_SUFFIX,
    parseProposals,
    lines,
  );
  const approvals = readStoreFile<ApprovalsFile>(
    projectDir,
    viewDocument,
    APPROVALS_SUFFIX,
    parseApprovals,
    lines,
  );
  return {
    stored: {
      proposals: proposals.content,
      approvals: approvals.content,
      lines,
      writable: approvals.read,
      proposalsSavedAt:
        proposals.content === null ? null : modifiedAt(projectDir, viewDocument.stem),
    },
    approvalsBytes: approvals.bytes,
    proposalsBytes: proposals.bytes,
  };
}

// --- Writing ------------------------------------------------------------------------

/** Create the store's folder if needed, and its `.gitignore` of `*` if missing; return the folder. */
export function ensureStore(projectDir: string): string {
  const directory = path.join(projectDir, LINKS_STORE_DIRECTORY);
  try {
    fs.mkdirSync(directory);
  } catch (error) {
    if (errorCode(error) !== "EEXIST" || !fs.statSync(directory).isDirectory()) {
      throw error;
    }
  }
  try {
    writeFileExclusive(path.join(directory, GITIGNORE_FILE), GITIGNORE_TEXT);
  } catch (error) {
    if (errorCode(error) !== "EEXIST") {
      throw error;
    }
  }
  return directory;
}

function sameBytes(left: Buffer | null, right: Buffer | null): boolean {
  return left === null || right === null ? left === right : left.equals(right);
}

/**
 * Write *data* as the document *stem*'s approvals file under its lock, if the file on disk still
 * holds *expected* (`null`: absent); a held lock or a difference throws a {@link StoreWriteRefusal}.
 */
export function writeApprovalsFile(
  projectDir: string,
  stem: string,
  data: Buffer,
  expected: Buffer | null,
  seams: LockSeams = REAL_SEAMS,
): void {
  const directory = ensureStore(projectDir);
  const final = path.join(directory, `${stem}${APPROVALS_SUFFIX}`);
  const suffix = randomBytes(SIBLING_BYTES).toString("hex");
  const sibling = path.join(directory, `.${stem}${APPROVALS_SUFFIX}.${suffix}.tmp`);
  holdingLock(
    directory,
    stem,
    () => {
      try {
        if (!sameBytes(readBytes(final), expected)) {
          throw new StoreWriteRefusal("changed on disk since it was read");
        }
        fs.writeFileSync(sibling, data, { flag: "wx" });
        fs.renameSync(sibling, final);
      } finally {
        fs.rmSync(sibling, { force: true });
      }
    },
    seams,
  );
}

/**
 * Whether the link view *view* the state *state* was read with places every proposal of
 * *proposals*, document *index*'s proposals file read again: its requirement is one of the
 * document's in the view, every element it names but *No element* is one of the state's, and its
 * link and context fingerprints are the view's, or the proposal is one the file held at the last
 * read (*before*, its bytes then), fingerprints included. The agent reads the model as it is now; a
 * proposal made since the view against an element, a requirement text or team fields the view does
 * not hold would be read as one naming an element gone, one changed since proposed, or one to
 * propose again. What it does not reach: an element or a requirement the model lost since the view,
 * which the view still holds.
 */
function placesAll(
  view: LinkView,
  index: number,
  state: LinkingState,
  proposals: ProposalsFile | null,
  before: Buffer | null,
): boolean {
  const document = view.documents[index]?.document;
  const viewed = new Map(
    view.requirements
      .filter((requirement) => (requirement.document ?? null) === document)
      .map((requirement) => [requirement.id, requirement]),
  );
  const held = new Set(proposedBefore(before));
  return (proposals?.proposals ?? []).every((proposal) => {
    const requirement = viewed.get(proposal.requirement);
    return (
      requirement !== undefined &&
      proposalLabels(proposal).every((label) => proposable(label, state.elements)) &&
      ((proposal.fingerprint === requirement.fingerprint &&
        proposal.context === requirement.context) ||
        held.has(proposalKey(proposal)))
    );
  });
}

/** A JSON string, and a JSON number or literal, from where a sticky search starts. */
const JSON_STRING = /"(?:[^"\\]|\\.)*"/y;
const JSON_WORD = /[-+0-9.a-zA-Z]+/y;

/**
 * Whether *bytes*, a store file JSON.parse read, is read by Python's strict reader too: no key twice
 * in one object, and no number written with a fraction or an exponent, which Python reads as a
 * float and no field of a store file takes.
 */
export function strictlyRead(bytes: Buffer | null): boolean {
  const text = bytes === null ? "" : bytes.toString("utf8");
  const objects: (Set<string> | null)[] = [];
  let key = false;
  for (let at = 0; at < text.length; at += 1) {
    const char = text[at];
    const search = char === '"' ? JSON_STRING : /[-0-9tfn]/.test(char) ? JSON_WORD : null;
    if (search !== null) {
      search.lastIndex = at;
      const token = search.exec(text)?.[0] ?? char;
      const keys = objects.at(-1);
      if (key && keys) {
        const name = JSON.parse(token) as string;
        if (keys.has(name)) {
          return false;
        }
        keys.add(name);
      }
      if (search === JSON_WORD && /^-?[0-9]/.test(token) && /[.eE]/.test(token)) {
        return false;
      }
      key = false;
      at += token.length - 1;
    } else if (char === "{" || char === "[") {
      objects.push(char === "{" ? new Set() : null);
      key = char === "{";
    } else if (char === "}" || char === "]") {
      objects.pop();
    } else if (char === ",") {
      key = objects.at(-1) instanceof Set;
    }
  }
  return true;
}

/** *proposal*'s requirement and its link and context fingerprints, as one key. */
function proposalKey(proposal: Proposal): string {
  return `${proposal.requirement}\u0000${proposal.fingerprint}\u0000${proposal.context ?? ""}`;
}

/** Each proposal's key ({@link proposalKey}) in the proposals file *bytes*; none when it cannot be read. */
function proposedBefore(bytes: Buffer | null): string[] {
  if (bytes === null) {
    return [];
  }
  try {
    const text = new TextDecoder("utf-8", { fatal: true, ignoreBOM: true }).decode(bytes);
    return parseProposals(text, PROPOSALS_SUFFIX).proposals.map(proposalKey);
  } catch {
    return [];
  }
}

/** The store's options: the refused-write callback of a timed flush, the seams. */
export interface LinkingStoreOptions {
  /** Called with each line of a flush the timer ran. */
  onRefused?: (line: string) => void;
  seams?: LockSeams;
}

/**
 * One project's tab state over the store: {@link load} reads it, {@link changed} queues the
 * approvals written {@link LINKING_WRITE_DELAY_MS} after the last action, {@link flush} writes now,
 * {@link rereadProposals} reads the proposals files an agent wrote, {@link close} ends it with its tab.
 */
export class LinkingStore {
  private view: LinkView | undefined;
  private current: LinkingState | undefined;
  /** The bytes last read from or written to each document's approvals file, by stem. */
  private readonly bytes = new Map<string, Buffer | null>();
  /** The bytes last read from each document's proposals file, by stem. */
  private readonly proposalsBytes = new Map<string, Buffer | null>();
  /** The parts handed in at each document's last read, and when the store first saw that many. */
  private readonly handedIn = new Map<string, { parts: number; savedAt: number | null }>();
  private timer: ReturnType<typeof setTimeout> | undefined;
  /** The tries again of writes that met a held lock, since one last went through or gave up. */
  private retries = 0;
  /** Whether {@link close} ran: the store writes nothing more and arms no timer. */
  private closed = false;

  constructor(
    private readonly projectDir: string,
    private readonly options: LinkingStoreOptions = {},
  ) {}

  /** The state shown; `undefined` before {@link load}. */
  get state(): LinkingState | undefined {
    return this.current;
  }

  /**
   * Read every document's store files beside *view* into a fresh state, one generation past the state
   * it replaces. A document with approvals not yet saved, whose approvals file is still as last read
   * or written (a write that met a held lock), keeps them, still to save; one whose file another
   * program changed meanwhile shows the file, with {@link notSavedLine} to the refusal callback.
   */
  load(view: LinkView): LinkingState {
    this.cancel();
    const before = this.current;
    const stores = new Map<string, StoredDocument>();
    const kept = new Set<string>();
    const lost: string[] = [];
    for (const document of view.documents) {
      const read = this.read(document);
      const was = before?.docs.find((doc) => doc.stem === document.stem);
      if (before !== undefined && was?.unsaved && was.writable) {
        if (
          read.stored.writable &&
          sameBytes(read.approvalsBytes, this.bytes.get(was.stem) ?? null)
        ) {
          read.stored.approvals = approvalsFileOf(before, was);
          kept.add(was.stem);
        } else {
          lost.push(was.name);
        }
      }
      stores.set(document.stem, read.stored);
      this.bytes.set(document.stem, read.approvalsBytes);
      this.proposalsBytes.set(document.stem, read.proposalsBytes);
    }
    this.view = view;
    const generation = before === undefined ? 0 : before.generation + 1;
    this.current = linkingState(view, stores, generation);
    for (const doc of this.current.docs) {
      doc.unsaved = kept.has(doc.stem);
    }
    if (kept.size > 0) {
      this.arm(LINKING_WRITE_DELAY_MS);
    }
    for (const name of lost) {
      this.options.onRefused?.(notSavedLine(name));
    }
    return this.current;
  }

  /**
   * Read *document*'s store files; the proposals file's time moves only when its parts handed in
   * grew, so a part handed out, which writes the file too, does not date the last part saved. What
   * it does not reach: a part handed out before the store first read the file dates it.
   */
  private read(document: ViewDocument): ReadDocument {
    const read = readStoredDocument(this.projectDir, document);
    const parts = read.stored.proposals?.parts.length;
    if (parts === undefined) {
      this.handedIn.delete(document.stem);
      return read;
    }
    const known = this.handedIn.get(document.stem);
    if (known !== undefined && known.parts === parts) {
      read.stored.proposalsSavedAt = known.savedAt;
    } else {
      this.handedIn.set(document.stem, { parts, savedAt: read.stored.proposalsSavedAt ?? null });
    }
    return read;
  }

  /** An action changed the state: write what changed once the actions pause. */
  changed(): void {
    this.retries = 0;
    this.arm(LINKING_WRITE_DELAY_MS);
  }

  /** Run a flush after *delay*, its lines to the refusal callback, in place of any queued one. */
  private arm(delay: number): void {
    this.cancel();
    if (this.closed) {
      return;
    }
    this.timer = setTimeout(() => {
      this.timer = undefined;
      for (const line of this.flush()) {
        this.options.onRefused?.(line);
      }
    }, delay);
  }

  /**
   * Whether a document's store file on disk differs from the bytes last read or written: a write
   * of another program. A file that cannot be read now differs only from one that was read.
   */
  changedOnDisk(): boolean {
    return (this.view?.documents ?? []).some(
      (document) =>
        this.differs(document.stem, APPROVALS_SUFFIX, this.bytes) ||
        this.differs(document.stem, PROPOSALS_SUFFIX, this.proposalsBytes),
    );
  }

  private differs(
    stem: string,
    suffix: string,
    known: ReadonlyMap<string, Buffer | null>,
  ): boolean {
    const last = known.get(stem) ?? null;
    try {
      return !sameBytes(readBytes(path.join(this.projectDir, storeFileName(stem, suffix))), last);
    } catch {
      return last !== null;
    }
  }

  /**
   * When only proposals files changed on disk since they were read (an agent's part): read each
   * such document's store files again without the link view (the core's {@link reloadProposals}:
   * each row over the approval it read, with what the person made of it since), and answer `true`.
   * Answers `false`, putting nothing in the state, when an approvals file changed too, when the link view's sentences name a
   * changed proposals file (a file it refused, or an entry it names), when a proposals file read is
   * one Python's strict reader refuses and JSON.parse reads ({@link strictlyRead}), or when the link
   * view cannot place a proposal read ({@link placesAll}): the link view is to be read again.
   */
  rereadProposals(): boolean {
    const view = this.view;
    const state = this.current;
    if (view === undefined || state === undefined) {
      return false;
    }
    const documents = view.documents.flatMap((document, index) =>
      this.differs(document.stem, PROPOSALS_SUFFIX, this.proposalsBytes)
        ? [{ document, index }]
        : [],
    );
    const named = (stem: string) =>
      view.problems.some((line) => line.startsWith(storeFileName(stem, PROPOSALS_SUFFIX)));
    if (
      documents.length === 0 ||
      documents.some(({ document }) => named(document.stem)) ||
      view.documents.some((document) => this.differs(document.stem, APPROVALS_SUFFIX, this.bytes))
    ) {
      return false;
    }
    const reads = documents.map(({ document, index }) => ({ index, read: this.read(document) }));
    if (
      reads.some(
        ({ index, read }) =>
          !sameBytes(read.approvalsBytes, this.bytes.get(view.documents[index].stem) ?? null) ||
          (read.stored.proposals !== null && !strictlyRead(read.proposalsBytes)) ||
          !placesAll(
            view,
            index,
            state,
            read.stored.proposals,
            this.proposalsBytes.get(view.documents[index].stem) ?? null,
          ),
      )
    ) {
      return false;
    }
    for (const { index, read } of reads) {
      this.proposalsBytes.set(view.documents[index].stem, read.proposalsBytes);
      reloadProposals(state, view, index, read.stored);
    }
    return true;
  }

  /** Stop the queue's timer; nothing queued is written. */
  private cancel(): void {
    if (this.timer !== undefined) {
      clearTimeout(this.timer);
      this.timer = undefined;
    }
  }

  /**
   * Write each document an action changed since its file was last read or written (`unsaved`) whose
   * approvals differ from that file's last bytes, now. A write refused because the file changed on
   * disk, or one that failed, reloads its document and gives one line. A write that met a held lock
   * keeps the change, `unsaved`, its undo steps and all: it is tried again after
   * {@link LINKING_LOCK_RETRY_MS}, up to {@link LINKING_LOCK_RETRIES} times, then gives
   * {@link notSavedYetLine}; {@link finalFlush} (the tab or the window closes) does not try it again.
   * After {@link close} it writes nothing and gives no line. A document no action changed is never
   * written, even when its file is not in the canonical form; a file that could not be read is never
   * written; and no file is created for a document without approvals.
   */
  flush(): string[] {
    const { lines, held } = this.writeChanged();
    if (held.length > 0 && this.retries < LINKING_LOCK_RETRIES) {
      this.retries += 1;
      this.arm(LINKING_LOCK_RETRY_MS);
      return lines;
    }
    this.retries = 0;
    return [...lines, ...held.map(notSavedYetLine)];
  }

  /**
   * {@link flush} when the tab or the window closes: a write that met a held lock is not tried
   * again and gives {@link lockHeldLine}.
   */
  finalFlush(): string[] {
    const { lines, held } = this.writeChanged();
    this.retries = 0;
    return [...lines, ...held.map(lockHeldLine)];
  }

  /**
   * The writes of {@link flush}, the queued one cancelled: the lines of the writes refused or
   * failed, and the names of the documents whose write met a held lock.
   */
  private writeChanged(): { lines: string[]; held: string[] } {
    this.cancel();
    const lines: string[] = [];
    const held: string[] = [];
    const state = this.current;
    if (state === undefined || this.closed) {
      return { lines, held };
    }
    state.docs.forEach((doc, index) => {
      if (!doc.writable || !doc.unsaved) {
        return;
      }
      const file = approvalsFileOf(state, doc);
      const last = this.bytes.get(doc.stem) ?? null;
      const data = Buffer.from(approvalsText(file), "utf8");
      // A file holding no approval is empty: nothing to create.
      if ((last === null && file.approvals.length === 0) || sameBytes(data, last)) {
        doc.unsaved = false; // what the file holds, or nothing to create
        return;
      }
      try {
        writeApprovalsFile(this.projectDir, doc.stem, data, last, this.options.seams);
        this.bytes.set(doc.stem, data);
        doc.unsaved = false;
      } catch (error) {
        if (error instanceof StoreLockHeld) {
          held.push(doc.name);
          return;
        }
        lines.push(
          error instanceof StoreWriteRefusal
            ? notSavedLine(doc.name)
            : writeFailedLine(doc.name, error),
        );
        this.reload(index);
      }
    });
    return { lines, held };
  }

  /**
   * The tab closed: {@link finalFlush}, its lines returned; then the store writes nothing more and
   * arms no timer, so no retry outlives the tab and no line of it reaches another tab. A tab opened
   * again reads the store anew.
   */
  close(): string[] {
    const lines = this.finalFlush();
    this.closed = true;
    return lines;
  }

  /** Read document *index*'s store files again into the state. */
  private reload(index: number): void {
    const view = this.view;
    const state = this.current;
    const document = view?.documents[index];
    if (view === undefined || state === undefined || document === undefined) {
      return;
    }
    const read = this.read(document);
    this.bytes.set(document.stem, read.approvalsBytes);
    this.proposalsBytes.set(document.stem, read.proposalsBytes);
    reloadDocument(state, view, index, read.stored);
  }
}
