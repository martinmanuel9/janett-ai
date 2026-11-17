# Data model

What the SQLite store keeps. A capture holds the uploaded bytes, a pcap or a
CSV, with its protocol (DIS or IPv6), and its ground truth: the planted
faults of a demo capture, or the labels of a labeled CSV. It also keeps its
packet count and planted fault kinds, so a listing never parses the bytes. A run applies the approved rules to one capture
and stores one verdict per rule. Rules are versioned, and each version carries
critiques and cites requirements. A rule version moves from draft to reviewed
to approved, and an approved version can be retired, which ends the
lifecycle. Runs use only approved versions that aren't retired. A rule and a
requirement each belong to one protocol. A verdict's outcome is pass, fail,
not applicable, not evaluated, when every record in scope lacks a field the
rule reads, or error, when the rule couldn't be evaluated. A verdict counts
its not-evaluated records. A manual review holds a person's flags on one capture. An agent run uses one
skill version on one capture and records each step of its trace. Skills are
versioned with the same lifecycle as rules. The `meta` and `spec_pages` (FTS5) tables
stand apart and have no relationships. `spec_pages` holds two corpora: the DIS
standard and the IPv6 RFCs.

```mermaid
erDiagram
  requirements {
    text id PK
    int grp
    text title
    text drafting
    text protocol "dis, ipv6"
  }
  rules {
    text id PK
    int version PK
    text status "draft, reviewed, approved, retired"
    text author
    json body "holds protocol"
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
    text protocol "dis, ipv6"
    text format "pcap, csv"
    json labels
    int packets
    json fault_kinds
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
    text outcome "pass, fail, not_applicable, not_evaluated, error"
    int not_evaluated
  }
  explanations {
    int run_id PK
    text rule_id PK
    text text
  }

  skills {
    text name PK
    int version PK
    text status "draft, reviewed, approved, retired"
    text body
  }
  manual_reviews {
    int id PK
    int capture_id FK
    int seconds
    text submitted
  }
  manual_flags {
    int id PK
    int review_id FK
    text requirement
    json packets
    text note
  }
  agent_runs {
    int id PK
    int capture_id FK
    text skill_name FK
    int skill_version FK
    text requirement_id
    text model
    text status "running, done, failed, stopped"
    json findings
    real seconds
  }
  agent_steps {
    int run_id PK
    int step PK
    text kind "model, tool, error"
    json content
  }
  spec_pages {
    text page
    text corpus "dis, ipv6"
    text text
  }

  captures ||--o{ manual_reviews : "is reviewed by"
  manual_reviews ||--o{ manual_flags : "holds"
  captures ||--o{ agent_runs : "is analyzed by"
  skills ||--o{ agent_runs : "guides"
  agent_runs ||--o{ agent_steps : "records"
  rules ||--o{ critiques : "is critiqued by"
  captures ||--o{ runs : "is checked by"
  runs ||--o{ verdicts : "yields"
  runs ||--o{ explanations : "explains"
  rules ||--o{ verdicts : "judges"
  requirements }o--o{ rules : "cited by"
```
