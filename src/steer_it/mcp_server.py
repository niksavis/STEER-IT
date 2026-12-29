import argparse
import json
import subprocess
import sys

from steer_it import home, version

NEWEST = "2026-07-28"
WITH_HANDSHAKE = ("2025-11-25", "2025-06-18")
META = "io.modelcontextprotocol/"
NOT_JSON, NO_REQUEST, NO_METHOD, WRONG, NO_VERSION = -32700, -32600, -32601, -32602, -32022
KEPT = {"ttlMs": 0, "cacheScope": "private"}
TOOLS = {"tools": {}}


class Refused(Exception):
    def __init__(self, code: int, message: str, **data: object) -> None:
        super().__init__(message)
        self.error = {"code": code, "message": message, **({"data": data} if data else {})}


class Server:
    def __init__(self, group: str, commands: argparse._SubParsersAction) -> None:
        self.group = group
        self.commands = commands.choices
        self.helps = {each.dest: each.help or "" for each in commands._choices_actions}
        self.shaken = False

    def answer(self, line: bytes) -> dict | None:
        number = None
        try:
            message = _message(line)
            if "id" not in message:
                return None
            number = _number(message["id"])
            found = self._result(message["method"], _object(message.get("params", {}), "params"))
        except Refused as refusal:
            return {"jsonrpc": "2.0", **({} if number is None else {"id": number}), "error": refusal.error}
        return {"jsonrpc": "2.0", "id": number, "result": {"resultType": "complete", "_meta": {f"{META}serverInfo": _program()}, **found}}

    def tools(self) -> list[dict]:
        return [{"name": f"{self.group}_{name}", "description": self.helps[name], "inputSchema": _schema(command)} for name, command in self.commands.items()]

    def _result(self, method: str, params: dict) -> dict:
        if method == "initialize":
            self.shaken = True
            asked = params.get("protocolVersion")
            return {"protocolVersion": asked if asked in WITH_HANDSHAKE else WITH_HANDSHAKE[0], "capabilities": TOOLS, "serverInfo": _program()}
        if method == "ping":
            return {}
        self._speaks(_object(params.get("_meta", {}), "_meta"))
        match method:
            case "server/discover":
                return {"supportedVersions": [NEWEST], "capabilities": TOOLS, **KEPT}
            case "tools/list":
                return {"tools": self.tools(), **KEPT}
            case "tools/call":
                return self._call(params.get("name"), _object(params.get("arguments", {}), "arguments"))
        raise Refused(NO_METHOD, "Method not found")

    def _speaks(self, meta: dict) -> None:
        asked = meta.get(f"{META}protocolVersion")
        if asked is None and self.shaken:
            return
        if not isinstance(asked, str) or not isinstance(meta.get(f"{META}clientCapabilities"), dict):
            raise Refused(WRONG, f"_meta needs {META}protocolVersion and {META}clientCapabilities")
        if asked != NEWEST:
            raise Refused(NO_VERSION, "Unsupported protocol version", supported=[NEWEST], requested=asked)

    def _call(self, tool: object, given: dict) -> dict:
        name = next((each for each in self.commands if tool == f"{self.group}_{each}"), None)
        if name is None:
            raise Refused(WRONG, "Unknown tool")
        try:
            ran = subprocess.run(
                [sys.executable, *home.PROGRAM, self.group, name, *_words(self.commands[name], given)],
                stdin=subprocess.DEVNULL, capture_output=True, encoding="utf-8", errors="replace",
            )
        except ValueError as error:
            return _said(str(error) if isinstance(error, Wrong) else "an argument holds a character that no command takes", True)
        return _said(ran.stdout.strip() or ran.stderr.strip(), ran.returncode != 0)


class Wrong(ValueError):
    pass


def run(group: str, commands: argparse._SubParsersAction) -> int:
    server = Server(group, commands)
    try:
        for line in sys.stdin.buffer:
            if line.strip() and (answer := server.answer(line)):
                print(json.dumps(answer), flush=True)
    except (BrokenPipeError, KeyboardInterrupt):
        sys.stdout = None
    return 0


def _message(line: bytes) -> dict:
    try:
        message = json.loads(line)
    except (ValueError, RecursionError):
        raise Refused(NOT_JSON, "Parse error") from None
    if not isinstance(message, dict) or message.get("jsonrpc") != "2.0" or not isinstance(message.get("method"), str):
        raise Refused(NO_REQUEST, "Invalid request")
    return message


def _number(found: object) -> str | int:
    if type(found) not in (str, int):
        raise Refused(NO_REQUEST, "The id must be a string or an integer")
    return found


def _object(found: object, what: str) -> dict:
    if not isinstance(found, dict):
        raise Refused(WRONG, f"{what} must be an object")
    return found


def _program() -> dict:
    return {"name": "steer-it", "version": version.number() or "unknown"}


def _said(text: str, failed: bool) -> dict:
    return {"content": [{"type": "text", "text": text}], "isError": failed}


def _values(command: argparse.ArgumentParser) -> list[argparse.Action]:
    return [each for each in command._actions if not isinstance(each, argparse._HelpAction)]


def _schema(command: argparse.ArgumentParser) -> dict:
    values = _values(command)
    return {
        "type": "object",
        "properties": {
            each.dest: {"type": "boolean" if each.nargs == 0 else "string", "description": each.help or "", **({"enum": list(each.choices)} if each.choices else {})}
            for each in values
        },
        "required": [each.dest for each in values if each.required and not each.option_strings],
        "additionalProperties": False,
    }


def _words(command: argparse.ArgumentParser, given: dict) -> list[str]:
    values = {each.dest: each for each in _values(command)}
    if unknown := given.keys() - values.keys():
        raise Wrong(f"unknown arguments: {', '.join(sorted(unknown))}. Known: {', '.join(values) or 'none'}")
    options, names = [], []
    for name, action in values.items():
        value = given.get(name)
        if value is None and not (action.required and not action.option_strings):
            continue
        if not isinstance(value, bool if action.nargs == 0 else str):
            raise Wrong(f"{name} must be a {'boolean' if action.nargs == 0 else 'string'}")
        if not action.option_strings:
            names.append(value)
        elif action.nargs != 0:
            options.append(f"{action.option_strings[0]}={value}")
        elif value:
            options.append(action.option_strings[0])
    return [*options, *(["--", *names] if names else [])]
