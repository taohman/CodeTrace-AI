export interface ProjectStats {
  total_files?: number;
  total_symbols?: number;
  total_edges?: number;
  total_api_endpoints?: number;
  vector_entries?: number;
  languages?: Record<string, number>;
  layers?: Record<string, number>;
}

export interface TechStackSummary {
  primary_languages?: string[];
  frameworks?: string[];
}

export interface ProjectRecord {
  id: string;
  name: string;
  source_type: "local" | "zip" | "git";
  root_path: string;
  git_url?: string | null;
  last_indexed_commit?: string | null;
  live_git_commit?: string | null;
  has_unindexed_commits?: boolean;
  index_status: string;
  effective_status: string;
  tech_stack_summary: TechStackSummary;
  stats_json: ProjectStats;
  updated_at: string;
}

export interface TreeNode {
  name: string;
  path: string;
  type: "folder" | "file";
  language?: string;
  layer?: string;
  line_count?: number;
  children?: TreeNode[];
}

export interface FileSymbolItem {
  id?: string;
  symbol_id?: string;
  name: string;
  qualified_name: string;
  kind: string;
  relative_path?: string;
  layer?: string;
  start_line: number;
  end_line: number;
  signature: string;
  docstring?: string;
  score?: number;
}

export interface FileDetailResponse {
  relative_path: string;
  language: string;
  layer: string;
  line_count: number;
  content: string;
  symbols: FileSymbolItem[];
  api_endpoints: Array<{
    direction: string;
    http_method: string;
    raw_path: string;
    normalized_path: string;
    line_number: number;
  }>;
}

export interface PlanStep {
  id: string;
  title: string;
  target_layer?: string | null;
  status: "pending" | "in_progress" | "verified" | "unverified";
  notes?: string | null;
}

export interface ToolExecutionRecord {
  step_index: number;
  tool_name: string;
  arguments: Record<string, unknown>;
  summary: string;
  result_count: number;
  duration_ms: number;
}

export interface FlowNode {
  id: string;
  label: string;
  layer: "frontend" | "backend" | "database" | "shared" | "external";
  file_path: string;
  symbol_name: string;
  kind: string;
  start_line: number;
  end_line: number;
  description: string;
  verified: boolean;
}

export interface FlowEdge {
  source_id: string;
  target_id: string;
  label: string;
  relation_type: string;
  evidence_ref: string;
  verified: boolean;
}

export interface ExecutionFlowGraph {
  title: string;
  diagram_type: "sequenceDiagram" | "flowchart" | "architecture" | "dependency";
  nodes: FlowNode[];
  edges: FlowEdge[];
  mermaid_code: string;
  unverified_notes: string[];
}

export interface ChangeImpactItem {
  category: "MUST CHANGE" | "SHOULD CHECK" | "OPTIONAL" | "NEW FILE";
  file_path: string;
  symbol_name?: string | null;
  layer: string;
  start_line?: number | null;
  end_line?: number | null;
  reason: string;
  proposed_change: string;
  affected_dependencies: string[];
  evidence_ref?: string | null;
}

export interface ChangeImpactReport {
  requirement_summary: string;
  items: ChangeImpactItem[];
  recommended_tests: string[];
  risks_and_unverified: string[];
}

export interface SourceCitation {
  file_path: string;
  symbol_name?: string | null;
  start_line?: number | null;
  end_line?: number | null;
  evidence: string;
}

export interface AgentAnalysisResponse {
  conversation_id: string;
  message_id: string;
  intent:
    | "FLOW_TRACE"
    | "FEATURE_MODIFICATION"
    | "IMPACT_ANALYSIS"
    | "ARCHITECTURE_OVERVIEW"
    | "CONVERSATIONAL";
  reused_cached_flow: boolean;
  plan: PlanStep[];
  tool_calls: ToolExecutionRecord[];
  answer_markdown: string;
  citations: SourceCitation[];
  execution_flow?: ExecutionFlowGraph | null;
  change_impact?: ChangeImpactReport | null;
  llm_mode: string;
}

export interface LLMSettingsStatus {
  provider: string;
  gemini_configured: boolean;
  gemini_model: string;
  openai_configured: boolean;
  openai_base_url: string;
  openai_model: string;
}

export interface PreviewDiffResponse {
  file_path: string;
  is_new_file: boolean;
  diff_unified: string;
  explanation: string;
  llm_mode: string;
}

export interface ConversationSummary {
  id: string;
  project_id: string;
  title: string;
  created_at: string;
  updated_at: string;
}

export interface ConversationMessageRecord {
  id: string;
  conversation_id: string;
  role: "user" | "assistant";
  content: string;
  agent_trace_json?: AgentAnalysisResponse | Record<string, never>;
  created_at: string;
}

export interface ApiEndpointInsight {
  id: string;
  direction: "EXPOSED_BACKEND" | "CONSUMED_FRONTEND";
  http_method: string;
  raw_path: string;
  normalized_path: string;
  line_number: number;
  relative_path: string;
  layer: string;
  symbol_name?: string | null;
  is_bridged: boolean;
}

export interface HotspotSymbolInsight {
  qualified_name: string;
  kind: string;
  start_line: number;
  end_line: number;
  relative_path: string;
  layer: string;
  incoming_refs: number;
}

export interface GitCommitInsight {
  commit_hash: string;
  author: string;
  date: string;
  message: string;
  changed_files: string[];
}

export interface LayerBreakdownItem {
  layer: string;
  file_count: number;
  total_lines: number;
}

export interface LanguageBreakdownItem {
  language: string;
  file_count: number;
  total_lines: number;
}

export interface ProjectInsightsResponse {
  project_id: string;
  endpoints: ApiEndpointInsight[];
  hotspots: HotspotSymbolInsight[];
  recent_commits: GitCommitInsight[];
  layer_breakdown?: LayerBreakdownItem[];
  language_breakdown?: LanguageBreakdownItem[];
}

export interface GitChangedFileStat {
  path: string;
  insertions: number;
  deletions: number;
}

export interface GitHistoryCommit {
  sha: string;
  short_sha: string;
  message: string;
  author: string;
  authored_at: string;
  files_changed: number;
  insertions: number;
  deletions: number;
  changed_files: GitChangedFileStat[];
}

export interface GitHistoryResponse {
  is_git_repo: boolean;
  branch: string | null;
  commits: GitHistoryCommit[];
}

export interface GitDiffFileEntry {
  path: string;
  change_type: string;
  patch: string;
}

export interface GitCommitDiffResponse {
  sha: string;
  short_sha: string;
  message: string;
  author: string;
  authored_at: string;
  files: GitDiffFileEntry[];
}

export interface AuditFinding {
  id: string;
  severity: "CRITICAL" | "WARNING" | "INFO";
  category: string;
  title: string;
  description: string;
  file_path: string;
  line_number: number;
}

export interface ProjectAuditResponse {
  project_id: string;
  health_score: number;
  summary: {
    critical: number;
    warning: number;
    info: number;
    total_files_scanned: number;
  };
  findings: AuditFinding[];
}

export interface GeneratedDocsResponse {
  project_id: string;
  filename: string;
  markdown: string;
  llm_mode: string;
}

export interface GitStatusChange {
  path: string;
  status: string;
}

export interface GitStatusResponse {
  is_git_repo: boolean;
  changes: GitStatusChange[];
}

export interface GitCommitResult {
  sha: string;
  short_sha: string;
  message: string;
  committed_files: string[];
}

export interface GeneratedTestResponse {
  file_path: string;
  test_filename: string;
  language: string;
  test_code: string;
  llm_mode: string;
}
