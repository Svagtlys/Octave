"""Octave recall — object memory as an MCP server (Phase 3, P3-3).

The scissors test's other pillar: curated memory the model can query and
write mid-conversation ("where did I put the drill?"). Runs as a stdio
MCP server spawned by pi from the built-in ``octave-recall`` entry of the
rendered ``mcp.json`` — so pi owns the client, Octave owns the data.

Process model: one server per pi session, scoped to exactly one user via
``OCTAVE_RECALL_USER_ID`` (injected by the fleet renderer). No auth
beyond that: single trust domain, and the scope is baked into every
query the tools can issue.
"""
