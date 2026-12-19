---
description: Add a new MCP server integration to Octave — creates gateway skill, configures the integration in octave.yaml, and registers tool roles. Use when connecting a new MCP server.
argument-hint: <mcp-name> <transport> <command>
allowed-tools: Bash, Read, Write, Edit, Glob, Grep
---

Add a new MCP server integration to Octave.

Arguments: $ARGUMENTS

## Steps

### 1. Parse integration details

Extract from $ARGUMENTS or ask the user:
- **mcp_name**: Unique identifier (e.g. "filesystem", "qdrant", "n8n")
- **transport**: "stdio", "http", or "sse"
- **command**: Command to start the MCP server (e.g. `["npx", "-y", "@modelcontextprotocol/server-filesystem", "/knowledge_base"]`)
- **roles**: Functional roles — `kb_read`, `kb_write`, or `on_demand`
- **env**: Environment variables (optional)
- **gateway_skill_path**: Path to gateway skill markdown (optional)

### 2. Create gateway skill

Create `.agents/skills/gateway-{mcp-name}/SKILL.md` with instructions for the LLM on how to use this MCP's tools:

```markdown
---
description: Gateway skill for {mcp_name} MCP — {brief description of tools provided}
allowed-tools: Read, Write
---

# {mcp_name} Gateway Skill

## Available Tools

| Tool | Description |
|------|-------------|
| {tool_name} | {description}

## Usage Guidelines

- {specific guidance for using these tools}
- {common patterns or gotchas}
```

### 3. Add integration to config

Append the integration block to `config/octave.yaml` under `integrations:`:

```yaml
  - name: "{mcp_name}"
    transport: "{transport}"
    command: {command}
    roles: [{roles}]
{env_block_if_needed}
    gateway_skill: ".agents/skills/gateway-{mcp-name}/SKILL.md"
```

### 4. Verify configuration

```bash
cd backend && python -c "import yaml; yaml.safe_load(open('../config/octave.yaml'))"
```

Confirm the YAML parses without errors.

### 5. Confirm with user

Show the user:
- Gateway skill created at `.agents/skills/gateway-{mcp-name}/SKILL.md`
- Integration added to `config/octave.yaml`
- Roles assigned: {roles}

Ask: "Should I test the MCP connection now?"
