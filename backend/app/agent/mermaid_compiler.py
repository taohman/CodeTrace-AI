import re
from pathlib import Path
from typing import Dict, List

from app.schemas.models import ExecutionFlowGraph, FlowEdge, FlowNode

LAYER_ORDER = {
    "frontend": 0,
    "backend": 1,
    "database": 2,
    "shared": 3,
    "external": 4,
}


def _sanitize_label(text: str) -> str:
    """Removes characters that could break Mermaid node or message syntax while preserving readability."""
    cleaned = text.replace('"', "'").replace("\n", " ").replace("<", "(").replace(">", ")")
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    return cleaned[:90]


def _safe_mermaid_id(index: int) -> str:
    return f"N{index}"


def compile_mermaid_diagram(flow: ExecutionFlowGraph) -> str:
    """Compiles a verified ExecutionFlowGraph into syntax-safe Mermaid code."""
    if not flow.nodes:
        return 'flowchart TD\n    Empty["No verified code symbols matched this query in the codebase"]'

    if flow.diagram_type == "sequenceDiagram":
        return _compile_sequence(flow.nodes, flow.edges)
    if flow.diagram_type == "architecture":
        return _compile_architecture_flowchart(flow.nodes, flow.edges, direction="LR")
    if flow.diagram_type == "dependency":
        return _compile_dependency_graph(flow.nodes, flow.edges)
    return _compile_architecture_flowchart(flow.nodes, flow.edges, direction="TD")


def _compile_sequence(nodes: List[FlowNode], edges: List[FlowEdge]) -> str:
    sorted_nodes = sorted(
        nodes,
        key=lambda n: (LAYER_ORDER.get(n.layer, 9), n.file_path, n.start_line),
    )
    id_map: Dict[str, str] = {}
    lines: List[str] = ["sequenceDiagram", "    autonumber"]

    for idx, node in enumerate(sorted_nodes, 1):
        alias = _safe_mermaid_id(idx)
        id_map[node.id] = alias
        short_file = Path(node.file_path).name
        actor_title = _sanitize_label(f"[{node.layer.upper()}] {node.symbol_name} ({short_file})")
        lines.append(f'    participant {alias} as "{actor_title}"')

    if not edges:
        for i in range(len(sorted_nodes) - 1):
            a1 = id_map[sorted_nodes[i].id]
            a2 = id_map[sorted_nodes[i + 1].id]
            lines.append(f"    {a1}->>{a2}: Invoke")
        return "\n".join(lines)

    forward_pairs: List[tuple[str, str, str]] = []
    for edge in edges:
        src = id_map.get(edge.source_id)
        tgt = id_map.get(edge.target_id)
        if not src or not tgt or src == tgt:
            continue
        msg = _sanitize_label(edge.label or edge.relation_type)
        arrow = "->>" if edge.verified else "--x"
        lines.append(f"    {src}{arrow}{tgt}: {msg}")
        forward_pairs.append((src, tgt, edge.relation_type))

    # Emit concise reverse response return path across major boundaries
    if forward_pairs:
        last_src, last_tgt, _ = forward_pairs[-1]
        lines.append(f"    {last_tgt}-->>{last_src}: Query result / entity data")
        first_src, first_tgt, _ = forward_pairs[0]
        if first_src != last_src:
            lines.append(f"    {first_tgt}-->>{first_src}: HTTP JSON Response / UI State Update")

    return "\n".join(lines)


def _compile_architecture_flowchart(
    nodes: List[FlowNode],
    edges: List[FlowEdge],
    direction: str = "LR",
) -> str:
    id_map: Dict[str, str] = {}
    by_layer: Dict[str, List[FlowNode]] = {
        "frontend": [],
        "backend": [],
        "database": [],
        "shared": [],
        "external": [],
    }
    for idx, node in enumerate(nodes, 1):
        id_map[node.id] = _safe_mermaid_id(idx)
        by_layer.setdefault(node.layer, []).append(node)

    lines: List[str] = [f"flowchart {direction}"]
    layer_titles = {
        "frontend": "Frontend UI & API Services",
        "backend": "Backend Routes, Controllers & Domain Services",
        "database": "Database ORM Models & Schema",
        "shared": "Shared & Config Modules",
        "external": "External / Unverified Services",
    }

    for layer_key in ("frontend", "backend", "database", "shared", "external"):
        lnodes = by_layer.get(layer_key, [])
        if not lnodes:
            continue
        sg_id = f"SG_{layer_key.capitalize()}"
        lines.append(f'    subgraph {sg_id}["{layer_titles[layer_key]}"]')
        for n in lnodes:
            nid = id_map[n.id]
            short_file = Path(n.file_path).name
            lbl = _sanitize_label(f"{n.symbol_name} ({short_file}:L{n.start_line})")
            lines.append(f'        {nid}["{lbl}"]')
        lines.append("    end")

    for edge in edges:
        src = id_map.get(edge.source_id)
        tgt = id_map.get(edge.target_id)
        if not src or not tgt or src == tgt:
            continue
        elbl = _sanitize_label(edge.label or edge.relation_type)
        conn = "-->" if edge.verified else "-.->"
        lines.append(f'    {src} {conn}|"{elbl}"| {tgt}')

    return "\n".join(lines)


def _compile_dependency_graph(nodes: List[FlowNode], edges: List[FlowEdge]) -> str:
    id_map: Dict[str, str] = {}
    lines: List[str] = ["flowchart LR"]

    for idx, node in enumerate(nodes, 1):
        nid = _safe_mermaid_id(idx)
        id_map[node.id] = nid
        short_file = Path(node.file_path).name
        lbl = _sanitize_label(f"[{node.layer.upper()}] {node.symbol_name} ({short_file}:L{node.start_line})")
        lines.append(f'    {nid}["{lbl}"]')

    for edge in edges:
        src = id_map.get(edge.source_id)
        tgt = id_map.get(edge.target_id)
        if not src or not tgt or src == tgt:
            continue
        elbl = _sanitize_label(edge.label or edge.relation_type)
        lines.append(f'    {src} -->|"{elbl}"| {tgt}')

    if nodes:
        focal = id_map[nodes[0].id]
        lines.append(f"    style {focal} fill:#dc2626,stroke:#991b1b,color:#ffffff")

    return "\n".join(lines)
