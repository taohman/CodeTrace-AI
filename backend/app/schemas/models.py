from typing import Any, Dict, List, Literal, Optional
from pydantic import BaseModel, Field


class SourceCitation(BaseModel):
    file_path: str
    symbol_name: Optional[str] = None
    start_line: Optional[int] = None
    end_line: Optional[int] = None
    evidence: str = ""


class PlanStep(BaseModel):
    id: str
    title: str
    target_layer: Optional[str] = None
    status: Literal["pending", "in_progress", "verified", "unverified"] = "pending"
    notes: Optional[str] = None


class ToolExecutionRecord(BaseModel):
    step_index: int
    tool_name: str
    arguments: Dict[str, Any]
    summary: str
    result_count: int = 0
    duration_ms: float = 0.0


class FlowNode(BaseModel):
    id: str
    label: str
    layer: Literal["frontend", "backend", "database", "shared", "external"]
    file_path: str
    symbol_name: str
    kind: str = "function"
    start_line: int = 1
    end_line: int = 1
    description: str = ""
    verified: bool = True


class FlowEdge(BaseModel):
    source_id: str
    target_id: str
    label: str
    relation_type: str = "CALLS"
    evidence_ref: str = ""
    verified: bool = True


class ExecutionFlowGraph(BaseModel):
    title: str
    diagram_type: Literal["sequenceDiagram", "flowchart", "architecture", "dependency"] = "sequenceDiagram"
    nodes: List[FlowNode] = Field(default_factory=list)
    edges: List[FlowEdge] = Field(default_factory=list)
    mermaid_code: str = ""
    unverified_notes: List[str] = Field(default_factory=list)


class ChangeImpactItem(BaseModel):
    category: Literal["MUST CHANGE", "SHOULD CHECK", "OPTIONAL", "NEW FILE"]
    file_path: str
    symbol_name: Optional[str] = None
    layer: str = "backend"
    start_line: Optional[int] = None
    end_line: Optional[int] = None
    reason: str
    proposed_change: str
    affected_dependencies: List[str] = Field(default_factory=list)
    evidence_ref: Optional[str] = None


class ChangeImpactReport(BaseModel):
    requirement_summary: str
    items: List[ChangeImpactItem] = Field(default_factory=list)
    recommended_tests: List[str] = Field(default_factory=list)
    risks_and_unverified: List[str] = Field(default_factory=list)


class AgentAnalysisResponse(BaseModel):
    conversation_id: str
    message_id: str
    intent: Literal[
        "FLOW_TRACE",
        "FEATURE_MODIFICATION",
        "IMPACT_ANALYSIS",
        "ARCHITECTURE_OVERVIEW",
        "CONVERSATIONAL",
    ]
    reused_cached_flow: bool = False
    plan: List[PlanStep] = Field(default_factory=list)
    tool_calls: List[ToolExecutionRecord] = Field(default_factory=list)
    answer_markdown: str
    citations: List[SourceCitation] = Field(default_factory=list)
    execution_flow: Optional[ExecutionFlowGraph] = None
    change_impact: Optional[ChangeImpactReport] = None
    llm_mode: str = "graph_assisted"


class ProjectCreateLocalRequest(BaseModel):
    name: str
    local_path: str


class ProjectCreateGitRequest(BaseModel):
    name: Optional[str] = None
    git_url: str
    branch: Optional[str] = None


class ChatQueryRequest(BaseModel):
    project_id: str
    query: str
    conversation_id: Optional[str] = None


class PreviewDiffRequest(BaseModel):
    file_path: str
    symbol_name: Optional[str] = None
    start_line: Optional[int] = None
    end_line: Optional[int] = None
    requirement: str
    proposed_change: str


class PreviewDiffResponse(BaseModel):
    file_path: str
    is_new_file: bool = False
    diff_unified: str
    explanation: str
    llm_mode: str = "graph_deterministic"
