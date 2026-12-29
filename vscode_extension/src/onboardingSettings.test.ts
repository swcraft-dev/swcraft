// The project's `.vscode/settings.json` as *Onboard Project* reads it to choose the Copilot
// profile: JSON with comments, held to the case table `swcraft init`'s reader is held to
// (`packages/tools/tests/fixtures/vscode_settings/agents_md_setting_cases.json`, read by
// `packages/tools/tests/test_template_contents.py` too), so the two readers cannot differ.

import assert from "node:assert/strict";
import * as fs from "node:fs";
import * as os from "node:os";
import * as path from "node:path";
import { test } from "node:test";
import { clientFilesFor, loadClientTable } from "./agentClients";
import {
  AGENTS_MD_RELATIVE_PATH,
  AGENTS_MD_SETTING,
  companionProfileFor,
  fullProfileMessage,
  MARKDOWN_MARKER_LINE,
} from "./onboarding";
import { PROJECT_ROOT } from "./testSupport";

/** The bundled client table, as the extension reads it at run time (see `onboarding.test.ts`). */
const TABLE = loadClientTable(path.join(PROJECT_ROOT, "fixtures", "agents"));

/** One settings file of the case table, as text or as hex when it is no UTF-8, and its verdict. */
interface SettingsCase {
  name: string;
  text?: string;
  hex?: string;
  verdict: "off" | "not-off" | "unreadable";
}

const SETTINGS_CASES = (
  JSON.parse(
    fs.readFileSync(
      path.join(
        PROJECT_ROOT,
        "..",
        "packages",
        "tools",
        "tests",
        "fixtures",
        "vscode_settings",
        "agents_md_setting_cases.json",
      ),
      "utf8",
    ),
  ) as { cases: SettingsCase[] }
).cases;

test("companionProfileFor: the settings file is read as VS Code reads it, an unreadable one keeps the full profile", () => {
  const chosen = ["copilot", "codex"];
  const expected = {
    off: { kind: "full", reason: "agents-md-off" },
    "not-off": { kind: "companion", profile: TABLE.copilotCompanionSettings.profile },
    unreadable: { kind: "full", reason: "settings-unreadable" },
  };
  assert.ok(SETTINGS_CASES.length >= 20, "the table is read");
  for (const settingsCase of SETTINGS_CASES) {
    const dir = fs.mkdtempSync(path.join(os.tmpdir(), "swcraft-vscode-settings-test-"));
    try {
      fs.writeFileSync(
        path.join(dir, AGENTS_MD_RELATIVE_PATH),
        `${MARKDOWN_MARKER_LINE}\n# SWCraft\n`,
        "utf8",
      );
      const file = path.join(dir, ...TABLE.copilotCompanionSettings.file.split("/"));
      fs.mkdirSync(path.dirname(file), { recursive: true });
      const bytes =
        settingsCase.hex !== undefined
          ? Buffer.from(settingsCase.hex, "hex")
          : Buffer.from(settingsCase.text ?? "", "utf8");
      fs.writeFileSync(file, bytes);
      assert.deepEqual(
        companionProfileFor(dir, TABLE, chosen, clientFilesFor(TABLE, chosen)),
        expected[settingsCase.verdict],
        settingsCase.name,
      );
      assert.deepEqual(fs.readFileSync(file), bytes, `${settingsCase.name}: only read`);
    } finally {
      fs.rmSync(dir, { recursive: true, force: true });
    }
  }
});

test("fullProfileMessage: a settings file that cannot be read is named as one that may turn AGENTS.md off", () => {
  const { file, profile } = TABLE.copilotCompanionSettings;
  assert.equal(
    fullProfileMessage(TABLE, "settings-unreadable"),
    `SWCraft: ${file} cannot be read as JSON with comments and may hold "${AGENTS_MD_SETTING}": false, which keeps Copilot off AGENTS.md, so ${profile.file} keeps SWCraft's instructions for Copilot in full.`,
  );
});
