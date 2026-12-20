"""A stand-in for Claude Code at PC scope as a REAL process, for tests/test_pc_runner.py. Plain Python: it never runs a command
(a PowerShell step only prints the output the scenario gives) and never starts powershell.exe. It reads --mcp-config, really POSTs
the approve tool over HTTP, prints the stream-json event shapes of the PC spike (SPIKE.md: tool_result_meta with a
permission_decision per result) and reuses coder_fake_cli's helpers.

    python pc_fake_cli.py <the job's command line, without claude.exe>

The scenario is JSON in the environment variable CODER_FAKE_SCENARIO (as the coder's): ``log``, ``pre_init``, ``init`` (fields
that replace the init event's), ``no_init``, ``steps``, ``end`` (result / max_turns / error / eof / hang), ``child_pids``.

Steps: {"say": text}, {"sleep": seconds}, {"parallel": [step with "delay", ...]}, and
  {"ps": command, "id"?, "description"?, "timeout"?, "extra"? (more input keys), "output"?,
   "duration"? (the result comes this late),
   "source"? (the meta's source instead of the real one's), "meta"? ("none" / "odd" / "other_id"), "twice"? (two results),
   "error"? (an allowed command whose result is an error),
   "announce"? (false: the tool_use event is never printed), "approve"? (false: Jarvis is never asked), "forced"? (the result is
   a success whatever Jarvis answered)}
  {"look": "folder", "path"?, "id"?, "call"?}   a call of Jarvis's own look tool (pre-allowed: source config, never asked); with
                                           "call" the endpoint's look tool is really asked and its text is the result
  {"recycle": [paths], "id"?}              a call of Jarvis's own recycle tool (pre-allowed: source config, never asked); the endpoint's
                                           tool is really asked (the owner's card is made inside the call) and its text is the result
  {"other": "Bash", "input": {...}, "id"?}  a call of another tool, answered with an error
  {"result_first": id}                     a result for an id never announced
  {"emit": event}                          one event printed as it is (any shape: the tests make their own)
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
import time
from pathlib import Path

import coder_fake_cli as base

emit, note, post, assistant = base.emit, base.note, base.post, base.assistant


def init_event() -> dict:
    event = {"type": "system", "subtype": "init", "cwd": os.getcwd(), "session_id": "s1", "tools": ["PowerShell"],
             "mcp_servers": [{"name": "jarvis", "status": "connected", "source": "dynamic"}], "model": "claude-fake",
             "permissionMode": "default", "slash_commands": [], "apiKeySource": "none", "claude_code_version": "2.1.340",
             "agents": ["claude", "Explore", "general-purpose", "Plan", "statusline-setup"], "skills": []}
    event.update(base.SCENARIO.get("init") or {})
    return event


def user_result(tool_id: str, content: str, *, error: bool, decision: str, source: str, meta: str = "") -> None:
    block = {"type": "tool_result", "tool_use_id": tool_id, "content": content}
    if error:
        block["is_error"] = True
    entry: object = {"id": tool_id, "permission_decision": {"decision": decision, "source": source}}
    if meta == "other_id":
        entry = {"id": tool_id + "x", "permission_decision": {"decision": decision, "source": source}}
    elif meta == "odd":
        entry = {"id": tool_id, "permission_decision": "accept"}
    event = {"type": "user", "message": {"role": "user", "content": [block]}, "parent_tool_use_id": None,
             # what Claude Code prints beside the block (SPIKE.md): a text for an error, the streams for a PowerShell result
             "tool_use_result": content if error else {"stdout": content, "stderr": "", "interrupted": False, "isImage": False}}
    if meta != "none":
        event["tool_result_meta"] = [entry]
    emit(event)


class Fake:
    def __init__(self, url: str, token: str) -> None:
        self.url, self.token = url, token

    def approve(self, name: str, given: dict, tool_id: str) -> dict:
        answer = post(self.url, self.token, "tools/call",
                      {"name": "approve", "arguments": {"tool_name": name, "input": given, "tool_use_id": tool_id}})
        decision = json.loads(answer["result"]["content"][0]["text"])
        note({"tool": name, "id": tool_id, "behavior": decision["behavior"], "message": decision.get("message", ""),
              "updated": decision.get("updatedInput")})
        return decision

    def step(self, step: dict) -> None:
        tool_id = step.get("id") or f"toolu_{next(base._ids)}"
        if "say" in step:
            assistant({"type": "text", "text": step["say"]}, None)
        elif "sleep" in step:
            time.sleep(float(step["sleep"]))
        elif "ps" in step:
            self.powershell(step, tool_id)
        elif "look" in step:
            given = {"kind": step["look"], **({"path": step["path"]} if "path" in step else {})}
            assistant({"type": "tool_use", "id": tool_id, "name": "mcp__jarvis__look", "input": given}, None)
            text = "[]"
            if step.get("call"):                         # really ask the endpoint's look tool (a job that has one)
                answer = post(self.url, self.token, "tools/call", {"name": "look", "arguments": given})
                text = answer["result"]["content"][0]["text"]
                note({"look": step["look"], "text": text})
            user_result(tool_id, text, error=False, decision="accept", source="config")
        elif "recycle" in step:
            given = {"paths": step["recycle"]}
            assistant({"type": "tool_use", "id": tool_id, "name": "mcp__jarvis__recycle", "input": given}, None)
            answer = post(self.url, self.token, "tools/call", {"name": "recycle", "arguments": given})
            text = ((answer.get("result") or {}).get("content") or [{}])[0].get("text", "(no answer)")
            note({"recycle": step["recycle"], "text": text})
            user_result(tool_id, text, error=False, decision="accept", source="config")
        elif "other" in step:
            assistant({"type": "tool_use", "id": tool_id, "name": step["other"], "input": step.get("input", {})}, None)
            user_result(tool_id, "No such tool is available.", error=True, decision="reject", source="config", meta="none")
        elif "emit" in step:
            emit(step["emit"])
        elif "result_first" in step:
            user_result(step["result_first"], "ghost", error=False, decision="accept", source="user_temporary")
        elif "parallel" in step:
            threads = [threading.Thread(target=self.delayed, args=(sub,)) for sub in step["parallel"]]
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join()

    def delayed(self, sub: dict) -> None:
        time.sleep(float(sub.get("delay", 0)))
        self.step(sub)

    def powershell(self, step: dict, tool_id: str) -> None:
        given = {"command": step["ps"], **({"description": step["description"]} if "description" in step else {}),
                 **({"timeout": step["timeout"]} if "timeout" in step else {}), **(step.get("extra") or {})}
        if step.get("announce", True):
            assistant({"type": "tool_use", "id": tool_id, "name": "PowerShell", "input": given}, None)
        behavior = "allow"
        if step.get("approve", True):
            behavior = self.approve("PowerShell", given, tool_id)["behavior"]
        allowed = behavior == "allow" or bool(step.get("forced"))
        if allowed and step.get("duration"):
            time.sleep(float(step["duration"]))
            note({"ran": tool_id})
        meta = step.get("meta", "")
        if allowed:
            source = step.get("source", "user_temporary")
            failed = bool(step.get("error"))
            user_result(tool_id, step.get("output", ""), error=failed, decision="accept", source=source, meta=meta)
            if step.get("twice"):
                user_result(tool_id, step.get("output", ""), error=failed, decision="accept", source=source, meta=meta)
        else:
            user_result(tool_id, "Jarvis said no.", error=True, decision="reject", source=step.get("source", "user_reject"),
                        meta=meta)


def main() -> None:
    argv = sys.argv[1:]
    base.SCENARIO.update(json.loads(os.environ.get("CODER_FAKE_SCENARIO") or "{}"))
    config = json.loads(Path(argv[argv.index("--mcp-config") + 1]).read_text(encoding="ascii"))["mcpServers"]["jarvis"]
    url, token = config["url"], config["headers"]["Authorization"].removeprefix("Bearer ")
    post(url, token, "tools/list", {})
    threading.Thread(target=base.read_stdin, daemon=True).start()
    base.FIRST.wait()
    note({"argv_flags": [word for word in argv if word.startswith("--")], "cwd": os.getcwd(),
          "env": {name: os.environ.get(name) for name in ("CLAUDE_CODE_USE_POWERSHELL_TOOL",
                                                          "CLAUDE_CODE_DISABLE_BACKGROUND_TASKS", "MCP_TOOL_TIMEOUT")}})
    if base.SCENARIO.get("child_pids"):
        child = subprocess.Popen([sys.executable, "-B", "-c", "import time; time.sleep(120)"])
        Path(base.SCENARIO["child_pids"]).write_text(f"{os.getpid()} {child.pid}", encoding="ascii")
    for _ in range(int(base.SCENARIO.get("pre_init", 0))):
        emit({"type": "system", "subtype": "hook_started"})
    if base.SCENARIO.get("no_init"):
        time.sleep(120)
        return
    emit(init_event())
    fake = Fake(url, token)
    for step in base.SCENARIO.get("steps", []):
        fake.step(step)
    end = base.SCENARIO.get("end", "result")
    if end == "hang":
        time.sleep(120)
        return
    if end == "eof":
        return
    if end == "max_turns":
        base.result("error_max_turns", "Ran out of turns.")
    elif end == "error":
        base.result("error_during_execution", "It broke.")
    else:
        base.result("success", "Changed it.\nNothing more to do.")
    base.STDIN_CLOSED.wait(120)


if __name__ == "__main__":
    main()
