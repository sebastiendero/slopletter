"""Streamable HTTP transport for the read-only Slop Letter MCP server."""
import json
from collections import OrderedDict
from threading import Lock
from uuid import uuid4

from flask import Blueprint, Response, jsonify, request
from werkzeug.exceptions import BadRequest

from geo import origin
from mcp_server import (DEFAULT_VERSION, MCPServer, PROMPTS, PROTOCOL_VERSIONS,
                        RESOURCES, SERVER_INFO, STORY_TEMPLATE, TOOLS)


def register_mcp_http(app, letter_db_path, scout_db_path=None):
    api = Blueprint("mcp_http", __name__)
    # Older clients omit the version header. Keep bounded, worker-local hints only.
    sessions = OrderedDict()
    lock = Lock()

    @api.after_request
    def cors(response):
        response.headers["Access-Control-Allow-Origin"] = "*"
        response.headers["Access-Control-Expose-Headers"] = "Mcp-Session-Id, MCP-Protocol-Version"
        return response

    @api.get("/.well-known/mcp.json")
    def discovery():
        return jsonify(**SERVER_INFO, description="Bilingual AI project briefings, tests and OSINT signals.",
                       protocolVersion=DEFAULT_VERSION, protocolVersions=PROTOCOL_VERSIONS,
                       transport="streamable-http", endpoint=origin("https://slopletter.com") + "/mcp",
                       tools=[t["name"] for t in TOOLS], prompts=[p["name"] for p in PROMPTS],
                       resources=[r["uri"] for r in RESOURCES],
                       resourceTemplates=[STORY_TEMPLATE["uriTemplate"]])

    @api.route("/mcp", methods=["GET", "POST", "DELETE", "OPTIONS"])
    def mcp():
        if request.method == "OPTIONS":
            return "", 204, {
                "Access-Control-Allow-Methods": "GET, POST, DELETE, OPTIONS",
                "Access-Control-Allow-Headers": "Content-Type, Accept, Mcp-Session-Id, MCP-Protocol-Version",
            }
        if request.method in ("GET", "HEAD"):
            return discovery()

        session = request.headers.get("Mcp-Session-Id")
        with lock:
            if request.method == "DELETE":
                sessions.pop(session, None)
                return "", 204
            version, legacy = sessions.get(session, (DEFAULT_VERSION, False))
        requested = request.headers.get("MCP-Protocol-Version")
        if requested in PROTOCOL_VERSIONS:
            version = requested

        headers = {"MCP-Protocol-Version": version}
        if session:
            headers["Mcp-Session-Id"] = session
        try:
            body = request.get_json(force=True)
        except BadRequest:
            return jsonify(jsonrpc="2.0", id=None, error=dict(code=-32700, message="Parse error")), 400, headers

        server = MCPServer(letter_db_path, scout_db_path)
        server.legacy = legacy
        batch = isinstance(body, list) and bool(body)
        replies = []
        for item in body if batch else [body]:
            reply = server.handle_request(item)
            if reply is None:
                continue
            if "result" in reply and item["method"] == "initialize":
                session = session or str(uuid4())
                version = reply["result"]["protocolVersion"]
                headers.update({"Mcp-Session-Id": session, "MCP-Protocol-Version": version})
                with lock:
                    sessions[session] = version, server.legacy
                    sessions.move_to_end(session)
                    if len(sessions) > 4096:
                        sessions.popitem(last=False)
            replies.append(reply)

        if not replies:
            return "", 202, headers
        accept = request.accept_mimetypes
        if accept.best_match(["application/json", "text/event-stream"]) == "text/event-stream":
            events = "".join(f"event: message\ndata: {json.dumps(reply)}\n\n" for reply in replies)
            return Response(events, mimetype="text/event-stream", headers=headers)
        return jsonify(replies if batch else replies[0]), 200, headers

    app.register_blueprint(api)
