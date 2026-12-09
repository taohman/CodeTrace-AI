"use client";

import React, { useCallback, useEffect, useState } from "react";
import {
  Activity,
  Bot,
  CheckCircle2,
  ChevronDown,
  ChevronRight,
  CircleDot,
  Cpu,
  Database,
  Download,
  FolderPlus,
  GitCommit,
  History,
  LayoutGrid,
  Loader2,
  PlusCircle,
  RefreshCw,
  Search,
  Send,
  Settings,
  Sparkles,
  Trash2,
  Wrench,
  XCircle,
} from "lucide-react";
import {
  deleteConversation,
  deleteProject,
  fetchConversationDetail,
  fetchLLMSettings,
  fetchProjectConversations,
  fetchProjectFile,
  fetchProjectInsights,
  fetchProjects,
  fetchProjectTree,
  importSampleProject,
  reindexProject,
  streamAgentQuery,
} from "@/lib/api";
import {
  AgentAnalysisResponse,
  ChangeImpactReport,
  ConversationSummary,
  ExecutionFlowGraph,
  FileDetailResponse,
  LLMSettingsStatus,
  PlanStep,
  ProjectInsightsResponse,
  ProjectRecord,
  ToolExecutionRecord,
  TreeNode,
} from "@/types/agent";
import { CodeExplorerPane } from "@/components/CodeExplorerPane";
import { CommandPalette } from "@/components/CommandPalette";
import { InspectorTab, VisualInspectorPane } from "@/components/VisualInspectorPane";
import { MarkdownRenderer } from "@/components/MarkdownRenderer";
import { ImportProjectModal, LLMSettingsModal } from "@/components/ProjectModals";

interface ChatTurn {
  id: string;
  query: string;
  response?: AgentAnalysisResponse;
  streamingAnswer?: string;
  livePlan: PlanStep[];
  liveTools: ToolExecutionRecord[];
  liveStatus?: string;
  isStreaming: boolean;
  error?: string;
}

const USE_CASE_PRESETS = [
  {
    badge: "Use Case 1 · Flow",
    prompt: "Luồng đăng nhập của hệ thống đang hoạt động như thế nào?",
  },
  {
    badge: "Use Case 2 · Modify",
    prompt:
      "Tôi muốn bổ sung chức năng khóa tài khoản sau 5 lần đăng nhập sai. Tôi cần chỉnh sửa những file nào?",
  },
  {
    badge: "Use Case 3 · Data Trace",
    prompt:
      "Dữ liệu thông tin người dùng được lấy từ Database và hiển thị trên giao diện như thế nào?",
  },
  {
    badge: "Use Case 4 · Impact",
    prompt: "Nếu thay đổi UserService thì những module nào có thể bị ảnh hưởng?",
  },
  {
    badge: "Order Flow",
    prompt: "Tôi muốn tìm hiểu luồng tạo đơn hàng trong hệ thống.",
  },
];

export default function WorkspacePage() {
  const [projects, setProjects] = useState<ProjectRecord[]>([]);
  const [activeProject, setActiveProject] = useState<ProjectRecord | null>(null);
  const [showDashboardDrawer, setShowDashboardDrawer] = useState<boolean>(false);
  const [showImportModal, setShowImportModal] = useState<boolean>(false);
  const [showSettingsModal, setShowSettingsModal] = useState<boolean>(false);
  const [showCommandPalette, setShowCommandPalette] = useState<boolean>(false);
  const [llmStatus, setLlmStatus] = useState<LLMSettingsStatus | null>(null);

  const [tree, setTree] = useState<TreeNode[]>([]);
  const [insights, setInsights] = useState<ProjectInsightsResponse | null>(null);
  const [activeFile, setActiveFile] = useState<FileDetailResponse | null>(null);
  const [highlightRange, setHighlightRange] = useState<{ start: number; end: number } | null>(null);

  const [inspectorTab, setInspectorTab] = useState<InspectorTab>("flow");
  const [activeFlow, setActiveFlow] = useState<ExecutionFlowGraph | null>(null);
  const [activeImpact, setActiveImpact] = useState<ChangeImpactReport | null>(null);

  const [conversationId, setConversationId] = useState<string | null>(null);
  const [conversations, setConversations] = useState<ConversationSummary[]>([]);
  const [showHistoryDrawer, setShowHistoryDrawer] = useState<boolean>(false);
  const [turns, setTurns] = useState<ChatTurn[]>([]);
  const [expandedToolsMap, setExpandedToolsMap] = useState<Record<string, boolean>>({});
  const [queryInput, setQueryInput] = useState<string>("");
  const [isBusy, setIsBusy] = useState<boolean>(false);
  const [reindexing, setReindexing] = useState<boolean>(false);
  const [bootstrapping, setBootstrapping] = useState<boolean>(true);

  const restoreConversationMessages = useCallback(
    async (convId: string) => {
      try {
        const detail = await fetchConversationDetail(convId);
        const restoredTurns: ChatTurn[] = [];
        let latestFlow: ExecutionFlowGraph | null = null;
        let latestImpact: ChangeImpactReport | null = null;

        for (const msg of detail.messages) {
          if (msg.role === "user") {
            restoredTurns.push({
              id: msg.id,
              query: msg.content,
              livePlan: [],
              liveTools: [],
              isStreaming: false,
            });
          } else if (msg.role === "assistant" && restoredTurns.length > 0) {
            const lastTurn = restoredTurns[restoredTurns.length - 1];
            const trace =
              msg.agent_trace_json && "intent" in msg.agent_trace_json
                ? (msg.agent_trace_json as AgentAnalysisResponse)
                : undefined;
            lastTurn.response = trace || {
              conversation_id: convId,
              message_id: msg.id,
              intent: "FLOW_TRACE",
              reused_cached_flow: false,
              plan: [],
              tool_calls: [],
              answer_markdown: msg.content,
              citations: [],
              llm_mode: "restored",
            };
            lastTurn.livePlan = lastTurn.response.plan || [];
            lastTurn.liveTools = lastTurn.response.tool_calls || [];
            if (lastTurn.response.execution_flow) {
              latestFlow = lastTurn.response.execution_flow;
            }
            if (lastTurn.response.change_impact) {
              latestImpact = lastTurn.response.change_impact;
            }
          }
        }

        setConversationId(convId);
        setTurns(restoredTurns);
        setActiveFlow(latestFlow);
        setActiveImpact(latestImpact);
        setInspectorTab(latestImpact ? "impact" : "flow");
        setShowHistoryDrawer(false);
      } catch {
        // Ignore missing conversation
      }
    },
    []
  );

  const selectProject = useCallback(
    async (proj: ProjectRecord, autoRestoreSession = true) => {
      setActiveProject(proj);
      if (typeof window !== "undefined") {
        window.localStorage.setItem("codetrace_active_project_id", proj.id);
      }
      setConversationId(null);
      setTurns([]);
      setActiveFlow(null);
      setActiveImpact(null);
      setActiveFile(null);
      setShowHistoryDrawer(false);
      try {
        const [treeData, convList, insightsData] = await Promise.all([
          fetchProjectTree(proj.id),
          fetchProjectConversations(proj.id).catch(() => []),
          fetchProjectInsights(proj.id).catch(() => null),
        ]);
        setTree(treeData.tree);
        setConversations(convList);
        setInsights(insightsData);

        if (autoRestoreSession && typeof window !== "undefined" && convList.length > 0) {
          const savedConvId = window.localStorage.getItem(`codetrace_active_conv_${proj.id}`);
          const targetConv = convList.find((c) => c.id === savedConvId) || (savedConvId === "__new__" ? null : convList[0]);
          if (targetConv) {
            await restoreConversationMessages(targetConv.id);
          }
        }
      } catch {
        setTree([]);
        setConversations([]);
      }
    },
    [restoreConversationMessages]
  );

  useEffect(() => {
    async function init() {
      try {
        const [projList, llmCfg] = await Promise.all([
          fetchProjects(),
          fetchLLMSettings().catch(() => null),
        ]);
        setProjects(projList);
        setLlmStatus(llmCfg);
        if (projList.length > 0) {
          const savedProjId =
            typeof window !== "undefined"
              ? window.localStorage.getItem("codetrace_active_project_id")
              : null;
          const initialProj = projList.find((p) => p.id === savedProjId) || projList[0];
          await selectProject(initialProj, true);
        }
      } finally {
        setBootstrapping(false);
      }
    }
    init();
  }, [selectProject]);

  useEffect(() => {
    function onKeyDown(e: KeyboardEvent) {
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "k") {
        e.preventDefault();
        setShowCommandPalette((o) => !o);
      } else if (e.key === "Escape") {
        setShowCommandPalette(false);
      }
    }
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, []);

  async function handleQuickLoadSample() {
    setBootstrapping(true);
    try {
      const proj = await importSampleProject();
      const updated = await fetchProjects();
      setProjects(updated);
      await selectProject(proj);
    } finally {
      setBootstrapping(false);
    }
  }

  async function handleOpenFile(filePath: string, startLine?: number, endLine?: number) {
    if (!activeProject) return;
    try {
      const detail = await fetchProjectFile(activeProject.id, filePath);
      setActiveFile(detail);
      setHighlightRange(
        startLine ? { start: startLine, end: endLine || startLine } : null
      );
      setInspectorTab("code");
    } catch {
      // File may be a proposed new migration file that does not exist yet
    }
  }

  async function handleReindex() {
    if (!activeProject || reindexing) return;
    setReindexing(true);
    try {
      const updatedProj = await reindexProject(activeProject.id);
      const list = await fetchProjects();
      setProjects(list);
      setActiveProject(updatedProj);
      const [treeData, insightsData] = await Promise.all([
        fetchProjectTree(updatedProj.id),
        fetchProjectInsights(updatedProj.id).catch(() => null),
      ]);
      setTree(treeData.tree);
      setInsights(insightsData);
    } finally {
      setReindexing(false);
    }
  }

  async function handleDeleteProject(projId: string) {
    await deleteProject(projId);
    const list = await fetchProjects();
    setProjects(list);
    if (activeProject?.id === projId) {
      if (list.length > 0) {
        await selectProject(list[0]);
      } else {
        setActiveProject(null);
        setTree([]);
      }
    }
  }

  async function handleLoadConversation(convId: string) {
    if (!activeProject) return;
    if (typeof window !== "undefined") {
      window.localStorage.setItem(`codetrace_active_conv_${activeProject.id}`, convId);
    }
    await restoreConversationMessages(convId);
  }

  async function handleDeleteConversation(convId: string) {
    if (!activeProject) return;
    await deleteConversation(convId);
    const convList = await fetchProjectConversations(activeProject.id).catch(() => []);
    setConversations(convList);
    if (conversationId === convId) {
      setConversationId(null);
      setTurns([]);
    }
  }

  async function handleRunQuery(customPrompt?: string) {
    const q = (customPrompt ?? queryInput).trim();
    if (!q || !activeProject || isBusy) return;
    if (!customPrompt) setQueryInput("");

    const turnId = `turn_${Date.now()}`;
    const newTurn: ChatTurn = {
      id: turnId,
      query: q,
      streamingAnswer: "",
      livePlan: [],
      liveTools: [],
      liveStatus: "Analyzing intent & querying Codebase Knowledge Index...",
      isStreaming: true,
    };
    setTurns((prev) => [...prev, newTurn]);
    setIsBusy(true);

    try {
      await streamAgentQuery(
        {
          project_id: activeProject.id,
          query: q,
          conversation_id: conversationId,
        },
        {
          onStatus: (_stage, message) => {
            setTurns((prev) =>
              prev.map((t) => (t.id === turnId ? { ...t, liveStatus: message } : t))
            );
          },
          onPlan: (plan) => {
            setTurns((prev) =>
              prev.map((t) => (t.id === turnId ? { ...t, livePlan: plan } : t))
            );
          },
          onToolCall: (toolCall) => {
            setTurns((prev) =>
              prev.map((t) =>
                t.id === turnId ? { ...t, liveTools: [...t.liveTools, toolCall] } : t
              )
            );
          },
          onToken: (delta) => {
            setTurns((prev) =>
              prev.map((t) =>
                t.id === turnId
                  ? {
                      ...t,
                      streamingAnswer: (t.streamingAnswer || "") + delta,
                      liveStatus: "Đang viết phân tích trực tiếp...",
                    }
                  : t
              )
            );
          },
          onComplete: (response) => {
            setConversationId(response.conversation_id);
            if (typeof window !== "undefined") {
              window.localStorage.setItem(
                `codetrace_active_conv_${activeProject.id}`,
                response.conversation_id
              );
            }
            fetchProjectConversations(activeProject.id)
              .then((list) => setConversations(list))
              .catch(() => {});
            setTurns((prev) =>
              prev.map((t) =>
                t.id === turnId
                  ? {
                      ...t,
                      response,
                      livePlan: response.plan,
                      liveTools: response.tool_calls,
                      isStreaming: false,
                    }
                  : t
              )
            );
            if (response.execution_flow) {
              setActiveFlow(response.execution_flow);
            }
            if (response.change_impact) {
              setActiveImpact(response.change_impact);
            }
            if (
              response.intent === "FEATURE_MODIFICATION" ||
              response.intent === "IMPACT_ANALYSIS"
            ) {
              setInspectorTab("impact");
            } else {
              setInspectorTab("flow");
            }
          },
          onError: (err) => {
            setTurns((prev) =>
              prev.map((t) =>
                t.id === turnId ? { ...t, isStreaming: false, error: err } : t
              )
            );
          },
        }
      );
    } catch (err: unknown) {
      setTurns((prev) =>
        prev.map((t) =>
          t.id === turnId
            ? {
                ...t,
                isStreaming: false,
                error: err instanceof Error ? err.message : "Failed to connect to backend API",
              }
            : t
        )
      );
    } finally {
      setIsBusy(false);
    }
  }

  function handleExportMarkdown(turn: ChatTurn) {
    if (!turn.response) return;
    const parts: string[] = [
      `# CodeTrace AI — Architectural & Impact Report`,
      `**Project:** ${activeProject?.name || "Unknown"}`,
      `**Intent:** \`${turn.response.intent}\` | **Engine:** \`${turn.response.llm_mode}\``,
      `**Question:** ${turn.query}`,
      "",
      "## Analysis",
      turn.response.answer_markdown,
    ];
    if (turn.response.execution_flow?.mermaid_code) {
      parts.push(
        "",
        "## Execution & Architecture Diagram",
        "```mermaid",
        turn.response.execution_flow.mermaid_code,
        "```"
      );
    }
    if (turn.response.change_impact?.items.length) {
      parts.push("", "## Change Impact Matrix");
      for (const it of turn.response.change_impact.items) {
        const ln = it.start_line ? `:L${it.start_line}` : "";
        parts.push(`- **[${it.category}]** \`${it.file_path}${ln}\` — ${it.reason}`);
      }
    }
    const blob = new Blob([parts.join("\n")], { type: "text/markdown;charset=utf-8" });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = `codetrace-report-${Date.now()}.md`;
    a.click();
    URL.revokeObjectURL(url);
  }

  return (
    <div className="flex flex-col h-screen bg-[radial-gradient(ellipse_at_top,_var(--tw-gradient-stops))] from-indigo-950/25 via-slate-950 to-slate-950 text-slate-100">
      {/* TOP NAVIGATION & PROJECT STATUS BAR */}
      <header className="h-14 px-4 py-2.5 border-b border-slate-800/80 bg-slate-950/80 backdrop-blur-md flex items-center justify-between gap-3 shrink-0">
        <div className="flex items-center gap-3 min-w-0">
          <div className="flex items-center gap-2.5">
            <div className="w-8 h-8 rounded-xl bg-gradient-to-br from-indigo-500 to-violet-600 flex items-center justify-center shadow-lg shadow-indigo-500/25 ring-1 ring-white/10">
              <Cpu className="w-4 h-4 text-white" />
            </div>
            <div>
              <h1 className="text-sm font-bold tracking-tight bg-gradient-to-r from-white to-slate-300 bg-clip-text text-transparent leading-none">
                CodeTrace AI
              </h1>
              <p className="text-[10px] text-slate-400 mt-0.5">
                AST Graph · Flow Tracer · Impact Engine
              </p>
            </div>
          </div>

          <div className="h-5 w-px bg-slate-800 mx-1" />

          <button
            type="button"
            onClick={() => setShowDashboardDrawer((s) => !s)}
            className="flex items-center gap-2 px-3 py-1.5 rounded-lg bg-slate-900 hover:bg-slate-800 border border-slate-800 text-xs transition-colors"
          >
            <LayoutGrid className="w-3.5 h-3.5 text-indigo-400" />
            <span className="font-medium truncate max-w-[220px]">
              {activeProject ? activeProject.name : "Project Dashboard"}
            </span>
            <ChevronDown className="w-3.5 h-3.5 text-slate-400" />
          </button>

          {activeProject && (
            <div className="hidden lg:flex items-center gap-2 text-[11px]">
              <span
                className={`px-2 py-0.5 rounded-full border font-medium ${
                  activeProject.effective_status === "ready"
                    ? "bg-emerald-500/10 text-emerald-300 border-emerald-500/30"
                    : "bg-amber-500/10 text-amber-300 border-amber-500/30"
                }`}
              >
                {activeProject.effective_status === "stale"
                  ? "Index Stale (New Git Commit)"
                  : "Index Ready"}
              </span>
              <span className="text-slate-400">
                {activeProject.stats_json?.total_files || 0} files ·{" "}
                {activeProject.stats_json?.total_symbols || 0} symbols ·{" "}
                {activeProject.stats_json?.total_edges || 0} graph edges
              </span>
              {activeProject.last_indexed_commit && (
                <span className="font-mono text-slate-500 flex items-center gap-1">
                  <GitCommit className="w-3 h-3" />
                  {activeProject.last_indexed_commit.slice(0, 7)}
                </span>
              )}
              <button
                type="button"
                onClick={handleReindex}
                disabled={reindexing}
                className="p-1 rounded hover:bg-slate-800 text-slate-400 hover:text-white"
                title="Incremental Re-index"
              >
                <RefreshCw className={`w-3.5 h-3.5 ${reindexing ? "animate-spin" : ""}`} />
              </button>
            </div>
          )}
        </div>

        <div className="flex items-center gap-2 shrink-0">
          {activeProject && (
            <>
              <button
                type="button"
                onClick={() => setShowCommandPalette(true)}
                className="hidden md:flex items-center gap-2 px-2.5 py-1.5 rounded-lg border border-slate-800 bg-slate-900/70 hover:bg-slate-900 hover:border-slate-700 text-xs text-slate-400 transition-colors"
                title="Quick Command Palette (Ctrl+K)"
              >
                <Search className="w-3.5 h-3.5 text-indigo-400" />
                <span>Quick Jump</span>
                <kbd className="text-[10px] px-1.5 py-0.2 rounded bg-slate-800 text-slate-300 font-mono">
                  Ctrl+K
                </kbd>
              </button>
              <button
                type="button"
                onClick={() => {
                  setShowHistoryDrawer((s) => !s);
                  setShowDashboardDrawer(false);
                }}
                className={`px-2.5 py-1.5 rounded-lg border text-xs flex items-center gap-1.5 transition-colors ${
                  showHistoryDrawer
                    ? "border-indigo-500 bg-indigo-500/15 text-indigo-200"
                    : "border-slate-800 hover:bg-slate-900 text-slate-300"
                }`}
              >
                <History className="w-3.5 h-3.5 text-indigo-400" />
                History ({conversations.length})
              </button>
              <button
                type="button"
                onClick={() => {
                  setConversationId(null);
                  setTurns([]);
                  if (typeof window !== "undefined" && activeProject) {
                    window.localStorage.setItem(`codetrace_active_conv_${activeProject.id}`, "__new__");
                  }
                }}
                className="px-2.5 py-1.5 rounded-lg border border-slate-800 hover:bg-slate-900 text-xs text-slate-300 flex items-center gap-1.5"
              >
                <PlusCircle className="w-3.5 h-3.5 text-indigo-400" />
                New Analysis
              </button>
            </>
          )}
          <button
            type="button"
            onClick={() => setShowImportModal(true)}
            className="px-3 py-1.5 rounded-lg bg-indigo-600 hover:bg-indigo-500 text-xs font-medium text-white flex items-center gap-1.5"
          >
            <FolderPlus className="w-3.5 h-3.5" />
            Import Project
          </button>
          <button
            type="button"
            onClick={() => setShowSettingsModal(true)}
            className="p-1.5 rounded-lg border border-slate-800 hover:bg-slate-900 text-slate-300"
            title="LLM Provider Settings"
          >
            <Settings className="w-4 h-4" />
          </button>
        </div>
      </header>

      {/* COLLAPSIBLE SAVED CONVERSATION HISTORY DRAWER */}
      {showHistoryDrawer && activeProject && (
        <div className="border-b border-slate-800 bg-slate-900/95 px-5 py-3.5 shadow-xl z-20">
          <div className="flex items-center justify-between mb-2.5">
            <h2 className="text-xs font-semibold uppercase tracking-wider text-slate-400">
              Saved Investigations for {activeProject.name} ({conversations.length})
            </h2>
            <button
              type="button"
              onClick={() => setShowHistoryDrawer(false)}
              className="text-xs text-slate-400 hover:text-white"
            >
              Close
            </button>
          </div>
          {conversations.length === 0 ? (
            <p className="text-xs text-slate-500">
              No saved analysis sessions for this project yet.
            </p>
          ) : (
            <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-2.5 max-h-52 overflow-y-auto">
              {conversations.map((c) => {
                const isSelected = conversationId === c.id;
                return (
                  <div
                    key={c.id}
                    className={`flex items-center justify-between gap-2 p-2.5 rounded-xl border transition-all ${
                      isSelected
                        ? "border-indigo-500 bg-indigo-500/15"
                        : "border-slate-800 bg-slate-950/80 hover:border-slate-700"
                    }`}
                  >
                    <button
                      type="button"
                      onClick={() => handleLoadConversation(c.id)}
                      className="text-left flex-1 min-w-0"
                    >
                      <div className="text-xs font-medium text-slate-100 truncate">
                        {c.title}
                      </div>
                      <div className="text-[10px] text-slate-500 mt-0.5">
                        {new Date(c.updated_at).toLocaleString()}
                      </div>
                    </button>
                    <button
                      type="button"
                      onClick={() => handleDeleteConversation(c.id)}
                      className="p-1 text-slate-500 hover:text-rose-400 shrink-0"
                      title="Delete Conversation"
                    >
                      <Trash2 className="w-3.5 h-3.5" />
                    </button>
                  </div>
                );
              })}
            </div>
          )}
        </div>
      )}

      {/* COLLAPSIBLE PROJECT DASHBOARD DRAWER (VIEW 1) */}
      {showDashboardDrawer && (
        <div className="border-b border-slate-800 bg-slate-900/95 px-5 py-4 shadow-xl z-20">
          <div className="flex items-center justify-between mb-3">
            <h2 className="text-xs font-semibold uppercase tracking-wider text-slate-400">
              Indexed Projects ({projects.length})
            </h2>
            <button
              type="button"
              onClick={() => setShowDashboardDrawer(false)}
              className="text-xs text-slate-400 hover:text-white"
            >
              Close
            </button>
          </div>
          {projects.length === 0 ? (
            <p className="text-xs text-slate-400">No projects indexed yet.</p>
          ) : (
            <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-3 max-h-60 overflow-y-auto">
              {projects.map((p) => {
                const layers = p.stats_json?.layers || {};
                const langs = Object.keys(p.stats_json?.languages || {}).join(", ");
                const isCurrent = activeProject?.id === p.id;
                return (
                  <div
                    key={p.id}
                    className={`p-3.5 rounded-xl border transition-all ${
                      isCurrent
                        ? "border-indigo-500 bg-indigo-500/10"
                        : "border-slate-800 bg-slate-950/80 hover:border-slate-700"
                    }`}
                  >
                    <div className="flex items-start justify-between gap-2">
                      <button
                        type="button"
                        onClick={() => {
                          selectProject(p);
                          setShowDashboardDrawer(false);
                        }}
                        className="text-left flex-1 min-w-0"
                      >
                        <div className="text-xs font-semibold text-white truncate">{p.name}</div>
                        <div className="text-[11px] text-slate-400 mt-0.5 truncate">
                          {langs || "Multi-lang"} · {p.stats_json?.total_files || 0} files
                        </div>
                      </button>
                      <button
                        type="button"
                        onClick={() => handleDeleteProject(p.id)}
                        className="p-1 text-slate-500 hover:text-rose-400"
                        title="Remove Project"
                      >
                        <Trash2 className="w-3.5 h-3.5" />
                      </button>
                    </div>
                    <div className="flex items-center gap-1.5 mt-2.5 text-[10px]">
                      <span className="px-1.5 py-0.5 rounded bg-sky-500/15 text-sky-300">
                        FE: {layers.frontend || 0}
                      </span>
                      <span className="px-1.5 py-0.5 rounded bg-indigo-500/15 text-indigo-300">
                        BE: {layers.backend || 0}
                      </span>
                      <span className="px-1.5 py-0.5 rounded bg-emerald-500/15 text-emerald-300">
                        DB: {layers.database || 0}
                      </span>
                      <span className="ml-auto text-emerald-400 uppercase font-semibold">
                        {p.effective_status}
                      </span>
                    </div>
                  </div>
                );
              })}
            </div>
          )}
        </div>
      )}

      {/* MAIN WORKSPACE: EMPTY ONBOARDING OR 3-COLUMN IDE */}
      {!activeProject ? (
        <main className="flex-1 flex items-center justify-center p-6">
          <div className="max-w-xl w-full rounded-2xl border border-slate-800 bg-slate-900/60 p-8 text-center space-y-5">
            <div className="w-12 h-12 rounded-2xl bg-indigo-600/20 border border-indigo-500/30 flex items-center justify-center mx-auto">
              <Database className="w-6 h-6 text-indigo-400" />
            </div>
            <div className="space-y-2">
              <h2 className="text-lg font-bold text-white">
                Analyze Any Codebase Across Frontend → Backend → Database
              </h2>
              <p className="text-xs text-slate-400 leading-relaxed">
                Build a Tree-sitter AST & Hybrid Knowledge Index from a ZIP archive, local project folder, or Git repository. Trace API & ORM execution flows, generate Mermaid architecture diagrams, and pinpoint exact files to modify for new requirements.
              </p>
            </div>
            <div className="flex flex-wrap items-center justify-center gap-3 pt-2">
              <button
                type="button"
                disabled={bootstrapping}
                onClick={handleQuickLoadSample}
                className="px-4 py-2.5 rounded-xl bg-indigo-600 hover:bg-indigo-500 text-xs font-semibold text-white flex items-center gap-2 shadow-lg shadow-indigo-600/20"
              >
                <Sparkles className="w-4 h-4" />
                {bootstrapping
                  ? "Loading..."
                  : "Load Sample Fullstack App (ShopFlow Commerce)"}
              </button>
              <button
                type="button"
                onClick={() => setShowImportModal(true)}
                className="px-4 py-2.5 rounded-xl border border-slate-700 hover:bg-slate-800 text-xs font-medium text-slate-200"
              >
                Import ZIP / Git / Local Folder
              </button>
            </div>
          </div>
        </main>
      ) : (
        <main className="flex-1 grid grid-cols-12 min-h-0 overflow-hidden">
          {/* LEFT COLUMN (2.5/12 -> col-span-3 xl:col-span-2): CODE EXPLORER */}
          <div className="col-span-3 xl:col-span-2 min-h-0 overflow-hidden">
            <CodeExplorerPane
              projectId={activeProject.id}
              tree={tree}
              selectedFilePath={activeFile?.relative_path || null}
              onSelectFile={handleOpenFile}
            />
          </div>

          {/* CENTER COLUMN (col-span-5): AI AGENT INVESTIGATION & CHAT */}
          <div className="col-span-5 flex flex-col min-h-0 overflow-hidden bg-slate-950">
            <div className="flex-1 overflow-y-auto p-4 space-y-5">
              {turns.length === 0 ? (
                <div className="space-y-5 py-4">
                  <div className="p-4 rounded-2xl border border-slate-800/90 bg-slate-900/40 space-y-2">
                    <div className="flex items-center gap-2 text-xs font-semibold text-indigo-300">
                      <Bot className="w-4 h-4" />
                      Autonomous Codebase Investigator Ready
                    </div>
                    <p className="text-xs text-slate-400 leading-relaxed">
                      Ask how an existing feature works, trace data from Database to UI, analyze module dependency impact, or ask which files need modification for a new business requirement.
                    </p>
                  </div>

                  <div className="space-y-2">
                    <div className="text-[11px] font-semibold uppercase tracking-wider text-slate-500">
                      Try Standard Architecture & Impact Use Cases
                    </div>
                    <div className="grid grid-cols-1 gap-2">
                      {USE_CASE_PRESETS.map((preset, idx) => (
                        <button
                          key={idx}
                          type="button"
                          onClick={() => handleRunQuery(preset.prompt)}
                          className="text-left p-3 rounded-xl border border-slate-800/90 bg-slate-900/50 hover:bg-slate-900 hover:border-indigo-500/50 transition-all group"
                        >
                          <span className="text-[10px] font-semibold px-2 py-0.5 rounded bg-indigo-500/15 text-indigo-300">
                            {preset.badge}
                          </span>
                          <p className="text-xs text-slate-200 mt-1.5 group-hover:text-white">
                            {preset.prompt}
                          </p>
                        </button>
                      ))}
                    </div>
                  </div>
                </div>
              ) : (
                turns.map((turn) => {
                  const showTools = expandedToolsMap[turn.id] ?? false;
                  return (
                    <div key={turn.id} className="space-y-3">
                      {/* Developer Prompt Bubble */}
                      <div className="flex justify-end">
                        <div className="max-w-[88%] rounded-2xl rounded-tr-sm bg-indigo-600 px-3.5 py-2.5 text-xs text-white shadow">
                          {turn.query}
                        </div>
                      </div>

                      {/* Agent Investigation Trace & Response Card */}
                      <div className="rounded-2xl border border-slate-800 bg-slate-900/60 p-4 space-y-3.5">
                        {/* Header badges */}
                        <div className="flex items-center justify-between gap-2 flex-wrap">
                          <div className="flex items-center gap-2">
                            <Bot className="w-4 h-4 text-indigo-400" />
                            <span className="text-xs font-semibold text-slate-200">
                              Agent Investigation
                            </span>
                            {turn.response && (
                              <span className="text-[10px] font-mono px-2 py-0.5 rounded bg-slate-800 text-indigo-300">
                                {turn.response.intent}
                              </span>
                            )}
                            {turn.response?.reused_cached_flow && (
                              <span className="text-[10px] px-2 py-0.5 rounded bg-emerald-500/15 text-emerald-300 border border-emerald-500/30">
                                Knowledge Cache Hit
                              </span>
                            )}
                          </div>
                          {turn.isStreaming && (
                            <span className="flex items-center gap-1.5 text-[11px] text-indigo-300">
                              <Loader2 className="w-3.5 h-3.5 animate-spin" />
                              {turn.liveStatus || "Investigating..."}
                            </span>
                          )}
                        </div>

                        {/* Live Agent Plan Checklist */}
                        {turn.livePlan.length > 0 && (
                          <div className="rounded-xl bg-slate-950/80 border border-slate-800/80 p-3 space-y-1.5">
                            <div className="text-[10px] font-semibold uppercase tracking-wider text-slate-400 flex items-center gap-1.5">
                              <Activity className="w-3 h-3 text-indigo-400" />
                              Agent Investigation Plan
                            </div>
                            {turn.livePlan.map((step) => (
                              <div key={step.id} className="flex items-start gap-2 text-xs">
                                {step.status === "verified" ? (
                                  <CheckCircle2 className="w-3.5 h-3.5 text-emerald-400 shrink-0 mt-0.5" />
                                ) : step.status === "unverified" ? (
                                  <XCircle className="w-3.5 h-3.5 text-amber-400 shrink-0 mt-0.5" />
                                ) : (
                                  <CircleDot className="w-3.5 h-3.5 text-indigo-400 shrink-0 mt-0.5" />
                                )}
                                <div className="flex-1">
                                  <span className="text-slate-200">{step.title}</span>
                                  {step.notes && (
                                    <span className="block text-[11px] text-amber-300/90">
                                      {step.notes}
                                    </span>
                                  )}
                                </div>
                              </div>
                            ))}
                          </div>
                        )}

                        {/* Collapsible Tool Calls Log */}
                        {turn.liveTools.length > 0 && (
                          <div className="rounded-xl bg-slate-950/60 border border-slate-800/70 overflow-hidden">
                            <button
                              type="button"
                              onClick={() =>
                                setExpandedToolsMap((m) => ({ ...m, [turn.id]: !showTools }))
                              }
                              className="w-full flex items-center justify-between px-3 py-2 text-xs text-slate-300 hover:bg-slate-900/70"
                            >
                              <span className="flex items-center gap-1.5 font-medium">
                                <Wrench className="w-3.5 h-3.5 text-emerald-400" />
                                {turn.liveTools.length} Codebase Tools Executed
                              </span>
                              {showTools ? (
                                <ChevronDown className="w-3.5 h-3.5 text-slate-500" />
                              ) : (
                                <ChevronRight className="w-3.5 h-3.5 text-slate-500" />
                              )}
                            </button>
                            {showTools && (
                              <div className="px-3 pb-2.5 space-y-1.5 border-t border-slate-800/70 pt-2 max-h-56 overflow-y-auto">
                                {turn.liveTools.map((tc) => (
                                  <div
                                    key={tc.step_index}
                                    className="text-[11px] font-mono p-2 rounded bg-slate-900/90 border border-slate-800/80"
                                  >
                                    <div className="flex items-center justify-between text-indigo-300">
                                      <span>
                                        #{tc.step_index} {tc.tool_name}
                                      </span>
                                      <span className="text-slate-500">{tc.duration_ms}ms</span>
                                    </div>
                                    <div className="text-slate-300 font-sans mt-0.5">
                                      {tc.summary}
                                    </div>
                                  </div>
                                ))}
                              </div>
                            )}
                          </div>
                        )}

                        {turn.error && (
                          <div className="p-3 rounded-lg bg-rose-500/15 border border-rose-500/30 text-xs text-rose-200">
                            {turn.error}
                          </div>
                        )}

                        {/* Live Streaming Token Answer (before complete event) */}
                        {turn.isStreaming && turn.streamingAnswer && (
                          <div className="pt-1">
                            <MarkdownRenderer
                              content={turn.streamingAnswer}
                              onOpenFileRef={handleOpenFile}
                            />
                          </div>
                        )}

                        {/* Final Grounded Synthesis Markdown */}
                        {turn.response && (
                          <div className="pt-1 space-y-3">
                            <MarkdownRenderer
                              content={turn.response.answer_markdown}
                              onOpenFileRef={handleOpenFile}
                            />

                            {/* Action buttons to inspect this turn's Diagram or Impact */}
                            <div className="flex flex-wrap gap-2 pt-2 border-t border-slate-800/80">
                              {turn.response.execution_flow && (
                                <button
                                  type="button"
                                  onClick={() => {
                                    setActiveFlow(turn.response?.execution_flow || null);
                                    setInspectorTab("flow");
                                  }}
                                  className="text-[11px] px-2.5 py-1 rounded-lg bg-indigo-500/15 hover:bg-indigo-500/25 text-indigo-300 border border-indigo-500/30"
                                >
                                  View Mermaid Diagram ({turn.response.execution_flow.nodes.length}{" "}
                                  nodes)
                                </button>
                              )}
                              {turn.response.change_impact && (
                                <button
                                  type="button"
                                  onClick={() => {
                                    setActiveImpact(turn.response?.change_impact || null);
                                    setInspectorTab("impact");
                                  }}
                                  className="text-[11px] px-2.5 py-1 rounded-lg bg-rose-500/15 hover:bg-rose-500/25 text-rose-300 border border-rose-500/30"
                                >
                                  View Change Impact ({turn.response.change_impact.items.length}{" "}
                                  files)
                                </button>
                              )}
                              <button
                                type="button"
                                onClick={() => handleExportMarkdown(turn)}
                                className="ml-auto inline-flex items-center gap-1 text-[11px] px-2.5 py-1 rounded-lg bg-slate-800/80 hover:bg-slate-800 text-slate-300 border border-slate-700/80"
                              >
                                <Download className="w-3 h-3" />
                                Export Report (.md)
                              </button>
                            </div>
                          </div>
                        )}
                      </div>
                    </div>
                  );
                })
              )}
            </div>

            {/* Natural Language Input Box */}
            <form
              onSubmit={(e) => {
                e.preventDefault();
                handleRunQuery();
              }}
              className="p-3 border-t border-slate-800 bg-slate-950/90"
            >
              <div className="flex items-center gap-2 rounded-xl border border-slate-800 bg-slate-900 px-3 py-2 focus-within:border-indigo-500">
                <input
                  type="text"
                  value={queryInput}
                  onChange={(e) => setQueryInput(e.target.value)}
                  disabled={isBusy}
                  placeholder="Hỏi về luồng nghiệp vụ, truy vết API/DB, hoặc yêu cầu tính năng mới..."
                  className="flex-1 bg-transparent text-xs text-white placeholder-slate-500 focus:outline-none"
                />
                <button
                  type="submit"
                  disabled={isBusy || !queryInput.trim()}
                  className="p-2 rounded-lg bg-indigo-600 hover:bg-indigo-500 disabled:opacity-40 text-white transition-colors"
                >
                  {isBusy ? (
                    <Loader2 className="w-3.5 h-3.5 animate-spin" />
                  ) : (
                    <Send className="w-3.5 h-3.5" />
                  )}
                </button>
              </div>
            </form>
          </div>

          {/* RIGHT COLUMN (col-span-4 xl:col-span-5): MERMAID FLOW, IMPACT & CODE VIEWER */}
          <div className="col-span-4 xl:col-span-5 min-h-0 overflow-hidden">
            <VisualInspectorPane
              projectId={activeProject.id}
              activeTab={inspectorTab}
              onTabChange={setInspectorTab}
              executionFlow={activeFlow}
              changeImpact={activeImpact}
              activeFile={activeFile}
              insights={insights}
              highlightRange={highlightRange}
              onJumpToCode={handleOpenFile}
              onTriggerPrompt={(p) => handleRunQuery(p)}
            />
          </div>
        </main>
      )}

      <CommandPalette
        open={showCommandPalette}
        projectId={activeProject?.id || null}
        onClose={() => setShowCommandPalette(false)}
        onSelectFile={handleOpenFile}
        onTriggerPrompt={(p) => handleRunQuery(p)}
      />

      <ImportProjectModal
        open={showImportModal}
        onClose={() => setShowImportModal(false)}
        onImported={async (proj) => {
          const list = await fetchProjects();
          setProjects(list);
          await selectProject(proj);
        }}
      />

      <LLMSettingsModal
        open={showSettingsModal}
        initialStatus={llmStatus}
        onClose={() => setShowSettingsModal(false)}
        onSaved={(st) => setLlmStatus(st)}
      />
    </div>
  );
}
