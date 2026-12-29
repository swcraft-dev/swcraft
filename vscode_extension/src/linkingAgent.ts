// The AI agent's part of the *Link Requirements* tab, in words: the prompt *Propose links* puts
// in the agent's chat, the client line, its progress over a document, the time its last part was
// saved and *Not here*'s shortlist.
//
// No `vscode` import. It reads the core's state and rows and imports the core; the core does not
// import it, so no import cycle forms. What the core reads of the AI agent stays there: the
// proposals file's record (`agentRecord`).

import { codePointOrder } from "./canonicalJson";
import {
  type AgentRecord,
  formatCount,
  isolated,
  type LinkDocument,
  type LinkingState,
  type LinkRow,
  NO_ELEMENT,
} from "./linkingCore";

/**
 * The prompt *Propose links* puts in the agent's chat, the same for every client and every model:
 * the document by its value, or by its store stem when it has none (as the tool reads either).
 */
export function proposePrompt(doc: LinkDocument): string {
  const name = doc.document ?? doc.stem;
  return `Propose requirement links for the document "${name}" with SWCraft's propose_links tool, part by part, until it answers done.`;
}

/** Whether *model*, as the agent handed it in, names a model: not absent, blank or *unknown*. */
function knownModel(model: string | null): model is string {
  return model !== null && model.trim() !== "" && model.trim().toLowerCase() !== "unknown";
}

/**
 * The client line: who proposed, the client the MCP handshake named (observed) under its label in
 * *labels*, else under its own name; then the model the agent says it runs, as its own statement
 * and only when it names one (no client tells a server which model it runs).
 */
export function clientLine(
  agent: AgentRecord,
  labels: Readonly<Record<string, string>> = {},
): string {
  const by =
    agent.client === null
      ? "a client that gave no name"
      : Object.hasOwn(labels, agent.client)
        ? labels[agent.client]
        : isolated(agent.client);
  return knownModel(agent.model)
    ? `Proposed by ${by}; the agent says it runs ${isolated(agent.model)}.`
    : `Proposed by ${by}.`;
}

/**
 * The line a view of *doc*'s AI proposals shows about the agent, its client line; `null` before its
 * first part.
 */
export function agentLine(state: LinkingState, doc: LinkDocument): string | null {
  const agent = doc.agent;
  if (agent === null || agent.parts === 0) {
    return null;
  }
  return clientLine(agent, state.clientLabels);
}

/**
 * The AI's progress over *doc*, as `propose_links` counts it (`requirement_link_parts.py::_progress`):
 * *proposed*, the requirements with a proposal of the AI's that holds now ({@link LinkRow.hasProposal})
 * and was made for their team fields now, unless settled ({@link settled}); *total*, those and the
 * requirements not settled and with no such proposal. A proposal made for other team fields is still
 * shown, and counted as not proposed. What holds the two alike is the rule alone: no shared vector runs
 * both, which would take a fixture the Python generator of `fixtures/linking/` writes.
 */
export function aiProgress(doc: LinkDocument): { proposed: number; total: number } {
  let proposed = 0;
  let total = 0;
  for (const rows of doc.byRequirement.values()) {
    const holds = rows.some((row) => row.hasProposal);
    if (holds && (!otherFields(rows) || settled(rows))) {
      proposed += 1;
      total += 1;
    } else if (!settled(rows)) {
      total += 1;
    }
  }
  return { proposed, total };
}

/**
 * Whether a requirement of *rows* is never proposed again: an approval read, one made since, or a
 * link in the model.
 */
function settled(rows: readonly LinkRow[]): boolean {
  return rows.some(
    (row) => row.stored !== null || row.to !== null || row.requirement.links.length > 0,
  );
}

/** Whether the proposal of a requirement of *rows* that holds was made for other team fields. */
function otherFields(rows: readonly LinkRow[]): boolean {
  return rows.some((row) => row.hasProposal && row.contextChanged);
}

/**
 * Whether *doc* holds a requirement whose shown proposal was made for other team fields and is not
 * settled: `propose_links` proposes it again, so *Propose links* stays offered.
 */
export function proposedForOtherFields(doc: LinkDocument): boolean {
  return [...doc.byRequirement.values()].some((rows) => otherFields(rows) && !settled(rows));
}

/** The local time *at* as `14:02`, and on another day than *now* as `on 2026-12-23 at 14:02`. */
function savedWhen(at: Date, now: Date): string {
  const two = (value: number) => String(value).padStart(2, "0");
  const time = `${two(at.getHours())}:${two(at.getMinutes())}`;
  const sameDay =
    at.getFullYear() === now.getFullYear() &&
    at.getMonth() === now.getMonth() &&
    at.getDate() === now.getDate();
  return sameDay
    ? `at ${time}`
    : `on ${at.getFullYear()}-${two(at.getMonth() + 1)}-${two(at.getDate())} at ${time}`;
}

/**
 * The lines a document's row shows while an agent proposes for it, or after: *The AI has proposed
 * N of M.* and, when the proposals file's time is known, *The AI's last part was saved at 14:02.*
 * (its own modification time); none before a part was handed out.
 */
export function aiRowLines(doc: LinkDocument, now: Date): string[] {
  const agent = doc.agent;
  if (agent === null || (agent.parts === 0 && !agent.open)) {
    return [];
  }
  const { proposed, total } = aiProgress(doc);
  const lines = [`The AI has proposed ${formatCount(proposed)} of ${formatCount(total)}.`];
  if (agent.parts > 0 && agent.savedAt !== null) {
    lines.push(`The AI's last part was saved ${savedWhen(new Date(agent.savedAt), now)}.`);
  }
  return lines;
}

/** How many of the AI's current group proposals elements may *Not here* offer. */
const SHORTLIST = 3;

/**
 * The elements *Not here* offers on a row of the AI's group *except*: the three with the most AI
 * group proposals in *doc* other than *except*, ties in code point order; never *no element*. A
 * count of the AI's own proposals: SWCraft ranks no element by text.
 */
export function aiShortlist(doc: LinkDocument, except: string): string[] {
  const counts = new Map<string, number>();
  for (const row of doc.rows) {
    const label = row.aiGroup;
    if (label !== null && label !== NO_ELEMENT && label !== except) {
      counts.set(label, (counts.get(label) ?? 0) + 1);
    }
  }
  return [...counts]
    .sort((a, b) => b[1] - a[1] || codePointOrder(a[0], b[0]))
    .slice(0, SHORTLIST)
    .map(([label]) => label);
}
