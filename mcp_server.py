"""Read-only Slop Letter MCP server. Run with python3 mcp_server.py."""
import json
import re
import sqlite3
import sys

from editorial_cards import extract_story_card_meta
from geo import DATA, LANGS, LEVELS, PublicData, readonly

PROTOCOL_VERSIONS = ("2025-03-26", "2024-11-05")
DEFAULT_VERSION = "2024-11-05"
SERVER_INFO = dict(name="slopletter", version="1.0.0")
CAPABILITIES = dict(tools=dict(listChanged=False), resources=dict(subscribe=False, listChanged=False),
                    prompts=dict(listChanged=False))

LANG = {"type": "string", "enum": list(LANGS), "default": "en"}
LEVEL = {"type": "string", "enum": list(LEVELS)}
TEXT = {"type": "string", "minLength": 1}


def limit(default):
    return {"type": "integer", "minimum": 1, "maximum": 100, "default": default}


def tool(name, description, properties, *required):
    return dict(name=name, description=description,
                annotations=dict(readOnlyHint=True, idempotentHint=True, openWorldHint=False),
                inputSchema=dict(type="object", properties=properties,
                                 required=list(required), additionalProperties=False))


LEGACY_TOOLS = [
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
TOOLS = LEGACY_TOOLS + [
    tool("get_story", "Read a published article, verdict, sources and five-minute test.",
         dict(slug=TEXT, lang=LANG), "slug"),
    tool("get_by_level", "Find published stories and live signals at a given experience level.",
         dict(level=LEVEL, lang=LANG, limit=limit(10)), "level"),
]
PROMPTS = [
    dict(name="morning_briefing", description="Summarize today's actionable takeaways.",
         arguments=[dict(name="lang", description="fr (default) or en", required=False)]),
    dict(name="confront_tools", description="Decide which project to adopt.",
         arguments=[dict(name=k, description="Project name or URL", required=True)
                    for k in ("project_a", "project_b")]),
    dict(name="evaluate_for_team", description="Assess a project's fit for your team.",
         arguments=[dict(name="slug", description="Published story slug", required=True),
                    dict(name="team_context", description="Team size and constraints", required=False)]),
]
STORY_TEMPLATE = dict(uriTemplate="slopletter://stories/{lang}/{slug}",
                      name="Published story", mimeType="application/json")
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


def render_prompt(name, args):
    prompt = next((p for p in PROMPTS if p["name"] == name), None)
    if not prompt or not isinstance(args, dict):
        raise InvalidParams("Invalid prompt")
    allowed = {a["name"] for a in prompt["arguments"]}
    required = {a["name"] for a in prompt["arguments"] if a["required"]}
    if (args.keys() - allowed or required - args.keys()
            or any(not isinstance(v, str) or not v.strip() for v in args.values())):
        raise InvalidParams("Invalid prompt arguments")
    if name == "morning_briefing":
        lang = args.get("lang", "fr")
        if lang not in LANGS:
            raise InvalidParams("Invalid lang")
        text = (f"Call get_latest_briefing with lang={lang}. Summarize today's actionable "
                f"takeaways in {lang}, citing sources and flagging older or unverified signals.")
    elif name == "confront_tools":
        text = (f"Call compare_projects with {json.dumps(args)}. Give a brutally honest adoption "
                "verdict, including the case for neither project. Cite the strongest evidence.")
    else:
        team = args.get("team_context", "small engineering team")
        text = (f"Call get_story with slug={json.dumps(args['slug'])}. Evaluate license, hardware "
                f"requirements and risks for {json.dumps(team)}. Flag unknowns and propose a test.")
    return dict(description=prompt["description"], messages=[
        dict(role="user", content=dict(type="text", text=text))])


def get_story(data, slug, lang):
    story = next((s for s in data.stories(lang) if s["slug"] == slug), None)
    if not story:
        raise InvalidParams("Story not found")
    meta = extract_story_card_meta(story, data.scout_path if story["url"] else None, lang)
    return dict(story, lang=lang, **meta)


def get_by_level(data, level, lang, limit):
    signals = [s for s in data.signals(limit=None) if s.get("level") == level]
    return dict(lang=lang, level=level, stories=data.stories(lang, level=level)[:limit],
                signals=signals[:limit])


class MCPServer:
    def __init__(self, letter_db_path=DATA / "letter.db", scout_db_path=DATA / "scout.db"):
        self.legacy = False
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
                version = params.get("protocolVersion")
                # Older stdio clients omit the version and expect the original catalog.
                self.legacy = "protocolVersion" not in params
                result = dict(protocolVersion=version if version in PROTOCOL_VERSIONS else DEFAULT_VERSION,
                              capabilities=dict(tools={}, resources={}) if self.legacy else CAPABILITIES,
                              serverInfo=SERVER_INFO)
            elif method == "notifications/initialized":
                return None
            elif method == "ping":
                result = {}
            elif method == "tools/list":
                result = dict(tools=LEGACY_TOOLS if self.legacy else TOOLS)
            elif method == "prompts/list":
                result = dict(prompts=PROMPTS)
            elif method == "prompts/get":
                result = render_prompt(params.get("name"), params.get("arguments", {}))
            elif method == "resources/templates/list":
                result = dict(resourceTemplates=[STORY_TEMPLATE])
            elif method == "resources/list":
                result = dict(resources=RESOURCES)
            elif method == "tools/call":
                name = params.get("name")
                args = arguments(name, params.get("arguments", {}))
                with readonly(self.letter_path) as db:
                    data = PublicData(db, self.scout_path)
                    call = {"get_latest_briefing": data.briefing, "search_slopletter": data.search,
                            "get_osint_signals": lambda **kw: dict(signals=data.signals(**kw)),
                            "get_yc_startups": data.startups, "compare_projects": data.compare,
                            "get_story": lambda **kw: get_story(data, **kw),
                            "get_by_level": lambda **kw: get_by_level(data, **kw)}[name]
                    payload = call(**args)
                result = dict(content=[dict(type="text", text=json.dumps(payload, ensure_ascii=False))])
            elif method == "resources/read":
                uri = params.get("uri")
                resource = next((r for r in RESOURCES if r["uri"] == uri), None)
                match = re.fullmatch(r"slopletter://stories/(en|fr)/([^/?#]+)", uri) if isinstance(uri, str) else None
                if match:
                    resource = STORY_TEMPLATE
                if not resource:
                    return error(-32002, "Resource not found", identifier)
                with readonly(self.letter_path) as db:
                    data = PublicData(db, self.scout_path)
                    if match:
                        lang, slug = match.groups()
                        try:
                            text = json.dumps(get_story(data, slug, lang), ensure_ascii=False)
                        except InvalidParams:
                            return error(-32002, "Resource not found", identifier)
                    elif uri.endswith("llms.txt"):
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
