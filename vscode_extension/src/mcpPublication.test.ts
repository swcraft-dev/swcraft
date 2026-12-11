// The MCP server publication's decisions, with a recording constructor and `Uri.file`: the
// definition each descriptor becomes, the provider's id and definition list, and which
// configuration change refreshes the set.
//
// What these do not reach: mcpAdapter.ts, which passes `vscode.McpStdioServerDefinition` and
// `vscode.Uri.file`, registers under `mcpDefinitionProvider(…).id` and holds the two
// subscriptions (the folder trigger among them); VS Code consulting the provider.

import assert from "node:assert/strict";
import { test } from "node:test";

import { MCP_PROVIDER_ID, type McpServerDescriptor } from "./mcpProvider";
import { mcpDefinitionProvider, refreshOnConfiguration, toStdioDefinition } from "./mcpPublication";
import { readManifest } from "./testSupport";
import { EXECUTABLE_SETTING } from "./toolchain";

/** What the recording constructor built: its five arguments, and the `cwd` assigned after. */
interface Built {
  args: unknown[];
  cwd?: { file: string };
}

const construct = (...args: unknown[]): Built => ({ args });
const file = (where: string) => ({ file: where });

function descriptor(name: string): McpServerDescriptor {
  return {
    label: `SWCraft (${name})`,
    command: "/opt/swcraft/bin/swcraft",
    args: ["mcp-serve", "--project", `/work/${name}/swcraft.yaml`],
    cwd: `/work/${name}`,
    env: { PYTHONUTF8: "1" },
    version: "0.24.0",
  };
}

test("the provider is registered under the id package.json declares", () => {
  const providers = readManifest().contributes?.mcpServerDefinitionProviders ?? [];
  assert.equal(providers.length, 1, "SWCraft publishes exactly one provider");
  const published = mcpDefinitionProvider({ definitions: () => [] }, construct, file);
  assert.equal(published.id, providers[0].id);
  assert.equal(published.id, MCP_PROVIDER_ID);
});

test("toStdioDefinition passes the five constructor arguments and carries the descriptor's cwd", () => {
  const one = descriptor("brake");
  const definition = toStdioDefinition(one, construct, file);
  assert.deepEqual(definition.args, [one.label, one.command, one.args, one.env, one.version]);
  assert.deepEqual(definition.cwd, { file: one.cwd }, "the server is spawned in the folder");
});

test("the provider's definitions are its descriptors as they are at the call, each one built", () => {
  let descriptors = [descriptor("brake")];
  const published = mcpDefinitionProvider({ definitions: () => descriptors }, construct, file);
  descriptors = [descriptor("brake"), descriptor("steer")];
  assert.deepEqual(
    published.definitions().map((definition) => definition.cwd),
    [{ file: "/work/brake" }, { file: "/work/steer" }],
  );
  assert.deepEqual(
    published.definitions().map((definition) => definition.args[0]),
    ["SWCraft (brake)", "SWCraft (steer)"],
  );
});

test("a configuration change refreshes the set only when it affects swcraft.executable", () => {
  let refreshed = 0;
  const provider = { refresh: () => (refreshed += 1) };
  const asked: string[] = [];
  refreshOnConfiguration(provider, (section) => {
    asked.push(section);
    return section === EXECUTABLE_SETTING;
  });
  assert.equal(refreshed, 1, "`swcraft.executable` names the command every definition spawns");
  assert.deepEqual(asked, [EXECUTABLE_SETTING]);

  refreshOnConfiguration(provider, (section) => section !== EXECUTABLE_SETTING);
  assert.equal(refreshed, 1, "another setting's change leaves the set alone");
});
