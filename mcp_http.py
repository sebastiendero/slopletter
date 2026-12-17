"""Stateless HTTP transport for the read-only Slop Letter MCP server."""
from flask import Blueprint, jsonify, request
from werkzeug.exceptions import BadRequest

from geo import origin
from mcp_server import MCPServer, TOOLS


def register_mcp_http(app, letter_db_path, scout_db_path=None):
    server = MCPServer(letter_db_path, scout_db_path)
    api = Blueprint("mcp_http", __name__)

    @api.after_request
    def cors(response):
        response.headers["Access-Control-Allow-Origin"] = "*"
        return response

    @api.route("/mcp", methods=["GET", "POST", "OPTIONS"])
    def mcp():
        if request.method == "OPTIONS":
            return "", 204, {
                "Access-Control-Allow-Methods": "GET, POST, OPTIONS",
                "Access-Control-Allow-Headers": "Content-Type, Accept, Mcp-Session-Id",
            }
        if request.method in ("GET", "HEAD"):
            info = server.handle_request(dict(jsonrpc="2.0", id=0, method="initialize"))["result"]
            return jsonify(**info["serverInfo"], protocolVersion=info["protocolVersion"],
                           transport="http", endpoint=origin("https://slopletter.com") + "/mcp",
                           tools=[tool["name"] for tool in TOOLS])

        try:
            body = request.get_json(force=True)
        except BadRequest:
            return jsonify(jsonrpc="2.0", id=None, error=dict(code=-32700, message="Parse error")), 400

        # An empty batch is a single invalid request under JSON-RPC 2.0.
        if isinstance(body, list) and body:
            responses = [server.handle_request(item) for item in body]
            replies = [reply for reply in responses if reply is not None]
            return jsonify(replies) if replies else ("", 202)
        reply = server.handle_request(body)
        return jsonify(reply) if reply is not None else ("", 202)

    app.register_blueprint(api)
