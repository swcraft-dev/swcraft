// The SWCraft Activity Bar tree driven through a recording fake host over a temporary tree: the
// project node, the sections and Setup's state, the command items with their status, running and
// out-of-date marks, and *Trace Links* with its pending line and mode nodes.
//
// What these do not reach: the host's VS Code implementation in commands.ts (one expression per
// member), treeAdapter.ts's conversion of a record into a `vscode.TreeItem` (the collapsible
// state, the `ThemeIcon` and `ThemeColor`, `traceTreeItem`), the `createTreeView` registration
// and what VS Code draws.

import assert from "node:assert/strict";
import * as fs from "node:fs";
import * as path from "node:path";
import { test } from "node:test";

import { ActivityTree, type SwcraftTreeNode, type TreeItemRecord } from "./activityTree";
import { EXPERIMENT_KINDS } from "./commandCore";
import { AGENT_PROFILE_RELATIVE_PATH } from "./healthCheck";
import { FakeActivityTreeHost, temporaryDirectories } from "./hostFakes";
import { PROJECT_ROOT } from "./testSupport";
import { isRefusal, pendingLine, readProposals } from "./traceCore";
import type { TraceElement } from "./traceLinks";
import {
  ARTIFACT_DEFINITIONS,
  type ArtifactMemento,
  buildProjectNode,
  buildTree,
  type CommandItemDescriptor,
  OUT_OF_DATE_ICON,
  RUNNING_TEXT,
  SETUP_SECTION_KEY,
  type SectionDescriptor,
  SetupSectionRecord,
  setupSectionId,
} from "./treeView";

/** A fresh temporary folder. */
const folder = temporaryDirectories("swcraft-activity-tree-");

/** `vscode.Memento`'s two methods over a map, with every write logged. */
class FakeMemento implements ArtifactMemento {
  readonly values = new Map<string, unknown>();
  readonly writes: string[] = [];

  get<T>(key: string): T | undefined {
    return this.values.get(key) as T | undefined;
  }

  update(key: string, value: unknown): void {
    this.writes.push(key);
    this.values.set(key, value);
  }
}

function treeOver(host: FakeActivityTreeHost, memento = new FakeMemento()) {
  return { tree: new ActivityTree(host, new SetupSectionRecord(memento)), memento };
}

/** The sections under the project node. */
function sections(tree: ActivityTree): Array<SwcraftTreeNode & { kind: "section" }> {
  return tree.children({ kind: "project" }) as Array<SwcraftTreeNode & { kind: "section" }>;
}

/** The command node of *commandId*, found through the tree's own children. */
function commandNode(tree: ActivityTree, commandId: string): SwcraftTreeNode & { kind: "command" } {
  for (const section of sections(tree)) {
    for (const child of tree.children(section)) {
      if (child.kind === "command" && child.descriptor.commandId === commandId) {
        return child;
      }
    }
  }
  assert.fail(`no item runs ${commandId}`);
}

/** A record that draws a `vscode.TreeItem` of its own, not a trace element. */
function drawn(record: TreeItemRecord): Exclude<TreeItemRecord, { trace: TraceElement }> {
  assert.ok(!("trace" in record), "a tree item record, not a trace element");
  return record;
}

/** A Trace Links proposals file holding ticked and rejected decisions. */
function tickedProposals() {
  const read = readProposals(
    fs.readFileSync(
      path.join(
        PROJECT_ROOT,
        "..",
        "packages",
        "tools",
        "tests",
        "fixtures",
        "trace_panel",
        "ticked_proposals.json",
      ),
    ),
  );
  assert.ok(!isRefusal(read), isRefusal(read) ? read.error : "");
  return read;
}

/** Put Setup's three facts on disk under *root*; *as* "dir" makes each a directory instead. */
function setUp(host: FakeActivityTreeHost, root: string, as: "file" | "dir" = "file"): void {
  const executable = path.join(root, "home", "bin", "swcraft");
  const profile = path.join(root, AGENT_PROFILE_RELATIVE_PATH);
  for (const target of [executable, profile]) {
    if (as === "dir") {
      fs.mkdirSync(target, { recursive: true });
    } else {
      fs.mkdirSync(path.dirname(target), { recursive: true });
      fs.writeFileSync(target, "", { encoding: "utf8" });
    }
  }
  host.executable = executable;
  host.manifests.add(root);
}

test("the root is the project node, drawn from the workspace and its manifest", () => {
  const none = new FakeActivityTreeHost();
  const { tree } = treeOver(none);
  assert.deepEqual(tree.children(), [{ kind: "project" }]);
  const empty = buildProjectNode({ workspaceRoot: undefined, hasManifest: false });
  assert.deepEqual(tree.item({ kind: "project" }), {
    label: empty.label,
    collapsible: "expanded",
    description: empty.description,
    contextValue: "swcraftProjectNode",
  });
  assert.equal(
    [...none.queries.keys()].some((key) => key.startsWith("hasManifestAt")),
    false,
    "no manifest is looked for without a workspace",
  );

  const root = folder();
  const host = new FakeActivityTreeHost(root);
  const project = treeOver(host).tree;
  const noManifest = buildProjectNode({ workspaceRoot: root, hasManifest: false });
  assert.equal(drawn(project.item({ kind: "project" })).label, noManifest.label);
  assert.equal(host.queries.get(`hasManifestAt ${root}`), 1);
  host.manifests.add(root);
  const detected = buildProjectNode({ workspaceRoot: root, hasManifest: true });
  const record = drawn(project.item({ kind: "project" }));
  assert.equal(record.label, detected.label);
  assert.equal(record.description, detected.description);
});

test("the project node unfolds into buildTree's sections, and a section into its command items", () => {
  const root = folder();
  const host = new FakeActivityTreeHost(root);
  host.artifactStates = { arxml: "current" };
  const { tree } = treeOver(host);
  const expected: SectionDescriptor[] = buildTree(
    Object.fromEntries(host.commandStatuses),
    host.clock,
    host.artifactStates,
    host.runningCommands,
    { collapsedByDefault: false, generation: 0 },
  );
  const got = sections(tree);
  assert.deepEqual(
    got.map((node) => node.descriptor),
    expected,
  );
  assert.equal(host.queries.get(`artifacts ${root}`), 1, "the artifacts of the workspace folder");
  for (const section of got) {
    assert.deepEqual(
      tree.children(section),
      section.descriptor.items.map((descriptor) => ({ kind: "command", descriptor })),
    );
  }
});

test("a section record takes its expansion and its id from the descriptor", () => {
  const { tree } = treeOver(new FakeActivityTreeHost(folder()));
  const descriptor = (collapsedByDefault: boolean): SectionDescriptor => ({
    id: `section:${collapsedByDefault}`,
    label: "Some section",
    collapsedByDefault,
    items: [],
  });
  assert.deepEqual(tree.item({ kind: "section", descriptor: descriptor(true) }), {
    label: "Some section",
    collapsible: "collapsed",
    id: "section:true",
    contextValue: "swcraftSectionNode",
  });
  const expanded = drawn(tree.item({ kind: "section", descriptor: descriptor(false) }));
  assert.equal(expanded.collapsible, "expanded");
  assert.equal(expanded.id, "section:false");
});

test("Setup collapses once its three facts hold as files, and the record advances before the tree is built", () => {
  const root = folder();
  const host = new FakeActivityTreeHost(root);
  const { tree, memento } = treeOver(host);
  const setupOf = () => {
    const setup = sections(tree).at(-1);
    assert.ok(setup !== undefined);
    return setup.descriptor;
  };

  // Nothing set up yet: expanded, generation 0, and the state written to the memento.
  const first = setupOf();
  assert.equal(first.collapsedByDefault, false);
  assert.equal(drawn(tree.item({ kind: "section", descriptor: first })).collapsible, "expanded");
  assert.deepEqual(memento.writes, [SETUP_SECTION_KEY]);

  // A directory at the executable's and at the profile's path is no file setup writes.
  setUp(host, root, "dir");
  assert.equal(setupOf().collapsedByDefault, false, "a directory does not count");

  // The three facts as files: the next refresh draws the advanced state, under its new id.
  const done = folder();
  host.root = done;
  setUp(host, done);
  const collapsed = setupOf();
  assert.equal(collapsed.collapsedByDefault, true);
  assert.equal(
    drawn(tree.item({ kind: "section", descriptor: collapsed })).collapsible,
    "collapsed",
  );
  assert.equal(collapsed.id, setupSectionId({ collapsedByDefault: true, generation: 1 }));
  assert.deepEqual(memento.values.get(SETUP_SECTION_KEY), {
    collapsedByDefault: true,
    generation: 1,
  });

  // Any one fact missing keeps Setup expanded, a directory in a file's place included.
  const cases = [
    "executable",
    "executable a directory",
    "manifest",
    "profile",
    "profile a directory",
  ] as const;
  for (const missing of cases) {
    const partial = folder();
    const partialHost = new FakeActivityTreeHost(partial);
    setUp(partialHost, partial);
    const profile = path.join(partial, AGENT_PROFILE_RELATIVE_PATH);
    if (missing === "executable") {
      partialHost.executable = path.join(partial, "nowhere", "swcraft");
    } else if (missing === "executable a directory") {
      fs.rmSync(partialHost.executable);
      fs.mkdirSync(partialHost.executable);
    } else if (missing === "manifest") {
      partialHost.manifests.clear();
    } else {
      fs.rmSync(profile);
      if (missing === "profile a directory") {
        fs.mkdirSync(profile);
      }
    }
    const setup = sections(treeOver(partialHost).tree).at(-1);
    assert.equal(setup?.descriptor.collapsedByDefault, false, `${missing} missing`);
  }
});

test("Setup's facts are read lazily: not while a toolchain command runs over a known state", () => {
  const root = folder();
  const host = new FakeActivityTreeHost(root);
  const memento = new FakeMemento();
  memento.values.set(SETUP_SECTION_KEY, { collapsedByDefault: false, generation: 3 });
  const { tree } = treeOver(host, memento);
  host.runningCommands.start("swcraft.installToolchain");
  const setup = sections(tree).at(-1);
  assert.equal(setup?.descriptor.id, setupSectionId({ collapsedByDefault: false, generation: 3 }));
  assert.equal(host.queries.get("toolchainExecutable"), undefined, "no fact read during the run");
  assert.equal(host.queries.get(`hasManifestAt ${root}`), undefined, "no fact read during the run");

  host.runningCommands.finish("swcraft.installToolchain");
  sections(tree);
  assert.equal(host.queries.get("toolchainExecutable"), 1, "read again once the run ends");
});

test("the tree draws an artifact item's icon from its descriptor's icon", () => {
  const [arxml] = ARTIFACT_DEFINITIONS;
  const host = new FakeActivityTreeHost(folder());
  host.artifactStates = { [arxml.artifact]: "outOfDate" };
  const { tree } = treeOver(host);
  const outOfDate = commandNode(tree, arxml.commandId);
  assert.deepEqual(outOfDate.descriptor.icon, OUT_OF_DATE_ICON);
  assert.deepEqual(drawn(tree.item(outOfDate)).icon, OUT_OF_DATE_ICON);

  host.artifactStates = { [arxml.artifact]: "current" };
  const current = commandNode(tree, arxml.commandId);
  assert.equal(drawn(tree.item(current)).icon, undefined, "a current artifact is not marked");
});

test("the tree draws the running set", () => {
  const [arxml] = ARTIFACT_DEFINITIONS;
  const host = new FakeActivityTreeHost(folder());
  const { tree } = treeOver(host);
  host.runningCommands.start(arxml.commandId);
  const record = drawn(tree.item(commandNode(tree, arxml.commandId)));
  assert.equal(record.description, RUNNING_TEXT);
  host.runningCommands.finish(arxml.commandId);

  // A recorded status reads against the host's clock.
  host.commandStatuses.set(arxml.commandId, { kind: "success", at: host.clock });
  const expected = buildTree(Object.fromEntries(host.commandStatuses), host.clock)
    .flatMap((section) => section.items)
    .find((item) => item.commandId === arxml.commandId);
  assert.equal(
    drawn(tree.item(commandNode(tree, arxml.commandId))).description,
    expected?.description,
  );
});

test("a command item runs its command and unfolds nothing", () => {
  const { tree } = treeOver(new FakeActivityTreeHost(folder()));
  const node = commandNode(tree, ARTIFACT_DEFINITIONS[0].commandId);
  const descriptor: CommandItemDescriptor = node.descriptor;
  assert.deepEqual(tree.item(node), {
    label: descriptor.label,
    collapsible: "none",
    id: descriptor.id,
    description: descriptor.description,
    tooltip: descriptor.tooltip,
    icon: undefined,
    command: { command: descriptor.commandId, title: descriptor.label },
    contextValue: "swcraftCommandItem",
  });
  assert.deepEqual(tree.children(node), []);
});

test("Trace Links shows the pending line and unfolds into the mode nodes, which unfold nothing", () => {
  const host = new FakeActivityTreeHost(folder());
  const { tree } = treeOver(host);
  // The trace experiment's own item, so the root is bound to that command and no other.
  const node = commandNode(tree, EXPERIMENT_KINDS.trace.commandId);
  const idle = drawn(tree.item(node));
  assert.equal(idle.collapsible, "expanded");
  assert.equal(idle.id, node.descriptor.id);
  assert.equal(idle.contextValue, "trace.root");
  assert.equal(idle.command, undefined, "it holds the modes and runs nothing");
  assert.equal(idle.description, node.descriptor.description, "nothing pending");

  host.proposals = tickedProposals();
  const pending = pendingLine(host.proposals);
  assert.ok(pending !== undefined);
  assert.equal(drawn(tree.item(node)).description, pending);

  const mode: TraceElement = { kind: "message", text: "a mode node" };
  host.traceChildren = [mode];
  const children = tree.children(node);
  assert.deepEqual(children, [{ kind: "trace", element: mode }]);
  assert.deepEqual(tree.item(children[0]), { trace: mode });
  assert.deepEqual(tree.children(children[0]), [], "the work is the Trace Links view's");
});

test("disposing the tree clears the pending status timers", () => {
  const host = new FakeActivityTreeHost(folder());
  const { dispose } = treeOver(host).tree;
  dispose();
  assert.deepEqual(host.events, ["clearStatusTimers"]);
});
