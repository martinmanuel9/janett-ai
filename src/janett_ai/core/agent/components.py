"""The AI Enabler components, and which one each kind of agent step belongs to."""

COMPONENTS: tuple[str, ...] = ("monitoring", "rag", "bau", "planning", "policies", "execution")

COMPONENT_LABELS: dict[str, str] = {
    "monitoring": "Monitoring",
    "rag": "RAG Knowledge",
    "bau": "Behavioral Analysis Unit (BAU)",
    "planning": "Planning",
    "policies": "Policies",
    "execution": "Execution",
}

_TOOL_COMPONENTS = {
    "list_requirements": "monitoring",
    "capture_summary": "monitoring",
    "query_packets": "monitoring",
    "list_packets": "monitoring",
    "get_packet": "monitoring",
    "field_stats": "monitoring",
    "search_spec": "rag",
    "search_requirements": "rag",
    "propose_rule": "planning",
    "trial_run": "execution",
    "finish": "execution",
}

_KIND_COMPONENTS = {"policy_check": "policies", "observation": "bau", "evidence": "rag", "expectation": "bau"}


def component_for(kind: str, content: dict, role: str) -> str:
    """Returns the component of a step from its kind and content; `role` is accepted for callers that have it.

    Tool steps go by the tool's name. Steps of a kind that no rule names, and transition steps without a known
    `component`, belong to Planning.
    """
    if not isinstance(content, dict):
        content = {}  # a malformed stored row must not abort the startup backfill
    if kind == "tool":
        name = content.get("name")
        return _TOOL_COMPONENTS.get(name, "planning") if isinstance(name, str) else "planning"
    if kind in ("component_start", "component_end", "component_error"):
        component = content.get("component")
        return component if isinstance(component, str) and component in COMPONENTS else "planning"
    return _KIND_COMPONENTS.get(kind, "planning")
