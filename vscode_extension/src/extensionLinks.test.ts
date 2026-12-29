// The extension's links driven through a recording fake host and a real `GuideSession` over a
// fake `swcraft docs` child: Open Guide and the guide page every guide link opens (the serve on
// the guide's own channel, the mapped address, the one guide tab, the fallbacks, the refusal),
// the `UriHandler`'s three routes (two over a temporary model), the rule links' map and their bounded
// wait, and the guide's spawner.
//
// What these do not reach: the host's VS Code implementation in commands.ts (one expression per
// member: `asExternalUri`, `getCommands`, `executeCommand`, `openExternal`, the notifications,
// `openModelFileAt`), that `registerCommands()` hands the URI handler and Open Guide what they
// need, and that *Learn more*'s `openHelp` member wraps `openGuidePage`. Which command opens
// the guide tab is `guideTabOpen()`'s (helpLinks.test.ts); the session is guideServer.test.ts's.

import assert from "node:assert/strict";
import { EventEmitter } from "node:events";
import * as fs from "node:fs";
import * as os from "node:os";
import * as path from "node:path";
import { PassThrough } from "node:stream";
import { after, test } from "node:test";

import {
  EXTENSION_LINKS_REACH,
  ExtensionLinks,
  guideNotOpenedLine,
  type LinksGuideChannel,
  RULE_LINK_WAIT_MS,
  refusedGuideLinkLine,
  ruleLinkMapper,
  spawnGuideChild,
} from "./extensionLinks";
import {
  buildDocsArgv,
  type GuideChildProcess,
  GuideSession,
  type GuideSpawnContext,
  guideRefusedMessage,
} from "./guideServer";
import {
  guideCommandArg,
  guidePageUrl,
  guideTabOpen,
  helpUri,
  INTEGRATED_BROWSER_OPEN,
  MODEL_URI_PATH,
  modelLinkAction,
  parseHelpUri,
  RULE_LINK_CALL_LIMIT_MS,
  RULES_PAGE,
  RuleLinkResolver,
  TRACE_URI_PATH,
  traceLinkAction,
  type UriParts,
} from "./helpLinks";
import {
  type DiagramsProject,
  diagramsProject,
  FAKE_COLUMNS,
  FakeExtensionLinksHost,
  type FakeLink,
  settle,
} from "./testSupport";
import { TRACE_TAB_COMMAND } from "./tracePageTab";

const EXTENSION_ID = "swcraft.swcraft-vscode";
const SERVED = "http://127.0.0.1:4321/";
const SWC = "swc/example/ExampleSWC.yaml";

const projects: DiagramsProject[] = [];
after(() => {
  for (const project of projects) {
    fs.rmSync(project.root, { recursive: true, force: true });
  }
});

/** A fake `swcraft docs` child: announces *SERVED*, or exits 2 with a refusal on stderr. */
class FakeGuideChild extends EventEmitter implements GuideChildProcess {
  readonly stdout = new PassThrough();
  readonly stderr = new PassThrough();

  constructor(answer: "serve" | "refuse") {
    super();
    setImmediate(() => {
      if (answer === "serve") {
        this.stdout.write(`Serving the user guide at ${SERVED}\n`);
      } else {
        this.stderr.write("Error: this install has no guide\n");
        setImmediate(() => this.emit("close", 2));
      }
    });
  }

  kill(): boolean {
    return true;
  }
}

/** A guide session whose spawner logs `spawn guide <executable> @ <cwd>` into *events*. */
function guideSession(events: string[], answer: "serve" | "refuse" = "serve"): GuideSession {
  return new GuideSession((context: GuideSpawnContext, argv: readonly string[]) => {
    assert.deepEqual([...argv], buildDocsArgv());
    events.push(`spawn guide ${context.executable} @ ${context.cwd}`);
    return new FakeGuideChild(answer);
  });
}

/** A guide channel named *name* that logs `<name> …` into *events*. */
function guideChannel(events: string[], name = "guide"): LinksGuideChannel {
  return {
    append: (text) => void events.push(`${name} ${text.trimEnd()}`),
    appendLine: (line) => void events.push(`${name} line ${line}`),
    show: () => void events.push(`${name} shown`),
  };
}

/** A host with the integrated browser and a guide session on its own channel. */
function setup(answer: "serve" | "refuse" = "serve"): {
  host: FakeExtensionLinksHost;
  links: ExtensionLinks<FakeLink>;
  session: GuideSession;
  channel: LinksGuideChannel;
} {
  const host = new FakeExtensionLinksHost(EXTENSION_ID);
  host.commandList = [INTEGRATED_BROWSER_OPEN];
  const session = guideSession(host.events, answer);
  const channel = guideChannel(host.events);
  host.guide = { session, channel };
  return { host, links: new ExtensionLinks(host), session, channel };
}

/** The events of a served guide's `swcraft docs` run, on *channel*, in *cwd*. */
function serveEvents(host: FakeExtensionLinksHost, cwd: string, channel = "guide"): string[] {
  return [
    `${channel} $ swcraft ${buildDocsArgv().join(" ")}`,
    `spawn guide ${host.executablePath} @ ${cwd}`,
    `${channel} Serving the user guide at ${SERVED}`,
  ];
}

/** The open of *page* at *anchor*, as `guideTabOpen()` decides it on the mapped address. */
function openEvents(host: FakeExtensionLinksHost, page: string, anchor?: string): string[] {
  const address = guidePageUrl(SERVED, page, anchor);
  const open = guideTabOpen(host.commandList, host.mapExternal(address), page);
  return [`asExternal ${address}`, `execute ${open.command} ${JSON.stringify(open.args)}`];
}

/** A guide link of this extension. */
function helpLink(query: string, authority = EXTENSION_ID): UriParts {
  return { scheme: "vscode", authority, path: "/guide", query };
}

/** A model link of this extension naming *storageName*, its query decoded as `vscode.Uri` keeps it. */
function modelLink(storageName: string): UriParts {
  return {
    scheme: "vscode",
    authority: EXTENSION_ID,
    path: MODEL_URI_PATH,
    query: `path=${storageName}`,
  };
}

test("Open Guide serves on the guide channel it is given and opens the lens's page in the one guide tab", async () => {
  const { host, links, session } = setup();
  host.root = "/w";
  host.mapExternal = (address) => `https://forwarded.example/${address.slice(SERVED.length)}`;
  const own = guideChannel(host.events, "opened");
  const arg = { page: "reference/rules", anchor: "missing-reference" };
  await links.openGuide(session, own, arg);
  const target = guideCommandArg(arg);
  assert.ok(target !== undefined);
  assert.deepEqual(host.events, [
    ...serveEvents(host, "/w", "opened"),
    ...openEvents(host, target.page, target.anchor),
  ]);
  assert.equal(host.queries.get("homedir"), undefined, "the workspace folder is the cwd");
  assert.ok(
    host.events.every((event) => !event.startsWith("channel ")),
    "no shared channel line",
  );

  // Anything else is the front page; a running server is reused.
  host.events.length = 0;
  await links.openGuide(session, own, "not an argument");
  assert.deepEqual(host.events, openEvents(host, ""));
});

test("with no folder open the guide is served from the home directory", async () => {
  const { host, links, session, channel } = setup();
  await links.openGuidePage(session, channel, "");
  assert.deepEqual(host.events, [...serveEvents(host, host.home), ...openEvents(host, "")]);
});

test("Open Guide and a guide link reach the same guide-tab open, the link on the window's guide", async () => {
  const opened = setup();
  await opened.links.openGuide(opened.session, opened.channel, { page: "reference/rules" });
  const linked = setup();
  await linked.links.handleUri(helpLink("section=reference/rules"));
  assert.deepEqual(linked.host.events, opened.host.events);
  const request = parseHelpUri(helpLink("section=reference/rules"), EXTENSION_ID);
  assert.equal(request.kind, "open");
  assert.ok(linked.host.events.every((event) => !event.startsWith("channel ")));
});

test("the open is decided on the mapped address; a throwing mapping or open takes openExternal", async () => {
  const address = guidePageUrl(SERVED, "", undefined);
  // The Simple Browser where there is no integrated browser.
  const simple = setup();
  simple.host.commandList = [];
  await simple.links.openGuidePage(simple.session, simple.channel, "");
  assert.deepEqual(simple.host.events.slice(3), openEvents(simple.host, ""));

  const mapping = setup();
  mapping.host.mapExternal = () => {
    throw new Error("cannot map");
  };
  await mapping.links.openGuidePage(mapping.session, mapping.channel, "");
  assert.deepEqual(mapping.host.events.slice(3), [
    `asExternal ${address}`,
    `openExternal ${address}`,
  ]);

  const opening = setup();
  opening.host.executeError = new Error("no browser");
  await opening.links.openGuidePage(opening.session, opening.channel, "");
  assert.deepEqual(opening.host.events.slice(3), [
    ...openEvents(opening.host, ""),
    `openExternal ${address}`,
  ]);
});

test("a refused external open hands the user the address; an opened one says nothing", async () => {
  const address = guidePageUrl(SERVED, "", undefined);
  const refused = setup();
  refused.host.executeError = new Error("no browser");
  refused.host.externalOpens = false;
  await refused.links.openGuidePage(refused.session, refused.channel, "");
  assert.deepEqual(refused.host.events.slice(-2), [
    `openExternal ${address}`,
    `inform ${guideNotOpenedLine(address)}`,
  ]);
  const opened = setup();
  opened.host.executeError = new Error("no browser");
  await opened.links.openGuidePage(opened.session, opened.channel, "");
  assert.equal(opened.host.events.at(-1), `openExternal ${address}`);
});

test("a refused serve shows its error once and opens nothing; a stopped session says nothing", async () => {
  const { host, links, session, channel } = setup("refuse");
  await Promise.all([
    links.openGuidePage(session, channel, ""),
    links.openGuide(session, channel, undefined),
  ]);
  const stderr = "Error: this install has no guide\n";
  assert.deepEqual(
    host.events.filter((event) => !event.startsWith("guide ")),
    [
      `spawn guide ${host.executablePath} @ ${host.home}`,
      `error ${guideRefusedMessage(2, stderr)}`,
    ],
    "one spawn, one error, no open and no status",
  );
  assert.ok(host.events.includes("guide shown"), "the refusal is shown on the guide channel");

  const stopped = setup();
  stopped.session.dispose();
  await stopped.links.openGuidePage(stopped.session, stopped.channel, "");
  assert.deepEqual(stopped.host.events, []);
});

test("a guide link is validated before it serves: a refused one is one guide-channel line", async () => {
  for (const link of [
    helpLink("page=reference/rules/&anchor=x", "another.extension"),
    helpLink("page=not-a-help-page/"),
    helpLink("section=a&section=b"),
  ]) {
    const { host, links } = setup();
    await links.handleUri(link);
    const request = parseHelpUri(link, EXTENSION_ID);
    assert.equal(request.kind, "refused");
    if (request.kind === "refused") {
      assert.deepEqual(host.events, [`guide line ${refusedGuideLinkLine(request.reason)}`]);
    }
  }
  // A guide link before the window's guide exists does nothing.
  const { host, links } = setup();
  host.guide = undefined;
  await links.handleUri(helpLink("section=reference/rules"));
  assert.deepEqual(host.events, []);
});

test("a rule link opens its rule's anchor on the rules page", async () => {
  const { host, links } = setup();
  const link = helpUri("vscode", EXTENSION_ID, RULES_PAGE, "missing-reference");
  assert.ok(link !== undefined);
  await links.handleUri(link);
  assert.deepEqual(host.events, [
    ...serveEvents(host, host.home),
    ...openEvents(host, RULES_PAGE, "missing-reference"),
  ]);
});

test("the URI handler takes the model route first: a model link opens with no guide session", async () => {
  const project = diagramsProject();
  projects.push(project);
  const { host, links } = setup();
  host.guide = undefined;
  host.model = project.modelRoot;
  const link = modelLink(SWC);
  await links.handleUri(link);
  const action = modelLinkAction(link, EXTENSION_ID, project.modelRoot);
  assert.equal(action.kind, "open");
  assert.deepEqual(host.events, [`open model ${SWC} null ${FAKE_COLUMNS.active}`]);
  if (action.kind === "open") {
    assert.deepEqual(host.openedTargets, [
      {
        realPath: action.path,
        storageName: action.name,
        modelRoot: project.modelRoot,
        member: null,
      },
    ]);
  }
});

test("the URI handler's trace route runs Show Traceability, spawns nothing and opens no guide session", async () => {
  const { host, links } = setup();
  await links.handleUri({
    scheme: "vscode",
    authority: EXTENSION_ID,
    path: TRACE_URI_PATH,
    query: "windowId=1",
  });
  assert.deepEqual(host.events, [`execute ${TRACE_TAB_COMMAND} []`]);

  const forged = setup();
  const link = { scheme: "vscode", authority: "someone.else", path: TRACE_URI_PATH, query: "" };
  await forged.links.handleUri(link);
  const action = traceLinkAction(link, EXTENSION_ID);
  assert.equal(action.kind, "log");
  if (action.kind === "log") {
    assert.deepEqual(forged.host.events, [`channel ${action.line}`]);
  }
});

test("a model link with no project is one warning with the action's text; a refused one is one shared-channel line", async () => {
  const noProject = setup();
  const link = modelLink(SWC);
  await noProject.links.handleUri(link);
  const notify = modelLinkAction(link, EXTENSION_ID, undefined);
  assert.equal(notify.kind, "notify");
  if (notify.kind === "notify") {
    assert.deepEqual(noProject.host.events, [`warn ${notify.message}`]);
  }

  const project = diagramsProject();
  projects.push(project);
  for (const refusedLink of [modelLink("../outside.yaml"), modelLink("swc/example/Absent.yaml")]) {
    const { host, links } = setup();
    host.model = project.modelRoot;
    await links.handleUri(refusedLink);
    const log = modelLinkAction(refusedLink, EXTENSION_ID, project.modelRoot);
    assert.equal(log.kind, "log");
    if (log.kind === "log") {
      assert.deepEqual(host.events, [`channel ${log.line}`]);
    }
  }
});

test("ruleLinkMapper hands each rule's whole link, on the scheme given, to the mapping and keeps its answer", async () => {
  const handed: UriParts[] = [];
  const answer: FakeLink = { scheme: "vscode-insiders", text: "mapped" };
  const map = ruleLinkMapper("vscode-insiders", EXTENSION_ID, (link) => {
    handed.push(link);
    return Promise.resolve(answer);
  });
  assert.equal(await map("missing-reference"), answer, "the mapped link is used unaltered");
  assert.deepEqual(handed, [
    helpUri("vscode-insiders", EXTENSION_ID, RULES_PAGE, "missing-reference"),
  ]);
  assert.equal(map("not a rule"), undefined, "a rule no link can name is not mapped");
  assert.equal(handed.length, 1);
});

test("resolveRuleLinks waits RULE_LINK_WAIT_MS at most, then answers without the unresolved rule", async (t) => {
  t.mock.timers.enable({ apis: ["setTimeout"] });
  const { host, links } = setup();
  const kept: FakeLink = { scheme: "vscode", text: "kept" };
  host.resolver = new RuleLinkResolver<FakeLink>(
    "vscode",
    ruleLinkMapper("vscode", EXTENSION_ID, (link) =>
      new URLSearchParams(link.query).get("anchor") === "fast"
        ? Promise.resolve(kept)
        : new Promise<FakeLink>(() => undefined),
    ),
  );
  let answer: ReadonlyMap<string, FakeLink> | undefined;
  void links.resolveRuleLinks(["fast", "slow"]).then((links) => {
    answer = links;
  });
  await settle();
  t.mock.timers.tick(RULE_LINK_WAIT_MS - 1);
  await settle();
  assert.equal(answer, undefined, "still waiting for the slow rule");
  t.mock.timers.tick(1);
  await settle();
  assert.deepEqual(answer, new Map([["fast", kept]]));
  assert.deepEqual(
    host.events.filter((event) => event.startsWith("channel ")),
    [],
    "no call passed its own limit",
  );
  // The slow call, past its own limit, is one line in the shared channel.
  t.mock.timers.tick(RULE_LINK_CALL_LIMIT_MS - RULE_LINK_WAIT_MS);
  await settle();
  assert.equal(host.events.filter((event) => event.startsWith("channel ")).length, 1);

  host.resolver = undefined;
  assert.deepEqual(await links.resolveRuleLinks(["fast"]), new Map());
});

test("the guide's spawner runs the executable in its directory with the CLI's environment", async () => {
  // Resolved first: on Windows the temporary directory can be an 8.3 short path the child expands.
  const cwd = fs.realpathSync.native(
    fs.mkdtempSync(path.join(os.tmpdir(), "swcraft-guide-child-")),
  );
  try {
    const child = spawnGuideChild({ executable: process.execPath, cwd }, [
      "-e",
      "process.stdout.write(`${process.cwd()}|${process.env.PYTHONUTF8}`)",
    ]);
    let stdout = "";
    child.stdout?.on("data", (chunk: Buffer) => {
      stdout += chunk.toString();
    });
    await new Promise((resolve) => child.on("close", resolve));
    assert.equal(stdout, `${cwd}|1`);
  } finally {
    fs.rmSync(cwd, { recursive: true, force: true });
  }
});

test("each method works taken off its instance, and the reach is EXTENSION_LINKS_REACH", async () => {
  // The guards over commands.ts' commands read a call on the controller from this table, so each
  // method is driven on a fresh host, taken off its instance, and its reach read from the events.
  const drives: Record<
    keyof ExtensionLinks<FakeLink>,
    (links: ExtensionLinks<FakeLink>, session: GuideSession, channel: LinksGuideChannel) => unknown
  > = {
    openGuide: ({ openGuide }, session, channel) => openGuide(session, channel),
    openGuidePage: ({ openGuidePage }, session, channel) => openGuidePage(session, channel, ""),
    handleUri: ({ handleUri }) => handleUri(helpLink("section=reference/rules")),
    resolveRuleLinks: ({ resolveRuleLinks }) => resolveRuleLinks(["fast"]),
  };
  for (const [method, reach] of Object.entries(EXTENSION_LINKS_REACH)) {
    const { host, session, channel, links } = setup();
    await drives[method as keyof ExtensionLinks<FakeLink>](links, session, channel);
    assert.equal(
      host.events.some((event) => event.startsWith("spawn guide")),
      reach.spawns,
      `${method}: spawns`,
    );
    assert.equal(
      host.queries.has("resolveManifestOrNotify"),
      reach.needsProject,
      `${method}: resolves`,
    );
    assert.equal(
      host.events.some((event) => event.startsWith("indicator ")),
      reach.showsIndicator,
      `${method}: shows the indicator`,
    );
  }
});
