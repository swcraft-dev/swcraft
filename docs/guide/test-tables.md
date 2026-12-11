<!-- draft: not yet reviewed by the product's author -->

# Test tables: the components and scheduling the test team verifies

<!-- purpose: Handing the test team tables of components and task scheduling, and keeping their review -->

The test team verifies the software against the architecture: which component runs where, in which
task, how often, on which core. SWCraft writes that part of the architecture as **test tables** — one
row per thing to verify, in plain CSV files a spreadsheet tool opens — and the test team adds its own
columns beside SWCraft's: how a row is verified, a comment, accepted or not.

Their columns are **theirs**. SWCraft never writes into the team's files: you take their folder back,
generate the tables again from the current model, and SWCraft joins their columns to the new rows by
each row's UUID. A row whose facts changed since the team accepted it is marked `stale`, so a
review is never silently carried over a change it did not see.

Every value in the tables is computed from the model. The same model and the same annotations give
the same bytes, and nothing in the tables is written by AI.

## In VS Code: one click { #in-vs-code-one-click }

<!-- purpose: Generating and reading the test tables in VS Code: the Test Tables item and its read-only tab -->

The SWCraft panel's *Model* section has **Test Tables**, directly under **Diagrams** (and the palette
*SWCraft: Test Tables*). Click it: it generates the tables again from the model as it is now, with
`swcraft generate test-tables`, and opens them in a tab of their own. While it runs, the item reads
`running…`; afterwards it says `generated` and the time, or `failed`. The command's own output goes to
the **SWCraft** output channel, like every other panel item's.

**The tab is read-only, and that is on purpose.** The tables are a generated result, like the
diagrams: you look at them, and to change one you change the model and press **Test Tables** again.
The CSV files are what goes to the test team, so nothing in VS Code edits them — not the tab, and not
SWCraft. (Opening a CSV file in a plain editor tab works too, but an editor that lines the columns up
for you does it by writing spaces into the file; the tab shows the same text without touching it.)

### The annotations folder { #the-annotations-folder }

<!-- purpose: The first press's question for the test team's folder, where the answer is kept, Change… -->

The first time you press **Test Tables**, a list asks for the test team's **annotations folder** — the
folder holding the tables they handed back ([below](#the-round-trip-with-the-test-team)):

- **Choose a folder…** opens a folder dialog at the project directory;
- **None yet (no annotations)** generates the tables without any — the usual answer before the first
  hand-over;
- once a folder was chosen, the list offers it first, marked *last used*.

Your answer is remembered at once in the setting `swcraft.testTables.annotations`, in the workspace
folder's settings (`.vscode/settings.json`, which your version control shows): a folder inside the
project as a path relative to the project directory, one outside it as an absolute path, and *None
yet* as an empty value. Only that file's value is read: one set in your user settings is not used.
After the first answer, a press asks nothing and generates with the folder you chose — or without
annotations, if you chose *None yet*. Escape ends the press, and nothing runs.

To choose again, click **Change…** at the top of the tab: it asks the same question, then generates.
The top line names the folder as you stored it — a project-relative path, `none yet`, or `a folder
outside the project` followed by its last name, so the tab never shows where your files are stored.

What the folder may be is the command line's to decide, and it refuses a folder inside the model,
`dist/` or `views/` ([below](#when-it-is-refused)). The refusal reaches the tab as any refusal does.

### What the tab shows { #what-the-tab-shows }

<!-- purpose: Reading the Test Tables tab: sub-tabs, groups, row colours, folded cells, shortened values -->

The top line names the project, the SWCraft release that wrote the tables and the annotations
folder, with **Change…** and **Generate** beside them, and under it each table's counts — rows,
accepted, `stale`, rejected and not reviewed — and the number of orphaned annotations.

Below are three sub-tabs: *Components*, *Scheduling* and *Orphaned annotations* with its row count.
Each shows its file as a table:

- **the rows are grouped** as the file groups them ([below](#the-four-files)): a component type with
  its runnables, a task with its entries. A group row is bold and has a control at its left that
  folds its rows away and opens them again; every group is open when the tab opens, and a gap and a
  divider stand before each group. A child row is indented under its group, and its first cell shows
  a short label — an entry `1. <occurrence> : <runnable>`, its place in the task's list first; a
  runnable its name — with the full `row_id` when you hold the pointer over it. The tab draws no
  `position` column: the label carries the place, and the file keeps the column;
- **each row is coloured by its own review state**: accepted green, `stale` orange, rejected red, a row
  nobody has reviewed left plain. A group row and its child rows are reviewed one by one, so a group
  can be accepted while one of its rows is `stale`. The colours are your colour theme's own, softened
  behind the text, and each coloured row has a bar of its colour at its left edge. The `review_state`
  cell holds the state in words as a coloured label, so no meaning rests on the colour alone. Plain
  rows are striped, and the row under the pointer is highlighted. In a high-contrast theme the rows
  are not filled: the label is framed in the state's colour instead;
- **a cell of several lines is drawn line by line** — a type's `occurrences`, a runnable's `mapped`.
  Past five lines it shows the first five and *N more*: a click opens the rest, and *less* folds it
  again;
- **the header stays at the top** while you scroll down, and **the first column stays put** while you
  scroll sideways — the row's `row_id` (`table` on the orphan tab) — so you always know which row you
  are reading. Scrolling sideways stops with a column's start at the edge of that first column;
- **a long value is shortened** with `…`, and the **full value shows when you hold the pointer over the
  cell**. Some cells are drawn more compactly than the file writes them: a list as names separated by
  commas, an empty list as a muted *(none)* (an empty cell stays empty — the two mean different things,
  [below](#an-empty-cell-and-an-empty-list)), the events on one line, and the two hashes by their first
  eight characters. The hover always shows the cell exactly as the file holds it, and the file itself
  is unchanged;
- **`row_uuid` is never shortened**: its cell is drawn whole, however long, so two rows never look
  alike. Dragging its header's edge still narrows it;
- each header shows the column's name exactly as the file writes it, never shortened; holding the
  pointer over it tells whose column it is — SWCraft's or the test team's — and what it means;
- you can widen or narrow a column by dragging the edge of its header. The tab forgets the widths and
  the folded groups when it closes; nothing is stored.

Nothing in the tab can be typed into. It shows what the last press generated: a press regenerates
and redraws it, and nothing else does — saving a model file does not, and neither does a
`swcraft generate test-tables` you run in a terminal, which the next press shows (it regenerates
anyway). The tab does not mark the tables as out of date when you save the model.

**With no tables yet**, the tab shows one line, *No test tables yet.*, and **Generate**. When the files
in `dist/test-tables/` cannot be read as SWCraft wrote them — one was edited, or is missing, or they
were written by an earlier release in an earlier format — it says *The test tables cannot be read;
generate them again.* with **Generate**, and never shows a part of a table. **Generate** is the same
press as the panel item.

**When the run is refused**, the tab shows *The test tables were not generated. The reason is in the
SWCraft output channel.* with **Generate**, and never the earlier tables beside it: the reason is the
command's `Error:` line in the output channel, the tree item says `failed`, and the command wrote
nothing ([below](#when-it-is-refused)).

The tab is a view of a generated file. It is no check of the model and no evidence of anything:
`swcraft validate` is the gate, and an accepted row is the test team's statement, not SWCraft's.

## On the command line { #on-the-command-line }

<!-- purpose: Running generate test-tables on the command line, with or without the test team's folder -->

```sh
swcraft generate test-tables --project swcraft.yaml
swcraft generate test-tables --project swcraft.yaml --annotations test-annotations
```

`swcraft generate test-tables` reads the model, writes the four files of `dist/test-tables/` (under
your manifest's `dist_root`) and writes nothing into your model. `--annotations` names the test team's
folder, which the command reads and never writes ([below](#the-round-trip-with-the-test-team));
without it, every row is *not reviewed*. The run prints where it wrote and one line per table:

```text
Generated test tables: <project>/dist/test-tables
components.csv: 4 rows (0 accepted, 0 stale, 0 rejected, 4 not reviewed)
scheduling.csv: 2 rows (0 accepted, 0 stale, 0 rejected, 2 not reviewed)
```

With `--annotations`, one more line counts the annotations whose row no longer exists:
`Orphaned annotations: 1`. Every run replaces the four files whole, and deletes from the folder a
table file of an earlier format that a run of an earlier release left there
([below](#tables-from-an-earlier-release)). `swcraft clean-outputs` removes them with the rest of
`dist/`, and **Build** neither writes nor needs them: run the command, or press **Test Tables**, when
you hand the tables over.

## The four files { #the-five-files }

<!-- purpose: What dist/test-tables/ holds: two grouped tables, the orphaned annotations and manifest.json -->

| File | Its rows |
|---|---|
| `components.csv` | a group row per component type, followed by a row per runnable of that type |
| `scheduling.csv` | a group row per task, followed by a row per entry of the task's list of runnables |
| `orphaned-annotations.csv` | an annotation of the test team whose row no longer exists |
| `manifest.json` | — it describes the other three |

The two tables are grouped the way a scheduling table usually is: a **group row** states what belongs
to the group as a whole, and the **child rows** after it state what belongs to each of its members.
Types are in name order, each followed by its runnables by name; tasks are in name order, each
followed by its entries in the order the task lists them.

`manifest.json` names the project, the SWCraft release, each table's row count and review-state
counts, each row kind with its `row_id` and `row_uuid` rule and the columns its `facts_hash` reads,
and every column with whose it is (`swcraft` or `test`), which row kinds it belongs to and what it
means, units included. It also carries a digest of every table's facts: two deliveries with the same
digest state the same facts, whatever the test team wrote beside them.

The CSV files are UTF-8, comma-separated, with a header row and every field in double quotes; every
line ends with a single line feed on every platform. A list or a structured value is one cell of JSON
(`["REQ_EXAMPLE_001@1"]`), a yes-or-no value is `true` or `false`, a period is in seconds (`0.01`). A
cell of several lines — `occurrences`, `mapped` — is one quoted cell with line breaks inside it, one
item per line, as a spreadsheet writes a cell with line breaks. The layout is SWCraft's own: no
standard prescribes a table, a CSV file or an *accepted* column.

## What each table says { #what-each-table-says }

<!-- purpose: The rows of components.csv and scheduling.csv, and what each fact is hashed from -->

Every table begins with `row_id` and `row_uuid` — the row's name and the UUID of the one element it
stands for ([below](#a-rows-identity-and-what-a-rename-does)) — and ends with the same five columns:
the test team's `verification_method`, `comment`, `accepted` and `accepted_facts_hash`, then
SWCraft's `review_state`. The part of `row_id` before its first `:` names the row's kind —
`component`, `runnable`, `task` or `entry` — so a spreadsheet filter on *row_id begins with entry:*
shows the entries alone. **Each fact is written once**: a group row carries the group's facts, a
child row only its own, and no column repeats a name `row_id` already holds.

### Columns by row kind { #columns-by-row-kind }

<!-- purpose: Which columns a component, runnable, task and entry row fills, and what each one means -->

A column belongs to one row kind or to both (`description` in `components.csv`, and `row_id`,
`row_uuid` and `facts_hash` everywhere); a column of the other kind is empty.

- **`components.csv`, a `component` row** (`component:<Type>`, the type's UUID): `kind`
  (`application`, `service` or `ecu_abstraction`), `external`, `asil_declared` (the level the
  component declares), `asil_effective` (the declared one, else the highest level of the requirements
  allocated to it; `QM` when nothing is allocated), `memory` (memory name to bytes, as declared),
  `satisfies` (the requirement links as declared), `occurrences` (each path from the root composition
  to an occurrence of the type, member names joined by `/`, one per line; empty for a type the root
  composition does not reach), `description`, `source_ref` (the file declaring the type, relative to
  the model directory).
- **`components.csv`, a `runnable` row** (`runnable:<Type>:<Runnable>`, the runnable's UUID):
  `symbol`, `events` (each event with its declared fields, periods as `period_s` in seconds),
  `min_start_interval_s`, `concurrent`, `wcet` (the budget as written, `400us`), `wcet_type`,
  `mapped` — one line per occurrence of its type, `<path> → <task>` or `<path> → not mapped`; for a
  type with no occurrence `not-in-composition`, or `not-in-composition → <task>` when a task lists the
  runnable by its type — and `description`.
- **`scheduling.csv`, a `task` row** (`task:<Task>`, the task's UUID): `period_s`, `priority`,
  `partition`, `core` (the core the task's partition is placed on), `wcet` (the task's budget as
  written), `description`, `source_ref` (the file declaring the task).
- **`scheduling.csv`, an `entry` row** (`entry:<Task>:<occurrence>:<Runnable>`, the entry's own UUID):
  `position` (its place in the task's list, counted from 1) and `component` (the type of the
  occurrence it runs). The occurrence is its path, or `<Type> (not in composition)` for an entry that
  names a type the root composition does not reach.

`facts_hash` is a short fingerprint of a row's facts: the columns of its kind above but the names
and `source_ref`, and what its names stand for, by UUID — never a name itself, and never a fact the
row does not show. So a type row hashes its occurrences by the UUIDs of the members on each path, a
runnable row its type and, for each line of `mapped`, the occurrence and the task by their UUIDs, and
its entry point (its `symbol`, else its name); an entry row hashes its task and the occurrence, type
and runnable it runs, by their UUIDs. A task row hashes none of its entries, and a type row none of
its runnables: each is a row of its own. `facts_hash` changes when a fact changes, and not when a
file is renamed or moved. A changed description changes it too: what is verified can depend on it.

`manifest.json` carries the tables' `schema_version`, `3.0.0` since the tables were grouped. A new
major number says that `facts_hash` is computed differently: every verdict given on tables of an
earlier major number that joins a row of the new tables turns `stale` once, on the first generation
with the new one; a verdict in a table the new format removed becomes an orphaned annotation.

### An empty cell and an empty list { #an-empty-cell-and-an-empty-list }

<!-- purpose: What an empty cell, [] and {} mean in a test table -->

**An empty cell of a column of the row's kind means "not declared in the model"** and nothing else;
a column of the other row kind is always empty. A list or a map is always written: `[]` or `{}` when
the model declares no member (`satisfies: []`, `memory: {}`). False is `false`, zero is `0`, a
safety level of QM is `QM`; what is not mapped is said in words — `not mapped` in `mapped` — never by
an empty cell.

### What the tables do not say { #what-the-tables-do-not-say }

<!-- purpose: The limits of the test tables: no execution order, no measured time, no data flow -->

- **No execution order.** `position` is the order in which the task lists its runnables, not the
  order in which they run; the tables say nothing about dispatch, preemption or interrupts.
- **No measured time.** `wcet` is the architect's budget, not a measurement.
- **No sequences, no data flow, no interfaces, no memory access of a partition**: later tables may
  carry them; these two do not.
- **No proof.** The tables are a view of the model and prove nothing about the software. An `accepted`
  row is the test team's statement, never SWCraft's, and no table is verification evidence.

## The round trip with the test team { #the-round-trip-with-the-test-team }

<!-- purpose: Handing the tables over, taking the team's folder back and regenerating with their review kept -->

1. **Hand the tables over.** Run `swcraft generate test-tables --project swcraft.yaml` (or press
   **Test Tables** with *None yet*) and give the test team the folder `dist/test-tables/` — a copy of
   it; how it reaches them is yours to choose.
2. **The team fills its columns.** In each table they fill `verification_method` and `comment` as they
   like, and `accepted` with `yes` or `no` (or leave it empty), on a group row and on a child row
   alike. They may hand back the generated files they edited, or slim files of their own holding
   `row_uuid` and their columns only (`row_id` helps a reader and is kept when present): SWCraft reads
   the test team's columns by name and ignores every other column, because the model is the truth for
   the facts. `manifest.json` handed back with the tables is expected and not read.
3. **Take their folder back** and keep it in the project outside the model, `dist/` and `views/` —
   `test-annotations/`, say — or anywhere outside the project.
4. **Generate again with their folder**:
   `swcraft generate test-tables --project swcraft.yaml --annotations test-annotations` (or press
   **Test Tables** and choose that folder once). SWCraft joins every annotation to the row of the same
   `row_uuid` in the same table ([below](#a-rows-identity-and-what-a-rename-does)) and computes
   `review_state`.
5. **Read `review_state`** in each row, or the counts the run prints:
   - `not-reviewed` — no annotation, or `accepted` empty; a comment or a method alone accepts nothing;
   - `accepted` or `rejected` — `accepted` is `yes` or `no`, and the row's facts are the ones the team
     looked at;
   - `stale` — the team accepted or rejected the row, and its facts have changed since. A `stale` row
     keeps the team's `accepted` value as they wrote it: SWCraft flags it, it does not clear it.

**How SWCraft knows the facts changed.** The first generation after a verdict writes the facts it
refers to into `accepted_facts_hash`: the value the team put there, else the row's own `facts_hash`
in the file they handed back — the facts they were looking at. Every later generation compares that
with the row's current `facts_hash`. When no facts can be found for a verdict, `accepted_facts_hash`
is written as `none`, which matches nothing, so the row stays `stale` until somebody looks at it — a
`stale` file handed back unedited stays `stale`.

**To accept a `stale` row again**, the team looks at its new facts and clears its
`accepted_facts_hash` cell: the next generation takes the row's current `facts_hash` as the facts the
verdict refers to, and the row is `accepted` (or `rejected`) again. Changing `accepted` alone is not
enough.

**Nothing is lost on the way.** An annotation whose row no longer exists goes to
`orphaned-annotations.csv` with the table it was for, never dropped. That file is read back too when
the team hands the bundle back, so an orphan survives every later round, and is joined to its row
again if the row comes back. A row whose four test-team cells are all empty is no annotation: it is
not carried and never becomes an orphan, so a row nobody annotated can leave the model without
leaving anything behind. The team's folder is never written: after a run its files are byte for byte
what they were.

## A row's identity, and what a rename does { #a-rows-identity-and-what-a-rename-does }

<!-- purpose: Which changes keep a row and its review, which turn it stale, and which make an orphan -->

**A row is its `row_uuid`**: the UUID of the one element it stands for — the component type, the
runnable, the task, or the entry in the task's list. A search for that value in the model finds the
element. `row_id` is the row's name for you to read; an annotation joins the row of the same
`row_uuid` in the same table, and no other, whatever its `row_id` says. A period, a partition, a
core, a file or a comment is never part of a row's identity.

So moving the file that declares a component or a task keeps every row and its verdict as they were:
only `source_ref` changes, and it is no fact. Changing a fact of a row — a period, a priority, a
runnable's events — keeps the row and the annotation, and a verdict on that row turns `stale`; the
rows of its group do not, because each row is reviewed on its own facts.

**A rename keeps the rows and their verdicts**, because a name is no fact:

- **renaming a component type, a composition member or a task** changes the `row_id` and the names
  in the cells, and turns nothing `stale`;
- **renaming a runnable** keeps its row and its entries' rows. Its runnable row turns `stale` only when
  the runnable declares no `symbol`, since its name is then its entry point; changing a `symbol`
  turns its row `stale` too. The entry rows keep their verdicts: an entry row hashes no symbol.

Placing another component type in a member turns the rows that run it `stale`: the occurrence's type
is hashed by its UUID, and what is verified changed.

**Moving an entry to another task** keeps its row only when the move keeps the entry's UUID: through
the assistant, the new entry states the old entry's `uuid` ([An element's UUID](model.md#an-elements-uuid)).
Then the moved entry's row turns `stale` (its task changed), and so does every entry row of either
task whose place in its list shifted, and the runnable's row (its `mapped` line changed); both task
rows keep their verdicts, because a task row hashes none of its entries. Reordering a task's list
turns the entries whose place shifted `stale`, and the task row keeps its verdict. A move that does
not state the UUID is a new entry: names never stand for a move.

**Removing an element and creating it again**, rather than renaming it, gives it a new UUID: its rows
are new rows, *not reviewed*, and their old annotations become orphans.

A spreadsheet tool that changes a `row_uuid` cell as it saves — reformatting it, say — breaks the join
for that row in the same way: the annotation becomes an orphan, which you see, never a silent loss.

## How `row_uuid` is written, and when it changes { #how-row-uuid-is-written-and-when-it-changes }

<!-- purpose: Where row_uuid comes from, why every element needs one, and when a row gets a new one -->

**One value, as the model holds it.** `row_uuid` is the element's `uuid`, written exactly as the
model holds it, with nothing added: a `DCE:` prefix, upper or lower case, whatever the element
states. A component type, a runnable, a task and an entry each hold their own
([how an element gets one](model.md#an-elements-uuid)).

**Every element a row needs holds one, or nothing is written.** The run refuses
([below](#when-it-is-refused)) when a component type, a runnable, a task, an entry, or a composition
member on the path to an occurrence holds no `uuid` — the members because an occurrence is hashed
by their UUIDs, so a gap would hide a rename. An empty `row_uuid` would leave every annotation on
that row an orphan. `swcraft uuid assign --project swcraft.yaml`, or **Assign UUIDs** in the panel,
gives each one its value once, and adds nothing but `uuid` lines.

**Unique.** Two elements holding one UUID is an error of `swcraft check-model`, which refuses the
tables too, so a `row_uuid` names exactly one row of its table.

**When a row's UUID changes.** A UUID never changes while the element exists: a rename keeps it.
An element removed and created again gets a new one, so its rows are new rows, and their old
annotations become orphans. An orphan keeps its `row_uuid` in `orphaned-annotations.csv`, so the
team can annotate the row that replaced it while the orphan is still in the folder they hand back.

## Tables from an earlier release { #tables-from-an-earlier-release }

<!-- purpose: What becomes of a test team folder written against the three tables of an earlier release -->

An earlier release wrote three tables — `components.csv`, `component-placement.csv` and
`runnable-scheduling.csv` — first without a `row_uuid` column (`schema_version` `1.0.0`), then, in
development builds before this format, with one that named an occurrence's rows by a value built
from several UUIDs (`2.0.0`). A folder the test team annotated against them is read as follows, and
nothing they wrote is dropped without a word:

- **`components.csv` without a `row_uuid` column** (`1.0.0`) is refused, naming the file and its
  header line. Give it the column, holding each annotated type's UUID — the new `components.csv`
  shows it on the type's row — or move the team's cells to the new file.
- **`components.csv` with a `row_uuid` column** (`2.0.0`): a row stating a component type's UUID
  joins the type's group row, the same value in the same table. (Those builds wrote a `:`, `/`, `%`
  or a space inside a UUID percent-encoded, so a row of a type whose UUID holds one — a `DCE:` prefix,
  say — states another value, joins no row and becomes an orphan.) A verdict on it turns `stale` once
  — the row's facts are hashed anew — and stays so until the team accepts it again; a comment or a
  method alone stays *not reviewed*. A row with an annotation and an empty `row_uuid` (the type had no
  UUID then) is refused, naming the file, the line and the column: fill in the type's UUID.
- **`component-placement.csv` and `runnable-scheduling.csv`**, in either format: read as annotations
  of their old table names. No row of the two tables can join one, so every annotation in them goes
  to `orphaned-annotations.csv` under its old table's name, where the team finds the new row by the
  element's name and annotates it. An empty `row_uuid`, or none, is not refused in these two files.
  Once a run has carried them into `orphaned-annotations.csv`, delete the old file from the team's
  folder: while it stays beside the orphan file, an annotation the two state alike is read once, and
  one they state differently is refused, naming both files.
- **`orphaned-annotations.csv`**: carried as it is; an orphan with an empty `row_uuid`, or from a file
  with no such column, stays an orphan.

A tables folder `dist/test-tables/` still holding files of an earlier format shows in the tab as
tables that cannot be read until the next press; the next run writes the four files and deletes the
two old tables.

## When it is refused { #when-it-is-refused }

<!-- purpose: Why generate test-tables refuses, and that a refused run writes nothing -->

The command exits 1 with one `Error:` line, and writes nothing, when:

- it cannot read the project, or the project's `toolchain_version` names another release;
- `swcraft check-model` reports an error — the line counts them; run `swcraft check-model` to read
  them. Warnings refuse nothing. A table built over a model the check refuses could publish a guess as
  a fact: a runnable in two tasks, say;
- an element a row needs holds no `uuid`: *the test tables need a uuid on every component type,
  runnable, composition member, task and task entry; 2 hold none: tasks:Task_10ms, tasks:Task_10ms
  entry {swc: ExampleConsumerSWC, runnable: ExampleConsumerRun}. Run swcraft uuid assign.* — five
  named at most, then how many more;
- `--annotations` is given empty; the annotations folder does not exist, lies inside the model
  directory, `dist/` or `views/` (the last two are emptied by `swcraft clean-outputs`), or overlaps
  `dist/test-tables/` — compared without regard to case, so `Dist/review` is refused on every
  computer, as it would be inside `dist/` on one whose disk ignores case;
- a file of the team's folder cannot be used: not UTF-8; `components.csv` or `scheduling.csv` without
  a `row_uuid` column, or with a row that fills a test-team cell and leaves `row_uuid` empty; the
  orphan file without a `table` column, or naming a table that never was; a header naming one column
  twice; one `row_uuid` twice in a table, in one file or across files (a row without one, in the old
  files and the orphan file, by its `row_id`); or an `accepted` value other than `yes`, `no` or empty
  (case and spaces aside: `Yes` reads as `yes`, `TRUE` is refused). The line names the file as you
  gave it, and the line and column.

A file in the team's folder that names no table is listed in one `Warning:` line and ignored; the run
goes on. Spreadsheet habits are read as they are meant: a byte order mark at the start, Windows line
ends, spaces around `row_id`, `accepted`, `accepted_facts_hash` and `facts_hash`, and empty rows at the
end. A `row_uuid` is read exactly as written, spaces included, because a model's `uuid` may hold them:
a cell your spreadsheet padded names another UUID, and its annotation becomes an orphan.

When the files cannot be written, the run says so: a failure before the first file is replaced
replaces nothing; on Windows, a file another program holds open can stop the run between two files,
and then the line says the test tables were *only partly replaced* — run the command again. In VS Code
every one of these shows as the refusal page of the tab, with the line in the output channel.
