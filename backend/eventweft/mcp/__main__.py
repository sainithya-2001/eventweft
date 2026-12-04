"""Run the EVENTWEFT MCP server over stdio: `python -m eventweft.mcp`. Needs the `[mcp]` extra."""
from __future__ import annotations

import atexit

from eventweft.mcp.server import build_server


def main() -> None:
    server, holder = build_server()
    atexit.register(holder.close)
    try:
        server.run("stdio")
    finally:
        holder.close()


if __name__ == "__main__":
    main()
