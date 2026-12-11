"""Connect to an MCP server and hand its tools to our agent loop.

Our Day 2 loop expects two things:
    tools        -> a list of tool schemas in the OpenAI format
    tool_runner  -> function(name, arguments_json) -> (args, result_json)
This file produces both from ANY MCP server: list its tools, convert their
schemas, and route each call through the MCP session instead of calling
Python functions directly.

The MCP SDK is async; our loop is plain (sync) code. An anyio "blocking portal"
runs the async MCP session in a background thread and lets sync code call it.
"""
import json
import os
import sys
from contextlib import contextmanager
from pathlib import Path

from anyio.from_thread import start_blocking_portal
from mcp.client.session import ClientSession
from mcp.client.stdio import StdioServerParameters, stdio_client
from mcp.client.streamable_http import create_mcp_http_client, streamable_http_client

ROOT = Path(__file__).resolve().parents[3]
SERVER = Path(__file__).with_name("server.py")


def _strip_titles(schema):
    """MCP schemas carry 'title' keys that some LLM APIs reject. Remove them."""
    if isinstance(schema, dict):
        return {k: _strip_titles(v) for k, v in schema.items() if k != "title"}
    if isinstance(schema, list):
        return [_strip_titles(v) for v in schema]
    return schema


def to_openai_tool(tool) -> dict:
    """MCP tool description -> the format chat.completions expects."""
    schema = getattr(tool, "input_schema", None) or getattr(tool, "inputSchema", {})
    return {"type": "function", "function": {
        "name": tool.name,
        "description": tool.description or "",
        "parameters": _strip_titles(schema),
    }}


def _transport():
    """Pick how to reach the kitchen.

    MCP_SERVER_URL set  -> HTTP: phone a remote server (Day 5, e.g. on Render), with the API key.
    not set             -> stdio: start server.py ourselves, in the same room (Day 4).
    """
    url = os.getenv("MCP_SERVER_URL")
    if url:
        import httpx2  # the HTTP library the MCP SDK uses
        headers = {"Authorization": f"Bearer {os.environ['MCP_API_KEY']}"}
        # 120 s: a free Render server may need ~1 minute to wake up from sleep.
        http = create_mcp_http_client(headers=headers, timeout=httpx2.Timeout(120.0))
        return streamable_http_client(url, http_client=http)
    # env=os.environ: by default the MCP SDK passes only a few safe variables to the
    # server process; pass ours so command-line overrides (e.g. EMBED_MODEL=...) reach it.
    params = StdioServerParameters(command=sys.executable, args=[str(SERVER)],
                                   cwd=str(ROOT), env=dict(os.environ))
    return stdio_client(params)


@contextmanager
def mcp_tools():
    """Connect to the MCP server and yield (tools, tool_runner).

    with mcp_tools() as (tools, run_tool):
        run_agent(question, tools=tools, tool_runner=run_tool)
    """
    with start_blocking_portal() as portal, \
         portal.wrap_async_context_manager(_transport()) as streams, \
         portal.wrap_async_context_manager(ClientSession(streams[0], streams[1])) as session:

        portal.call(session.initialize)                 # 1. handshake
        listed = portal.call(session.list_tools)        # 2. discover tools at runtime (read the menu)
        tools = [to_openai_tool(t) for t in listed.tools]

        def tool_runner(name: str, arguments_json: str | None) -> tuple[dict, str]:
            try:
                args = json.loads(arguments_json or "{}")
            except json.JSONDecodeError:
                return {}, json.dumps({"error": f"arguments were not valid JSON: {arguments_json!r}"})
            try:
                result = portal.call(session.call_tool, name, args)   # 3. place the order
            except Exception as err:
                return args, json.dumps({"error": f"MCP call failed: {type(err).__name__}: {err}"})
            text = "".join(getattr(c, "text", "") for c in result.content)
            if getattr(result, "is_error", False) or getattr(result, "isError", False):
                # e.g. unknown tool or invalid arguments, rejected by the server
                return args, json.dumps({"error": text}, ensure_ascii=False)
            return args, text

        yield tools, tool_runner
