// The CLI's spawn: the child's environment, the streamed and captured output, and the echo of
// the command line. vscode-free, so it runs under plain `node --test` with real children; the
// output channel is the structural `RunChannel`, which `vscode.OutputChannel` satisfies.

import { spawn } from "node:child_process";
import * as os from "node:os";
import { StringDecoder } from "node:string_decoder";
import { type ChildCapture, captureChild, decodeChunks } from "./commandCore";
import type { VersionProbe } from "./healthCheck";
import { SWCRAFT_COMMAND_NAME } from "./toolchain";
import { quoteArgvForEcho } from "./toolchainInstall";
import type { SpawnCliOptions, SpawnCliResult } from "./viewRunHost";

/** The part of an output channel a spawn writes to. */
export interface RunChannel {
  append(value: string): void;
  appendLine(value: string): void;
}

/**
 * The environment every CLI spawn runs in: the extension host's own, plus `PYTHONUTF8=1`.
 *
 * On Windows, Python >= 3.11 writes a piped stdout/stderr in the locale encoding unless
 * UTF-8 mode is on, so a non-ASCII project path in an error or traceback came back
 * mojibake. The switch is a no-op where the locale is already UTF-8.
 */
export function cliEnv(): NodeJS.ProcessEnv {
  return { ...process.env, PYTHONUTF8: "1" };
}

/**
 * Spawn *executable* with *argv* in *cwd*, streaming stdout/stderr to *outputChannel* and
 * resolving once the process exits or fails to launch.
 *
 * **The echo is the canonical command line, not the spawn's first argument:**
 * `$ swcraft validate --project swcraft.yaml` is what a reader can retype in a terminal.
 * The spawn uses the absolute path so it depends on no `PATH` (a GUI-launched VS Code does
 * not inherit the shell's); the launch-failure line and *Check Editor Tooling* name it.
 *
 * **`options.input`** is written to the child's stdin as UTF-8, which is then closed; without it
 * the stdin is left as the spawn opens it. A child may exit without reading it: the pipe's error
 * then (`EPIPE`, `EOF` on Windows, `ERR_STREAM_DESTROYED`) is taken and dropped, and the run's
 * exit and streams decide the outcome, read on `'close'`.
 */
export function spawnCli(
  executable: string,
  argv: string[],
  cwd: string,
  outputChannel: RunChannel,
  options: SpawnCliOptions = {},
): Promise<SpawnCliResult> {
  // `echoStdout: false`: the stdout is a JSON document the caller reads, never written to
  // the channel.
  const echoStdout = options.echoStdout ?? true;
  outputChannel.appendLine(`$ ${SWCRAFT_COMMAND_NAME} ${argv.join(" ")}`);
  return new Promise<SpawnCliResult>((resolve) => {
    const child = spawn(executable, argv, { cwd, env: cliEnv() });
    // The captured streams are decoded once at the end, and the channel is fed through one
    // streaming decoder per stream, so a multi-byte character split across chunks survives.
    const stdoutChunks: Buffer[] = [];
    const stdout = (): string => decodeChunks(stdoutChunks);
    const stderrChunks: Buffer[] = [];
    const stderr = (): string => decodeChunks(stderrChunks);
    const stdoutDecoder = new StringDecoder("utf8");
    const stderrDecoder = new StringDecoder("utf8");
    child.stdout?.on("data", (chunk: Buffer) => {
      stdoutChunks.push(chunk);
      if (echoStdout) {
        outputChannel.append(stdoutDecoder.write(chunk));
      }
    });
    child.stderr?.on("data", (chunk: Buffer) => {
      stderrChunks.push(chunk);
      outputChannel.append(stderrDecoder.write(chunk));
    });
    child.on("error", (err) => {
      outputChannel.appendLine(
        `SWCraft: failed to launch the SWCraft CLI (${executable}): ${err.message}`,
      );
      resolve({ exitCode: null, spawnFailed: true, stdout: stdout(), stderr: stderr() });
    });
    child.on("close", (code) => {
      // A character still incomplete at the end is flushed as the replacement character.
      outputChannel.append(stdoutDecoder.end() + stderrDecoder.end());
      resolve({ exitCode: code, spawnFailed: false, stdout: stdout(), stderr: stderr() });
    });
    if (options.input !== undefined && child.stdin !== null) {
      // A child that exits before reading closes the pipe under the write; that is no failure
      // of the run, whose own exit says what happened.
      child.stdin.on("error", () => {});
      child.stdin.end(options.input, "utf8");
    }
  });
}

/** What a streamed run left: its exit, and what it wrote. */
export interface StreamedRun {
  exitCode: number | null;
  /** The signal that ended the child, when one did: `close` then gives `exitCode: null`. */
  signal: NodeJS.Signals | null;
  spawnFailed: boolean;
  /** Everything the child wrote, both pipes, in arrival order — what the channel showed. */
  output: string;
  /**
   * What the child wrote to **stderr** alone, where a failure's last sentence is read from:
   * two pipes have no order between them, so *output* can carry a stdout line after it.
   */
  errors: string;
}

/**
 * Spawn *argv* streaming to *outputChannel* **and** keeping what it wrote: the installer's
 * transcript belongs in the channel as it happens, and its **last sentence** is what a
 * failure notification shows. The echo is the argv itself, since this command line is how
 * a rollback is done.
 */
export function spawnStreaming(
  argv: string[],
  cwd: string,
  outputChannel: RunChannel,
): Promise<StreamedRun> {
  outputChannel.appendLine(`$ ${quoteArgvForEcho(argv)}`);
  return new Promise<StreamedRun>((resolve) => {
    let output = "";
    let errors = "";
    const child = spawn(argv[0], argv.slice(1), { cwd, env: cliEnv() });
    // One streaming decoder per pipe, as in spawnCli: a multi-byte character split across
    // chunks survives.
    const stdoutDecoder = new StringDecoder("utf8");
    const stderrDecoder = new StringDecoder("utf8");
    const collect = (text: string): string => {
      output += text;
      outputChannel.append(text);
      return text;
    };
    child.stdout?.on("data", (chunk: Buffer) => {
      collect(stdoutDecoder.write(chunk));
    });
    child.stderr?.on("data", (chunk: Buffer) => {
      errors += collect(stderrDecoder.write(chunk));
    });
    child.on("error", (err) => {
      outputChannel.appendLine(`SWCraft: failed to launch ${argv[0]}: ${err.message}`);
      resolve({
        exitCode: null,
        signal: null,
        spawnFailed: true,
        output: `${output}${err.message}\n`,
        errors: `${errors}${err.message}\n`,
      });
    });
    child.on("close", (code, signal) => {
      // A character still incomplete at the end is flushed as the replacement character.
      collect(stdoutDecoder.end());
      errors += collect(stderrDecoder.end());
      resolve({ exitCode: code, signal, spawnFailed: false, output, errors });
    });
  });
}

/**
 * `spawnCli()`'s capture sibling: the child's stdout/stderr are collected and returned, and
 * no output channel is touched. A QuickPick needs the stdout as a value, and a picker must
 * not pop the output panel open; the caller decides what to do with `stderr`.
 *
 * *signal* stops the child as the timeout does: the result is `exitCode: null`, not
 * `spawnFailed`, and the caller that aborted reads it in that light. The settle logic is
 * commandCore's `captureChild()`.
 */
export function spawnCliCapture(
  executable: string,
  argv: string[],
  cwd: string,
  timeoutMs?: number,
  signal?: AbortSignal,
): Promise<ChildCapture> {
  return captureChild(
    spawn(executable, argv, { cwd, env: cliEnv() }),
    executable,
    timeoutMs,
    signal,
  );
}

/** How long `swcraft --version` is given to answer: well above an interpreter start. */
export const VERSION_PROBE_TIMEOUT_MS = 15_000;

/**
 * How long a whole-model read (`swcraft list --format json`, Find All References' `impact`)
 * is given to answer. Longer than the version probe because it reads every element file, and
 * still bounded: a CLI that never returns would be a QuickPick that never opens.
 */
export const LIST_PROBE_TIMEOUT_MS = 60_000;

/**
 * Ask the resolved executable for its version: `swcraft --version`, captured.
 *
 * Run from the home directory: this asks about the installation, and `cli.main()` loads a
 * `.env` from the working directory. Only run when the executable exists: the health check
 * has a better sentence for a launch failure. **Bounded**, because a hanging executable would hang
 * *Check Editor Tooling*, the surface meant to diagnose it, and in *Update Toolchain* would
 * keep the unpacked wheels in the temp directory.
 */
export async function probeToolchainVersion(executable: string): Promise<VersionProbe> {
  const result = await spawnCliCapture(
    executable,
    ["--version"],
    os.homedir(),
    VERSION_PROBE_TIMEOUT_MS,
  );
  return {
    ok: !result.spawnFailed && result.exitCode === 0,
    output: `${result.stdout}${result.stderr}`,
  };
}
