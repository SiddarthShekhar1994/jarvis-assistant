"""A stand-in for Claude Code as a REAL process, for tests/test_coder_runner.py. Plain Python: it never starts anything real
and never runs a command (a Bash step only prints the output the scenario gives). It reads --mcp-config, really POSTs the
approve tool over HTTP for each scripted step, prints the stream-json event shapes of the real thing (see the coder spike
notes), and really edits files in its working directory when Jarvis allows the step.

    python coder_fake_cli.py <the job's command line, without claude.exe>

The scenario is JSON in the environment variable CODER_FAKE_SCENARIO:

    log           a file the fake appends JSON lines to: what it was told and what it was answered
    pre_init      that many system events before the init event
    init          fields that replace the init event's (a guard test sets apiKeySource ...)
    no_init       never prints the init event
    steps         a list, run in order (below)
    end           "result" (default), "max_turns", "error", "eof" (no result), "hang" (nothing more, waits to be killed)
    child_pids    a file: the fake's pid and a child's (a sleeper), to see a kill take the whole tree

Steps: {"say": text}, {"read": file}, {"tool": "Edit"|"Write"|"MultiEdit", "file": f, "old": s, "new": s | "content": s},
{"bash": command, "output": text}, {"agent": name, "id": id, "background": bool}, {"agent_done": id}, {"notify": id},
{"result": true} (a result in the middle: the lead's turn ends while a task is open), {"sleep": seconds},
{"parallel": [step with "delay", ...]}. A step may have "parent": the Agent tool_use id it runs under, and "id".
"""

from __future__ import annotations

import http.client
import itertools
import json
import os
import subprocess
import sys
import threading
import time
from pathlib import Path
from urllib.parse import urlsplit

_out = threading.Lock()
_ids = itertools.count(1)
SCENARIO: dict = {}
STDIN_CLOSED = threading.Event()


def emit(event: dict) -> None:
    with _out:
        sys.stdout.write(json.dumps(event) + "\n")
        sys.stdout.flush()


def note(entry: dict) -> None:
    path = SCENARIO.get("log")
    if path:
        with _out, open(path, "a", encoding="utf-8") as handle:
            handle.write(json.dumps(entry) + "\n")


def post(url: str, token: str, method: str, params: dict) -> dict:
    parts = urlsplit(url)
    connection = http.client.HTTPConnection(parts.hostname, parts.port, timeout=60)
    connection.request("POST", parts.path, json.dumps({"jsonrpc": "2.0", "id": 1, "method": method, "params": params}),
                       {"Authorization": f"Bearer {token}", "Content-Type": "application/json"})
    answer = json.loads(connection.getresponse().read())
    connection.close()
    return answer


def init_event() -> dict:
    event = {"type": "system", "subtype": "init", "cwd": os.getcwd(), "session_id": "s1",
             "tools": ["Task", "Bash", "Edit", "Glob", "Grep", "Read", "Write"],
             "mcp_servers": [{"name": "jarvis", "status": "connected", "source": "dynamic"}], "model": "claude-fake",
             "permissionMode": "default", "slash_commands": [], "apiKeySource": "none", "claude_code_version": "2.1.325",
             "agents": ["checker", "claude", "coder", "Explore", "general-purpose", "Plan", "statusline-setup"],
             "skills": []}
    event.update(SCENARIO.get("init") or {})
    return event


def assistant(block: dict, parent: str | None) -> None:
    emit({"type": "assistant", "message": {"role": "assistant", "content": [block]}, "parent_tool_use_id": parent})


def tool_result(tool_id: str, content: str, parent: str | None, *, rejected: bool = False) -> None:
    block = {"type": "tool_result", "tool_use_id": tool_id, "content": content}
    if rejected:
        block["is_error"] = True
    meta = {"id": tool_id, "permission_decision": {"decision": "reject" if rejected else "accept", "source": "user_temporary"}}
    emit({"type": "user", "message": {"role": "user", "content": [block]}, "parent_tool_use_id": parent,
          "tool_result_meta": [meta]})


class Fake:
    def __init__(self, url: str, token: str) -> None:
        self.url, self.token = url, token

    def approve(self, name: str, given: dict, tool_id: str) -> dict:
        answer = post(self.url, self.token, "tools/call",
                      {"name": "approve", "arguments": {"tool_name": name, "input": given, "tool_use_id": tool_id}})
        decision = json.loads(answer["result"]["content"][0]["text"])
        note({"tool": name, "behavior": decision["behavior"], "message": decision.get("message", "")})
        return decision

    def step(self, step: dict) -> None:
        parent = step.get("parent")
        tool_id = step.get("id") or f"toolu_{next(_ids)}"
        if "say" in step:
            assistant({"type": "text", "text": step["say"]}, parent)
        elif "read" in step:
            assistant({"type": "tool_use", "id": tool_id, "name": "Read",
                       "input": {"file_path": str(Path.cwd() / step["read"])}}, parent)
            tool_result(tool_id, "1\tcontents", parent)
        elif "tool" in step:
            self.change(step, tool_id, parent)
        elif "bash" in step:
            given = {"command": step["bash"], "description": "run"}
            assistant({"type": "tool_use", "id": tool_id, "name": "Bash", "input": given}, parent)
            decision = self.approve("Bash", given, tool_id)
            if decision["behavior"] == "allow":
                tool_result(tool_id, step.get("output", ""), parent)
            else:
                tool_result(tool_id, decision["message"], parent, rejected=True)
        elif "agent" in step:
            given = {"description": step.get("description", "A helper's job"), "subagent_type": step["agent"],
                     "prompt": "Do it.", "run_in_background": bool(step.get("background"))}
            assistant({"type": "tool_use", "id": tool_id, "name": "Agent", "input": given}, parent)
            self.approve("Agent", given, tool_id)
            emit({"type": "system", "subtype": "task_started", "task_id": f"task-{tool_id}", "tool_use_id": tool_id,
                  "description": given["description"], "subagent_type": step["agent"]})
        elif "agent_done" in step:
            emit({"type": "system", "subtype": "task_notification", "task_id": f"task-{step['agent_done']}",
                  "tool_use_id": step["agent_done"], "status": "completed", "summary": "Done."})
            tool_result(step["agent_done"], "Done.", None)
        elif "notify" in step:
            emit({"type": "system", "subtype": "task_notification", "task_id": f"task-{step['notify']}",
                  "tool_use_id": step["notify"], "status": "completed", "summary": "Done."})
            note({"notified": step["notify"]})
        elif "result" in step:
            result("success", "Done in the middle.")
        elif "sleep" in step:
            time.sleep(float(step["sleep"]))
        elif "parallel" in step:
            threads = [threading.Thread(target=self.delayed, args=(sub,)) for sub in step["parallel"]]
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join()

    def delayed(self, sub: dict) -> None:
        time.sleep(float(sub.get("delay", 0)))
        self.step(sub)

    def change(self, step: dict, tool_id: str, parent: str | None) -> None:
        name = step["tool"]
        target = str(step["file"]) if os.path.isabs(str(step["file"])) else str(Path.cwd() / step["file"])
        if name == "Write":
            given = {"file_path": target, "content": step.get("content", "")}
        else:
            given = {"file_path": target, "old_string": step.get("old", ""), "new_string": step.get("new", "")}
        assistant({"type": "tool_use", "id": tool_id, "name": name, "input": given}, parent)
        decision = self.approve(name, given, tool_id)
        if decision["behavior"] != "allow":
            tool_result(tool_id, decision["message"], parent, rejected=True)
            return
        path = Path(target)
        if name == "Write":
            path.parent.mkdir(parents=True, exist_ok=True)
            with open(path, "w", encoding="utf-8", newline="") as handle:
                handle.write(given["content"])
        else:
            with open(path, "r", encoding="utf-8", newline="") as handle:
                text = handle.read()
            with open(path, "w", encoding="utf-8", newline="") as handle:
                handle.write(text.replace(given["old_string"], given["new_string"], 1))
        tool_result(tool_id, f"The file {path.name} has been updated successfully.", parent)


def result(subtype: str, text: str) -> None:
    note({"result": subtype})
    emit({"type": "result", "subtype": subtype, "is_error": subtype != "success", "result": text, "num_turns": 7,
          "permission_denials": [], "usage": {"input_tokens": 10, "output_tokens": 5}})


def read_stdin() -> None:
    first = True
    for line in sys.stdin:
        if first:
            first = False
            message = json.loads(line)
            note({"first": message["message"]["content"]})
            FIRST.set()
    note({"stdin": "closed"})        # written before the main thread is told: it may leave the moment it knows
    STDIN_CLOSED.set()
    FIRST.set()


FIRST = threading.Event()


def main() -> None:
    argv = sys.argv[1:]
    SCENARIO.update(json.loads(os.environ.get("CODER_FAKE_SCENARIO") or "{}"))
    config = json.loads(Path(argv[argv.index("--mcp-config") + 1]).read_text(encoding="ascii"))["mcpServers"]["jarvis"]
    url, token = config["url"], config["headers"]["Authorization"].removeprefix("Bearer ")
    post(url, token, "tools/list", {})
    threading.Thread(target=read_stdin, daemon=True).start()
    FIRST.wait()
    note({"argv_flags": [word for word in argv if word.startswith("--")]})
    if SCENARIO.get("child_pids"):
        child = subprocess.Popen([sys.executable, "-B", "-c", "import time; time.sleep(120)"])
        Path(SCENARIO["child_pids"]).write_text(f"{os.getpid()} {child.pid}", encoding="ascii")
    for _ in range(int(SCENARIO.get("pre_init", 0))):
        emit({"type": "system", "subtype": "hook_started"})
    if SCENARIO.get("no_init"):
        time.sleep(120)
        return
    emit(init_event())
    fake = Fake(url, token)
    for step in SCENARIO.get("steps", []):
        fake.step(step)
    end = SCENARIO.get("end", "result")
    if end == "hang":
        time.sleep(120)
        return
    if end == "eof":
        return
    if end == "max_turns":
        result("error_max_turns", "Ran out of turns.")
    elif end == "error":
        result("error_during_execution", "It broke.")
    else:
        result("success", "Added the change.\nIt is in app.py.")
    STDIN_CLOSED.wait(120)


if __name__ == "__main__":
    main()
