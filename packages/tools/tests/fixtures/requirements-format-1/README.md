# The requirements import as format 1 of the mapping file reads it

Recorded once, at commit `8ad360360`, before the needs mapping file's format 2 and the declared Sphinx-Needs table
change the code that produced it. The recorder is the one-off script `20261223-requirements-format-1-record.py`, kept
with the development notes; it is not run again, so these bytes stay the ones taken before the change. A test that
grades the new code **reads** them and never records.

| File | What it holds | What it is an oracle for |
|---|---|---|
| `imports/<case>/result.json` | One real `swcraft import requirements` into a fresh copy of `examples/basic`, for every needs file of `../contracts/requirements-interchange/` (`examples/`, `negative/`, `negative-reader-only/` and `schema-stricter/` with no mapping; the Sphinx build, SWCraft's own output, the team's build and the team's converter file with the mapping the tests read each through): the argv, the exit code, both streams, the requirement files written | The requirement files of an accepted import, and the refusal of a refused one |
| `imports/<case>/requirements/*.yaml` | The requirement files that run added or changed | The same import under the format-2 mapping writes the same bytes |
| `bookkeeping.json` | The need keys the reader ignores unchecked, group by group as the code divides them; the package schema's need properties, typed and allowed; the mapping's forbidden names with their reasons, the backlink suffix, the reader's refused need keys; the mapping SWCraft's own names make | The declared table holds every key, in its group, so the move loses nothing |
| `mappings.json` | Every mapping file of the fixtures, read by format 1: its dump, or its refusal (key path and sentence) | What each case's mapping meant: the import's oracle translates it into the stored answers of the same meaning, the mapping files themselves being gone; the refusals are kept as read and compared by none |

A case whose file names an empty `current_version` is refused without `--baseline`; it is recorded so, and once more
with `--baseline RECORDED` beside it (`…--baseline-RECORDED`).

What is **not** an oracle here: the report a run prints (`stdout`) gains the key table of the needs file (only
whether a refused run prints one is compared), and the
refusals that name `ignore` or `types` name the new keys, by design; the mapping SWCraft's own names make
(`default_mapping`) is retired, with its default description source `content`, its type map `req`/`spec` and its
removal status `rejected`; it is still read, as the meaning a case recorded with no mapping was imported under. A later
comparison names those differences, never re-records them; the cases whose outcome moved are a closed list in the test
that reads the record.
