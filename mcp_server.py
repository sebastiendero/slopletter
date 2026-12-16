"""Read-only Slop Letter MCP server. Run with python3 mcp_server.py."""
import json
import sqlite3
import sys

from geo import DATA, LANGS, LEVELS, PublicData, readonly

LANG = {"type": "string", "enum": list(LANGS), "default": "en"}
LEVEL = {"type": "string", "enum": list(LEVELS)}
TEXT = {"type": "string", "minLength": 1}


def limit(default):
    return {"type": "integer", "minimum": 1, "maximum": 100, "default": default}


def tool(name, description, properties, *required):
    return dict(name=name, description=description,
                inputSchema=dict(type="object", properties=properties,
                                 required=list(required), additionalProperties=False))


TOOLS = [
    tool("get_latest_briefing", "Latest published issue, stories and daily OSINT briefing.",
         dict(lang=LANG, level=LEVEL)),
    tool("search_slopletter", "Search published stories, recent leads and startups.",
         dict(query=TEXT, lang=LANG, limit=limit(10)), "query"),
    tool("get_osint_signals", "Ranked OSINT signals, optionally by bucket (e.g. trending or compound).",
         dict(limit=limit(15), bucket=TEXT)),
    tool("get_yc_startups", "YC and Launch HN AI startups, optionally by batch.",
         dict(limit=limit(20), batch=TEXT)),
    tool("compare_projects", "Compare evidence for two projects by name or URL.",
         dict(project_a=TEXT, project_b=TEXT), "project_a", "project_b"),
]
RESOURCES = [
    dict(uri="slopletter://" + path, name=name,
         mimeType="text/plain" if path == "llms.txt" else "application/json")
    for path, name in (("latest/en", "Latest English issue"), ("latest/fr", "Dernier numéro"),
                       ("signals/today", "Today's signals"), ("llms.txt", "Agent index"))
]


class InvalidParams(Exception):
    pass


def arguments(name, args):
    spec = next((t["inputSchema"] for t in TOOLS if t["name"] == name), None)
    if not spec:
        raise InvalidParams("Unknown tool")
    props = spec["properties"]
    if not isinstance(args, dict) or args.keys() - props.keys() or set(spec["required"]) - args.keys():
        raise InvalidParams("Invalid tool arguments")
    result = {}
    for key, rule in props.items():
        value = args.get(key, rule.get("default"))
        if value is None and key not in args:
            continue
        if rule["type"] == "integer":
            valid = type(value) is int and rule["minimum"] <= value <= rule["maximum"]
        else:
            valid = isinstance(value, str) and value.strip() and (
                "enum" not in rule or value in rule["enum"])
        if not valid:
            raise InvalidParams("Invalid " + key)
        result[key] = value
    return result


class MCPServer:
    def __init__(self, letter_db_path=DATA / "letter.db", scout_db_path=DATA / "scout.db"):
        self.letter_path = letter_db_path
        self.scout_path = scout_db_path

    def handle_request(self, req):
        def error(code, message, identifier=None):
            return dict(jsonrpc="2.0", id=identifier, error=dict(code=code, message=message))

        if (not isinstance(req, dict) or req.get("jsonrpc") != "2.0"
                or not isinstance(req.get("method"), str)
                or type(req.get("id")) not in (str, int, type(None))):
            return error(-32600, "Invalid Request")
        if "id" not in req:
            return None
        method, identifier = req["method"], req["id"]
        params = req.get("params", {})
        if not isinstance(params, dict):
            return error(-32602, "Invalid params", identifier)
        try:
            if method == "initialize":
                result = dict(protocolVersion="2024-11-05", capabilities=dict(tools={}, resources={}),
                              serverInfo=dict(name="slopletter", version="1.0.0"))
            elif method == "notifications/initialized":
                return None
            elif method == "ping":
                result = {}
            elif method == "tools/list":
                result = dict(tools=TOOLS)
            elif method == "resources/list":
                result = dict(resources=RESOURCES)
            elif method == "tools/call":
                name = params.get("name")
                args = arguments(name, params.get("arguments", {}))
                with readonly(self.letter_path) as db:
                    data = PublicData(db, self.scout_path)
                    call = {"get_latest_briefing": data.briefing, "search_slopletter": data.search,
                            "get_osint_signals": lambda **kw: dict(signals=data.signals(**kw)),
                            "get_yc_startups": data.startups, "compare_projects": data.compare}[name]
                    payload = call(**args)
                result = dict(content=[dict(type="text", text=json.dumps(payload, ensure_ascii=False))])
            elif method == "resources/read":
                uri = params.get("uri")
                resource = next((r for r in RESOURCES if r["uri"] == uri), None)
                if not resource:
                    return error(-32002, "Resource not found", identifier)
                with readonly(self.letter_path) as db:
                    data = PublicData(db, self.scout_path)
                    if uri.endswith("llms.txt"):
                        text = data.index()
                    elif uri.endswith("today"):
                        text = json.dumps(dict(signals=data.signals()), ensure_ascii=False)
                    else:
                        text = json.dumps(data.latest(uri[-2:]), ensure_ascii=False)
                result = dict(contents=[dict(uri=uri, mimeType=resource["mimeType"], text=text)])
            else:
                return error(-32601, "Method not found", identifier)
        except InvalidParams as exc:
            return error(-32602, str(exc), identifier)
        except (sqlite3.Error, OSError, ValueError, TypeError, KeyError):
            return error(-32603, "Unable to read public data", identifier)
        return dict(jsonrpc="2.0", id=identifier, result=result)


def serve_stdio(server=None):
    server = server or MCPServer()
    for line in sys.stdin:
        try:
            req = json.loads(line)
        except json.JSONDecodeError:
            response = dict(jsonrpc="2.0", id=None, error=dict(code=-32700, message="Parse error"))
        else:
            response = server.handle_request(req)
        if response is not None:
            print(json.dumps(response), flush=True)


if __name__ == "__main__":
    serve_stdio()
