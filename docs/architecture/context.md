# System context

Janett AI as one system, the people who use it, and the outside services it
calls. Analysts upload DIS captures and approve rules. The LLM provider is
configurable; the licensed DIS standards are mounted read-only and are optional.

```mermaid
flowchart LR
  analyst([Analyst])
  reviewer([Rule reviewer])
  janett[Janett AI<br/>DIS conformance workbench]
  llm["LLM provider<br/>Claude default, OpenAI or Ollama"]
  stds[(Licensed DIS standards<br/>read-only mount)]
  janettTool[JANETT coverage manifest]

  analyst -->|pcap upload| janett
  reviewer -->|approves rules| janett
  janett --> llm
  stds --> janett
  janettTool --> janett
```
