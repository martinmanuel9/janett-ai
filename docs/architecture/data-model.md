# Data model

What the SQLite store keeps. A capture holds the pcap bytes and, for demo
captures, the planted faults. A run applies the approved rules to one capture
and stores one verdict per rule. Rules are versioned, and each version carries
critiques and cites requirements. The `meta` and `spec_pages` (FTS5) tables
stand apart and have no relationships.

```mermaid
erDiagram
  requirements {
    text id PK
    int grp
    text title
    text drafting
  }
  rules {
    text id PK
    int version PK
    text status
    text author
    json body
  }
  critiques {
    int id PK
    text rule_id FK
    int rule_version FK
    text verdict
    json remarks
  }
  captures {
    int id PK
    text name
    blob pcap
    json planted
  }
  runs {
    int id PK
    int capture_id FK
    text created
  }
  verdicts {
    int id PK
    int run_id FK
    text rule_id
    int rule_version
    text outcome
  }
  explanations {
    int run_id PK
    text rule_id PK
    text text
  }

  rules ||--o{ critiques : "is critiqued by"
  captures ||--o{ runs : "is checked by"
  runs ||--o{ verdicts : "yields"
  runs ||--o{ explanations : "explains"
  rules ||--o{ verdicts : "judges"
  requirements }o--o{ rules : "cited by"
```
