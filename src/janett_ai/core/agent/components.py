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

_KIND_COMPONENTS = {"policy_check": "policies", "observation": "bau"}


def component_for(kind: str, content: dict, role: str) -> str:
    """Returns the component of a step from its kind and content; `role` is accepted for callers that have it.

    Tool steps go by the tool's name. Steps of a kind that no rule names belong to Planning.
    """
    if kind == "tool":
        return _TOOL_COMPONENTS.get(content.get("name", ""), "planning")
    if kind in ("component_start", "component_end", "component_error"):
        return content["component"]
    return _KIND_COMPONENTS.get(kind, "planning")
