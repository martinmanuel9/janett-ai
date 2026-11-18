# Containers

What runs in Docker Compose. One image runs as two services, beside a third, `db`, that runs Postgres 17 with pgvector. The image build
has a Node stage that builds the `janett_ui` Magic UI components and the
Tailwind CSS from `frontend/`; the Python stage copies that output in, so the
running containers have no Node. The UI holds no logic and calls only the
API. The database publishes no port and keeps its data on its own volume. The API
applies its migrations at startup, after `db` passes its health check. An optional
Studio profile adds Supabase Studio, which listens on `127.0.0.1`. The API owns the database, the built-in skills, the IPv6 RFC texts, and
the agent loop, which runs in a background thread and calls the model. The API also asks Ollama for
embeddings, so spec search can match meaning as well as words. The DIS
standard is a PDF on a read-only volume; the RFCs ship in the image.

```mermaid
flowchart LR
  user([Browser])
  build[[Image build<br/>Node stage: npm build of frontend/]]
  subgraph compose[Docker Compose host]
    ui[ui service<br/>Dash + janett_ui components]
    api[api service<br/>FastAPI + janett_ai.core]
    agent[Agent loop<br/>background thread]
    db[(db service<br/>Postgres 17 + pgvector<br/>janett-db volume)]
    studio[Supabase Studio<br/>optional profile, 127.0.0.1]
    skills[(Built-in skills<br/>in the image)]
    rfcs[(IPv6 RFCs 8200 + 4291<br/>in the image)]
    stds[(DIS standard PDF<br/>read-only volume)]
  end
  ollama[Ollama on the host]
  claude[Claude API, optional]

  build -.->|assets| ui
  user -->|HTTP| ui
  ui -->|HTTP + API key| api
  api -->|starts| agent
  api -->|SQL, migrations| db
  agent -->|trace, drafts| db
  studio -.->|browses| db
  api -->|reads| skills
  api -->|reads| stds
  api -->|indexes| rfcs
  agent -->|chat| ollama
  api -->|embeddings| ollama
  agent -->|chat| claude
```
