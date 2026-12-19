---
description: Rebuild the Context Vault index from the knowledge base — scans tagged content, parses frontmatter, and regenerates the preferences/skills/prompts indexes. Use when KB content changes or vault becomes stale.
allowed-tools: Bash, Read, Glob, Grep
---

Rebuild the Context Vault from the knowledge base.

## Steps

### 1. Verify KB exists and is accessible

```bash
ls -la knowledge_base/
```

If the directory doesn't exist, tell the user and stop.

### 2. Scan tagged directories

Identify content in each tagged directory:

```bash
echo "=== Preferences ==="
find knowledge_base/preferences/ -name "*.md" 2>/dev/null | wc -l

echo "=== Skills ==="
find knowledge_base/skills/ -name "*.md" 2>/dev/null | wc -l

echo "=== Prompts ==="
find knowledge_base/prompts/ -name "*.md" 2>/dev/null | wc -l

echo "=== General (non-indexed) ==="
find knowledge_base/general/ -name "*.md" 2>/dev/null | wc -l
```

### 3. Parse frontmatter for skills

For each skill file, extract trigger keywords and tool dependencies:

```bash
for skill in knowledge_base/skills/*.md; do
  echo "--- $(basename $skill) ---"
  grep -A5 "^octave:" "$skill" 2>/dev/null || echo "  (no frontmatter)"
done
```

### 4. Trigger rebuild via backend

```bash
cd backend
python -c "
from context.vault import ContextVaultManager
vault = ContextVaultManager('../knowledge_base')
vault.rebuild()
print('Context Vault rebuilt successfully')
print(f'  Preferences: {len(vault.preferences)}')
print(f'  Skills: {len(vault.skills)}')
print(f'  Prompts: {len(vault.prompts)}')
" 2>&1
```

If the rebuild script doesn't exist yet (backend not implemented), report the scan results from steps 2-3 and tell the user: "Backend vault manager not yet implemented. KB scan results shown above."

### 5. Report results

Show the user:
- Files indexed per category
- Any parsing warnings or errors
- Total token estimate for context assembly
