# System context

Janett AI as one system, the people who use it, and the outside services it
calls. Analysts review captures by hand or run the agent, and a reviewer
approves rules and skills. The default model runs on local Ollama, so no data
leaves the host; Claude is optional. The licensed DIS standards are mounted
read-only and are optional.

```mermaid
flowchart LR
  analyst([Analyst])
  reviewer([Rule and skill reviewer])
  janett[Janett AI<br/>DIS conformance workbench]
  ollama["Local Ollama<br/>ornith-1.5, default"]
  claude["Claude API<br/>optional, needs a key"]
  stds[(Licensed DIS standards<br/>read-only mount)]
  janettTool[JANETT coverage manifest]

  analyst -->|pcap, manual flags| janett
  reviewer -->|approves rules and skills| janett
  janett --> ollama
  janett --> claude
  stds --> janett
  janettTool --> janett
```
