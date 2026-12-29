// The CLI's spawn (cliRun.ts), run against real children (`process.execPath -e …`): what the
// channel is shown, what is captured, the exit code, a launch failure, the input written to the
// child's stdin and the environment the child sees, and the toolchain installer's streamed run (`spawnStreaming`: both pipes, stderr
// kept apart, the ending signal). What these tests do not reach: which executable is resolved and
// passed (editorHealth.ts' `resolutionOf`, its one `resolveSwcraft()` call site), and the VS Code
// output channel behind `RunChannel`. The version
// probe's bound runs under `mock.timers`, never a real wait.

import assert from "node:assert/strict";
import { spawn } from "node:child_process";
import { createHash } from "node:crypto";
import * as fs from "node:fs";
import * as os from "node:os";
import * as path from "node:path";
import { mock, test } from "node:test";
import {
  cliEnv,
  probeToolchainVersion,
  type RunChannel,
  spawnCli,
  spawnCliCapture,
  spawnStreaming,
  VERSION_PROBE_TIMEOUT_MS,
} from "./cliRun";
import { SWCRAFT_COMMAND_NAME } from "./toolchain";
import { quoteArgvForEcho } from "./toolchainInstall";

/** A `RunChannel` that records each call in order. */
class RecordingChannel implements RunChannel {
  readonly calls: ["append" | "appendLine", string][] = [];

  append(value: string): void {
    this.calls.push(["append", value]);
  }

  appendLine(value: string): void {
    this.calls.push(["appendLine", value]);
  }

  /** Everything written after the echo, as one text. */
  afterEcho(): string {
    return this.calls
      .slice(1)
      .map(([kind, value]) => (kind === "appendLine" ? `${value}\n` : value))
      .join("");
  }
}

/** The argv that runs *script* in a Node.js child. */
function nodeScript(script: string): string[] {
  return ["-e", script];
}

const echoLine = (argv: string[]): string => `$ ${SWCRAFT_COMMAND_NAME} ${argv.join(" ")}`;

test("spawnCli echoes `$ swcraft <argv>` first and spawns the executable it is given, in cwd", async () => {
  const cwd = fs.realpathSync(os.tmpdir());
  const argv = nodeScript("process.stdout.write(process.execPath + '|' + process.cwd())");
  const channel = new RecordingChannel();
  const result = await spawnCli(process.execPath, argv, cwd, channel);
  assert.deepEqual(channel.calls[0], ["appendLine", echoLine(argv)]);
  assert.equal(result.stdout, `${process.execPath}|${cwd}`);
  assert.equal(result.exitCode, 0);
  assert.equal(result.spawnFailed, false);
});

/** Wait, a turn at a time, until *ready* holds; fails after *timeoutMs*. */
async function until(ready: () => boolean, timeoutMs = 10_000): Promise<void> {
  const deadline = Date.now() + timeoutMs;
  while (!ready()) {
    assert.ok(Date.now() < deadline, "timed out waiting for the child");
    await new Promise((resolve) => setTimeout(resolve, 5));
  }
}

test("spawnCli keeps a character split across two writes whole, in the result and on the channel", async () => {
  // "é" is 0xC3 0xA9. The child writes the second half only once the test has seen the first
  // chunk on the channel and created the flag file, so the two halves arrive as two chunks.
  // The flag is written and the child awaited even when the wait fails, before the folder goes;
  // the child also ends itself after 15 s.
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), "swcraft-cliRun-"));
  const flag = path.join(dir, "go");
  try {
    const argv = nodeScript(
      "const fs = require('node:fs');" +
        "setTimeout(() => process.exit(2), 15000).unref();" +
        "process.stdout.write(Buffer.from([0x61, 0xc3]));" +
        `const timer = setInterval(() => { if (fs.existsSync(${JSON.stringify(flag)})) {` +
        " clearInterval(timer); process.stdout.write(Buffer.from([0xa9, 0x0a])); } }, 5);",
    );
    const channel = new RecordingChannel();
    const running = spawnCli(process.execPath, argv, os.tmpdir(), channel);
    try {
      await until(() => channel.calls.length > 1);
    } finally {
      fs.writeFileSync(flag, "", { encoding: "utf8" });
      await running;
    }
    const result = await running;
    assert.equal(result.stdout, "aé\n");
    assert.deepEqual(
      channel.calls.slice(1).filter(([, value]) => value !== ""),
      [
        ["append", "a"],
        ["append", "é\n"],
      ],
      "the first chunk ended inside the character, and the decoder held its half",
    );
  } finally {
    fs.rmSync(dir, { recursive: true, force: true });
  }
});

test("spawnCli flushes a character still incomplete at the end as the replacement character", async () => {
  const argv = nodeScript("process.stdout.write(Buffer.from([0x61, 0xc3]))");
  const channel = new RecordingChannel();
  const result = await spawnCli(process.execPath, argv, os.tmpdir(), channel);
  assert.equal(result.stdout, "a\ufffd");
  assert.equal(channel.afterEcho(), "a\ufffd");
});

test("spawnCli with echoStdout false captures stdout and writes none of it to the channel", async () => {
  const argv = nodeScript("process.stdout.write('{\"document\": 1}')");
  const channel = new RecordingChannel();
  const result = await spawnCli(process.execPath, argv, os.tmpdir(), channel, {
    echoStdout: false,
  });
  assert.equal(result.stdout, '{"document": 1}');
  assert.deepEqual(channel.calls[0], ["appendLine", echoLine(argv)]);
  assert.equal(channel.afterEcho(), "");
});

test("spawnCli captures stderr and echoes it, beside the exit code", async () => {
  const argv = nodeScript("process.stderr.write('refused\\n'); process.exit(3)");
  const channel = new RecordingChannel();
  const result = await spawnCli(process.execPath, argv, os.tmpdir(), channel, {
    echoStdout: false,
  });
  assert.deepEqual(result, { exitCode: 3, spawnFailed: false, stdout: "", stderr: "refused\n" });
  assert.equal(channel.afterEcho(), "refused\n");
});

test("spawnCli reports a launch failure as spawnFailed, with one channel line naming the executable", async () => {
  const missing = path.join(os.tmpdir(), "swcraft-cliRun-test-missing", "swcraft");
  const argv = ["check-model"];
  const channel = new RecordingChannel();
  const result = await spawnCli(missing, argv, os.tmpdir(), channel);
  assert.deepEqual(result, { exitCode: null, spawnFailed: true, stdout: "", stderr: "" });
  assert.deepEqual(channel.calls[0], ["appendLine", echoLine(argv)]);
  const lines = channel.calls.slice(1).filter(([kind]) => kind === "appendLine");
  assert.equal(lines.length, 1);
  assert.ok(lines[0][1].includes(missing), "the launch failure names the executable it tried");
});

// --- spawnCli's input: the draft answers a requirements import reads on stdin ----------

/** About 1 MiB of text, multi-byte characters included: far more than any pipe buffer holds. */
const LARGE_INPUT = `{"answers": "${"é ü ✓ ascii ".repeat(70_000)}"}`;

test("spawnCli's input of 1 MiB to a child that exits without reading raises nothing", async () => {
  assert.ok(Buffer.byteLength(LARGE_INPUT, "utf8") > 1024 * 1024);
  const argv = nodeScript("process.exit(3)");
  const result = await spawnCli(process.execPath, argv, os.tmpdir(), new RecordingChannel(), {
    echoStdout: false,
    input: LARGE_INPUT,
  });
  assert.deepEqual(result, { exitCode: 3, spawnFailed: false, stdout: "", stderr: "" });
});

test("spawnCli's input arrives whole, as UTF-8, and the stdin is then closed", async () => {
  // The child answers only once its stdin ends, so a pipe left open would hang the test.
  const argv = nodeScript(
    "const chunks = [];" +
      "process.stdin.on('data', (chunk) => chunks.push(chunk));" +
      "process.stdin.on('end', () => { const all = Buffer.concat(chunks);" +
      " process.stdout.write(all.length + ' ' + require('node:crypto').createHash('sha256')" +
      ".update(all).digest('hex')); });",
  );
  const result = await spawnCli(process.execPath, argv, os.tmpdir(), new RecordingChannel(), {
    echoStdout: false,
    input: LARGE_INPUT,
  });
  const sent = Buffer.from(LARGE_INPUT, "utf8");
  const digest = createHash("sha256").update(sent).digest("hex");
  assert.equal(result.exitCode, 0);
  assert.equal(result.stdout, `${sent.length} ${digest}`);
});

test("spawnCli's input to an executable that cannot start is a launch failure and raises nothing", async () => {
  const missing = path.join(os.tmpdir(), "swcraft-cliRun-test-missing", "swcraft");
  const result = await spawnCli(missing, ["import"], os.tmpdir(), new RecordingChannel(), {
    input: LARGE_INPUT,
  });
  assert.deepEqual(result, { exitCode: null, spawnFailed: true, stdout: "", stderr: "" });
});

test("the child's environment is the parent's plus PYTHONUTF8=1, for spawnCli and spawnCliCapture", async () => {
  const expected = { ...process.env, PYTHONUTF8: "1" };
  assert.deepEqual(cliEnv(), expected);
  const argv = nodeScript("process.stdout.write(JSON.stringify(process.env))");
  const streamed = await spawnCli(process.execPath, argv, os.tmpdir(), new RecordingChannel(), {
    echoStdout: false,
  });
  assert.deepEqual(JSON.parse(streamed.stdout), expected);
  const captured = await spawnCliCapture(process.execPath, argv, os.tmpdir(), 30_000);
  assert.equal(captured.exitCode, 0);
  assert.deepEqual(JSON.parse(captured.stdout), expected);
});

test("the version probe answers ok with the version the executable printed", async () => {
  const probe = await probeToolchainVersion(process.execPath);
  assert.equal(probe.ok, true);
  assert.equal(probe.output.trim(), process.version);
});

test("the version probe is given a timeout: an executable that does not answer within it is not ok", async () => {
  // `spawnCliCapture()` resolves only on close/error, so a wedged executable would hang *Check
  // Editor Tooling* with no cancellation, and *Update Toolchain* after the unpack, so its
  // `finally` never runs and the wheels stay in the temp directory. The timer is set in the
  // call's own turn, so a tick of the bound fires it before the child can exit.
  mock.timers.enable({ apis: ["setTimeout"] });
  const scheduled = mock.method(globalThis, "setTimeout");
  try {
    const probing = probeToolchainVersion(process.execPath);
    assert.deepEqual(
      scheduled.mock.calls.map((call) => call.arguments[1]),
      [VERSION_PROBE_TIMEOUT_MS],
      "the one timer the probe sets is VERSION_PROBE_TIMEOUT_MS",
    );
    mock.timers.tick(VERSION_PROBE_TIMEOUT_MS);
    const probe = await probing;
    assert.equal(probe.ok, false, "stopped at the bound, not answered");
  } finally {
    scheduled.mock.restore();
    mock.timers.reset();
  }
});

// --- spawnStreaming: the toolchain installer's run ----------------------------

test("spawnStreaming keeps stderr apart for the failure message and still streams both pipes", async () => {
  const cwd = fs.realpathSync(os.tmpdir());
  const argv = [
    process.execPath,
    ...nodeScript(
      "process.stdout.write('out one\\n');" +
        "setTimeout(() => { process.stderr.write('err one\\n');" +
        "setTimeout(() => { process.stdout.write('out two\\n'); process.exitCode = 3; }, 50); }, 50);",
    ),
  ];
  const channel = new RecordingChannel();
  const run = await spawnStreaming(argv, cwd, channel);
  assert.deepEqual(channel.calls[0], ["appendLine", `$ ${quoteArgvForEcho(argv)}`]);
  assert.equal(run.output, channel.afterEcho(), "the output is what the channel showed");
  assert.deepEqual(run.output.split("\n").filter(Boolean).sort(), [
    "err one",
    "out one",
    "out two",
  ]);
  assert.equal(run.errors, "err one\n", "stderr alone");
  assert.equal(run.exitCode, 3);
  assert.equal(run.signal, null);
  assert.equal(run.spawnFailed, false);
});

test("spawnStreaming keeps a character split across two writes whole, on each pipe", async () => {
  // "ü" is 0xC3 0xBC on stdout, "€" is 0xE2 0x82 0xAC on stderr. The child writes the second
  // halves only once the test has seen both first chunks on the channel and created the flag
  // file, so each pipe delivers two chunks. The child also ends itself after 15 s.
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), "swcraft-cliRun-"));
  const flag = path.join(dir, "go");
  try {
    const argv = [
      process.execPath,
      ...nodeScript(
        "const fs = require('node:fs');" +
          "setTimeout(() => process.exit(2), 15000).unref();" +
          "process.stdout.write(Buffer.from([0x61, 0xc3]));" +
          "process.stderr.write(Buffer.from([0x62, 0xe2, 0x82]));" +
          `const timer = setInterval(() => { if (fs.existsSync(${JSON.stringify(flag)})) {` +
          " clearInterval(timer); process.stdout.write(Buffer.from([0xbc, 0x0a]));" +
          " process.stderr.write(Buffer.from([0xac, 0x0a])); } }, 5);",
      ),
    ];
    const channel = new RecordingChannel();
    const running = spawnStreaming(argv, os.tmpdir(), channel);
    try {
      await until(() => channel.afterEcho().includes("a") && channel.afterEcho().includes("b"));
    } finally {
      fs.writeFileSync(flag, "", { encoding: "utf8" });
      await running;
    }
    const run = await running;
    const chunks = channel.calls.slice(1).filter(([, value]) => value !== "");
    assert.ok(chunks.length >= 4, `two chunks per pipe reached the channel: ${chunks.length}`);
    assert.equal(run.output, channel.afterEcho(), "the output is what the channel showed");
    assert.ok(!run.output.includes("�"), "no replacement character");
    // The two pipes interleave in any order, so the output is compared character by character.
    assert.deepEqual([...run.output].sort(), [..."aü\nb€\n"].sort());
    assert.equal(run.errors, "b€\n", "stderr alone, whole");
    assert.equal(run.exitCode, 0);
  } finally {
    fs.rmSync(dir, { recursive: true, force: true });
  }
});

test("spawnStreaming reports a launch failure in both texts, with one channel line", async () => {
  const missing = path.join(fs.realpathSync(os.tmpdir()), "swcraft-no-such-program");
  const channel = new RecordingChannel();
  const run = await spawnStreaming([missing, "--home", "x"], os.tmpdir(), channel);
  assert.equal(run.spawnFailed, true);
  assert.equal(run.exitCode, null);
  assert.equal(channel.calls.length, 2);
  assert.equal(channel.calls[1]?.[0], "appendLine");
  assert.ok((channel.calls[1]?.[1] ?? "").includes(missing), "the line names the program");
  assert.ok(run.output.endsWith("\n") && run.output === run.errors);
});

test("spawnStreaming passes the signal that ended the child on to its answer", async (t) => {
  const script = nodeScript("process.kill(process.pid, 'SIGTERM'); setTimeout(() => {}, 5000);");
  // A capability probe, not a platform check: where `close` reports no signal for a child that
  // killed itself (Windows reports an exit code), the case cannot be observed.
  const probed = await new Promise<NodeJS.Signals | null>((resolve) => {
    spawn(process.execPath, script).on("close", (_code, signal) => resolve(signal));
  });
  if (probed !== "SIGTERM") {
    t.skip("this platform's close reports no signal for a child that killed itself");
    return;
  }
  const run = await spawnStreaming(
    [process.execPath, ...script],
    os.tmpdir(),
    new RecordingChannel(),
  );
  assert.equal(run.exitCode, null);
  assert.equal(run.signal, "SIGTERM");
  assert.equal(run.spawnFailed, false);
});
