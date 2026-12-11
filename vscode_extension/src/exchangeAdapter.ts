// The extension's one setting writer, shared by the requirements import's mapping and the Test
// Tables annotations pick.

import * as vscode from "vscode";

/**
 * The extension's **one setting writer**: *value* written into *setting* in the workspace
 * folder's `.vscode/settings.json`, or cleared for `undefined`. Each caller reads its setting
 * back as `inspect().workspaceFolderValue` alone, so a user or workspace-file value is
 * neither used nor left behind. A failed write is one channel line, never a throw.
 */
export async function rememberWorkspaceSetting(
  workspaceRoot: string,
  setting: string,
  value: string | undefined,
  outputChannel: vscode.OutputChannel,
): Promise<void> {
  try {
    await vscode.workspace
      .getConfiguration(undefined, vscode.Uri.file(workspaceRoot))
      .update(setting, value, vscode.ConfigurationTarget.WorkspaceFolder);
  } catch (error) {
    const detail = error instanceof Error ? error.message : String(error);
    outputChannel.appendLine(`SWCraft: the setting ${setting} was not written: ${detail}`);
  }
}
