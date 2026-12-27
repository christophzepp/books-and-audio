"""MCP stdio, read-only as in arr-mcp/src/stdio.ts. Run locally in this container."""

import json
import os
import sys
import mcp22
from runtime22 import context
from operations22 import Operations


def serve(ctx, token, source, output):
    for line in iter(lambda: source.readline(32769), b""):
        if len(line) > 32768:
            return 2
        account = mcp22.authenticate(token, ctx)
        if not account:
            return 3
        tools = mcp22.catalog(ctx)
        account = dict(
            account,
            actions=[],
            deletion=False,
            allowed=[k for k in account["allowed"] if k in tools and callable(tools[k][1])],
        )
        try:
            response = mcp22.dispatch(json.loads(line), account, ctx)
        except (ValueError, TypeError, KeyError, RecursionError):
            response = {"jsonrpc": "2.0", "error": {"code": -32700, "message": "Parse error"}, "id": None}
        if response is not None:
            output.write((json.dumps(response, ensure_ascii=False) + "\n").encode())
            output.flush()
    return 0


if __name__ == "__main__":
    sys.exit(
        serve(context(Operations()), os.environ.pop("BA_MCP_TOKEN", ""), sys.stdin.buffer, sys.stdout.buffer)
    )
