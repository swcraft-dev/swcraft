// The panel review as activation sets it up: the real `registerReviewView` of commands.ts, with the
// `vscode` module answered by an inert stand-in, since plain node has none. Home and project are
// temporary directories.
//
// What this does not reach: VS Code itself. The stand-in answers every call with itself, so the
// view, the watcher and the window's events exist and never fire. That `activate()` calls
// `registerReviewView` is activation.test.ts's.

import assert from "node:assert/strict";
import * as fs from "node:fs";
import Module from "node:module";
import * as os from "node:os";
import * as path from "node:path";
import { after, test } from "node:test";

import { PANEL_FILE, panelRecord, REVIEWS_DIRNAME } from "./reviewCore";
import { PROJECT_ROOT } from "./testSupport";

const root = fs.mkdtempSync(path.join(os.tmpdir(), "swcraft-review-activation-"));
after(() => fs.rmSync(root, { recursive: true, force: true }));

/** A value that can be called, constructed and read, and answers with itself; *known* members are real. */
function inert(known: Record<string, unknown> = {}): unknown {
  // Not an arrow function: an adapter's own class extends one of these.
  function base(): void {}
  const value: unknown = new Proxy(base, {
    get: (_target, key) => {
      if (key === Symbol.toPrimitive) {
        return () => "inert";
      }
      if (typeof key === "symbol" || key === "then") {
        return undefined;
      }
      return Object.hasOwn(known, key) ? known[key] : value;
    },
    set: () => true,
    apply: () => value,
    construct: () => value as object,
  });
  return value;
}

/** commands.ts, loaded with *vscode* as its `vscode` module. */
function loadCommands(vscode: unknown): typeof import("./commands") {
  const loader = Module as unknown as { _load(request: string, ...rest: unknown[]): unknown };
  const load = loader._load;
  loader._load = (request, ...rest) =>
    request === "vscode" ? vscode : load.call(loader, request, ...rest);
  try {
    return require("./commands");
  } finally {
    loader._load = load;
  }
}

test("activation writes panel.json: registering the review view starts the first re-read", () => {
  const home = path.join(root, "home");
  const project = path.join(root, "project");
  fs.mkdirSync(home);
  fs.mkdirSync(project);
  fs.writeFileSync(path.join(project, "swcraft.yaml"), "model_root: model\n", "utf8");
  // The SWCraft home is the user's own; `LOCALAPPDATA` comes first on Windows.
  Object.assign(process.env, { HOME: home, LOCALAPPDATA: home, USERPROFILE: home });

  const workspace = inert({ workspaceFolders: [{ uri: { fsPath: project } }] });
  const commands = loadCommands(inert({ workspace }));
  const subscriptions: { dispose(): unknown }[] = [];
  const context = inert({ subscriptions, extensionPath: PROJECT_ROOT }) as Parameters<
    typeof commands.registerReviewView
  >[0];
  const provider = inert() as Parameters<typeof commands.registerCommands>[1];
  const written = (): string[] =>
    (fs.readdirSync(home, { recursive: true }) as string[]).filter(
      (name) => path.basename(name) === PANEL_FILE,
    );
  try {
    commands.registerCommands(context, provider);
    assert.deepEqual(written(), [], "the commands alone announce nothing");
    commands.registerReviewView(context);

    const files = written();
    assert.equal(files.length, 1, "one panel.json, in the user's SWCraft home");
    assert.equal(path.basename(path.dirname(files[0])), REVIEWS_DIRNAME);
    assert.equal(fs.readFileSync(path.join(home, files[0]), "utf8"), panelRecord());
  } finally {
    // The registration's timer is among them.
    for (const subscription of subscriptions) {
      subscription.dispose();
    }
  }
});
