"""MediKeep MCP server.

A standalone MCP (Model Context Protocol) server that exposes the MediKeep
medical-records REST API as LLM tools, so chat UIs such as Open WebUI can
read and (optionally) write medical records through their model.

The server talks to MediKeep over HTTP and manages its own JWT (auto login,
re-login before expiry, TOTP support). See ``medikeep_mcp.server`` for the
tool surface and ``docs/MCP_INTEGRATION.md`` for deployment.
"""

__version__ = "0.1.0"
