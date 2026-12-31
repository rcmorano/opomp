#!/usr/bin/env python3
"""Deterministic omp A/B benchmark for the minimal oppi extension."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
EXTENSION = ROOT / "extension.ts"
OMP = shutil.which("omp") or "omp"

SCENARIOS = {
    "bash_alias": {
        "prompt": "Run the aliased bash command.",
        "script": [
            {"tool_calls": [{"name": "bash", "arguments": {"cmd": "printf 'alias-ok\\n'", "timeoutSeconds": 2}}]},
            {"content": "done"},
        ],
        "expect": "alias-ok",
    },
    "write_alias": {
        "prompt": "Write aliased and canonical files.",
        "script": [
            {"tool_calls": [{"name": "write", "arguments": {"file_path": "out.txt", "contents": "write-ok\n"}}]},
            {"tool_calls": [{"name": "write", "arguments": {"path": "canonical.txt", "content": "canonical-ok\n"}}]},
            {"content": "done"},
        ],
        "expect": "Successfully wrote",
        "files": [
            {"path": "out.txt", "content": "write-ok\n"},
            {"path": "canonical.txt", "content": "canonical-ok\n"},
        ],
    },
    "output_cap_error": {
        "prompt": "Produce bounded error output.",
        "script": [
            {
                "tool_calls": [
                    {
                        "name": "bash",
                        "arguments": {
                            "command": "printf 'HEAD\\n'; seq 1 2000; printf 'TAIL\\n'; exit 1"
                        },
                    }
                ]
            },
            {"content": "done"},
        ],
        "expect": "HEAD",
        "env": {"OPPI_MAX_OUTPUT_CHARS": "200"},
    },
    "output_cap_success": {
        "prompt": "Produce complete successful output.",
        "script": [
            {
                "tool_calls": [
                    {
                        "name": "bash",
                        "arguments": {
                            "command": "printf 'HEAD\\n'; seq 1 2000; printf 'TAIL\\n'"
                        },
                    }
                ]
            },
            {"content": "done"},
        ],
        "expect": "HEAD",
        "env": {"OPPI_MAX_OUTPUT_CHARS": "200"},
    },
    "prompt_append": {
        "prompt": "Say done.",
        "script": [{"content": "done"}],
    },
}


def text_content(value):
    if isinstance(value, str):
        return value
    if isinstance(value, list):
        return "".join(
            part.get("text", "") for part in value if isinstance(part, dict) and part.get("type") == "text"
        )
    return ""


class MockServer:
    def __init__(self, script, record):
        self.script = script
        self.record = record
        self.requests = []
        self.session_count = 0
        self.lock = threading.Lock()
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def reply(self, body, status=200, content_type="application/json"):
                self.send_response(status)
                self.send_header("content-type", content_type)
                self.end_headers()
                self.wfile.write(body)

            def do_GET(self):
                self.reply(json.dumps({"data": [{"id": "mock"}]}).encode())

            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers.get("content-length", 0))) or b"{}")
                is_probe = "17 times 23" in json.dumps(body.get("messages", []))
                with outer.lock:
                    if is_probe:
                        turn = {"content": "391"}
                        name = f"probe-{len(outer.requests):03d}.json"
                    else:
                        n = outer.session_count
                        outer.session_count += 1
                        turn = outer.script[n] if n < len(outer.script) else {"content": "done"}
                        name = f"req-{n:03d}.json"
                    outer.requests.append(body)
                    (outer.record / name).write_text(json.dumps(body, indent=1))
                calls = [
                    {
                        "index": i,
                        "id": f"call_{len(outer.requests)}_{i}",
                        "type": "function",
                        "function": {
                            "name": call["name"],
                            "arguments": call["arguments"]
                            if isinstance(call["arguments"], str)
                            else json.dumps(call["arguments"]),
                        },
                    }
                    for i, call in enumerate(turn.get("tool_calls", []))
                ]
                usage = {
                    "prompt_tokens": len(json.dumps(body)) // 4,
                    "completion_tokens": 10,
                    "total_tokens": len(json.dumps(body)) // 4 + 10,
                }
                finish = "tool_calls" if calls else "stop"
                if body.get("stream"):
                    delta = {"role": "assistant"}
                    if turn.get("content"):
                        delta["content"] = turn["content"]
                    if calls:
                        delta["tool_calls"] = calls
                    chunks = [
                        {"choices": [{"index": 0, "delta": delta, "finish_reason": None}]},
                        {"choices": [{"index": 0, "delta": {}, "finish_reason": finish}]},
                        {"choices": [], "usage": usage},
                    ]
                    payload = b""
                    for chunk in chunks:
                        chunk.update(id=f"m{len(outer.requests)}", object="chat.completion.chunk", model="mock")
                        payload += f"data: {json.dumps(chunk)}\n\n".encode()
                    payload += b"data: [DONE]\n\n"
                    self.reply(payload, content_type="text/event-stream")
                else:
                    message = {"role": "assistant", "content": turn.get("content")}
                    if calls:
                        message["tool_calls"] = [{k: v for k, v in call.items() if k != "index"} for call in calls]
                    self.reply(
                        json.dumps(
                            {
                                "id": f"m{len(outer.requests)}",
                                "object": "chat.completion",
                                "model": "mock",
                                "choices": [{"index": 0, "message": message, "finish_reason": finish}],
                                "usage": usage,
                            }
                        ).encode()
                    )

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.port = self.server.server_address[1]
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def close(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join()


def run_one(name, scenario, use_extension):
    with tempfile.TemporaryDirectory(prefix=f"oppi-omp-{name}-") as temporary:
        base = Path(temporary)
        agent = base / "agent"
        cwd = base / "cwd"
        record = base / "record"
        agent.mkdir()
        cwd.mkdir()
        record.mkdir()
        for filename, content in scenario.get("setup", {}).items():
            (cwd / filename).write_text(content)
        server = MockServer(scenario["script"], record)
        try:
            (agent / "models.yml").write_text(
                f"""providers:
  mock:
    baseUrl: http://127.0.0.1:{server.port}/v1
    api: openai-completions
    apiKey: MOCK_KEY
    models:
      - id: mock
        name: mock
        reasoning: false
        contextWindow: 200000
        maxTokens: 8192
        input: [text]
"""
            )
            env = os.environ.copy()
            env["PI_CODING_AGENT_DIR"] = str(agent)
            env.update(scenario.get("env", {}))
            command = [OMP]
            if use_extension:
                command += ["--extension", str(EXTENSION)]
            command += [
                "--no-extensions",
                "--model",
                "mock/mock",
                "--no-session",
                "--no-lsp",
                "--no-title",
                "--no-rules",
                "--no-skills",
                "--no-context-files",
                "--tools=bash,read,edit,write",
                "--auto-approve",
                "-p",
                scenario["prompt"],
            ]
            result = subprocess.run(command, cwd=cwd, env=env, capture_output=True, text=True, timeout=30)
            requests = [json.loads(path.read_text()) for path in sorted(record.glob("req-*.json"))]
            first = requests[0] if requests else {}
            first_messages = first.get("messages", [])
            system = text_content(first_messages[0].get("content", "")) if first_messages else ""
            tool_schema_chars = sum(len(json.dumps(tool)) for tool in first.get("tools", []))
            tool_messages = {}
            for request_index, request in enumerate(requests):
                for message_index, message in enumerate(request.get("messages", [])):
                    if message.get("role") != "tool":
                        continue
                    key = message.get("tool_call_id") or f"{request_index}:{message_index}"
                    tool_messages[key] = text_content(message.get("content", ""))
            tool_text = list(tool_messages.values())
            successful_tools = [text for text in tool_text if not text.startswith("Validation failed")]
            joined_tools = "\n".join(successful_tools)
            expected = scenario.get("expect")
            file_checks = scenario.get("files", [])
            file_ok = None
            if file_checks:
                file_ok = True
                for check in file_checks:
                    target = cwd / check["path"]
                    if not target.exists() or target.read_text() != check["content"]:
                        file_ok = False
                        break
            metrics = {
                "requests": len(requests),
                "prompt_chars": len(system),
                "tool_schema_chars": tool_schema_chars,
                "oppi_prompt": "oppi prompt additions" in system,
                "tool_result_chars": sum(len(text) for text in successful_tools),
                "tool_output_ok": expected in joined_tools if expected else None,
                "validation_errors": len(tool_text) - len(successful_tools),
                "file_ok": file_ok,
                "output_truncated": "chars omitted" in joined_tools,
                "command_failed": "[exit code " in joined_tools,
                "exit_code": result.returncode,
                "stderr": result.stderr[-500:],
            }
            return metrics
        finally:
            server.close()


def run_pair(name):
    scenario = SCENARIOS[name]
    return run_one(name, scenario, False), run_one(name, scenario, True)


class OpompIntegrationTests(unittest.TestCase):
    def test_bash_aliases(self):
        without, with_ = run_pair("bash_alias")
        self.assertEqual(without["validation_errors"], 1)
        self.assertFalse(without["tool_output_ok"])
        self.assertTrue(with_["tool_output_ok"])
        self.assertEqual(with_["validation_errors"], 0)

    def test_write_aliases_and_canonical_writes(self):
        without, with_ = run_pair("write_alias")
        self.assertFalse(without["file_ok"])
        self.assertEqual(without["validation_errors"], 1)
        self.assertTrue(with_["file_ok"])
        self.assertEqual(with_["validation_errors"], 0)

    def test_prompt_append(self):
        without, with_ = run_pair("prompt_append")
        self.assertFalse(without["oppi_prompt"])
        self.assertTrue(with_["oppi_prompt"])
        self.assertGreater(with_["prompt_chars"], without["prompt_chars"])

    def test_output_cap_applies_to_bash_errors(self):
        without, with_ = run_pair("output_cap_error")
        self.assertTrue(without["command_failed"])
        self.assertFalse(without["output_truncated"])
        self.assertTrue(with_["output_truncated"])
        self.assertLess(with_["tool_result_chars"], without["tool_result_chars"])

    def test_output_cap_preserves_successful_bash_output(self):
        without, with_ = run_pair("output_cap_success")
        self.assertFalse(without["command_failed"])
        self.assertFalse(with_["command_failed"])
        self.assertFalse(with_["output_truncated"])
        self.assertGreater(with_["tool_result_chars"], 1000)


if __name__ == "__main__":
    unittest.main()
