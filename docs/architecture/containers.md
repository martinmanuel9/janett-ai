# Containers

What runs in Docker Compose. One image runs as two services. The UI holds no
logic and calls only the API. The API owns the SQLite volume, the built-in
skills, and the agent loop, which runs in a background thread and calls the
model.

```mermaid
flowchart LR
  user([Browser])
  subgraph compose[Docker Compose host]
    ui[ui service<br/>Dash]
    api[api service<br/>FastAPI + janett_ai.core]
    agent[Agent loop<br/>background thread]
    db[(SQLite + FTS5<br/>data volume)]
    skills[(Built-in skills<br/>in the image)]
    stds[(Standards<br/>read-only volume)]
  end
  ollama[Ollama on the host]
  claude[Claude API, optional]

  user -->|HTTP| ui
  ui -->|HTTP + API key| api
  api -->|starts| agent
  api -->|SQL| db
  agent -->|trace, drafts| db
  api -->|reads| skills
  api -->|reads| stds
  agent -->|HTTP| ollama
  agent -->|HTTPS| claude
```
