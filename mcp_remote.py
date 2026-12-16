"""Standalone read-only MCP bridge to the public Slop Letter HTTP API."""
import argparse
import json
import os
import sys
import unicodedata
import urllib.error
import urllib.request
from http.client import HTTPException
from urllib.parse import urlencode, urlsplit

DEFAULT_URL = "http://127.0.0.1:8765"
LANGS = ("en", "fr")
LEVELS = ("beginner", "practitioner", "advanced")

# Keep the wire contract independent of the local server and its database modules.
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


def fetch(url):
    with urllib.request.urlopen(url, timeout=15) as response:
        if response.status != 200:
            raise OSError(f"HTTP {response.status}")
        return response.read().decode("utf-8")


def normalize(value):
    return "".join(c for c in unicodedata.normalize("NFD", value.strip().casefold())
                   if not unicodedata.combining(c)).rstrip("/")


def best_matches(query, rows):
    needle = normalize(query)

    def rank(row):
        fields = [row.get(k) for k in ("project", "topic", "url", "slug", "permalink")]
        fields.extend((row.get("links") or {}).values())
        names = [normalize(v) for v in fields if isinstance(v, str)]
        if needle in names:
            return 3
        title = normalize(row.get("title") or "")
        if needle == title or any(v.endswith("/" + needle) for v in names):
            return 2
        return int(any(needle in v for v in [*names, title]))

    # Preserve API ranking and publication order for ties.
    ranked = sorted(rows, key=rank, reverse=True)
    return [row for row in ranked[:3] if rank(row)]


class RemoteMCPServer:
    def __init__(self, base_url, fetcher=None):
        """fetcher(url) may return UTF-8 bytes, text or a decoded JSON object."""
        parsed = urlsplit(base_url)
        if parsed.scheme not in ("http", "https") or not parsed.hostname or parsed.query or parsed.fragment:
            raise ValueError("Expected an HTTP or HTTPS base URL")
        self.base_url = base_url.rstrip("/")
        self.fetch = fetcher or fetch

    def api(self, endpoint, **params):
        url = self.base_url + "/api/v1/" + endpoint
        if params:
            url += "?" + urlencode(params)
        data = self.fetch(url)
        if isinstance(data, (bytes, str)):
            data = json.loads(data)
        if not isinstance(data, dict) or "error" in data:
            raise ValueError("Invalid API response")
        if endpoint in ("signals", "stories", "startups") and not isinstance(data.get(endpoint), list):
            raise ValueError("Invalid API collection")
        return data

    def call(self, name, args):
        if name == "get_latest_briefing":
            daily = self.api("briefing", **args)
            return dict(self.api("latest", **args), briefing=daily["briefing"])
        if name == "search_slopletter":
            stories = self.api("stories", lang=args["lang"], q=args["query"])
            return dict(stories=stories["stories"][:args["limit"]])
        if name == "get_osint_signals":
            return self.api("signals", **args)
        if name == "get_yc_startups":
            return self.api("startups", **args)
        signals = self.api("signals", limit=100)["signals"]
        stories = self.api("stories")["stories"]
        return {key: dict(project=query, signals=best_matches(query, signals),
                          stories=best_matches(query, stories))
                for key, query in args.items()}

    def read_resource(self, uri):
        if uri.endswith("llms.txt"):
            text = self.fetch(self.base_url + "/llms.txt")
            return text.decode("utf-8") if isinstance(text, bytes) else text
        data = self.api("signals", limit=15) if uri.endswith("today") else self.api("latest", lang=uri[-2:])
        return json.dumps(data, ensure_ascii=False)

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
                payload = self.call(name, args)
                result = dict(content=[dict(type="text", text=json.dumps(payload, ensure_ascii=False))])
            elif method == "resources/read":
                uri = params.get("uri")
                resource = next((r for r in RESOURCES if r["uri"] == uri), None)
                if not resource:
                    return error(-32002, "Resource not found", identifier)
                text = self.read_resource(uri)
                result = dict(contents=[dict(uri=uri, mimeType=resource["mimeType"], text=text)])
            else:
                return error(-32601, "Method not found", identifier)
        except InvalidParams as exc:
            return error(-32602, str(exc), identifier)
        except (OSError, HTTPException, ValueError, TypeError, KeyError, AttributeError) as exc:
            message = "Unable to read public Slop Letter data"
            if isinstance(exc, urllib.error.HTTPError):
                message += f" (HTTP {exc.code})"
            if method != "tools/call":
                return error(-32603, message, identifier)
            result = dict(isError=True, content=[dict(type="text", text=message)])
        return dict(jsonrpc="2.0", id=identifier, result=result)


def serve_stdio(server):
    for line in sys.stdin:
        try:
            req = json.loads(line)
        except json.JSONDecodeError:
            response = dict(jsonrpc="2.0", id=None, error=dict(code=-32700, message="Parse error"))
        else:
            response = server.handle_request(req)
        if response is not None:
            print(json.dumps(response), flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", default=os.getenv("SLOPLETTER_URL") or DEFAULT_URL,
                        help="Slop Letter base URL (defaults to SLOPLETTER_URL or %(default)s)")
    try:
        server = RemoteMCPServer(parser.parse_args().url)
    except ValueError as exc:
        parser.error(str(exc))
    serve_stdio(server)


if __name__ == "__main__":
    main()
