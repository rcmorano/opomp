# opomp

**opomp (optimized omp)** is a minimal, omp-native port of selected behaviors from Hugging Face's [oppi](https://github.com/huggingface/oppi) Pi harness extension.

## Origin

oppi is Pi 1.2.0 plus `extension/oppi.ts`, reworked from Harness Leaderboard trajectory findings. This project started from oppi commit `7524422` and its tool/prompt experiments. opomp keeps omp's own runtime and native tools instead of carrying Pi forward as a fork.

## What is ported

- Bash and write argument aliases, implemented with deferred same-name wrappers that delegate through `ctx.invokeTool`.
- Bash output head/tail truncation through `tool_result`, controlled by `OPPI_MAX_OUTPUT_CHARS` (default `12000`).
- A small autonomous-agent prompt addition through `before_agent_start`.

Native read/edit behavior, native tool descriptions, and user tool selections are preserved. The wrappers register at `session_start` so omp's native metadata remains available.

## Why opomp does not completely mimic oppi

oppi targets Pi 1.2 and replaces its four tools and system prompt. omp's APIs and native implementations have diverged:

- Pi's `getShellConfig` export is absent, and omp's prompt and tool contracts differ.
- omp's edit modes and schemas are not Pi 1.2's `edits[{oldText,newText}]` contract.
- omp validates model tool arguments before `tool_call` hooks, so aliases require same-name wrappers rather than a hook-only port.
- omp already handles single-string read aliases and provides native bash timeouts, background jobs, output artifacts, and carriage-return normalization.
- Carriage-return collapsing was tested and removed because it had no effect after omp's native normalization.
- The Harbor adapter and Pi lockfile are Pi/Harbor-specific and are not part of this project.

opomp is therefore a selective optimization layer, not a drop-in oppi replacement or a complete Pi harness fork.

## Use

From this repository directory:

```bash
omp --extension "$PWD/extension.ts" "your task"
```

## Benchmark

```bash
python3 benchmark.py
```

The harness runs matched scripted tasks with and without the extension using a local mock model. It records model-visible prompt/schema sizes, tool success, validation errors, output truncation, and write side effects. It does not measure model latency or answer quality.

The saved results are in `benchmark-results.json`.
