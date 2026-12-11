// Sync guard: activityTree.ts's TREE_VIEW_ID, the id commands.ts creates the SWCraft TreeView
// under, must name the view id package.json's `contributes.views` declares for the SWCraft
// Activity Bar entry. A typo in either silently breaks the TreeView (a view created for an id VS
// Code never renders, or a declared view with no tree) with no other automated signal.
//
// That the adapter creates the view under this constant, once, is adapterBoundary.test.ts's sweep
// (`createTreeView(TREE_VIEW_ID` written once, in commands.ts).

import assert from "node:assert/strict";
import * as fs from "node:fs";
import * as path from "node:path";
import { test } from "node:test";

import { TREE_VIEW_ID } from "./activityTree";

// tsc emits src/**/*.ts -> out/ (rootDir: src), so this compiled test lives
// at out/treeViewId.test.js; package.json is one level up from out/.
const PACKAGE_JSON_PATH = path.join(__dirname, "..", "package.json");

function packageJsonViewId(): string {
  const pkg = JSON.parse(fs.readFileSync(PACKAGE_JSON_PATH, "utf8")) as {
    contributes: { views: Record<string, Array<{ id: string }>> };
  };
  const views = pkg.contributes.views.swcraft;
  assert.ok(
    views && views.length > 0,
    "package.json's contributes.views.swcraft must declare at least one view",
  );
  return views[0].id;
}

test("activityTree.ts's TREE_VIEW_ID matches package.json's contributes.views.swcraft[0].id", () => {
  assert.equal(
    TREE_VIEW_ID,
    packageJsonViewId(),
    "TREE_VIEW_ID in activityTree.ts must match the view id declared in package.json, " +
      "or createTreeView() creates a view VS Code never renders",
  );
});
