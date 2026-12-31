# opomp

**opomp (optimized omp)** is a minimal, omp-native port of selected behaviors from Hugging Face's [oppi](https://github.com/huggingface/oppi) Pi harness extension.

## Origin

oppi is Pi 1.2.0 plus `extension/oppi.ts`, reworked from Harness Leaderboard trajectory findings. This project started from oppi commit `7524422` and its tool/prompt experiments. opomp keeps omp's own runtime and native tools instead of carrying Pi forward as a fork.

## What is ported

- Bash and write argument aliases, implemented with deferred same-name wrappers that delegate through `ctx.invokeTool`.
- Bash error output head/tail truncation through `tool_result`, controlled by `OPPI_MAX_OUTPUT_CHARS` (default `12000`); successful bash results are left unchanged.
- A small autonomous-agent prompt addition through `before_agent_start`.

Native read/edit behavior, native tool descriptions, and user tool selections are preserved. The wrappers register at `session_start` so omp's native metadata remains available.

## How opomp improves omp's defaults

Loading the extension is opt-in; without opomp loaded, its changes are not applied. The port changes the model-facing interface around native tools rather than replacing omp's execution engine.

| Default omp behavior | opomp change | Why it helps |
| --- | --- | --- |
| Bash requires `command` and numeric `timeout`; write requires `path` and `content`. | Accepts Pi-style aliases such as `cmd`, `script`, `timeoutSeconds`, `file_path`, and `contents`. | Prevents otherwise valid calls from other harnesses from failing validation. |
| Bash errors can contain large output that is important to diagnose. | Caps model-visible bash error text at `OPPI_MAX_OUTPUT_CHARS`, preserving head and tail with a truncation marker. | Bounds error context without hiding successful output. Native artifacts and execution remain unchanged. |
| omp's prompt is comprehensive but does not include oppi's autonomous and task-fact guidance. | Appends a small prompt block with those instructions. | Makes behavior more consistent across models at a measured, explicit prompt cost. |
| Native tool metadata and disabled states are user-controlled. | Registers wrappers at `session_start`, reuses native descriptions, and marks disabled tools inactive. | Avoids hiding native guidance or unexpectedly enabling tools. |

The port does not claim to improve omp's native timeout, background-job, read/edit, or carriage-return behavior; those remain native.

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

## Tests

Run the project tests from this directory:

```bash
python3 -m unittest discover -s tests -p 'test_*.py'
```

The suite uses Python's standard-library `unittest` and a local scripted mock model. Each test runs matched omp sessions with and without the extension in fresh temporary working directories and isolated `PI_CODING_AGENT_DIR`s. `reasoning: false` suppresses thinking probes; no external model tokens are used.

Coverage includes:

- Bash and write aliases, including canonical write regression coverage.
- Prompt append behavior.
- Bash error output capping with `OPPI_MAX_OUTPUT_CHARS=200`.
- Successful bash output remaining complete when the same limit is set.

The integration harness records prompt/schema sizes, unique tool results deduplicated by `tool_call_id`, validation errors, truncation markers, command failure, and exact file contents. These are test diagnostics, not benchmark scores or token measurements.
