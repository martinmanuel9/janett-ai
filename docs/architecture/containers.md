# Containers

What runs in Docker Compose. One image runs as two services. The UI holds no
logic and calls only the API. The API owns the SQLite volume and all calls to
the LLM provider.

```mermaid
flowchart LR
  user([Browser])
  subgraph compose[Docker Compose host]
    ui[ui service<br/>Dash]
    api[api service<br/>FastAPI + janett_ai.core]
    db[(SQLite + sqlite-vec<br/>data volume)]
    stds[(Standards<br/>read-only volume)]
  end
  llm[LLM provider]

  user -->|HTTP| ui
  ui -->|HTTP + API key| api
  api -->|SQL| db
  api -->|reads| stds
  api -->|HTTPS| llm
```
