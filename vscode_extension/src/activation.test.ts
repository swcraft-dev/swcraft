// Activation: the order of the registrations, the two guards, the two unawaited calls and the
// deactivation's flush, driven over `FakeActivationHost`, so no `vscode` is loaded.
//
// What this file does not reach: extension.ts's two one-line exports and its host's members, one
// expression each (the activation smoke runs `activate()`, and a window closed in the walk runs
// `deactivate()`), and what each registration then does, which is its own module's test's.

import assert from "node:assert/strict";
import { type TestContext, test } from "node:test";

import {
  activatedLine,
  activateWith,
  agentProfileFailedLine,
  deactivateWith,
  MCP_REGISTRATION_WARNING,
  mcpRegistrationFailedLine,
  NAVIGATION_WARNING,
  navigationFailedLine,
} from "./activation";
import { logClientSwcraftFailure } from "./editorHealth";
import { FakeActivationHost } from "./hostFakes";
import { settle } from "./testSupport";

const ROOT = "/work/project";

/** The registrations after the commands, in activation's order. */
const VIEW_REGISTRATIONS = [
  "registerTreeView",
  "registerTraceView",
  "registerResourceView",
  "registerImpactView",
  "registerReviewView",
  "registerLayerFileContext",
];

/** The events of an activation whose MCP registration answered. */
function activatedEvents(provider: "registered" | "inert"): string[] {
  return [
    `log ${activatedLine(ROOT)}`,
    "registerMcpServerProvider",
    ...(provider === "inert" ? ["inertMcpProvider"] : []),
  ];
}

/** Collect the unhandled rejections while the test runs. */
function unhandledRejections(t: TestContext): unknown[] {
  const reasons: unknown[] = [];
  const listener = (reason: unknown): void => {
    reasons.push(reason);
  };
  process.on("unhandledRejection", listener);
  t.after(() => {
    process.off("unhandledRejection", listener);
  });
  return reasons;
}

test("the MCP provider is registered first, during activation, and that provider is the one the commands get", () => {
  // The toolchain run fires the provider's change event after an install (toolchainRun.test.ts),
  // and VS Code consults providers when a chat message is submitted, so a later registration
  // publishes nothing on that turn.
  const host = new FakeActivationHost(ROOT);
  activateWith(host);
  assert.deepEqual(host.events, [
    ...activatedEvents("registered"),
    "registerCommands registered",
    ...VIEW_REGISTRATIONS,
    "offerAgentProfile",
    "checkClientSwcraftOnPath",
    "registerNavigation",
  ]);
  assert.deepEqual(host.handed, [{ label: "registered" }]);
  assert.equal(host.returned.length, 1);
  assert.equal(host.handed[0], host.returned[0], "the very provider registration returned");
  assert.equal(host.queries.get("workspaceRoot"), 1);
});

test("the activation line names no folder when none is open", () => {
  const host = new FakeActivationHost();
  activateWith(host);
  assert.equal(host.events[0], `log ${activatedLine(undefined)}`);
});

test("a throwing MCP registration still registers the commands, with the inert provider, and warns", () => {
  // `vscode.lm.registerMcpServerDefinitionProvider` is the one API a host may not implement; a
  // throw must not take `SWCraft: Install Toolchain` and the rest with it.
  const host = new FakeActivationHost(ROOT);
  const failure = new Error("no lm API");
  host.mcpError = failure;
  activateWith(host);
  assert.deepEqual(host.events, [
    ...activatedEvents("inert"),
    `error ${mcpRegistrationFailedLine(failure)}`,
    `warn ${MCP_REGISTRATION_WARNING}`,
    "registerCommands inert",
    ...VIEW_REGISTRATIONS,
    "offerAgentProfile",
    "checkClientSwcraftOnPath",
    "registerNavigation",
  ]);
  assert.deepEqual(host.handed, [{ label: "inert" }]);
  assert.equal(host.returned.length, 1);
  assert.equal(host.handed[0], host.returned[0], "the very provider inertMcpProvider() returned");
});

test("activation returns while the agent profile notice and the client check are still open", async () => {
  // The notice waits on the user and the check may spawn two `swcraft --version` probes;
  // activation waits on neither, and navigation is registered before either answers.
  const host = new FakeActivationHost(ROOT);
  const releaseNotice = host.hold("offerAgentProfile");
  const releaseCheck = host.hold("checkClientSwcraftOnPath");
  activateWith(host);
  assert.equal(host.events.at(-1), "registerNavigation");
  releaseNotice();
  releaseCheck();
  await settle();
  assert.equal(host.events.at(-1), "registerNavigation", "nothing runs after they answer");
});

test("a rejected agent profile notice is logged, never thrown", async (t) => {
  const reasons = unhandledRejections(t);
  const host = new FakeActivationHost(ROOT);
  const failure = new Error("no profile");
  host.profileError = failure;
  activateWith(host);
  await settle();
  assert.equal(host.events.at(-1), `error ${agentProfileFailedLine(failure)}`);
  assert.deepEqual(reasons, []);
});

test("a rejected client check is logged by logClientSwcraftFailure, never thrown", async (t) => {
  // The check itself, a bare swcraft looked up among PATH's executable files included, and
  // logClientSwcraftFailure's line are editorHealth.test.ts's; after Onboard Project it is
  // onboardProject.test.ts's; that nothing runs it on a save is adapterBoundary.test.ts's sweep.
  const reasons = unhandledRejections(t);
  const logged: unknown[][] = [];
  t.mock.method(console, "error", (...args: unknown[]) => {
    logged.push(args);
  });
  const failure = new Error("no table");
  logClientSwcraftFailure(failure);
  const expected = logged.splice(0);
  const host = new FakeActivationHost(ROOT);
  host.clientError = failure;
  activateWith(host);
  await settle();
  assert.deepEqual(logged, expected);
  assert.equal(host.events.at(-1), "registerNavigation", "no host error line for it");
  assert.deepEqual(reasons, []);
});

test("navigation is registered last, and its throw leaves every earlier registration and warns", () => {
  // A missing or damaged references.json throws out of registerNavigation(); the guard keeps that
  // from taking the commands, the tree and the layer-file context key with it.
  const host = new FakeActivationHost(ROOT);
  const failure = new Error("no references.json");
  host.navigationError = failure;
  assert.doesNotThrow(() => activateWith(host));
  assert.deepEqual(host.events, [
    ...activatedEvents("registered"),
    "registerCommands registered",
    ...VIEW_REGISTRATIONS,
    "offerAgentProfile",
    "checkClientSwcraftOnPath",
    "registerNavigation",
    `error ${navigationFailedLine(failure)}`,
    `warn ${NAVIGATION_WARNING}`,
  ]);
});

test("deactivateWith returns the very promise the host's flush returns", async () => {
  // VS Code awaits deactivate(); the flush itself (the timer cancelled, the queued edit written)
  // is traceLinks.test.ts's.
  const flushed = Promise.resolve();
  let calls = 0;
  const answer = deactivateWith({
    flushTraceWrites: () => {
      calls += 1;
      return flushed;
    },
  });
  assert.equal(answer, flushed);
  assert.equal(calls, 1);
  await answer;
});
