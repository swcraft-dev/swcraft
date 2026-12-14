// The panel review driven through a recording fake host over a temporary reviews directory and a
// temporary project: the re-read and its transitions, a tab per key, the disabled line, the
// disposal, the tab's answer (the only write of a decision), the two commands, the row's click
// and the reach table.
//
// What these do not reach: the host's VS Code implementation in commands.ts (one expression per
// member), the adapter's tree items, the view's registration, watcher and timer, and the tab as
// VS Code draws it (`FakeTabPanel` records what is set, not what a webview shows).

import assert from "node:assert/strict";
import * as fs from "node:fs";
import * as os from "node:os";
import * as path from "node:path";
import { after, test } from "node:test";

import {
  checkApproval,
  DECISION_SUFFIX,
  decisionFileName,
  decisionRecord,
  EARLIER_ANSWER_IN_PLACE,
  NO_LONGER_WAITING,
  PANEL_FILE,
  type PendingRecord,
  panelRecord,
  parsePending,
  pendingFileName,
  REVIEW_AVAILABLE_KEY,
  REVIEW_OPEN_COMMAND,
  REVIEW_TAB_VIEW_TYPE,
  type ReviewNode,
  reviewBadgeTooltip,
  reviewKey,
  reviewTabTitle,
  STALE_MS,
  UNREADABLE_LABEL,
} from "./reviewCore";
import {
  REVIEW_OPEN_TITLE,
  REVIEW_TABS_REACH,
  ReviewTabs,
  reviewNodeCommand,
  reviewNodeIcon,
} from "./reviewTabs";
import { FAKE_COLUMNS, FakeReviewTabsHost, type FakeTabPanel, PROJECT_ROOT } from "./testSupport";

function vector(name: string): string {
  return fs.readFileSync(path.join(PROJECT_ROOT, "fixtures", "review", name), "utf8");
}
const PENDING = vector("pending.json");
const OTHER_WAIT = "0f".repeat(16);

const roots: string[] = [];
after(() => {
  for (const root of roots) {
    fs.rmSync(root, { recursive: true, force: true });
  }
});

/** A project with its manifest, a reviews directory, and a host that sees the project. */
function setup(): { host: FakeReviewTabsHost; reviews: ReviewTabs; dir: string; manifest: string } {
  const root = fs.mkdtempSync(path.join(os.tmpdir(), "swcraft-review-tabs-"));
  roots.push(root);
  const project = path.join(root, "project");
  fs.mkdirSync(project);
  fs.writeFileSync(path.join(project, "swcraft.yaml"), "model_root: model\n", "utf8");
  const manifest = fs.realpathSync.native(path.join(project, "swcraft.yaml"));
  const dir = path.join(root, "reviews");
  fs.mkdirSync(dir);
  const host = new FakeReviewTabsHost(dir, [manifest]);
  return { host, reviews: new ReviewTabs(host), dir, manifest };
}

/** A shared vector's record, `pending.json`'s by default, asked by the project at *manifest*. */
function recordOf(
  manifest: string,
  overrides: Partial<PendingRecord> = {},
  text = PENDING,
): PendingRecord {
  const parsed = parsePending(text);
  assert.ok(parsed.ok);
  return {
    ...parsed.record,
    project: { ...parsed.record.project, manifest },
    ...overrides,
  };
}

function writePending(dir: string, record: PendingRecord): void {
  fs.writeFileSync(path.join(dir, pendingFileName(record)), JSON.stringify(record), "utf8");
}

function removePending(dir: string, record: PendingRecord): void {
  fs.rmSync(path.join(dir, pendingFileName(record)));
}

function decisions(dir: string): string[] {
  return fs.readdirSync(dir).filter((name) => name.endsWith(DECISION_SUFFIX));
}

function rowOf(record: PendingRecord): { changeSetId: string; question: string } {
  return { changeSetId: record.change_set_id, question: record.question };
}

function creates(host: FakeReviewTabsHost): string[] {
  return host.events.filter((event) => event.startsWith("create "));
}

/** The one panel the host created. */
function onlyPanel(host: FakeReviewTabsHost): FakeTabPanel {
  assert.equal(host.panels.length, 1, "one review tab was created");
  return host.panels[0];
}

test("a re-read opens one tab per live record of this window's project, in the active group, keeping the focus", () => {
  const { host, reviews, dir, manifest } = setup();
  const record = recordOf(manifest);
  writePending(dir, record);
  // Another project's question is not this window's.
  writePending(
    dir,
    recordOf("/elsewhere/swcraft.yaml", { change_set_id: "cs-20261025T120000Z-0a1b2d" }),
  );
  reviews.rereadReviews();
  assert.deepEqual(host.events, [
    `context ${REVIEW_AVAILABLE_KEY} true`,
    `badge 1 ${reviewBadgeTooltip(1)}`,
    "tree changed",
    `create ${REVIEW_TAB_VIEW_TYPE} ${reviewTabTitle(record)} ${FAKE_COLUMNS.active} true ${JSON.stringify({ enableScripts: true, localResourceRoots: [] })}`,
  ]);
  assert.match(onlyPanel(host).webview.html, new RegExp(record.change_set_id));
  assert.deepEqual(
    reviews.reviewViewChildren().map((node) => node.key),
    [reviewKey(record)],
  );
  assert.deepEqual(reviews.reviewViewChildren(reviews.reviewViewChildren()[0]), []);

  // A re-read never reopens a record this window opened a tab for, even once that tab closed.
  reviews.rereadReviews();
  onlyPanel(host).close();
  reviews.rereadReviews();
  assert.equal(creates(host).length, 1);
});

test("with no project detected a re-read lists nothing, opens nothing and clears the badge", () => {
  const { host, reviews, dir, manifest } = setup();
  writePending(dir, recordOf(manifest));
  host.manifests = [];
  reviews.rereadReviews();
  assert.deepEqual(host.events, [
    `context ${REVIEW_AVAILABLE_KEY} false`,
    "badge none",
    "tree changed",
  ]);
  assert.equal(host.queries.get("reviewsDir"), undefined, "the directory is not read");
  assert.deepEqual(reviews.reviewViewChildren(), []);
});

test("panel.json is written by the first re-read and again when it is missing, and left alone while it is there", () => {
  const { reviews, dir } = setup();
  const file = path.join(dir, PANEL_FILE);
  // Another release's file: what this extension shows must stand in its place.
  fs.writeFileSync(file, "{}", "utf8");
  reviews.rereadReviews();
  assert.equal(fs.readFileSync(file, "utf8"), panelRecord());

  // A window of another release may have started since.
  fs.writeFileSync(file, "{}", "utf8");
  reviews.rereadReviews();
  assert.equal(fs.readFileSync(file, "utf8"), "{}");

  // The user emptied the directory, or removed it, while the window is open.
  fs.rmSync(file);
  reviews.rereadReviews();
  assert.equal(fs.readFileSync(file, "utf8"), panelRecord());
  fs.rmSync(dir, { recursive: true });
  reviews.rereadReviews();
  assert.deepEqual(fs.readdirSync(dir), [PANEL_FILE]);
});

test("panel.json is not written without a project", () => {
  const { host, reviews, dir } = setup();
  host.manifests = [];
  reviews.rereadReviews();
  assert.deepEqual(fs.readdirSync(dir), []);
});

test("a panel.json that cannot be written is logged once, tried again and stops nothing else", () => {
  const { host, reviews, dir, manifest } = setup();
  // A folder at the name refuses the rename, on every platform.
  fs.mkdirSync(path.join(dir, PANEL_FILE));
  writePending(dir, recordOf(manifest));
  reviews.rereadReviews();
  reviews.rereadReviews();
  assert.equal(host.errors.length, 1);
  assert.match(host.errors[0], /panel\.json could not be written/);
  assert.equal(creates(host).length, 1, "the waiting question is shown all the same");

  fs.rmdirSync(path.join(dir, PANEL_FILE));
  reviews.rereadReviews();
  assert.equal(fs.readFileSync(path.join(dir, PANEL_FILE), "utf8"), panelRecord());
});

test("a question whose heartbeat is older than STALE_MS by the host's clock is not shown", () => {
  const { host, reviews, dir, manifest } = setup();
  writePending(dir, recordOf(manifest));
  host.nowMs = Date.now() + STALE_MS + 1_000;
  reviews.rereadReviews();
  assert.deepEqual(host.events, [
    `context ${REVIEW_AVAILABLE_KEY} true`,
    "badge none",
    "tree changed",
  ]);
});

test("a tab per key: revealed when its record is the same, replaced when the key holds another", () => {
  const { host, reviews, dir, manifest } = setup();
  const record = recordOf(manifest);
  writePending(dir, record);
  reviews.rereadReviews();
  const first = onlyPanel(host);
  host.events.length = 0;
  reviews.reviewOpenCommand(rowOf(record));
  assert.deepEqual(host.events.slice(-1), ["reveal undefined true"]);
  assert.equal(creates(host).length, 0);

  // Another server's wait under the same key: the old tab goes, the new record's tab opens.
  const newer = recordOf(manifest, { wait: OTHER_WAIT });
  writePending(dir, newer);
  host.events.length = 0;
  reviews.rereadReviews();
  const changes = host.events.filter((event) => event === "dispose" || event.startsWith("create "));
  assert.deepEqual(
    changes.map((event) => event.split(" ")[0]),
    ["dispose", "create"],
  );
  assert.equal(host.panels.length, 2);
  assert.notEqual(host.panels[1], first);
});

test("a disposal leaves a newer tab at the key alone", () => {
  const { host, reviews, dir, manifest } = setup();
  writePending(dir, recordOf(manifest));
  reviews.rereadReviews();
  host.panels[0].holdDisposal = true;
  const newer = recordOf(manifest, { wait: OTHER_WAIT });
  writePending(dir, newer);
  reviews.rereadReviews();
  assert.equal(host.panels.length, 2);
  assert.ok(host.panels[0].disposed, "the re-read disposed the older tab");
  // VS Code reports the older panel's disposal after the newer tab took its key.
  host.panels[0].fireDisposal();
  host.events.length = 0;
  reviews.reviewOpenCommand(rowOf(newer));
  assert.equal(creates(host).length, 0, "the newer tab is still the key's");
  assert.deepEqual(host.events.slice(-1), ["reveal undefined true"]);
});

test("the re-read's transitions: a vanished question disables its tab, its return enables it, a forgotten one opens again", () => {
  const { host, reviews, dir, manifest } = setup();
  const record = recordOf(manifest);
  writePending(dir, record);
  reviews.rereadReviews();
  const panel = onlyPanel(host);
  removePending(dir, record);
  reviews.rereadReviews();
  assert.deepEqual(panel.posts, [{ type: "disable", line: NO_LONGER_WAITING }]);

  // The same record back (a re-read that failed for a moment): the page is rendered afresh.
  panel.webview.html = "";
  writePending(dir, record);
  reviews.rereadReviews();
  assert.match(panel.webview.html, new RegExp(record.change_set_id));
  panel.setVisible(true);
  assert.equal(panel.posts.length, 1, "an enabled tab shown again gets no disable line");

  // Closed, then gone from a successful listing: forgotten, so its return opens a tab again.
  panel.close();
  removePending(dir, record);
  reviews.rereadReviews();
  assert.equal(panel.posts.length, 1, "a closed tab whose question vanished is posted nothing");
  writePending(dir, record);
  reviews.rereadReviews();
  assert.equal(creates(host).length, 2);
});

test("the disabled line is re-sent when a hidden tab is shown again", () => {
  const { host, reviews, dir, manifest } = setup();
  const record = recordOf(manifest);
  writePending(dir, record);
  reviews.rereadReviews();
  const panel = onlyPanel(host);
  removePending(dir, record);
  reviews.rereadReviews();
  panel.setVisible(false);
  assert.equal(panel.posts.length, 1, "a hidden tab is sent nothing");
  panel.setVisible(true);
  assert.deepEqual(panel.posts, [
    { type: "disable", line: NO_LONGER_WAITING },
    { type: "disable", line: NO_LONGER_WAITING },
  ]);
});

test("only a tab's message writes a decision; the open and refresh commands write none", () => {
  const { host, reviews, dir, manifest } = setup();
  const record = recordOf(manifest);
  writePending(dir, record);
  reviews.reviewOpenCommand(rowOf(record));
  reviews.reviewRefreshCommand();
  reviews.rereadReviews();
  assert.deepEqual(decisions(dir), [], "the open and refresh commands write no decision");
  const panel = onlyPanel(host);
  panel.receive({ type: "ready" });
  assert.deepEqual(decisions(dir), [], "a message that is no answer writes nothing");

  panel.receive({ decision: "approve", digest: record.digest });
  assert.deepEqual(decisions(dir), [decisionFileName(record)]);
  assert.equal(
    fs.readFileSync(path.join(dir, decisionFileName(record)), "utf8"),
    decisionRecord(record, "approve", record.digest),
  );
  assert.ok(host.events.includes("dispose"), "the answered tab closes");
});

test("Stop the plan writes a stop on the item's question; on a plan question it writes nothing", () => {
  const { host, reviews, dir, manifest } = setup();
  const item = recordOf(manifest, {}, vector("pending-item.json"));
  const plan = recordOf(manifest, {}, vector("pending-plan.json"));
  writePending(dir, item);
  writePending(dir, plan);
  reviews.rereadReviews();
  assert.ok(host.events.includes(`badge 2 ${reviewBadgeTooltip(2, true)}`));
  assert.equal(host.panels.length, 2);
  const tabOf = (record: PendingRecord) =>
    host.panels.find((panel) => panel.title === reviewTabTitle(record));
  tabOf(plan)?.receive({ decision: "stop", digest: plan.digest });
  assert.deepEqual(decisions(dir), []);
  tabOf(item)?.receive({ decision: "stop", digest: item.digest });
  assert.deepEqual(decisions(dir), [decisionFileName(item)]);
  assert.equal(
    fs.readFileSync(path.join(dir, decisionFileName(item)), "utf8"),
    vector("decision-stop.json"),
  );
});

test("the stop question's tab writes a stop or a keep, and refuses an approve", () => {
  for (const decision of ["stop", "reject", "approve"] as const) {
    const { host, reviews, dir, manifest } = setup();
    const stop = recordOf(manifest, {}, vector("pending-plan-stop.json"));
    writePending(dir, stop);
    reviews.rereadReviews();
    assert.ok(host.events.includes(`badge 1 ${reviewBadgeTooltip(1, true)}`));
    const panel = onlyPanel(host);
    assert.equal(panel.title, reviewTabTitle(stop));
    panel.receive({ decision, digest: stop.digest });
    if (decision === "approve") {
      assert.deepEqual(decisions(dir), []);
      continue;
    }
    const written = JSON.parse(fs.readFileSync(path.join(dir, decisionFileName(stop)), "utf8"));
    assert.deepEqual([written.question, written.decision], ["plan-stop", decision]);
  }
});

test("a question of another release is a row with no tab, counted on the badge", () => {
  const { host, reviews, dir, manifest } = setup();
  const record = recordOf(manifest);
  writePending(dir, record);
  const foreign = "cs-20261212T120000Z-0a1b2c.colour";
  fs.writeFileSync(
    path.join(dir, `${foreign}.pending.json`),
    JSON.stringify({ format: 3, project: { name: "x", manifest } }),
    "utf8",
  );
  fs.writeFileSync(path.join(dir, "panel.json"), JSON.stringify({ project: { manifest } }), "utf8");
  reviews.rereadReviews();
  assert.equal(creates(host).length, 1, "only the readable question opens a tab");
  assert.ok(host.events.includes(`badge 2 ${reviewBadgeTooltip(2, true)}`));
  const rows = reviews.reviewViewChildren();
  assert.deepEqual(
    rows.map((row) => [row.key, row.question]),
    [
      [reviewKey(record), "delta"],
      [foreign, undefined],
    ],
  );
  assert.equal(rows[1].label, UNREADABLE_LABEL);
  assert.equal(reviewNodeCommand(rows[1]), undefined);
  assert.notEqual(reviewNodeIcon(rows[1]), reviewNodeIcon(rows[0]));
  // Gone from the directory, gone from the view.
  fs.rmSync(path.join(dir, `${foreign}.pending.json`));
  reviews.rereadReviews();
  assert.equal(reviews.reviewViewChildren().length, 1);
});

test("a click that met an earlier answer leaves the review tab live", () => {
  const { host, reviews, dir, manifest } = setup();
  const record = recordOf(manifest);
  writePending(dir, record);
  reviews.rereadReviews();
  const panel = onlyPanel(host);
  // An answer to an earlier copy of the question, still at the decision's name.
  const earlier = decisionRecord({ ...record, wait: OTHER_WAIT }, "approve", record.digest);
  fs.writeFileSync(path.join(dir, decisionFileName(record)), earlier, "utf8");
  panel.receive({ decision: "reject" });
  assert.deepEqual(panel.posts, [{ type: "note", line: EARLIER_ANSWER_IN_PLACE }]);
  assert.equal(fs.readFileSync(path.join(dir, decisionFileName(record)), "utf8"), earlier);
  assert.ok(!host.events.includes("dispose"));

  // Live: once the server cleared the earlier answer, the next click is written.
  fs.rmSync(path.join(dir, decisionFileName(record)));
  panel.receive({ decision: "reject" });
  assert.equal(
    fs.readFileSync(path.join(dir, decisionFileName(record)), "utf8"),
    decisionRecord(record, "reject", record.digest),
  );
});

test("a click on a disabled review tab answers nothing and re-sends the tab's disabled line", () => {
  const { host, reviews, dir, manifest } = setup();
  const record = recordOf(manifest);
  writePending(dir, record);
  reviews.rereadReviews();
  const panel = onlyPanel(host);
  // An approval whose posted digest is not the question's disables the tab; the question is
  // still waiting, so only the disabled check stops the next click.
  panel.receive({ decision: "approve", digest: "sha256:0" });
  const refusal = checkApproval(record, record.text, "sha256:0");
  assert.ok(!refusal.ok);
  assert.deepEqual(panel.posts, [{ type: "disable", line: refusal.reason }]);
  panel.receive({ decision: "reject" });
  assert.deepEqual(decisions(dir), []);
  assert.deepEqual(panel.posts, [
    { type: "disable", line: refusal.reason },
    { type: "disable", line: refusal.reason },
  ]);
});

test("a row that matches no live record opens nothing and writes nothing", () => {
  const { host, reviews, dir, manifest } = setup();
  const record = recordOf(manifest);
  writePending(dir, record);
  // The re-read opens the live record's tab; a stale row then opens or reveals nothing more.
  reviews.rereadReviews();
  host.events.length = 0;
  reviews.reviewOpenCommand({
    changeSetId: `${record.change_set_id}-gone`,
    question: record.question,
  });
  reviews.reviewOpenCommand({
    changeSetId: record.change_set_id,
    question: `${record.question}-gone`,
  });
  assert.deepEqual(
    host.events.filter((event) => event.startsWith("create ") || event.startsWith("reveal ")),
    [],
  );
  assert.deepEqual(decisions(dir), []);
  // The live row, for contrast, reveals its tab.
  reviews.reviewOpenCommand(rowOf(record));
  assert.ok(host.events.some((event) => event.startsWith("reveal ")));
});

test("the review view's commands with no project show the usual notification and read nothing", () => {
  const { host, reviews, dir, manifest } = setup();
  writePending(dir, recordOf(manifest));
  host.manifests = [];
  reviews.reviewOpenCommand(rowOf(recordOf(manifest)));
  reviews.reviewRefreshCommand();
  assert.deepEqual(host.events, ["no project", "no project"]);
  assert.equal(host.queries.get("reviewsDir"), undefined);
});

test("the review view's row click is the open command with the row's change set and question", () => {
  const changeSetId = "cs-20261025T120000Z-0a1b2c";
  const node: ReviewNode = {
    key: `${changeSetId}.delta`,
    changeSetId,
    question: "delta",
    label: "Add the wheel speed port",
    description: "",
    tooltip: "",
  };
  assert.deepEqual(reviewNodeCommand(node), {
    command: REVIEW_OPEN_COMMAND,
    title: REVIEW_OPEN_TITLE,
    arguments: [{ changeSetId: node.changeSetId, question: node.question }],
  });
});

test("each method works taken off its instance, and the reach is REVIEW_TABS_REACH", () => {
  const drivers: Record<keyof ReviewTabs, (reviews: ReviewTabs) => unknown> = {
    rereadReviews: (reviews) => reviews.rereadReviews(),
    reviewViewChildren: (reviews) => reviews.reviewViewChildren(),
    reviewOpenCommand: (reviews) => reviews.reviewOpenCommand(undefined),
    reviewRefreshCommand: (reviews) => reviews.reviewRefreshCommand(),
  };
  for (const [name, reach] of Object.entries(REVIEW_TABS_REACH)) {
    const { host, reviews } = setup();
    host.manifests = [];
    const method = name as keyof ReviewTabs;
    // Taken off the instance: an arrow field keeps it.
    const detached = { [method]: reviews[method] } as unknown as ReviewTabs;
    drivers[method](detached);
    const resolved = (host.queries.get("resolveManifestOrNotify") ?? 0) > 0;
    assert.deepEqual({ spawns: false, needsProject: resolved, showsIndicator: false }, reach, name);
  }
});
