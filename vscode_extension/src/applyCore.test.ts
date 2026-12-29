// Apply's pure logic (applyCore.ts): the dry run's and the applied run's documents, and the dry
// run's preview in the links' words, read on `swcraft links apply`'s own answers, the
// runs the Python side writes into src/fixtures/linking/apply/runs.json
// (test_requirement_link_view.py holds it byte-equal).

import assert from "node:assert/strict";
import { test } from "node:test";

import { APPLY_UNREADABLE_LINE, applyDocumentOf, applyPreview } from "./applyCore";
import { LINKS_APPLY_WORDING } from "./linkingTab";
import { readLinkingFixture } from "./linkingTestSupport";

/** The fixture's dry run, its applied run and the dry run after it, which has nothing left to write. */
function runs(): Record<"dryRun" | "applied" | "noChange", { stdout: string }> {
  return JSON.parse(readLinkingFixture("apply/runs.json"));
}

test("applyDocumentOf reads the dry run's document, and the applied run's only when asked for it", () => {
  const { dryRun, applied, noChange } = runs();
  const document = applyDocumentOf(dryRun.stdout);
  assert.deepEqual(document?.summary, {
    written: 1,
    confirmed: 1,
    rejected: 0,
    alreadyDone: 2,
    stale: 1,
    notWritten: 0,
    undecided: 0,
    files: 2,
    noChange: false,
  });
  assert.match(document?.plan ?? "", /^sha256:[0-9a-f]{64}$/);
  assert.deepEqual(
    document?.write.map((item) => [item.requirement, item.target]),
    [["PF-4", { kind: "core", owner: null, name: "Core0" }]],
  );
  assert.equal(applyDocumentOf(noChange.stdout)?.summary.noChange, true);
  assert.equal(applyDocumentOf(noChange.stdout)?.summary.alreadyDone, 4);
  // The applied run prints the plan it wrote: the dry run's document but for its dryRun.
  assert.equal(applyDocumentOf(applied.stdout), undefined, "no dry run");
  const written = applyDocumentOf(applied.stdout, { dryRun: false });
  assert.deepEqual(written, { ...document, dryRun: false });
  assert.equal(applyDocumentOf(dryRun.stdout, { dryRun: false }), undefined, "no applied run");
  assert.equal(applyDocumentOf("Write links to the model\n", { dryRun: false }), undefined);
  assert.equal(applyDocumentOf("", { dryRun: false }), undefined);
});

test("applyDocumentOf refuses a document of another shape as a whole", () => {
  const raw = JSON.parse(runs().dryRun.stdout);
  const forms: [string, unknown][] = [
    ["not JSON", "{"],
    ["another kind", { ...raw, kind: "link-view" }],
    ["another schema", { ...raw, schemaVersion: 2 }],
    ["an applied run", { ...raw, dryRun: false }],
    ["a plan of another form", { ...raw, plan: "sha256:12" }],
    ["a count not a count", { ...raw, summary: { ...raw.summary, written: -1 } }],
    ["no noChange", { ...raw, summary: { ...raw.summary, noChange: "no" } }],
    ["a section not a list", { ...raw, stale: {} }],
    ["an item without its element", { ...raw, write: [{ ...raw.write[0], target: null }] }],
    [
      "an owner of another type",
      { ...raw, write: [{ ...raw.write[0], target: { kind: "port", owner: 1, name: "p" } }] },
    ],
    ["a reason not a text", { ...raw, stale: [{ ...raw.stale[0], reason: 3 }] }],
    [
      "a raised level without its after",
      { ...raw, raisedLevels: [{ component: "C", before: "QM", declared: null }] },
    ],
  ];
  for (const [what, form] of forms) {
    const text = typeof form === "string" ? form : JSON.stringify(form);
    assert.equal(applyDocumentOf(text), undefined, what);
    // The applied run's document is read as strictly: each other form refused there too.
    if (typeof form !== "string" && what !== "an applied run") {
      const applied = JSON.stringify({ ...(form as object), dryRun: false });
      assert.equal(applyDocumentOf(applied, { dryRun: false }), undefined, `applied: ${what}`);
    }
  }
  assert.notEqual(applyDocumentOf(JSON.stringify(raw)), undefined, "the unchanged document reads");
  const applied = JSON.stringify({ ...raw, dryRun: false });
  assert.notEqual(applyDocumentOf(applied, { dryRun: false }), undefined, "and the applied one");
});

/** A CLI run as `spawnCli()` answers it, with the Markdown report file it wrote. */
function applyRun(exitCode: number | null, stdout: string, stderr = "", reportMarkdown?: string) {
  return { exitCode, stdout, stderr, spawnFailed: false, reportMarkdown };
}

test("applyPreview: Write under a plan that writes something, none under No change, a refusal or an unreadable run", () => {
  const { dryRun, noChange } = runs();
  const write = applyPreview(applyRun(0, dryRun.stdout, "", "# m\n"), "/s", LINKS_APPLY_WORDING);
  assert.equal(write.kind, "write");
  assert.deepEqual(
    write.kind === "write" ? write.document : undefined,
    applyDocumentOf(dryRun.stdout),
  );
  // The imports' dry-run report: the CLI's Markdown form, the full list, no line of the extension's.
  assert.deepEqual(write.report, { cliText: dryRun.stdout, notes: [], markdown: "# m\n" });
  const unchanged = applyPreview(applyRun(0, noChange.stdout), "/s", LINKS_APPLY_WORDING);
  assert.deepEqual(unchanged, {
    kind: "noChange",
    report: { cliText: noChange.stdout, notes: [] },
    document: applyDocumentOf(noChange.stdout),
  });
  const refused = applyPreview(applyRun(1, "", "Error: refused\n"), "/s", LINKS_APPLY_WORDING);
  assert.equal(refused.kind, "shown");
  assert.deepEqual(refused.report.notes, ["Nothing was written."]);
  const unreadable = applyPreview(
    applyRun(0, "Write links to the model\n"),
    "/s",
    LINKS_APPLY_WORDING,
  );
  assert.deepEqual(unreadable, {
    kind: "shown",
    report: { cliText: "Write links to the model\n", notes: [APPLY_UNREADABLE_LINE] },
  });
  const stopped = applyPreview(applyRun(null, ""), "/s", LINKS_APPLY_WORDING);
  assert.deepEqual(stopped.report.notes, [LINKS_APPLY_WORDING.stopped, "Nothing was written."]);
});
