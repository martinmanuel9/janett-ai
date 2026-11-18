# AI Enabler

The AI Enabler architecture from `requirements/architecture.png`. The
JANETT Module lists all six services, and janett-ai builds two of them. The
**Observer** checks what the module captured and the **Controller** plans
rules from that. **RAG Knowledge** feeds both **Monitoring** and **BAU**, and
**Policies** feeds both **Planning** and **Execution**. In a run, the Policy
check (the critic) reviews observations under **BAU**.

```mermaid
flowchart LR
  subgraph jm[JANETT Module]
    dms["Data Management Service (not built)"]
    dls["Data Logger Service (not built)"]
    cnpa[Communication Network Packet Analysis]
    ccs[Compliance Checker Services]
    eas["Event Alert Service (not built)"]
    ipts["Inter Protocol Transformation Service (not built)"]
  end
  subgraph obs[Observer]
    mon[Monitoring]
    rag[RAG Knowledge]
    bau["Behavioral Analysis Unit (BAU)<br/>Policy check"]
  end
  subgraph ctl[Controller]
    plan[Planning]
    pol[Policies]
    exe[Execution]
  end
  jm --> obs
  ctl --> jm
  obs <--> ctl
  rag --> mon
  rag --> bau
  pol --> plan
  pol --> exe
```
