// The grouped rows and the multi-line cells of the Test Tables tab, on tables built in memory: the
// committed bundle's own checks are testTablesTab.test.ts'.

import assert from "node:assert/strict";
import * as fs from "node:fs";
import * as os from "node:os";
import * as path from "node:path";
import { after, test } from "node:test";

import {
  CELL_LINES_SHOWN,
  cellLinesHtml,
  childRowLabel,
  GROUP_ROW_KINDS,
  LESS_TEXT,
  moreText,
  parseCsv,
  readTestTables,
  rowKindOf,
  TEST_TABLES_LABELS,
  TEST_TABLES_SCRIPT,
  TEST_TABLES_STYLE,
  type TestTablesColumn,
  type TestTablesRead,
  type TestTablesTable,
  testTablesPage,
} from "./testTablesTab";

const NONCE = "bm9uY2Vub25jZW5vbmNl";
const UUID = "5d0c1c9e-2f1b-4b8e-9a51-0e3c7f2a9b44";

const temporaryDirectories: string[] = [];
after(() => {
  for (const directory of temporaryDirectories) {
    fs.rmSync(directory, { recursive: true, force: true });
  }
});

function column(name: string): TestTablesColumn {
  return { name, owner: name === "comment" ? "test" : "swcraft", meaning: `the ${name}` };
}

const COLUMNS = ["row_id", "row_uuid", "task", "description", "comment", "review_state"].map(
  column,
);

function scheduling(rows: string[][]): TestTablesTable {
  return {
    file: "scheduling.csv",
    label: "Scheduling",
    columns: COLUMNS,
    rows,
    reviewStates: { accepted: 0, stale: 0, rejected: 0, "not-reviewed": rows.length },
  };
}

function page(tables: TestTablesTable[]): string {
  const read: Extract<TestTablesRead, { kind: "tables" }> = {
    kind: "tables",
    project: "p",
    swcraftVersion: "0.0.0",
    tables,
    orphans: {
      file: "orphaned-annotations.csv",
      label: "Orphaned annotations",
      columns: [column("table")],
      rows: [],
    },
  };
  return testTablesPage(read, { nonce: NONCE, annotations: "review" });
}

const SIX = [
  "Line 1 of the description.",
  "Line 2 of the description.",
  "Line 3 of the description.",
  "Line 4 of the description.",
  "Line 5 of the description.",
  "Line 6 of the description.",
].join("\n");

const TASK_ROW = ["task:T", UUID, "T", SIX, "", "not-reviewed"];
const ENTRY_ROW = [
  "entry:T:/r/a:A",
  "0b9e6a0e-7c51-4c4e-8d0a-2b1f3e4d5c6a",
  "T",
  "",
  "",
  "not-reviewed",
];

test("the sub-tabs are Components, Scheduling and Orphaned annotations; no retired table is labelled", () => {
  assert.deepEqual(TEST_TABLES_LABELS, {
    "components.csv": "Components",
    "scheduling.csv": "Scheduling",
    "orphaned-annotations.csv": "Orphaned annotations",
  });
  assert.deepEqual([...GROUP_ROW_KINDS].sort(), ["component", "task"]);
});

test("parseCsv: a quoted cell holding line breaks, a 54-line one included, is one field", () => {
  const long = Array.from({ length: 54 }, (_, index) => `/Root/m${index + 1}`).join("\n");
  const records = parseCsv(`"row_id","occurrences"\n"component:T","${long}"\n"component:U",""\n`);
  assert.ok(records !== undefined);
  assert.equal(records.length, 3);
  assert.equal(records[1][1].split("\n").length, 54);
  assert.equal(records[1][1], long);
});

test("a group row: bold, its disclosure open, the rows after it its children, indented", () => {
  const html = page([
    scheduling([
      TASK_ROW,
      ENTRY_ROW,
      ENTRY_ROW.map((cell, index) => (index === 0 ? "entry:T:/r/a:B" : cell)),
    ]),
  ]);
  assert.match(
    html,
    /<tr class="group" data-group="0"><td[^>]*><div class="cell"><button type="button" class="toggle" aria-expanded="true"[^>]*data-group="0">▾<\/button>task:T<\/div><\/td>/,
  );
  assert.equal((html.match(/<tr class="child" data-parent="0">/g) ?? []).length, 2);
  assert.match(TEST_TABLES_STYLE, /tbody tr\.group > td \{ font-weight: 600; \}/);
  assert.match(
    TEST_TABLES_STYLE,
    /tbody tr\.child > td:first-child > \.cell \{ padding-left: 40px; \}/,
  );
  assert.match(TEST_TABLES_STYLE, /tbody tr\[hidden\] \{ display: none; \}/);
});

test("the kind is row_id's prefix: no column repeats it; the orphan file opens no group", () => {
  assert.equal(rowKindOf("entry:T:/r/a:A"), "entry");
  assert.equal(rowKindOf("task:T"), "task");
  assert.equal(rowKindOf("plain"), "plain");
  assert.ok(!COLUMNS.some((each) => each.name === "row_kind"));
  const orphans = { ...scheduling([TASK_ROW, ENTRY_ROW]), reviewStates: undefined };
  const html = page([orphans]);
  assert.ok(!html.includes('class="group'));
  assert.ok(!html.includes('<tr class="child'));
});

test("each row keeps its own review state: a stale group row over a not-reviewed child", () => {
  const stale = [...TASK_ROW.slice(0, -1), "stale"];
  const html = page([
    {
      ...scheduling([stale, ENTRY_ROW]),
      reviewStates: { accepted: 0, stale: 1, rejected: 0, "not-reviewed": 1 },
    },
  ]);
  assert.match(html, /<tr class="group tinted row-stale" data-group="0">/);
  assert.match(html, /<tr class="child" data-parent="0">/);
});

test("row_uuid is drawn whole", () => {
  const html = page([scheduling([TASK_ROW])]);
  assert.ok(html.includes(`<div class="cell whole">${UUID}</div>`));
});

test("a multi-line cell: line by line; past five, the first five and 'N more', the rest folded", () => {
  const six = cellLinesHtml(SIX);
  assert.equal((six.match(/<div class="line">/g) ?? []).length, CELL_LINES_SHOWN);
  assert.equal((six.match(/<div class="line folded" hidden>/g) ?? []).length, 1);
  assert.ok(
    six.endsWith(
      `<button type="button" class="more" aria-expanded="false" data-more="1 more" data-less="${LESS_TEXT}">1 more</button>`,
    ),
  );
  assert.equal(moreText(49), "49 more");

  const five = cellLinesHtml(SIX.split("\n").slice(0, 5).join("\n"));
  assert.equal((five.match(/<div class="line">/g) ?? []).length, 5);
  assert.ok(!five.includes("more"));
  assert.ok(!five.includes("hidden"));

  assert.equal(cellLinesHtml("one line"), "one line");
  assert.equal(
    cellLinesHtml("<b>\n&"),
    '<div class="line">&lt;b&gt;</div><div class="line">&amp;</div>',
  );
});

test("a multi-line cell breaks at CRLF, CR and LF alike", () => {
  for (const end of ["\r\n", "\r", "\n"]) {
    const six = cellLinesHtml(SIX.split("\n").join(end));
    assert.equal((six.match(/<div class="line">/g) ?? []).length, CELL_LINES_SHOWN);
    assert.equal((six.match(/<div class="line folded" hidden>/g) ?? []).length, 1);
    assert.ok(six.endsWith(">1 more</button>"));
  }
  assert.equal(
    cellLinesHtml("a\rb\r\nc"),
    '<div class="line">a</div><div class="line">b</div><div class="line">c</div>',
  );
});

test("a multi-line cell's hover is the whole cell as read", () => {
  const html = page([scheduling([TASK_ROW])]);
  assert.ok(html.includes(`title="${SIX}"`));
});

test("the script holds both toggles, and stores nothing", () => {
  assert.ok(TEST_TABLES_SCRIPT.includes('document.querySelectorAll("button.toggle[data-group]")'));
  assert.ok(TEST_TABLES_SCRIPT.includes("row.hidden = !open;"));
  assert.ok(TEST_TABLES_SCRIPT.includes('document.querySelectorAll("button.more")'));
  assert.ok(TEST_TABLES_SCRIPT.includes("line.hidden = !open;"));
  assert.ok(!TEST_TABLES_SCRIPT.includes("setState"));
  assert.ok(!TEST_TABLES_SCRIPT.includes("localStorage"));
});

test("a bundle of an earlier schema is unreadable, never a partial table", () => {
  const dist = fs.mkdtempSync(path.join(os.tmpdir(), "swcraft-test-tables-groups-"));
  temporaryDirectories.push(dist);
  const directory = path.join(dist, "test-tables");
  fs.mkdirSync(directory);
  const columns = ["row_id", "row_uuid", "review_state"].map(column);
  const orphanColumns = ["table", "row_id", "row_uuid"].map(column);
  fs.writeFileSync(
    path.join(directory, "manifest.json"),
    JSON.stringify({
      schema_version: "2.0.0",
      project: "p",
      swcraft_version: "0.0.0",
      tables: [
        {
          file: "components.csv",
          columns,
          rows: 1,
          review_states: { accepted: 0, stale: 0, rejected: 0, "not-reviewed": 1 },
        },
      ],
      orphaned_annotations: { file: "orphaned-annotations.csv", columns: orphanColumns, rows: 0 },
    }),
    "utf-8",
  );
  fs.writeFileSync(
    path.join(directory, "components.csv"),
    `"row_id","row_uuid","review_state"\n"component:T","${UUID}","not-reviewed"\n`,
    "utf-8",
  );
  fs.writeFileSync(
    path.join(directory, "orphaned-annotations.csv"),
    `"table","row_id","row_uuid"\n`,
    "utf-8",
  );

  const read = readTestTables(dist);
  assert.deepEqual(read, {
    kind: "unreadable",
    reason: "the bundle's schema_version is not 3.x: generate the tables again",
  });
});

test("a child row's first cell: '<position>. <occurrence> : <runnable>' from row_id and position, the full row_id on hover; no position column", () => {
  const columns = ["row_id", "position", "component"];
  assert.equal(
    childRowLabel(columns, [
      "entry:Task_100ms:VehicleStateManager:PublishOperatingState",
      "1",
      "VehicleStateManager",
    ]),
    "1. VehicleStateManager : PublishOperatingState",
  );
  assert.equal(
    childRowLabel(columns, ["entry:T:Chassis/BrakeSubsystem/FrontBrakeSensor:Publish", "2", "S"]),
    "2. Chassis/BrakeSubsystem/FrontBrakeSensor : Publish",
  );
  assert.equal(
    childRowLabel(columns, ["entry:T:Logger (not in composition):Log", "3", "Logger"]),
    "3. Logger (not in composition) : Log",
  );
  assert.equal(childRowLabel(columns, ["runnable:T:Run", "", ""]), "Run");
  assert.equal(childRowLabel(columns, ["task:T", "", ""]), undefined);
  // A row_id of another shape, an entry without its position, or a table without row_id keeps the row_id.
  assert.equal(childRowLabel(columns, ["entry:T:A", "1", ""]), undefined);
  assert.equal(childRowLabel(columns, ["entry:T:/r/a:A", "", ""]), undefined);
  assert.equal(childRowLabel(["row_id"], ["entry:T:/r/a:A"]), undefined);
  assert.equal(childRowLabel(columns, ["runnable:T", "", ""]), undefined);
  // A task name may hold ':' (a task is no ARXML-bound element): the group row names the task, and the
  // runnable, an AUTOSAR Identifier, is the part after the last ':', whatever the occurrence holds.
  assert.equal(childRowLabel(columns, ["entry:T:fast:a:R", "1", ""], "task:T:fast"), "1. a : R");
  assert.equal(
    childRowLabel(columns, ["entry:T:fast:x:y:R", "2", ""], "task:T:fast"),
    "2. x:y : R",
  );
  assert.equal(childRowLabel(columns, ["entry:T:a:R", "3", ""], "task:T"), "3. a : R");
  assert.equal(childRowLabel(columns, ["runnable:C:Run", "", ""], "component:C"), "Run");
  const fastTask = {
    ...scheduling([TASK_ROW, ENTRY_ROW]),
    columns: [...COLUMNS.slice(0, 1), column("position"), ...COLUMNS.slice(1)],
    rows: [
      ["task:T:fast", "", ...TASK_ROW.slice(1)],
      ["entry:T:fast:a:R", "1", ...ENTRY_ROW.slice(1)],
    ],
  };
  assert.ok(
    page([fastTask]).includes(
      '<tr class="child" data-parent="0"><td title="entry:T:fast:a:R"><div class="cell">1. a : R</div></td>',
    ),
  );
  const withPosition = {
    ...scheduling([TASK_ROW, ENTRY_ROW]),
    columns: [...COLUMNS.slice(0, 1), column("position"), ...COLUMNS.slice(1)],
    rows: [
      [TASK_ROW[0], "", ...TASK_ROW.slice(1)],
      [ENTRY_ROW[0], "1", ...ENTRY_ROW.slice(1)],
    ],
  };
  const html = page([withPosition]);
  assert.ok(
    html.includes(
      '<tr class="child" data-parent="0"><td title="entry:T:/r/a:A"><div class="cell">1. /r/a : A</div></td>',
    ),
  );
  assert.ok(!html.includes(">position</div>"));
  assert.equal(
    (html.split("</table>")[0].match(/<th scope="col"/g) ?? []).length,
    withPosition.columns.length - 1,
  );
  assert.match(
    html,
    /<div class="cell"><button type="button" class="toggle"[^>]*>▾<\/button>task:T<\/div>/,
  );
});

test("the label and the toggle go to the row_id column wherever the manifest puts it", () => {
  const moved = [1, 0, 2, 3, 4, 5];
  const child = ["runnable:C:Run", ...ENTRY_ROW.slice(1)];
  const table = {
    ...scheduling([TASK_ROW, child]),
    columns: moved.map((index) => COLUMNS[index]),
    rows: [TASK_ROW, child].map((row) => moved.map((index) => row[index])),
  };
  const html = page([table]);
  assert.match(
    html,
    /<tr class="group" data-group="0"><td[^>]*><div class="cell whole">[^<]*<\/div><\/td><td[^>]*><div class="cell"><button type="button" class="toggle"[^>]*>▾<\/button>task:T<\/div>/,
  );
  assert.match(
    html,
    /<tr class="child" data-parent="0"><td[^>]*><div class="cell whole">[^<]*<\/div><\/td><td title="runnable:C:Run"><div class="cell">Run<\/div><\/td>/,
  );
});

test("striping skips the gap rows and the rows a collapsed group hides", () => {
  assert.match(TEST_TABLES_STYLE, /tbody tr:nth-child\(even of :not\(\.gap\):not\(\[hidden\]\)\)/);
  assert.match(TEST_TABLES_STYLE, /tbody tr\[hidden\] \{ display: none; \}/);
});

test("before every group row but the first: a gap row with a divider; striping skips the gaps", () => {
  const html = page([
    scheduling([
      TASK_ROW,
      ENTRY_ROW,
      TASK_ROW.map((cell, index) => (index === 0 ? "task:U" : cell)),
    ]),
  ]);
  const gap = `<tr class="gap" aria-hidden="true"><td colspan="${COLUMNS.length}"></td></tr>`;
  assert.equal(html.split(gap).length - 1, 1);
  assert.ok(html.indexOf(gap) < html.indexOf('data-group="2"'));
  assert.ok(html.indexOf(gap) > html.indexOf('data-parent="0"'));
  assert.match(
    TEST_TABLES_STYLE,
    /tbody tr\.gap > td \{ height: 10px; padding: 0; border-right: none;\s+border-bottom: 2px solid var\(--vscode-panel-border\);/,
  );
});

test("a group row with no child draws no toggle, so nothing reads as folded", () => {
  const html = page([
    scheduling([
      TASK_ROW,
      TASK_ROW.map((cell, index) => (index === 0 ? "task:U" : cell)),
      ENTRY_ROW,
    ]),
  ]);
  assert.match(
    html,
    /data-group="0"><td[^>]*><div class="cell"><span class="toggle" aria-hidden="true"><\/span>task:T<\/div>/,
  );
  assert.match(
    html,
    /data-group="1"><td[^>]*><div class="cell"><button type="button" class="toggle"/,
  );
});

test("every group opens expanded: the script shows every child row and opens every toggle on load", () => {
  assert.ok(
    TEST_TABLES_SCRIPT.includes(
      'for (const row of Array.from(document.querySelectorAll("tr[data-parent]"))) row.hidden = false;',
    ),
  );
  assert.ok(TEST_TABLES_SCRIPT.includes('toggle.setAttribute("aria-expanded", "true");'));
  const html = page([scheduling([TASK_ROW, ENTRY_ROW])]);
  assert.ok(!/<tr[^>]*data-parent[^>]*hidden/.test(html));
  assert.ok(!html.includes('aria-expanded="false" aria-label="Show or hide'));
});
