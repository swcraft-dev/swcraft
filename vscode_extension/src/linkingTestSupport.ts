// What the Link Requirements tab's tests share: the committed fixture `src/fixtures/linking/` (one
// project's link view and store files, as Python writes them, with its `refused/` and `apply/`
// variants), a large one-document state built here, and a stand-in for the tab's page that runs the
// page's own script (`LINKING_SCRIPT`) against a small document of its own: an element tree parsed
// from the renders' HTML, the selectors the script uses, the events the tests fire and the
// messages the script posts. A test module: testSupport.ts' `sweptModules()` leaves it out by name.
//
// What the stand-in does not reach: a browser's layout, scrolling and focus rules (it records the
// script's scroll and focus calls), event bubbling past the document (the script listens on the
// document alone), and any HTML the renders do not produce (comments, raw text, entities other
// than the five `escapeHtml()` writes).

import assert from "node:assert/strict";
import * as fs from "node:fs";
import * as path from "node:path";

import {
  APPROVALS_KIND,
  APPROVALS_SUFFIX,
  type Approval,
  type HandedPart,
  LINK_VIEW_KIND,
  LINK_VIEW_SCHEMA_VERSION,
  LINKS_STORE_DIRECTORY,
  type LinkingState,
  type LinkView,
  linkingState,
  openDocumentAt,
  PROPOSALS_KIND,
  PROPOSALS_SUFFIX,
  type Proposal,
  type ProposalsFile,
  parseApprovals,
  parseLinkView,
  parseProposals,
  STORE_FORMAT_VERSION,
  type StoredDocument,
  selectView,
} from "./linkingCore";
import type { LinkingRender } from "./linkingPage";

// --- The committed fixture ------------------------------------------------------------

/** The committed fixture's folder: tsc emits src/**\/*.ts -> out/, so it is one level up, in src/. */
export const LINKING_FIXTURE = path.join(__dirname, "..", "src", "fixtures", "linking");

/** The fixture file *name* (a path under the fixture's folder) as text. */
export function readLinkingFixture(name: string): string {
  return fs.readFileSync(path.join(LINKING_FIXTURE, name), { encoding: "utf8" });
}

/** The fixture's documents by their index in its link view. */
export const PLANT = 0;
export const PLATFORM = 1;
export const SERVICE = 2;

/** The fixture's Plant Spec's first ready element, where the document opens. */
export const PLANT_FIRST_READY = "swc:Valve";

/** Open the fixture's Plant Spec of *state* on {@link PLANT_FIRST_READY}. */
export function openPlant(state: LinkingState): void {
  openDocumentAt(state, PLANT);
  selectView(state, PLANT_FIRST_READY);
}

/** The link view of the fixture's *variant* (`""`, `refused` or `apply`). */
export function linkingFixtureView(variant = ""): LinkView {
  return parseLinkView(readLinkingFixture(path.join(variant, "link-view.json")));
}

/** The store files of the fixture's *variant* for each document of *view*, as the core reads them. */
export function linkingFixtureStores(view: LinkView, variant = ""): Map<string, StoredDocument> {
  const stores = new Map<string, StoredDocument>();
  for (const { stem } of view.documents) {
    const read = (suffix: string) => {
      const name = path.join(variant, "store", `${stem}${suffix}`);
      return fs.existsSync(path.join(LINKING_FIXTURE, name)) ? readLinkingFixture(name) : null;
    };
    const proposals = read(PROPOSALS_SUFFIX);
    const approvals = read(APPROVALS_SUFFIX);
    stores.set(stem, {
      proposals: proposals === null ? null : parseProposals(proposals, stem),
      approvals: approvals === null ? null : parseApprovals(approvals, stem),
      lines: [],
      writable: true,
    });
  }
  return stores;
}

/** The approvals file of the fixture's document *index* in the project *dir*. */
export function linkingApprovalsPath(dir: string, index: number): string {
  const stem = linkingFixtureView().documents[index].stem;
  return path.join(dir, LINKS_STORE_DIRECTORY, `${stem}${APPROVALS_SUFFIX}`);
}

/** Copy the store files of the fixture's *variant* into *storeDirectory*, over what is there. */
export function copyLinkingFixtureStore(storeDirectory: string, variant = ""): void {
  const from = path.join(LINKING_FIXTURE, variant, "store");
  for (const name of fs.readdirSync(from)) {
    fs.copyFileSync(path.join(from, name), path.join(storeDirectory, name));
  }
}

// --- A document an AI agent proposes for ----------------------------------------------

/** The agent fixture's elements: four components, `swc:A` to `swc:D`. */
export const AGENT_ELEMENTS = ["A", "B", "C", "D"];

/** The agent fixture's requirement *index*'s id: `R-01` and on. */
export function agentRequirement(index: number): string {
  return `R-${String(index + 1).padStart(2, "0")}`;
}

/** The link fingerprint every requirement of the agent fixture holds. */
export const AGENT_FINGERPRINT = `sha256:${"c".repeat(64)}`;
/** The context fingerprint every requirement of the agent fixture holds, and its proposals. */
export const AGENT_CONTEXT = `sha256:${"d".repeat(64)}`;
/** A part's token of the agent fixture. */
export const AGENT_TOKEN = "a".repeat(32);

/** A component's address in the agent fixture. */
export function component(name: string): { kind: string; owner: null; name: string } {
  return { kind: "swc", owner: null, name };
}

/** The agent fixture's link view: one document *Spec* of *size* requirements, the four components. */
export function agentLinkView(size: number): LinkView {
  return {
    kind: LINK_VIEW_KIND,
    schemaVersion: LINK_VIEW_SCHEMA_VERSION,
    documents: [{ stem: "spec-1", document: "Spec", counts: {} }],
    requirements: Array.from({ length: size }, (_, index) => ({
      id: agentRequirement(index),
      title: "",
      description: `The system shall do thing ${index + 1}.`,
      version: 1,
      fingerprint: AGENT_FINGERPRINT,
      context: AGENT_CONTEXT,
      links: [],
      document: "Spec",
    })),
    elements: AGENT_ELEMENTS.map((name) => ({
      address: component(name),
      kind: "swc",
      label: `swc:${name}`,
      fullName: name,
      description: `Component ${name}.`,
    })),
    problems: [],
  };
}

/** One document's store files as the core reads them, from the files' contents. */
export function agentStored(
  proposals: Partial<ProposalsFile>,
  approvals: Approval[] = [],
  savedAt: number | null = null,
): StoredDocument {
  return {
    proposals: {
      kind: PROPOSALS_KIND,
      formatVersion: STORE_FORMAT_VERSION,
      document: "Spec",
      proposals: [],
      parts: [],
      openPart: null,
      ...proposals,
    },
    approvals: {
      kind: APPROVALS_KIND,
      formatVersion: STORE_FORMAT_VERSION,
      document: "Spec",
      approvals,
    },
    lines: [],
    writable: true,
    proposalsSavedAt: savedAt,
  };
}

/** A person's approval of requirement *id* for component *name*, at the fixture's fingerprint. */
export function personApproval(id: string, name: string, marks: Partial<Approval> = {}): Approval {
  return {
    requirement: id,
    version: 1,
    fingerprint: AGENT_FINGERPRINT,
    target: component(name),
    proposedBy: "person",
    ...marks,
  };
}

/** The AI's group proposal of requirement *id* for component *name*. */
export function aiGroup(id: string, name: string): Proposal {
  return {
    requirement: id,
    version: 1,
    fingerprint: AGENT_FINGERPRINT,
    context: AGENT_CONTEXT,
    by: "ai",
    group: { target: component(name), reason: `it does what ${name} does` },
  };
}

/** The AI's proposal of requirement *id* for no element. */
export function aiNoElement(id: string): Proposal {
  const { group: _group, ...rest } = aiGroup(id, "A");
  return { ...rest, group: { target: null, reason: "it is not software" } };
}

/** The AI's unclear proposal of requirement *id*, between the components *names*. */
export function aiUnclear(id: string, ...names: string[]): Proposal {
  const { group: _group, ...rest } = aiGroup(id, "A");
  const unclear = names.map((name) => ({ target: component(name), reason: `it may be ${name}` }));
  return { ...rest, unclear };
}

/** A handed-in part of requirements *ids*, from *client*, its agent saying it runs *model*. */
export function handedPart(
  ids: string[],
  model = "a model it names",
  client: string | null = "Visual Studio Code",
): HandedPart {
  return { token: AGENT_TOKEN, requirements: ids, client, model };
}

/** The agent fixture's state of *size* requirements over the store files *stored*. */
export function agentLinkingState(size: number, stored: StoredDocument): LinkingState {
  return linkingState(agentLinkView(size), new Map([["spec-1", stored]]));
}

/**
 * One document, *Large*, of *size* requirements, each proposed in one group for the component
 * *Big*: a list longer than one rendered step.
 */
export function largeLinkingState(size: number): LinkingState {
  const digest = `sha256:${"a".repeat(64)}`;
  const requirements = Array.from({ length: size }, (_, index) => ({
    id: `R-${String(index).padStart(4, "0")}`,
    title: "",
    description: `Requirement ${index}.`,
    version: 1,
    fingerprint: digest,
    context: AGENT_CONTEXT,
    links: [],
    document: "Large",
  }));
  const view: LinkView = {
    kind: LINK_VIEW_KIND,
    schemaVersion: LINK_VIEW_SCHEMA_VERSION,
    documents: [{ stem: "large-1", document: "Large", counts: {} }],
    requirements,
    elements: [
      {
        address: { kind: "swc", owner: null, name: "Big" },
        kind: "swc",
        label: "swc:Big",
        fullName: "Big",
        description: "",
      },
    ],
    problems: [],
  };
  const proposals = requirements.map((requirement) => ({
    requirement: requirement.id,
    version: 1,
    fingerprint: digest,
    context: AGENT_CONTEXT,
    by: "ai" as const,
    group: { target: { kind: "swc", owner: null, name: "Big" }, reason: "r" },
  }));
  const stored: StoredDocument = {
    proposals: {
      kind: PROPOSALS_KIND,
      formatVersion: STORE_FORMAT_VERSION,
      document: "Large",
      proposals,
      parts: [],
      openPart: null,
    },
    approvals: null,
    lines: [],
    writable: true,
  };
  return linkingState(view, new Map([["large-1", stored]]));
}

/** A group of requirements the AI proposes under one topic (`null`: none), and how many. */
export type TopicGroup = readonly [string | null, number];

/**
 * One document, *Topics*, whose requirements the AI proposes for the component *Big* in *big*'s
 * groups, in order, then for the component *Small* in *small*'s; the ids `T-0001` and on. The
 * store's approvals file holds *approvals*.
 */
export function topicLinkingState(
  big: readonly TopicGroup[],
  small: readonly TopicGroup[] = [],
  approvals: Approval[] = [],
): LinkingState {
  const of = (name: string, groups: readonly TopicGroup[]) =>
    groups.flatMap(([topic, count]) =>
      Array.from({ length: count }, (): [string, string | null] => [name, topic]),
    );
  const proposed = [...of("Big", big), ...of("Small", small)];
  const id = (index: number) => `T-${String(index + 1).padStart(4, "0")}`;
  const view: LinkView = {
    kind: LINK_VIEW_KIND,
    schemaVersion: LINK_VIEW_SCHEMA_VERSION,
    documents: [{ stem: "topics-1", document: "Topics", counts: {} }],
    requirements: proposed.map((_, index) => ({
      id: id(index),
      title: "",
      description: `The system shall keep value ${index + 1}.`,
      version: 1,
      fingerprint: AGENT_FINGERPRINT,
      context: AGENT_CONTEXT,
      links: [],
      document: "Topics",
    })),
    elements: ["Big", "Small", "Spare"].map((name) => ({
      address: component(name),
      kind: "swc",
      label: `swc:${name}`,
      fullName: name,
      description: "",
    })),
    problems: [],
  };
  const proposals: Proposal[] = proposed.map(([name, topic], index) => ({
    requirement: id(index),
    version: 1,
    fingerprint: AGENT_FINGERPRINT,
    context: AGENT_CONTEXT,
    by: "ai",
    group: { target: component(name), reason: "r", ...(topic === null ? {} : { topic }) },
  }));
  const stored: StoredDocument = {
    proposals: {
      kind: PROPOSALS_KIND,
      formatVersion: STORE_FORMAT_VERSION,
      document: "Topics",
      proposals,
      parts: [],
      openPart: null,
    },
    approvals: {
      kind: APPROVALS_KIND,
      formatVersion: STORE_FORMAT_VERSION,
      document: "Topics",
      approvals,
    },
    lines: [],
    writable: true,
  };
  return linkingState(view, new Map([["topics-1", stored]]));
}

// --- A stand-in for the page ----------------------------------------------------------

const VOID_TAGS = new Set(["input", "br", "wbr", "img", "hr", "meta"]);
const ENTITIES: Record<string, string> = { amp: "&", lt: "<", gt: ">", quot: '"', "#39": "'" };

/** *text* with the five entities `escapeHtml()` writes decoded. */
export function decodeEntities(text: string): string {
  return text.replace(/&(amp|lt|gt|quot|#39);/g, (_, name: string) => ENTITIES[name]);
}

/** A text node of the stand-in. */
export class PageText {
  parentElement: PageElement | null = null;
  constructor(readonly textContent: string) {}
}

/** One compound selector: a tag, classes, an id and attributes (`[name]`, `[name=value]`). */
interface Compound {
  tag: string | null;
  classes: string[];
  attributes: [string, string | null][];
}

function unescapeCss(text: string): string {
  return text.replace(/\\([\s\S])/g, "$1");
}

function parseCompound(text: string): Compound {
  const compound: Compound = { tag: null, classes: [], attributes: [] };
  const pattern =
    /^[a-zA-Z][\w-]*|\.(?:[\w-]|\\.)+|#(?:[\w-]|\\.)+|\[([\w-]+)(?:=("(?:[^"\\]|\\.)*"|[^\]]*))?\]/y;
  let at = 0;
  while (at < text.length) {
    pattern.lastIndex = at;
    const match = pattern.exec(text);
    if (match === null) {
      throw new Error(`the page's stand-in reads no such selector: ${text}`);
    }
    const token = match[0];
    if (token.startsWith(".")) {
      compound.classes.push(unescapeCss(token.slice(1)));
    } else if (token.startsWith("#")) {
      compound.attributes.push(["id", unescapeCss(token.slice(1))]);
    } else if (token.startsWith("[")) {
      const value = match[2];
      compound.attributes.push([
        match[1],
        value === undefined
          ? null
          : unescapeCss(value.startsWith('"') ? value.slice(1, -1) : value),
      ]);
    } else {
      compound.tag = token.toLowerCase();
    }
    at = pattern.lastIndex;
  }
  return compound;
}

/** A selector's compounds, outermost first: whitespace is the descendant combinator. */
function parseSelector(selector: string): Compound[] {
  const parts: string[] = [];
  let current = "";
  let depth = 0;
  let quoted = false;
  for (let index = 0; index < selector.length; index += 1) {
    const char = selector[index];
    if (char === "\\") {
      current += char + selector[index + 1];
      index += 1;
      continue;
    }
    if (char === '"') {
      quoted = !quoted;
    } else if (!quoted && char === "[") {
      depth += 1;
    } else if (!quoted && char === "]") {
      depth -= 1;
    }
    if (/\s/.test(char) && depth === 0 && !quoted) {
      if (current !== "") {
        parts.push(current);
      }
      current = "";
    } else {
      current += char;
    }
  }
  if (current !== "") {
    parts.push(current);
  }
  if (parts.some((part) => part.includes(","))) {
    throw new Error(`the page's stand-in reads no selector list: ${selector}`);
  }
  return parts.map(parseCompound);
}

function matchesCompound(element: PageElement, compound: Compound): boolean {
  return (
    (compound.tag === null || element.localName === compound.tag) &&
    compound.classes.every((name) => element.classList.contains(name)) &&
    compound.attributes.every(([name, value]) =>
      value === null ? element.hasAttribute(name) : element.getAttribute(name) === value,
    )
  );
}

function matchesChain(element: PageElement, chain: readonly Compound[]): boolean {
  if (!matchesCompound(element, chain[chain.length - 1])) {
    return false;
  }
  let rest = chain.length - 2;
  for (let at = element.parentElement; at !== null && rest >= 0; at = at.parentElement) {
    if (matchesCompound(at, chain[rest])) {
      rest -= 1;
    }
  }
  return rest < 0;
}

/**
 * Assert that *actual* is *expected*, by identity. Two stand-in elements are never compared by
 * `assert.equal`: on a failure Node inspects both, and an element reaches the whole page through
 * getters that build a new object each time, so that inspection does not end.
 */
export function sameElement(
  actual: PageElement | null | undefined,
  expected: PageElement | null | undefined,
  message = "",
): void {
  if (actual !== expected) {
    const name = (element: PageElement | null | undefined) =>
      element === null || element === undefined
        ? String(element)
        : `<${element.localName} data-a=${element.getAttribute("data-a")} data-id=${element.getAttribute("data-id")}>`;
    assert.fail(`${message}: ${name(actual)} is not ${name(expected)}`);
  }
}

/** A box of the stand-in's page, as `getBoundingClientRect` answers it. */
export interface PageRect {
  left: number;
  top: number;
  right: number;
  bottom: number;
  width: number;
  height: number;
}

/** One element of the stand-in: the members `LINKING_SCRIPT` reads and calls. */
export class PageElement {
  readonly localName: string;
  parentElement: PageElement | null = null;
  childNodes: (PageElement | PageText)[] = [];
  readonly style: Record<string, string> = {};
  scrollTop = 0;
  /** The height of what shows of a scroller, set by a test that lays the page out. */
  clientHeight = 0;
  /** The height of the whole of what it holds, set by a test that lays the page out. */
  scrollHeight = 0;
  /** The box `getBoundingClientRect` answers, set by a test that lays the page out; none by default. */
  rect: PageRect = { left: 0, top: 0, right: 0, bottom: 0, width: 0, height: 0 };
  /** What `scrollIntoView` was called with, each call. */
  readonly scrolledIntoView: unknown[] = [];
  private readonly attributes = new Map<string, string>();
  private ownValue: string | undefined;

  constructor(
    readonly page: PageDocument,
    tag: string,
  ) {
    this.localName = tag.toLowerCase();
  }

  get tagName(): string {
    return this.localName.toUpperCase();
  }

  getAttribute(name: string): string | null {
    return this.attributes.get(name) ?? null;
  }

  setAttribute(name: string, value: string): void {
    this.attributes.set(name, String(value));
  }

  removeAttribute(name: string): void {
    this.attributes.delete(name);
  }

  hasAttribute(name: string): boolean {
    return this.attributes.has(name);
  }

  get id(): string {
    return this.getAttribute("id") ?? "";
  }

  set id(value: string) {
    this.setAttribute("id", value);
  }

  get className(): string {
    return this.getAttribute("class") ?? "";
  }

  set className(value: string) {
    this.setAttribute("class", value);
  }

  get classList() {
    const names = () => this.className.split(/\s+/).filter(Boolean);
    return {
      contains: (name: string) => names().includes(name),
      add: (name: string) => {
        if (!names().includes(name)) {
          this.className = [...names(), name].join(" ");
        }
      },
      remove: (name: string) => {
        this.className = names()
          .filter((each) => each !== name)
          .join(" ");
      },
      toggle: (name: string, force: boolean) => {
        this.className = [
          ...names().filter((each) => each !== name),
          ...(force ? [name] : []),
        ].join(" ");
      },
    };
  }

  /** `data-*` attributes by their camel-cased names, as the DOM's `dataset`. */
  get dataset(): Record<string, string | undefined> {
    const attribute = (key: string) =>
      `data-${key.replace(/[A-Z]/g, (letter) => `-${letter.toLowerCase()}`)}`;
    return new Proxy(
      {},
      {
        get: (_, key) =>
          typeof key === "string" ? (this.getAttribute(attribute(key)) ?? undefined) : undefined,
      },
    );
  }

  get hidden(): boolean {
    return this.hasAttribute("hidden");
  }

  set hidden(value: boolean) {
    if (value) {
      this.setAttribute("hidden", "");
    } else {
      this.removeAttribute("hidden");
    }
  }

  get disabled(): boolean {
    return this.hasAttribute("disabled");
  }

  set disabled(value: boolean) {
    if (value) {
      this.setAttribute("disabled", "");
    } else {
      this.removeAttribute("disabled");
    }
  }

  /** An input's value: what the person typed, else its attribute. */
  get value(): string {
    return this.ownValue ?? this.getAttribute("value") ?? "";
  }

  set value(text: string) {
    this.ownValue = text;
  }

  get children(): PageElement[] {
    return this.childNodes.filter((node): node is PageElement => node instanceof PageElement);
  }

  get firstChild(): PageElement | PageText | null {
    return this.childNodes[0] ?? null;
  }

  get textContent(): string {
    return this.childNodes.map((node) => node.textContent).join("");
  }

  set textContent(text: string) {
    for (const node of this.childNodes) {
      node.parentElement = null;
    }
    const node = new PageText(text);
    node.parentElement = this;
    this.childNodes = [node];
  }

  set innerHTML(html: string) {
    for (const node of this.childNodes) {
      node.parentElement = null;
    }
    this.childNodes = [];
    parseHtmlInto(this, html);
    this.page.layOut?.(this.page);
  }

  matches(selector: string): boolean {
    return matchesChain(this, parseSelector(selector));
  }

  closest(selector: string): PageElement | null {
    const chain = parseSelector(selector);
    for (let at: PageElement | null = this; at !== null; at = at.parentElement) {
      if (matchesChain(at, chain)) {
        return at;
      }
    }
    return null;
  }

  /** Every element under this one, in document order. */
  descendants(): PageElement[] {
    return this.children.flatMap((child) => [child, ...child.descendants()]);
  }

  querySelectorAll(selector: string): PageElement[] {
    const chain = parseSelector(selector);
    return this.descendants().filter((element) => matchesChain(element, chain));
  }

  querySelector(selector: string): PageElement | null {
    return this.querySelectorAll(selector)[0] ?? null;
  }

  getBoundingClientRect(): PageRect {
    return this.rect;
  }

  scrollIntoView(options: unknown): void {
    this.scrolledIntoView.push(options);
  }

  focus(_options?: unknown): void {
    this.page.activeElement = this;
  }

  /** A click on this element, as the browser sends it to the document's listeners. */
  click(): void {
    this.page.fire("click", this);
  }
}

function parseHtmlInto(root: PageElement, html: string): void {
  const token =
    /<\/([a-zA-Z][\w-]*)\s*>|<([a-zA-Z][\w-]*)((?:\s+[\w:-]+(?:="[^"]*")?)*)\s*\/?>|([^<]+)/g;
  let open = root;
  let consumed = 0;
  for (const match of html.matchAll(token)) {
    if (match.index !== consumed) {
      throw new Error(
        `the page's stand-in cannot read the HTML at ${consumed}: ${html.slice(consumed, consumed + 40)}`,
      );
    }
    consumed = match.index + match[0].length;
    const [, closing, tag, attributes, text] = match;
    if (text !== undefined) {
      const node = new PageText(decodeEntities(text));
      node.parentElement = open;
      open.childNodes.push(node);
    } else if (closing !== undefined) {
      if (open === root || open.localName !== closing.toLowerCase()) {
        throw new Error(`the page's stand-in finds </${closing}> closing <${open.localName}>`);
      }
      open = open.parentElement ?? root;
    } else {
      const element = new PageElement(root.page, tag);
      for (const attribute of (attributes ?? "").matchAll(/([\w:-]+)(?:="([^"]*)")?/g)) {
        element.setAttribute(attribute[1], decodeEntities(attribute[2] ?? ""));
      }
      element.parentElement = open;
      open.childNodes.push(element);
      if (!VOID_TAGS.has(element.localName)) {
        open = element;
      }
    }
  }
  if (consumed !== html.length || open !== root) {
    throw new Error("the page's stand-in finds HTML left open");
  }
}

/** An event as the script reads it: its target, key and modifiers, and whether it was prevented. */
export interface PageEvent {
  type: string;
  target: PageElement;
  key?: string;
  metaKey: boolean;
  ctrlKey: boolean;
  altKey: boolean;
  defaultPrevented: boolean;
  preventDefault(): void;
}

/** The stand-in's document: the page's three parts, the listeners and the focus. */
export class PageDocument {
  readonly body: PageElement;
  activeElement: PageElement | null = null;
  /**
   * The test's layout, run each time a part's HTML is set, before the script reads it: the
   * stand-in lays nothing out itself.
   */
  layOut: ((document: PageDocument) => void) | null = null;
  /** The root's style: the custom properties the script sets (`--top`). */
  readonly documentElement = {
    style: {
      properties: new Map<string, string>(),
      setProperty(name: string, value: string): void {
        this.properties.set(name, value);
      },
    },
  };
  private readonly listeners = new Map<string, ((event: PageEvent) => void)[]>();

  constructor() {
    this.body = new PageElement(this, "body");
  }

  addEventListener(type: string, listener: (event: PageEvent) => void): void {
    this.listeners.set(type, [...(this.listeners.get(type) ?? []), listener]);
  }

  getElementById(id: string): PageElement | null {
    return this.body.querySelector(`#${id}`);
  }

  querySelectorAll(selector: string): PageElement[] {
    return this.body.querySelectorAll(selector);
  }

  querySelector(selector: string): PageElement | null {
    return this.body.querySelector(selector);
  }

  /** Send an event of *type* at *target* to the document's listeners; the event after them. */
  fire(
    type: string,
    target: PageElement,
    init: Partial<Pick<PageEvent, "key" | "metaKey" | "ctrlKey" | "altKey">> = {},
  ): PageEvent {
    const event: PageEvent = {
      type,
      target,
      metaKey: false,
      ctrlKey: false,
      altKey: false,
      ...init,
      defaultPrevented: false,
      preventDefault() {
        event.defaultPrevented = true;
      },
    };
    for (const listener of this.listeners.get(type) ?? []) {
      listener(event);
    }
    return event;
  }
}

/** `CSS.escape` for the ids the page carries: every character but a letter, digit, `-` or `_` escaped. */
function cssEscape(text: string): string {
  return text.replace(/[^\w-]/g, (char) => `\\${char}`);
}

/** The page's script running in the stand-in: what it posted, and the means to drive it. */
export interface RunningPage {
  document: PageDocument;
  /** Every message the script posted, in order. */
  posted: unknown[];
  /** The text `getSelection()` answers: what the person has selected. */
  selection: { text: string };
  /** Send *render* to the script, as the tab posts it. */
  show(render: LinkingRender): void;
  /** The one element *selector* finds; fails when there is none. */
  one(selector: string): PageElement;
  /** A key pressed with the focus on *target* (the document's body by default). */
  press(
    key: string,
    target?: PageElement,
    modifiers?: Partial<Pick<PageEvent, "metaKey" | "ctrlKey" | "altKey">>,
  ): PageEvent;
  /** *text* typed into the input *input*: its value set, then the `input` event. */
  type(input: PageElement, text: string): void;
  /** The tab's width changed: the `resize` event, after the test laid the page out anew. */
  resize(): void;
}

/**
 * Run *script* (the page's `LINKING_SCRIPT`) in a stand-in page holding *render*'s parts, as
 * `linkingPage()` lays them out: `#head`, `#page` and `#foot`.
 */
export function runLinkingScript(script: string, render: LinkingRender): RunningPage {
  const document = new PageDocument();
  const parts = (["header#head", "div#page", "footer#foot"] as const).map((spec) => {
    const [tag, id] = spec.split("#");
    const element = new PageElement(document, tag);
    element.id = id;
    element.parentElement = document.body;
    document.body.childNodes.push(element);
    return element;
  });
  const [head, page, foot] = parts;
  head.innerHTML = render.head;
  page.innerHTML = render.page;
  page.className = render.all ? "all" : "";
  foot.innerHTML = render.foot;
  const posted: unknown[] = [];
  const selection = { text: "" };
  const messageListeners: ((event: { data: unknown }) => void)[] = [];
  const resizeListeners: (() => void)[] = [];
  const window = {
    addEventListener: (type: string, listener: (event: { data: unknown }) => void) => {
      if (type === "message") {
        messageListeners.push(listener);
      } else if (type === "resize") {
        resizeListeners.push(() => listener({ data: undefined }));
      }
    },
  };
  const acquireVsCodeApi = () => ({
    postMessage: (message: unknown) => {
      posted.push(message);
    },
  });
  new Function("acquireVsCodeApi", "document", "window", "getSelection", "CSS", script)(
    acquireVsCodeApi,
    document,
    window,
    () => selection.text,
    { escape: cssEscape },
  );
  const one = (selector: string) => {
    const found = document.querySelectorAll(selector);
    if (found.length !== 1) {
      throw new Error(`${found.length} elements match ${selector}`);
    }
    return found[0];
  };
  return {
    document,
    posted,
    selection,
    show: (shown) => {
      for (const listener of messageListeners) {
        listener({ data: shown });
      }
    },
    one,
    press: (key, target = document.body, modifiers = {}) =>
      document.fire("keydown", target, { key, ...modifiers }),
    type: (input, text) => {
      input.value = text;
      document.fire("input", input);
    },
    resize: () => {
      for (const listener of resizeListeners) {
        listener();
      }
    },
  };
}
