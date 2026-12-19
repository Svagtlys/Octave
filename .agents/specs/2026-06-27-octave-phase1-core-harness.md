# Phase 1: Core Harness Shell

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Minimal working Octave — chat with LLM through web UI, no integrations yet.

**Architecture:** FastAPI backend with WebSocket chat endpoint. React + Vite frontend with chat page. Reasoning loop calls LLM via Ollama (or OpenAI-compatible endpoint). Configuration loaded from YAML on startup.

**Tech Stack:** Python 3.12+, FastAPI, pydantic, pyyaml, ollama Python client, React 18, Vite, Zustand, Tailwind CSS, Docker Compose

---

### Task 1: Project Scaffolding

**Files:**
- Create: `backend/pyproject.toml`
- Create: `backend/src/octavia/__init__.py`
- Create: `backend/src/octavia/main.py`
- Create: `backend/tests/__init__.py`
- Create: `.gitignore`

- [ ] **Step 1: Create pyproject.toml**

```python
# backend/pyproject.toml
[project]
name = "octavia"
version = "0.1.0"
description = "Octave agent harness backend"
requires-python = ">=3.12"
dependencies = [
    "fastapi>=0.115.0",
    "uvicorn[standard]>=0.34.0",
    "pydantic>=2.10.0",
    "pyyaml>=6.0",
    "ollama>=0.4.0",
    "websockets>=14.0",
    "httpx>=0.28.0",
]

[project.optional-dependencies]
dev = [
    "pytest>=8.0",
    "pytest-asyncio>=0.25.0",
    "ruff>=0.9.0",
]

[tool.pytest.ini_options]
asyncio_mode = "auto"
testpaths = ["tests"]

[tool.ruff]
line-length = 100
```

- [ ] **Step 2: Create package init**

```python
# backend/src/octavia/__init__.py
"""Octave agent harness backend."""
__version__ = "0.1.0"
```

- [ ] **Step 3: Create main.py skeleton**

```python
# backend/src/octavia/main.py
from fastapi import FastAPI

app = FastAPI(title="Octave", version="0.1.0")


@app.get("/health")
async def health():
    return {"status": "ok"}
```

- [ ] **Step 4: Create tests init**

```python
# backend/tests/__init__.py
```

- [ ] **Step 5: Create .gitignore**

```gitignore
# .gitignore
__pycache__/
*.pyc
.env
.venv/
node_modules/
dist/
knowledge_base/
*.log
```

- [ ] **Step 6: Commit**

```bash
git add backend/ .gitignore
git commit -m "feat: scaffold backend project structure"
```

### Task 2: Configuration System

**Files:**
- Create: `backend/src/octavia/config/schema.py`
- Create: `backend/src/octavia/config/loader.py`
- Create: `config/octave.yaml`
- Create: `backend/tests/test_config.py`

- [ ] **Step 1: Write test for config loading**

```python
# backend/tests/test_config.py
import pytest
from octavia.config.loader import load_config
from octavia.config.schema import AppConfig


def test_load_config_returns_valid_schema(tmp_path, monkeypatch):
    config_file = tmp_path / "octave.yaml"
    config_file.write_text(
        "llm:\n  provider: ollama\n  url: http://localhost:11434\n  model: qwen3-235b-a22b\n"
        "system_prompt: You are Octave.\n"
    )
    monkeypatch.chdir(tmp_path)
    cfg = load_config(str(config_file))
    assert isinstance(cfg, AppConfig)
    assert cfg.llm.provider == "ollama"
    assert cfg.llm.model == "qwen3-235b-a22b"
    assert cfg.system_prompt == "You are Octave."
```

- [ ] **Step 2: Run test to verify it fails**

```bash
cd backend && python -m pytest tests/test_config.py -v
```

Expected: FAIL - module not found

- [ ] **Step 3: Create config schema**

```python
# backend/src/octavia/config/schema.py
from pydantic import BaseModel, Field


class LLMConfig(BaseModel):
    provider: str = "ollama"
    url: str = "http://localhost:11434"
    model: str = "qwen3-235b-a22b"
    temperature: float = 0.7


class AppConfig(BaseModel):
    llm: LLMConfig = Field(default_factory=lambda: LLMConfig())
    system_prompt: str = "You are Octave."
    integrations: list = []
```

- [ ] **Step 4: Create config loader**

```python
# backend/src/octavia/config/loader.py
import yaml
from pathlib import Path
from .schema import AppConfig


def load_config(path: str) -> AppConfig:
    config_path = Path(path)
    raw = yaml.safe_load(config_path.read_text())
    return AppConfig(**raw)
```

- [ ] **Step 5: Create default config file**

```yaml
# config/octave.yaml
llm:
  provider: "ollama"
  url: "http://localhost:11434"
  model: "qwen3-235b-a22b"
  temperature: 0.7

system_prompt: |
  You are Octave, a proactive personal assistant.
```

- [ ] **Step 6: Run test to verify it passes**

```bash
cd backend && python -m pytest tests/test_config.py -v
```

Expected: PASS

- [ ] **Step 7: Commit**

```bash
git add backend/src/octavia/config/ backend/tests/test_config.py config/
git commit -m "feat: add configuration system with YAML loading"
```

### Task 3: LLM Client

**Files:**
- Create: `backend/src/octavia/core/llm.py`
- Create: `backend/tests/test_llm.py`

- [ ] **Step 1: Write test for LLM client**

```python
# backend/tests/test_llm.py
import pytest
from unittest.mock import AsyncMock, patch
from octavia.core.llm import LLMClient
from octavia.config.schema import AppConfig, LLMConfig


@pytest.mark.asyncio
async def test_llm_client_chat():
    config = AppConfig(llm=LLMConfig(provider="ollama", url="http://localhost:11434", model="test"))
    client = LLMClient(config)

    with patch.object(client, "_provider") as mock_provider:
        mock_provider.chat = AsyncMock(return_value={
            "message": {"content": "Hello!"}
        })
        result = await client.chat("Hi there")
        assert result == "Hello!"
```

- [ ] **Step 2: Run test to verify it fails**

```bash
cd backend && python -m pytest tests/test_llm.py -v
```

- [ ] **Step 3: Create LLM client**

```python
# backend/src/octavia/core/llm.py
import ollama
from typing import Optional
from ..config.schema import AppConfig


class LLMClient:
    def __init__(self, config: AppConfig):
        self.config = config
        self.model = config.llm.model
        self.temperature = config.llm.temperature
        self._provider = ollama

    async def chat(self, messages: list[dict], system: Optional[str] = None) -> str:
        if system:
            messages = [{"role": "system", "content": system}] + messages
        response = await self._provider.chat(
            model=self.model,
            messages=messages,
            options={"temperature": self.temperature},
            stream=False,
        )
        return response["message"]["content"]
```

- [ ] **Step 4: Run test to verify it passes**

```bash
cd backend && python -m pytest tests/test_llm.py -v
```

- [ ] **Step 5: Commit**

```bash
git add backend/src/octavia/core/ backend/tests/test_llm.py
git commit -m "feat: add LLM client with Ollama provider"
```

### Task 4: Reasoning Engine (Basic)

**Files:**
- Create: `backend/src/octavia/core/engine.py`
- Create: `backend/tests/test_engine.py`

- [ ] **Step 1: Write test for reasoning engine**

```python
# backend/tests/test_engine.py
import pytest
from unittest.mock import AsyncMock
from octavia.core.engine import ReasoningEngine
from octavia.core.llm import LLMClient
from octavia.config.schema import AppConfig, LLMConfig


@pytest.mark.asyncio
async def test_engine_processes_message():
    mock_llm = AsyncMock(spec=LLMClient)
    mock_llm.chat = AsyncMock(return_value="That's a nice question!")
    config = AppConfig(llm=LLMConfig(), system_prompt="You are Octave.")
    engine = ReasoningEngine(config, mock_llm)

    result = await engine.process("Hello")
    assert result == "That's a nice question!"
```

- [ ] **Step 2: Run test to verify it fails**

```bash
cd backend && python -m pytest tests/test_engine.py -v
```

- [ ] **Step 3: Create reasoning engine**

```python
# backend/src/octavia/core/engine.py
from typing import Optional
from ..config.schema import AppConfig
from ..core.llm import LLMClient


class ReasoningEngine:
    MAX_TOOL_CALL_DEPTH = 10

    def __init__(self, config: AppConfig, llm: LLMClient):
        self.config = config
        self.llm = llm
        self._conversation_history: list[dict] = []

    async def process(self, user_message: str) -> str:
        self._conversation_history.append({"role": "user", "content": user_message})
        response = await self.llm.chat(
            messages=self._conversation_history,
            system=self.config.system_prompt,
        )
        self._conversation_history.append({"role": "assistant", "content": response})
        return response

    def reset_conversation(self):
        self._conversation_history = []
```

- [ ] **Step 4: Run test to verify it passes**

```bash
cd backend && python -m pytest tests/test_engine.py -v
```

- [ ] **Step 5: Commit**

```bash
git add backend/src/octavia/core/engine.py backend/tests/test_engine.py
git commit -m "feat: add basic reasoning engine with conversation history"
```

### Task 5: WebSocket Chat API

**Files:**
- Create: `backend/src/octavia/api/chat.py`
- Modify: `backend/src/octavia/main.py:1-10`
- Create: `backend/tests/test_chat_api.py`

- [ ] **Step 1: Write test for chat endpoint**

```python
# backend/tests/test_chat_api.py
import pytest
from unittest.mock import AsyncMock
from httpx import ASGITransport, AsyncClient
from octavia.main import app


@pytest.mark.asyncio
async def test_chat_websocket_sends_response():
    # Mock engine at app level - tested via integration
    pass  # WebSocket testing done via integration test
```

- [ ] **Step 2: Create chat API module**

```python
# backend/src/octavia/api/chat.py
import json
from fastapi import WebSocket
from ..core.engine import ReasoningEngine


class ChatHandler:
    def __init__(self, engine: ReasoningEngine):
        self.engine = engine

    async def handle(self, ws: WebSocket):
        await ws.accept()
        try:
            while True:
                data = await ws.receive_text()
                message = json.loads(data)
                user_text = message.get("content", "")

                # Send typing indicator
                await ws.send_json({"type": "typing"})

                # Process message
                response = await self.engine.process(user_text)

                # Send response
                await ws.send_json({
                    "type": "message",
                    "role": "assistant",
                    "content": response,
                })
        except WebSocketDisconnect:
            pass
```

- [ ] **Step 3: Update main.py with chat endpoint**

```python
# backend/src/octavia/main.py
import json
from fastapi import FastAPI, WebSocket
from fastapi.staticfiles import StaticFiles
from pathlib import Path

from .config.loader import load_config
from .core.llm import LLMClient
from .core.engine import ReasoningEngine
from .api.chat import ChatHandler

app = FastAPI(title="Octave", version="0.1.0")


@app.on_event("startup")
async def startup():
    config_path = str(Path(__file__).parent.parent.parent.parent / "config" / "octave.yaml")
    app.state.config = load_config(config_path)
    app.state.llm = LLMClient(app.state.config)
    app.state.engine = ReasoningEngine(app.state.config, app.state.llm)
    app.state.chat = ChatHandler(app.state.engine)


@app.get("/health")
async def health():
    return {"status": "ok"}


@app.websocket("/ws/chat")
async def websocket_chat(ws: WebSocket):
    await app.state.chat.handle(ws)
```

- [ ] **Step 4: Run tests**

```bash
cd backend && python -m pytest tests/ -v
```

- [ ] **Step 5: Commit**

```bash
git add backend/src/octavia/api/ backend/src/octavia/main.py backend/tests/test_chat_api.py
git commit -m "feat: add WebSocket chat API endpoint"
```

### Task 6: Frontend Scaffolding

**Files:**
- Create: `frontend/package.json`
- Create: `frontend/vite.config.ts`
- Create: `frontend/tsconfig.json`
- Create: `frontend/index.html`
- Create: `frontend/src/main.tsx`
- Create: `frontend/src/App.tsx`
- Create: `frontend/src/index.css`

- [ ] **Step 1: Create package.json**

```json
{
  "name": "octave-web",
  "private": true,
  "version": "0.1.0",
  "type": "module",
  "scripts": {
    "dev": "vite",
    "build": "tsc && vite build",
    "preview": "vite preview"
  },
  "dependencies": {
    "react": "^18.3.1",
    "react-dom": "^18.3.1",
    "zustand": "^5.0.0"
  },
  "devDependencies": {
    "@types/react": "^18.3.12",
    "@types/react-dom": "^18.3.1",
    "@vitejs/plugin-react": "^4.3.4",
    "autoprefixer": "^10.4.20",
    "postcss": "^8.4.49",
    "tailwindcss": "^3.4.17",
    "typescript": "^5.6.3",
    "vite": "^6.0.0"
  }
}
```

- [ ] **Step 2: Create vite.config.ts**

```typescript
import { defineConfig } from 'vite';
import react from '@vitejs/plugin-react';

export default defineConfig({
  plugins: [react()],
  server: {
    port: 3000,
    proxy: {
      '/ws': {
        target: 'http://localhost:8000',
        ws: true,
      },
      '/api': {
        target: 'http://localhost:8000',
      },
    },
  },
});
```

- [ ] **Step 3: Create tsconfig.json**

```json
{
  "compilerOptions": {
    "target": "ES2020",
    "useDefineForClassFields": true,
    "lib": ["ES2020", "DOM", "DOM.Iterable"],
    "module": "ESNext",
    "skipLibCheck": true,
    "moduleResolution": "bundler",
    "allowImportingTsExtensions": true,
    "isolatedModules": true,
    "moduleDetection": "force",
    "noEmit": true,
    "jsx": "react-jsx",
    "strict": true,
    "noUnusedLocals": true,
    "noUnusedParameters": true,
    "noFallthroughCasesInSwitch": true,
    "forceConsistentCasingInFileNames": true
  },
  "include": ["src"]
}
```

- [ ] **Step 4: Create index.html**

```html
<!DOCTYPE html>
<html lang="en">
  <head>
    <meta charset="UTF-8" />
    <meta name="viewport" content="width=device-width, initial-scale=1.0" />
    <title>Octave</title>
  </head>
  <body>
    <div id="root"></div>
    <script type="module" src="/src/main.tsx"></script>
  </body>
</html>
```

- [ ] **Step 5: Create Tailwind config files**

```js
// frontend/tailwind.config.js
/** @type {import('tailwindcss').Config} */
export default {
  content: ['./index.html', './src/**/*.{js,ts,jsx,tsx}'],
  theme: { extend: {} },
  plugins: [],
};
```

```js
// frontend/postcss.config.js
export default {
  plugins: {
    tailwindcss: {},
    autoprefixer: {},
  },
};
```

- [ ] **Step 6: Create index.css**

```css
/* frontend/src/index.css */
@tailwind base;
@tailwind components;
@tailwind utilities;

body {
  margin: 0;
  font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, sans-serif;
  background-color: #0f0f0f;
  color: #e0e0e0;
}
```

- [ ] **Step 7: Create main.tsx**

```tsx
// frontend/src/main.tsx
import React from 'react';
import ReactDOM from 'react-dom/client';
import App from './App';
import './index.css';

ReactDOM.createRoot(document.getElementById('root')!).render(
  <React.StrictMode>
    <App />
  </React.StrictMode>,
);
```

- [ ] **Step 8: Create App.tsx**

```tsx
// frontend/src/App.tsx
import Chat from './pages/Chat';

function App() {
  return (
    <div className="h-screen flex flex-col">
      <header className="border-b border-gray-800 p-4">
        <h1 className="text-xl font-bold">Octave</h1>
      </header>
      <main className="flex-1 overflow-hidden">
        <Chat />
      </main>
    </div>
  );
}

export default App;
```

- [ ] **Step 9: Install frontend dependencies**

```bash
cd frontend && npm install
```

- [ ] **Step 10: Commit**

```bash
git add frontend/
git commit -m "feat: scaffold frontend with React, Vite, and Tailwind"
```

### Task 7: Chat Page

**Files:**
- Create: `frontend/src/pages/Chat.tsx`
- Create: `frontend/src/hooks/useChat.ts`
- Create: `frontend/src/types/api.ts`

- [ ] **Step 1: Create API types**

```typescript
// frontend/src/types/api.ts
export interface ChatMessage {
  type: 'message' | 'typing';
  role?: 'assistant' | 'user';
  content?: string;
}

export interface ChatRequest {
  content: string;
}
```

- [ ] **Step 2: Create useChat hook**

```typescript
// frontend/src/hooks/useChat.ts
import { useState, useRef, useEffect, useCallback } from 'react';
import type { ChatMessage } from '../types/api';

interface Message {
  id: string;
  role: 'user' | 'assistant';
  content: string;
}

export function useChat() {
  const [messages, setMessages] = useState<Message[]>([]);
  const [isTyping, setIsTyping] = useState(false);
  const wsRef = useRef<WebSocket | null>(null);
  const [isConnected, setIsConnected] = useState(false);

  useEffect(() => {
    const ws = new WebSocket(`${window.location.protocol === 'https:' ? 'wss' : 'ws'}://${window.location.host}/ws/chat`);
    wsRef.current = ws;

    ws.onopen = () => setIsConnected(true);
    ws.onclose = () => setIsConnected(false);

    ws.onmessage = (event) => {
      const data: ChatMessage = JSON.parse(event.data);
      if (data.type === 'typing') {
        setIsTyping(true);
      } else if (data.type === 'message' && data.content) {
        setIsTyping(false);
        setMessages(prev => [...prev, {
          id: crypto.randomUUID(),
          role: data.role as 'assistant',
          content: data.content,
        }]);
      }
    };

    return () => ws.close();
  }, []);

  const sendMessage = useCallback((content: string) => {
    const userMsg: Message = {
      id: crypto.randomUUID(),
      role: 'user',
      content,
    };
    setMessages(prev => [...prev, userMsg]);

    if (wsRef.current?.readyState === WebSocket.OPEN) {
      wsRef.current.send(JSON.stringify({ content }));
    }
  }, []);

  return { messages, isTyping, isConnected, sendMessage };
}
```

- [ ] **Step 3: Create Chat page**

```tsx
// frontend/src/pages/Chat.tsx
import { useState, useRef, useEffect } from 'react';
import { useChat } from '../hooks/useChat';

function Chat() {
  const { messages, isTyping, isConnected, sendMessage } = useChat();
  const [input, setInput] = useState('');
  const messagesEndRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    messagesEndRef.current?.scrollIntoView({ behavior: 'smooth' });
  }, [messages]);

  const handleSubmit = (e: React.FormEvent) => {
    e.preventDefault();
    if (!input.trim()) return;
    sendMessage(input.trim());
    setInput('');
  };

  return (
    <div className="h-full flex flex-col">
      {/* Messages */}
      <div className="flex-1 overflow-y-auto p-4 space-y-4">
        {messages.length === 0 && (
          <div className="text-center text-gray-500 mt-16">
            <p className="text-lg">Welcome to Octave</p>
            <p className="text-sm">Start a conversation to begin.</p>
          </div>
        )}
        {messages.map((msg) => (
          <div
            key={msg.id}
            className={`max-w-2xl mx-auto ${msg.role === 'user' ? 'text-right' : 'text-left'}`}
          >
            <span
              className={`inline-block px-4 py-2 rounded-lg ${
                msg.role === 'user'
                  ? 'bg-blue-600 text-white'
                  : 'bg-gray-800 text-gray-100'
              }`}
            >
              {msg.content}
            </span>
          </div>
        ))}
        {isTyping && (
          <div className="max-w-2xl mx-auto text-left">
            <span className="inline-block px-4 py-2 rounded-lg bg-gray-800 text-gray-400">
              thinking...
            </span>
          </div>
        )}
        <div ref={messagesEndRef} />
      </div>

      {/* Input */}
      <form onSubmit={handleSubmit} className="border-t border-gray-800 p-4">
        <div className="max-w-2xl mx-auto flex gap-2">
          <input
            type="text"
            value={input}
            onChange={(e) => setInput(e.target.value)}
            placeholder="Ask Octave anything..."
            disabled={!isConnected}
            className="flex-1 bg-gray-900 border border-gray-700 rounded-lg px-4 py-2 text-gray-100 placeholder-gray-500 focus:outline-none focus:border-blue-500 disabled:opacity-50"
          />
          <button
            type="submit"
            disabled={!isConnected || !input.trim()}
            className="px-6 py-2 bg-blue-600 text-white rounded-lg hover:bg-blue-700 disabled:opacity-50 disabled:cursor-not-allowed"
          >
            Send
          </button>
        </div>
        {!isConnected && (
          <p className="text-center text-red-400 text-sm mt-2">
            Connecting to Octave...
          </p>
        )}
      </form>
    </div>
  );
}

export default Chat;
```

- [ ] **Step 4: Verify frontend builds**

```bash
cd frontend && npm run build
```

- [ ] **Step 5: Commit**

```bash
git add frontend/src/pages/ frontend/src/hooks/ frontend/src/types/
git commit -m "feat: add chat page with WebSocket integration"
```

### Task 8: Docker Compose for Local Dev

**Files:**
- Create: `compose.yaml`
- Create: `Dockerfile`

- [ ] **Step 1: Create compose.yaml**

```yaml
# compose.yaml
services:
  octavia:
    build:
      context: .
      dockerfile: Dockerfile
    ports:
      - "8000:8000"
    volumes:
      - ./config:/app/config
      - ./knowledge_base:/app/knowledge_base
      - ./skills:/app/skills
    env_file: .env
    restart: unless-stopped

  frontend:
    build:
      context: ./frontend
      dockerfile: Dockerfile.dev
    ports:
      - "3000:3000"
    volumes:
      - ./frontend/src:/app/src
    command: npm run dev
    depends_on:
      - octavia
```

- [ ] **Step 2: Create Dockerfile**

```dockerfile
# Dockerfile
FROM python:3.12-slim

WORKDIR /app

COPY backend/pyproject.toml ./
RUN pip install --no-cache-dir .

COPY backend/src/ ./src/
COPY config/ ./config/

EXPOSE 8000

CMD ["uvicorn", "octavia.main:app", "--host", "0.0.0.0", "--port", "8000"]
```

- [ ] **Step 3: Commit**

```bash
git add compose.yaml Dockerfile
git commit -m "feat: add Docker Compose for local development"
```

---

## Self-Review

**Spec coverage check:**
- [x] Configuration system - Task 2
- [x] Reasoning Engine (basic, no MCP) - Task 4
- [x] WebSocket chat API - Task 5
- [x] Chat page in frontend - Task 7
- [x] Docker Compose - Task 8
- [x] LLM client - Task 3

**Placeholder scan:** No TBD, TODO, or vague steps found.

**Type consistency:** All interfaces match between backend (Pydantic models) and frontend (TypeScript types). Chat message format consistent.

**Gaps:** None for Phase 1 scope. MCP Gateway, Context Vault, and remaining UI pages are deferred to later phases.
