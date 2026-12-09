"use client";

import React, { useEffect, useRef, useState } from "react";
import {
  AlertTriangle,
  Check,
  CheckCircle2,
  Copy,
  Download,
  FileCode,
  FileDiff,
  FileText,
  Flame,
  FlaskConical,
  GitBranch,
  GitCommit,
  Globe,
  History,
  Layers,
  Loader2,
  ShieldAlert,
  ShieldCheck,
  Sparkles,
} from "lucide-react";
import {
  ChangeImpactItem,
  ChangeImpactReport,
  ExecutionFlowGraph,
  FileDetailResponse,
  FlowNode,
  GeneratedDocsResponse,
  GeneratedTestResponse,
  GitCommitDiffResponse,
  GitHistoryCommit,
  GitStatusChange,
  PreviewDiffResponse,
  ProjectAuditResponse,
  ProjectInsightsResponse,
} from "@/types/agent";
import {
  commitProjectChanges,
  fetchProjectAudit,
  fetchProjectGitDiff,
  fetchProjectGitHistory,
  fetchProjectGitStatus,
  generateFileTests,
  generateProjectDocs,
  previewFileDiff,
} from "@/lib/api";
import { MermaidDiagram } from "@/components/MermaidDiagram";

export type InspectorTab = "flow" | "impact" | "code" | "insights" | "git" | "audit";

interface VisualInspectorPaneProps {
  projectId: string | null;
  activeTab: InspectorTab;
  onTabChange: (tab: InspectorTab) => void;
  executionFlow: ExecutionFlowGraph | null;
  changeImpact: ChangeImpactReport | null;
  activeFile: FileDetailResponse | null;
  insights: ProjectInsightsResponse | null;
  highlightRange: { start: number; end: number } | null;
  onJumpToCode: (filePath: string, startLine?: number, endLine?: number) => void;
  onTriggerPrompt: (prompt: string) => void;
}

const IMPACT_STYLES: Record<string, string> = {
  "MUST CHANGE": "bg-rose-500/15 text-rose-300 border-rose-500/40",
  "NEW FILE": "bg-emerald-500/15 text-emerald-300 border-emerald-500/40",
  "SHOULD CHECK": "bg-amber-500/15 text-amber-300 border-amber-500/40",
  OPTIONAL: "bg-sky-500/15 text-sky-300 border-sky-500/40",
};

const LAYER_PILL: Record<string, string> = {
  frontend: "border-sky-500/40 bg-sky-500/10 text-sky-300",
  backend: "border-indigo-500/40 bg-indigo-500/10 text-indigo-300",
  database: "border-emerald-500/40 bg-emerald-500/10 text-emerald-300",
  shared: "border-slate-600 bg-slate-800 text-slate-300",
  external: "border-amber-500/40 bg-amber-500/10 text-amber-300",
};

const METHOD_BADGE: Record<string, string> = {
  GET: "bg-emerald-500/15 text-emerald-300 border-emerald-500/35",
  POST: "bg-sky-500/15 text-sky-300 border-sky-500/35",
  PUT: "bg-amber-500/15 text-amber-300 border-amber-500/35",
  PATCH: "bg-amber-500/15 text-amber-300 border-amber-500/35",
  DELETE: "bg-rose-500/15 text-rose-300 border-rose-500/35",
  ANY: "bg-purple-500/15 text-purple-300 border-purple-500/35",
};

export function VisualInspectorPane({
  projectId,
  activeTab,
  onTabChange,
  executionFlow,
  changeImpact,
  activeFile,
  insights,
  highlightRange,
  onJumpToCode,
  onTriggerPrompt,
}: VisualInspectorPaneProps) {
  const highlightedLineRef = useRef<HTMLDivElement | null>(null);
  const [diffMap, setDiffMap] = useState<Record<string, PreviewDiffResponse>>({});
  const [diffOpenMap, setDiffOpenMap] = useState<Record<string, boolean>>({});
  const [diffLoadingKey, setDiffLoadingKey] = useState<string | null>(null);
  const [copiedKey, setCopiedKey] = useState<string | null>(null);

  // Git History & Commit Diff Inspector state
  const [gitCommits, setGitCommits] = useState<GitHistoryCommit[]>([]);
  const [gitBranch, setGitBranch] = useState<string | null>(null);
  const [isGitRepo, setIsGitRepo] = useState<boolean>(true);
  const [gitLoading, setGitLoading] = useState<boolean>(false);
  const [selectedCommitDiff, setSelectedCommitDiff] = useState<GitCommitDiffResponse | null>(null);
  const [commitDiffLoading, setCommitDiffLoading] = useState<boolean>(false);

  // Git Working Tree & Commit state
  const [gitChanges, setGitChanges] = useState<GitStatusChange[]>([]);
  const [selectedCommitFiles, setSelectedCommitFiles] = useState<Record<string, boolean>>({});
  const [commitMessage, setCommitMessage] = useState<string>("");
  const [committing, setCommitting] = useState<boolean>(false);
  const [commitNotice, setCommitNotice] = useState<string | null>(null);

  // Auto Unit Test Generator state
  const [generatedTest, setGeneratedTest] = useState<GeneratedTestResponse | null>(null);
  const [testLoading, setTestLoading] = useState<boolean>(false);

  async function refreshGitData(pid: string) {
    setGitLoading(true);
    try {
      const [histRes, statusRes] = await Promise.all([
        fetchProjectGitHistory(pid, 20),
        fetchProjectGitStatus(pid).catch(() => ({ is_git_repo: true, changes: [] })),
      ]);
      setIsGitRepo(histRes.is_git_repo);
      setGitBranch(histRes.branch);
      setGitCommits(histRes.commits || []);
      const ch = statusRes.changes || [];
      setGitChanges(ch);
      const sel: Record<string, boolean> = {};
      ch.forEach((c) => {
        sel[c.path] = true;
      });
      setSelectedCommitFiles(sel);
    } catch {
      setGitCommits([]);
    } finally {
      setGitLoading(false);
    }
  }

  useEffect(() => {
    setGeneratedTest(null);
  }, [activeFile?.relative_path]);

  async function handleGitCommit() {
    if (!projectId || !commitMessage.trim()) return;
    const files = Object.entries(selectedCommitFiles)
      .filter(([, checked]) => checked)
      .map(([fp]) => fp);
    setCommitting(true);
    setCommitNotice(null);
    try {
      const res = await commitProjectChanges(projectId, {
        message: commitMessage.trim(),
        files: files.length > 0 ? files : undefined,
      });
      setCommitMessage("");
      setCommitNotice(`Committed ${res.short_sha}: ${res.message}`);
      await refreshGitData(projectId);
    } catch (err: unknown) {
      setCommitNotice(err instanceof Error ? err.message : "Commit failed");
    } finally {
      setCommitting(false);
    }
  }

  async function handleGenerateTests() {
    if (!projectId || !activeFile) return;
    setTestLoading(true);
    try {
      const res = await generateFileTests(projectId, activeFile.relative_path);
      setGeneratedTest(res);
    } catch {
      setGeneratedTest(null);
    } finally {
      setTestLoading(false);
    }
  }

  // Codebase Audit & Auto-Docs state
  const [auditReport, setAuditReport] = useState<ProjectAuditResponse | null>(null);
  const [auditLoading, setAuditLoading] = useState<boolean>(false);
  const [generatedDocs, setGeneratedDocs] = useState<GeneratedDocsResponse | null>(null);
  const [docsLoading, setDocsLoading] = useState<boolean>(false);

  useEffect(() => {
    if (!projectId || activeTab !== "audit") return;
    let cancelled = false;
    setAuditLoading(true);
    fetchProjectAudit(projectId)
      .then((res) => {
        if (!cancelled) setAuditReport(res);
      })
      .catch(() => {
        if (!cancelled) setAuditReport(null);
      })
      .finally(() => {
        if (!cancelled) setAuditLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [projectId, activeTab]);

  async function handleGenerateDocs() {
    if (!projectId) return;
    setDocsLoading(true);
    try {
      const res = await generateProjectDocs(projectId);
      setGeneratedDocs(res);
    } catch {
      // Ignore error gracefully
    } finally {
      setDocsLoading(false);
    }
  }

  function handleDownloadDocs() {
    if (!generatedDocs) return;
    const blob = new Blob([generatedDocs.markdown], { type: "text/markdown;charset=utf-8" });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = generatedDocs.filename;
    a.click();
    URL.revokeObjectURL(url);
  }

  useEffect(() => {
    if (!projectId || activeTab !== "git") return;
    refreshGitData(projectId);
  }, [projectId, activeTab]);

  async function handleInspectCommit(sha: string) {
    if (!projectId) return;
    if (selectedCommitDiff?.sha === sha) {
      setSelectedCommitDiff(null);
      return;
    }
    setCommitDiffLoading(true);
    try {
      const diffRes = await fetchProjectGitDiff(projectId, sha);
      setSelectedCommitDiff(diffRes);
    } catch {
      setSelectedCommitDiff(null);
    } finally {
      setCommitDiffLoading(false);
    }
  }

  async function handleToggleDiffPreview(item: ChangeImpactItem, cardKey: string) {
    if (!projectId || !changeImpact) return;
    if (diffMap[cardKey]) {
      setDiffOpenMap((prev) => ({ ...prev, [cardKey]: !prev[cardKey] }));
      return;
    }
    setDiffLoadingKey(cardKey);
    try {
      const res = await previewFileDiff(projectId, {
        file_path: item.file_path,
        symbol_name: item.symbol_name,
        start_line: item.start_line,
        end_line: item.end_line,
        requirement: changeImpact.requirement_summary,
        proposed_change: item.proposed_change,
      });
      setDiffMap((prev) => ({ ...prev, [cardKey]: res }));
      setDiffOpenMap((prev) => ({ ...prev, [cardKey]: true }));
    } catch {
      // Ignore network failure gracefully
    } finally {
      setDiffLoadingKey(null);
    }
  }

  useEffect(() => {
    if (activeTab === "code" && highlightedLineRef.current) {
      highlightedLineRef.current.scrollIntoView({ behavior: "smooth", block: "center" });
    }
  }, [activeTab, activeFile?.relative_path, highlightRange?.start]);

  const impactCount = changeImpact?.items.length || 0;
  const flowNodeCount = executionFlow?.nodes.length || 0;

  const groupedNodes: Record<string, FlowNode[]> = {
    frontend: [],
    backend: [],
    database: [],
  };
  executionFlow?.nodes.forEach((n) => {
    const key = n.layer in groupedNodes ? n.layer : "backend";
    groupedNodes[key].push(n);
  });

  return (
    <section className="flex flex-col h-full bg-[var(--ct-bg-panel)] border-l border-[var(--ct-border)]">
      <div className="flex items-center overflow-x-auto border-b border-[var(--ct-border)] bg-[var(--ct-bg-elevated)] px-3 pt-2.5 gap-1">
        <button
          type="button"
          onClick={() => onTabChange("flow")}
          className={`flex items-center gap-1.5 px-3 py-2 text-xs font-medium rounded-t-xl border-b-2 transition-all shrink-0 ${
            activeTab === "flow"
              ? "border-indigo-400 text-white bg-[var(--ct-bg-panel)]"
              : "border-transparent text-slate-400 hover:text-slate-200"
          }`}
        >
          <GitBranch className="w-3.5 h-3.5" />
          Execution Flow
          {flowNodeCount > 0 && (
            <span className="text-[10px] px-1.5 py-0.2 rounded-full bg-indigo-500/20 text-indigo-300">
              {flowNodeCount}
            </span>
          )}
        </button>

        <button
          type="button"
          onClick={() => onTabChange("impact")}
          className={`flex items-center gap-1.5 px-3 py-2 text-xs font-medium rounded-t-lg border-b-2 transition-colors ${
            activeTab === "impact"
              ? "border-rose-500 text-white bg-slate-900"
              : "border-transparent text-slate-400 hover:text-slate-200"
          }`}
        >
          <ShieldAlert className="w-3.5 h-3.5" />
          Change Impact
          {impactCount > 0 && (
            <span className="text-[10px] px-1.5 py-0.2 rounded-full bg-rose-500/20 text-rose-300">
              {impactCount}
            </span>
          )}
        </button>

        <button
          type="button"
          onClick={() => onTabChange("code")}
          className={`flex items-center gap-1.5 px-3 py-2 text-xs font-medium rounded-t-lg border-b-2 transition-colors ${
            activeTab === "code"
              ? "border-emerald-500 text-white bg-slate-900"
              : "border-transparent text-slate-400 hover:text-slate-200"
          }`}
        >
          <FileCode className="w-3.5 h-3.5" />
          Source Viewer
        </button>

        <button
          type="button"
          onClick={() => onTabChange("insights")}
          className={`flex items-center gap-1.5 px-3 py-2 text-xs font-medium rounded-t-lg border-b-2 transition-colors shrink-0 ${
            activeTab === "insights"
              ? "border-amber-500 text-white bg-[var(--ct-bg-panel)]"
              : "border-transparent text-slate-400 hover:text-slate-200"
          }`}
        >
          <Globe className="w-3.5 h-3.5" />
          API & Hotspots
          {(insights?.endpoints.length || 0) > 0 && (
            <span className="text-[10px] px-1.5 py-0.2 rounded-full bg-amber-500/20 text-amber-300">
              {insights?.endpoints.length}
            </span>
          )}
        </button>

        <button
          type="button"
          onClick={() => onTabChange("git")}
          className={`flex items-center gap-1.5 px-3 py-2 text-xs font-medium rounded-t-lg border-b-2 transition-colors shrink-0 ${
            activeTab === "git"
              ? "border-cyan-500 text-white bg-[var(--ct-bg-panel)]"
              : "border-transparent text-slate-400 hover:text-slate-200"
          }`}
        >
          <History className="w-3.5 h-3.5" />
          Git History
        </button>

        <button
          type="button"
          onClick={() => onTabChange("audit")}
          className={`flex items-center gap-1.5 px-3 py-2 text-xs font-medium rounded-t-lg border-b-2 transition-colors shrink-0 ${
            activeTab === "audit"
              ? "border-emerald-500 text-white bg-[var(--ct-bg-panel)]"
              : "border-transparent text-slate-400 hover:text-slate-200"
          }`}
        >
          <ShieldCheck className="w-3.5 h-3.5" />
          Audit & Docs
        </button>
      </div>

      <div className="flex-1 overflow-y-auto p-3.5 space-y-4">
        {/* TAB 1: EXECUTION FLOW & MERMAID */}
        {activeTab === "flow" && (
          <>
            {!executionFlow ? (
              <div className="text-center py-16 px-4 text-xs text-slate-500 space-y-2">
                <Layers className="w-8 h-8 mx-auto text-slate-600" />
                <p>
                  Ask the AI Agent to trace a feature or data flow to visualize its verified{" "}
                  <span className="text-slate-300">Frontend → Backend → Database</span> architecture and Mermaid diagram.
                </p>
              </div>
            ) : (
              <div className="space-y-4">
                <MermaidDiagram
                  code={executionFlow.mermaid_code}
                  title={`${executionFlow.diagram_type} — ${executionFlow.nodes.length} verified nodes, ${executionFlow.edges.length} edges`}
                  nodes={executionFlow.nodes}
                  onNodeClick={(node) =>
                    onJumpToCode(node.file_path, node.start_line, node.end_line)
                  }
                />

                {executionFlow.unverified_notes.length > 0 && (
                  <div className="p-3 rounded-lg border border-amber-500/30 bg-amber-500/10 text-xs text-amber-200 space-y-1">
                    <div className="font-semibold flex items-center gap-1.5">
                      <AlertTriangle className="w-3.5 h-3.5 text-amber-400" />
                      Verification Notes
                    </div>
                    {executionFlow.unverified_notes.map((note, idx) => (
                      <p key={idx}>• {note}</p>
                    ))}
                  </div>
                )}

                <div className="space-y-3">
                  <h4 className="text-xs font-semibold uppercase tracking-wider text-slate-400">
                    Verified Cross-Layer Nodes (Click to inspect source lines)
                  </h4>
                  {(["frontend", "backend", "database"] as const).map((layerKey) => {
                    const lnodes = groupedNodes[layerKey];
                    if (!lnodes || lnodes.length === 0) return null;
                    return (
                      <div key={layerKey} className="space-y-1.5">
                        <div className="text-[11px] font-semibold uppercase text-slate-400">
                          {layerKey} Layer ({lnodes.length})
                        </div>
                        <div className="grid grid-cols-1 gap-1.5">
                          {lnodes.map((node) => (
                            <button
                              key={node.id}
                              type="button"
                              onClick={() =>
                                onJumpToCode(node.file_path, node.start_line, node.end_line)
                              }
                              className="text-left p-2.5 rounded-lg border border-slate-800 bg-slate-950/70 hover:border-indigo-500/50 hover:bg-slate-900 transition-all"
                            >
                              <div className="flex items-center justify-between gap-2">
                                <span className="text-xs font-mono font-semibold text-slate-100 truncate">
                                  {node.symbol_name}
                                </span>
                                <span
                                  className={`text-[10px] px-1.5 py-0.5 rounded border ${
                                    LAYER_PILL[node.layer] || LAYER_PILL.shared
                                  }`}
                                >
                                  {node.kind}
                                </span>
                              </div>
                              <div className="text-[11px] font-mono text-indigo-400 mt-1 truncate">
                                {node.file_path}:L{node.start_line}-L{node.end_line}
                              </div>
                            </button>
                          ))}
                        </div>
                      </div>
                    );
                  })}
                </div>
              </div>
            )}
          </>
        )}

        {/* TAB 2: CHANGE IMPACT ANALYSIS */}
        {activeTab === "impact" && (
          <>
            {!changeImpact ? (
              <div className="text-center py-16 px-4 text-xs text-slate-500 space-y-2">
                <ShieldAlert className="w-8 h-8 mx-auto text-slate-600" />
                <p>
                  Submit a new feature modification request (Use Case 2) or module dependency impact question (Use Case 4) to generate categorized{" "}
                  <span className="text-rose-300">MUST CHANGE</span> /{" "}
                  <span className="text-amber-300">SHOULD CHECK</span> /{" "}
                  <span className="text-sky-300">OPTIONAL</span> locations.
                </p>
              </div>
            ) : (
              <div className="space-y-4">
                <div className="p-3 rounded-xl bg-slate-950/80 border border-slate-800">
                  <div className="text-[11px] uppercase tracking-wider text-slate-400 font-semibold">
                    Analyzed Requirement
                  </div>
                  <p className="text-xs text-slate-200 mt-1">{changeImpact.requirement_summary}</p>
                </div>

                <div className="space-y-2.5">
                  {changeImpact.items.map((item, idx) => {
                    const cardKey = `${item.file_path}_${item.symbol_name || idx}`;
                    const diffData = diffMap[cardKey];
                    const isDiffOpen = diffOpenMap[cardKey] ?? false;
                    const isLoadingDiff = diffLoadingKey === cardKey;

                    return (
                      <div
                        key={cardKey}
                        className="p-3 rounded-xl border border-slate-800 bg-slate-950/80 space-y-2"
                      >
                        <div className="flex items-center justify-between gap-2 flex-wrap">
                          <span
                            className={`text-[10px] font-bold px-2 py-0.5 rounded border ${
                              IMPACT_STYLES[item.category] || IMPACT_STYLES.OPTIONAL
                            }`}
                          >
                            {item.category}
                          </span>
                          <div className="flex items-center gap-1.5">
                            <button
                              type="button"
                              disabled={isLoadingDiff}
                              onClick={() => handleToggleDiffPreview(item, cardKey)}
                              className="inline-flex items-center gap-1 text-[10px] font-medium px-2 py-0.5 rounded bg-indigo-500/15 hover:bg-indigo-500/25 text-indigo-300 border border-indigo-500/30 transition-colors"
                            >
                              {isLoadingDiff ? (
                                <Loader2 className="w-3 h-3 animate-spin" />
                              ) : (
                                <FileDiff className="w-3 h-3" />
                              )}
                              {diffData
                                ? isDiffOpen
                                  ? "Hide Diff"
                                  : "Show Diff"
                                : "Preview Suggested Diff"}
                            </button>
                            <span className="text-[10px] uppercase px-1.5 py-0.5 rounded bg-slate-800 text-slate-400">
                              {item.layer}
                            </span>
                          </div>
                        </div>

                        <button
                          type="button"
                          onClick={() =>
                            onJumpToCode(
                              item.file_path,
                              item.start_line || undefined,
                              item.end_line || undefined
                            )
                          }
                          className="text-left block w-full group"
                        >
                          <div className="text-xs font-mono font-semibold text-indigo-300 group-hover:underline break-all">
                            {item.file_path}
                            {item.start_line ? `:L${item.start_line}` : ""}
                            {item.end_line && item.end_line !== item.start_line
                              ? `-L${item.end_line}`
                              : ""}
                          </div>
                          {item.symbol_name && (
                            <div className="text-[11px] font-mono text-slate-300 mt-0.5">
                              Symbol: {item.symbol_name}
                            </div>
                          )}
                        </button>

                        <p className="text-xs text-slate-300">
                          <span className="text-slate-400 font-medium">Why: </span>
                          {item.reason}
                        </p>
                        <p className="text-xs text-emerald-300/90">
                          <span className="text-slate-400 font-medium">Action: </span>
                          {item.proposed_change}
                        </p>

                        {diffData && isDiffOpen && (
                          <div className="mt-2 rounded-lg border border-slate-800 bg-slate-900/90 overflow-hidden">
                            <div className="flex items-center justify-between px-2.5 py-1.5 border-b border-slate-800 bg-slate-950/70 gap-2">
                              <span className="text-[11px] text-slate-300 truncate">
                                {diffData.explanation}
                              </span>
                              <button
                                type="button"
                                onClick={async () => {
                                  await navigator.clipboard.writeText(diffData.diff_unified);
                                  setCopiedKey(cardKey);
                                  setTimeout(() => setCopiedKey(null), 1600);
                                }}
                                className="p-1 rounded hover:bg-slate-800 text-slate-400 hover:text-white shrink-0"
                                title="Copy Unified Diff"
                              >
                                {copiedKey === cardKey ? (
                                  <Check className="w-3.5 h-3.5 text-emerald-400" />
                                ) : (
                                  <Copy className="w-3.5 h-3.5" />
                                )}
                              </button>
                            </div>
                            <div className="p-2 overflow-x-auto max-h-64 font-mono text-[11px] leading-5">
                              {diffData.diff_unified.split("\n").map((dLine, dIdx) => {
                                let lineCls = "text-slate-300";
                                if (dLine.startsWith("+++") || dLine.startsWith("---")) {
                                  lineCls = "text-slate-400 font-semibold";
                                } else if (dLine.startsWith("@@")) {
                                  lineCls = "bg-indigo-500/15 text-indigo-300";
                                } else if (dLine.startsWith("+")) {
                                  lineCls = "bg-emerald-500/15 text-emerald-300";
                                } else if (dLine.startsWith("-")) {
                                  lineCls = "bg-rose-500/15 text-rose-300";
                                }
                                return (
                                  <pre key={dIdx} className={`px-1.5 whitespace-pre ${lineCls}`}>
                                    {dLine || " "}
                                  </pre>
                                );
                              })}
                            </div>
                          </div>
                        )}
                      </div>
                    );
                  })}
                </div>

                {changeImpact.recommended_tests.length > 0 && (
                  <div className="p-3 rounded-xl border border-purple-500/30 bg-purple-500/10 space-y-1.5">
                    <div className="text-xs font-semibold text-purple-200 flex items-center gap-1.5">
                      <CheckCircle2 className="w-3.5 h-3.5 text-purple-300" />
                      Tests to Add / Verify
                    </div>
                    {changeImpact.recommended_tests.map((t, i) => (
                      <p key={i} className="text-xs text-purple-100/90">
                        • {t}
                      </p>
                    ))}
                  </div>
                )}
              </div>
            )}
          </>
        )}

        {/* TAB 3: SOURCE CODE VIEWER */}
        {activeTab === "code" && (
          <>
            {!activeFile ? (
              <div className="text-center py-16 px-4 text-xs text-slate-500">
                Select any file from the Code Explorer, Execution Flow node, or Citation chip to view numbered source code.
              </div>
            ) : (
              <div className="space-y-3">
                <div className="p-2.5 rounded-lg bg-slate-950 border border-slate-800 space-y-2">
                  <div className="flex items-center justify-between gap-2 flex-wrap">
                    <span className="text-xs font-mono font-semibold text-indigo-300 break-all">
                      {activeFile.relative_path}
                    </span>
                    <div className="flex items-center gap-1.5 shrink-0">
                      <button
                        type="button"
                        onClick={() =>
                          onTriggerPrompt(
                            `Giải thích chi tiết chức năng và luồng xử lý của file ${activeFile.relative_path}`
                          )
                        }
                        className="inline-flex items-center gap-1 text-[10px] font-medium px-2 py-0.5 rounded bg-indigo-500/15 hover:bg-indigo-500/25 text-indigo-300 border border-indigo-500/30"
                      >
                        <Sparkles className="w-3 h-3" />
                        Explain
                      </button>
                      <button
                        type="button"
                        onClick={() =>
                          onTriggerPrompt(
                            `Nếu thay đổi file ${activeFile.relative_path} thì những module nào có thể bị ảnh hưởng?`
                          )
                        }
                        className="inline-flex items-center gap-1 text-[10px] font-medium px-2 py-0.5 rounded bg-rose-500/15 hover:bg-rose-500/25 text-rose-300 border border-rose-500/30"
                      >
                        <ShieldAlert className="w-3 h-3" />
                        Impact
                      </button>
                      <button
                        type="button"
                        disabled={testLoading}
                        onClick={handleGenerateTests}
                        className="inline-flex items-center gap-1 text-[10px] font-medium px-2 py-0.5 rounded bg-emerald-500/15 hover:bg-emerald-500/25 text-emerald-300 border border-emerald-500/30 disabled:opacity-50"
                      >
                        {testLoading ? (
                          <Loader2 className="w-3 h-3 animate-spin" />
                        ) : (
                          <FlaskConical className="w-3 h-3" />
                        )}
                        Gen Test
                      </button>
                      <span className="text-[10px] px-2 py-0.5 rounded bg-slate-800 text-slate-300 uppercase">
                        {activeFile.layer} · {activeFile.language}
                      </span>
                    </div>
                  </div>

                  {generatedTest && generatedTest.file_path === activeFile.relative_path && (
                    <div className="rounded-lg border border-emerald-500/35 bg-slate-900/80 overflow-hidden">
                      <div className="px-2.5 py-1.5 border-b border-slate-800 flex items-center justify-between gap-2">
                        <span className="text-[11px] font-mono font-semibold text-emerald-300">
                          {generatedTest.test_filename} ({generatedTest.llm_mode})
                        </span>
                        <div className="flex items-center gap-1.5">
                          <button
                            type="button"
                            onClick={() => {
                              navigator.clipboard.writeText(generatedTest.test_code);
                              setCopiedKey("gen_test");
                              setTimeout(() => setCopiedKey(null), 1500);
                            }}
                            className="text-[10px] px-2 py-0.5 rounded bg-slate-800 hover:bg-slate-700 text-slate-200 flex items-center gap-1"
                          >
                            {copiedKey === "gen_test" ? (
                              <Check className="w-3 h-3 text-emerald-400" />
                            ) : (
                              <Copy className="w-3 h-3" />
                            )}
                            Copy
                          </button>
                          <button
                            type="button"
                            onClick={() => {
                              const blob = new Blob([generatedTest.test_code], {
                                type: "text/plain;charset=utf-8",
                              });
                              const url = URL.createObjectURL(blob);
                              const a = document.createElement("a");
                              a.href = url;
                              a.download = generatedTest.test_filename;
                              a.click();
                              URL.revokeObjectURL(url);
                            }}
                            className="text-[10px] px-2 py-0.5 rounded bg-emerald-600 text-white flex items-center gap-1"
                          >
                            <Download className="w-3 h-3" />
                            Tải
                          </button>
                        </div>
                      </div>
                      <pre className="p-2.5 text-[11px] font-mono text-slate-200 overflow-x-auto max-h-56 leading-5">
                        {generatedTest.test_code}
                      </pre>
                    </div>
                  )}

                  {activeFile.symbols.length > 0 && (
                    <div className="flex flex-wrap gap-1">
                      {activeFile.symbols.map((sym) => (
                        <button
                          key={`${sym.qualified_name}_${sym.start_line}`}
                          type="button"
                          onClick={() =>
                            onJumpToCode(activeFile.relative_path, sym.start_line, sym.end_line)
                          }
                          className="text-[10px] font-mono px-1.5 py-0.5 rounded bg-slate-900 hover:bg-indigo-500/20 text-slate-300 hover:text-indigo-200 border border-slate-800"
                        >
                          {sym.name} (L{sym.start_line})
                        </button>
                      ))}
                    </div>
                  )}
                </div>

                <div className="rounded-xl border border-slate-800 bg-slate-950 overflow-x-auto font-mono text-xs">
                  {activeFile.content.split("\n").map((lineText, idx) => {
                    const lineNum = idx + 1;
                    const isHighlighted =
                      highlightRange !== null &&
                      lineNum >= highlightRange.start &&
                      lineNum <= highlightRange.end;
                    const isFirstHighlighted =
                      highlightRange !== null && lineNum === highlightRange.start;

                    return (
                      <div
                        key={lineNum}
                        ref={isFirstHighlighted ? highlightedLineRef : undefined}
                        className={`flex px-2 py-0.5 leading-5 ${
                          isHighlighted
                            ? "bg-indigo-500/20 border-l-2 border-indigo-400"
                            : "hover:bg-slate-900/60"
                        }`}
                      >
                        <span className="w-11 shrink-0 select-none text-right pr-3 text-slate-600">
                          {lineNum}
                        </span>
                        <pre className="text-slate-200 whitespace-pre">{lineText || " "}</pre>
                      </div>
                    );
                  })}
                </div>
              </div>
            )}
          </>
        )}

        {/* TAB 4: API CATALOG, HOTSPOTS & METRICS */}
        {activeTab === "insights" && (
          <div className="space-y-5">
            {/* 0. Codebase Layer & Language Breakdown */}
            {insights?.layer_breakdown && insights.layer_breakdown.length > 0 && (
              <div className="p-3 rounded-xl border border-slate-800 bg-slate-950/70 space-y-2.5">
                <h4 className="text-xs font-semibold uppercase tracking-wider text-slate-400 flex items-center gap-1.5">
                  <Layers className="w-3.5 h-3.5 text-indigo-400" />
                  Codebase Metrics by Layer
                </h4>
                <div className="space-y-2">
                  {(() => {
                    const totalLines = Math.max(
                      1,
                      insights.layer_breakdown.reduce((acc, l) => acc + l.total_lines, 0)
                    );
                    return insights.layer_breakdown.map((item) => {
                      const pct = Math.max(4, Math.round((item.total_lines / totalLines) * 100));
                      return (
                        <div key={item.layer} className="space-y-1">
                          <div className="flex items-center justify-between text-[11px]">
                            <span className="font-medium uppercase text-slate-300">
                              {item.layer}
                            </span>
                            <span className="text-slate-400 font-mono">
                              {item.file_count} files · {item.total_lines.toLocaleString()} LOC ({pct}%)
                            </span>
                          </div>
                          <div className="h-1.5 rounded-full bg-slate-800 overflow-hidden">
                            <div
                              className="h-full rounded-full bg-indigo-500/80"
                              style={{ width: `${pct}%` }}
                            />
                          </div>
                        </div>
                      );
                    });
                  })()}
                </div>
                {insights.language_breakdown && insights.language_breakdown.length > 0 && (
                  <div className="flex flex-wrap gap-1.5 pt-1 border-t border-slate-800">
                    {insights.language_breakdown.map((lang) => (
                      <span
                        key={lang.language}
                        className="text-[10px] px-2 py-0.5 rounded-md bg-slate-900 border border-slate-800 text-slate-300 font-mono"
                      >
                        {lang.language}: {lang.file_count} files
                      </span>
                    ))}
                  </div>
                )}
              </div>
            )}

            {/* 1. API Endpoint Catalog */}
            <div className="space-y-2.5">
              <div className="flex items-center justify-between">
                <h4 className="text-xs font-semibold uppercase tracking-wider text-slate-400 flex items-center gap-1.5">
                  <Globe className="w-3.5 h-3.5 text-amber-400" />
                  API Endpoints Catalog ({insights?.endpoints.length || 0})
                </h4>
              </div>
              {!insights || insights.endpoints.length === 0 ? (
                <p className="text-xs text-slate-500 p-3 rounded-xl border border-slate-800 bg-slate-950/60">
                  No HTTP API endpoints detected in this codebase.
                </p>
              ) : (
                <div className="space-y-1.5">
                  {insights.endpoints.map((ep) => (
                    <div
                      key={ep.id}
                      className="p-2.5 rounded-xl border border-slate-800/90 bg-slate-950/80 hover:border-slate-700 transition-colors flex items-center justify-between gap-2"
                    >
                      <button
                        type="button"
                        onClick={() => onJumpToCode(ep.relative_path, ep.line_number, ep.line_number)}
                        className="text-left min-w-0 flex-1"
                      >
                        <div className="flex items-center gap-2 flex-wrap">
                          <span
                            className={`text-[10px] font-bold px-1.5 py-0.5 rounded border ${
                              METHOD_BADGE[ep.http_method] || METHOD_BADGE.ANY
                            }`}
                          >
                            {ep.http_method}
                          </span>
                          <span className="text-xs font-mono font-semibold text-slate-100 truncate">
                            {ep.raw_path}
                          </span>
                          <span className="text-[10px] px-1.5 py-0.2 rounded bg-slate-800 text-slate-400">
                            {ep.direction === "EXPOSED_BACKEND" ? "Backend Route" : "Frontend Call"}
                          </span>
                          {ep.is_bridged && (
                            <span className="text-[10px] px-1.5 py-0.2 rounded bg-emerald-500/15 text-emerald-300 border border-emerald-500/30">
                              FE↔BE Bridged
                            </span>
                          )}
                        </div>
                        <div className="text-[11px] font-mono text-indigo-400/90 truncate mt-1">
                          {ep.relative_path}:L{ep.line_number}
                          {ep.symbol_name ? ` (${ep.symbol_name})` : ""}
                        </div>
                      </button>

                      <button
                        type="button"
                        onClick={() =>
                          onTriggerPrompt(
                            `Truy vết luồng xử lý của API ${ep.http_method} ${ep.raw_path} từ Frontend đến Backend và Database?`
                          )
                        }
                        className="px-2.5 py-1 rounded-lg bg-indigo-500/15 hover:bg-indigo-500/25 text-indigo-300 border border-indigo-500/30 text-[11px] font-medium shrink-0"
                      >
                        Trace
                      </button>
                    </div>
                  ))}
                </div>
              )}
            </div>

            {/* 2. High Blast-Radius Hotspots */}
            <div className="space-y-2.5">
              <h4 className="text-xs font-semibold uppercase tracking-wider text-slate-400 flex items-center gap-1.5">
                <Flame className="w-3.5 h-3.5 text-rose-400" />
                High Blast-Radius Symbols ({insights?.hotspots.length || 0})
              </h4>
              {!insights || insights.hotspots.length === 0 ? (
                <p className="text-xs text-slate-500 p-3 rounded-xl border border-slate-800 bg-slate-950/60">
                  No high-coupling hotspots detected yet.
                </p>
              ) : (
                <div className="grid grid-cols-1 gap-1.5">
                  {insights.hotspots.map((hs, idx) => (
                    <div
                      key={`${hs.qualified_name}_${idx}`}
                      className="p-2.5 rounded-xl border border-slate-800/90 bg-slate-950/80 hover:border-slate-700 transition-colors flex items-center justify-between gap-2"
                    >
                      <button
                        type="button"
                        onClick={() => onJumpToCode(hs.relative_path, hs.start_line, hs.end_line)}
                        className="text-left min-w-0 flex-1"
                      >
                        <div className="flex items-center gap-2">
                          <span className="text-xs font-mono font-semibold text-slate-100 truncate">
                            {hs.qualified_name}
                          </span>
                          <span className="text-[10px] px-1.5 py-0.2 rounded bg-rose-500/15 text-rose-300 border border-rose-500/30 shrink-0">
                            {hs.incoming_refs} callers
                          </span>
                        </div>
                        <div className="text-[11px] font-mono text-slate-400 truncate mt-0.5">
                          {hs.relative_path}:L{hs.start_line}
                        </div>
                      </button>
                      <button
                        type="button"
                        onClick={() =>
                          onTriggerPrompt(
                            `Nếu thay đổi ${hs.qualified_name} trong ${hs.relative_path} thì những module nào có thể bị ảnh hưởng?`
                          )
                        }
                        className="px-2.5 py-1 rounded-lg bg-rose-500/15 hover:bg-rose-500/25 text-rose-300 border border-rose-500/30 text-[11px] font-medium shrink-0"
                      >
                        Impact
                      </button>
                    </div>
                  ))}
                </div>
              )}
            </div>

            {/* 3. Recent Git Activity */}
            {insights && insights.recent_commits.length > 0 && (
              <div className="space-y-2.5">
                <h4 className="text-xs font-semibold uppercase tracking-wider text-slate-400 flex items-center gap-1.5">
                  <GitCommit className="w-3.5 h-3.5 text-emerald-400" />
                  Recent Git Activity
                </h4>
                <div className="space-y-1.5">
                  {insights.recent_commits.map((cm) => (
                    <div
                      key={cm.commit_hash}
                      className="p-2.5 rounded-xl border border-slate-800/80 bg-slate-950/60 text-xs space-y-1"
                    >
                      <div className="flex items-center justify-between gap-2">
                        <span className="font-medium text-slate-200 truncate">{cm.message}</span>
                        <span className="font-mono text-[10px] text-indigo-300 shrink-0">
                          {cm.commit_hash}
                        </span>
                      </div>
                      <div className="text-[11px] text-slate-500">
                        {cm.author} · {new Date(cm.date).toLocaleDateString()} ·{" "}
                        {cm.changed_files.length} files
                      </div>
                    </div>
                  ))}
                </div>
              </div>
            )}
          </div>
        )}

        {/* TAB 5: GIT HISTORY & COMMIT DIFF INSPECTOR */}
        {activeTab === "git" && (
          <div className="space-y-4">
            <div className="flex items-center justify-between">
              <h4 className="text-xs font-semibold uppercase tracking-wider text-slate-400 flex items-center gap-1.5">
                <History className="w-3.5 h-3.5 text-cyan-400" />
                Git Commit Timeline
              </h4>
              {gitBranch && (
                <span className="text-[11px] px-2 py-0.5 rounded-full bg-cyan-500/15 text-cyan-300 border border-cyan-500/30 font-mono">
                  {gitBranch}
                </span>
              )}
            </div>

            {projectId && isGitRepo && (
              <div className="p-3 rounded-xl border border-slate-800 bg-slate-950/75 space-y-2.5">
                <div className="flex items-center justify-between">
                  <span className="text-xs font-semibold text-slate-200">
                    Working Tree Changes ({gitChanges.length})
                  </span>
                  {commitNotice && (
                    <span className="text-[11px] text-emerald-300 font-mono truncate max-w-[200px]">
                      {commitNotice}
                    </span>
                  )}
                </div>
                {gitChanges.length === 0 ? (
                  <p className="text-[11px] text-slate-500">
                    Working tree sạch — chưa có file nào thay đổi để commit.
                  </p>
                ) : (
                  <>
                    <div className="max-h-36 overflow-y-auto space-y-1">
                      {gitChanges.map((ch) => (
                        <label
                          key={ch.path}
                          className="flex items-center gap-2 text-[11px] font-mono px-2 py-1 rounded hover:bg-slate-900 cursor-pointer"
                        >
                          <input
                            type="checkbox"
                            checked={!!selectedCommitFiles[ch.path]}
                            onChange={(e) =>
                              setSelectedCommitFiles((prev) => ({
                                ...prev,
                                [ch.path]: e.target.checked,
                              }))
                            }
                            className="rounded border-slate-700"
                          />
                          <span className="px-1.5 py-0.2 rounded bg-amber-500/15 text-amber-300 text-[10px] shrink-0">
                            {ch.status}
                          </span>
                          <span className="truncate text-slate-200">{ch.path}</span>
                        </label>
                      ))}
                    </div>
                    <div className="flex items-center gap-2 pt-1">
                      <input
                        type="text"
                        value={commitMessage}
                        onChange={(e) => setCommitMessage(e.target.value)}
                        placeholder="Nhập commit message (vd: feat: update auth)..."
                        className="flex-1 px-2.5 py-1.5 rounded-lg border border-slate-800 bg-slate-900 text-xs text-slate-100 placeholder-slate-500 focus:outline-none focus:border-indigo-500"
                      />
                      <button
                        type="button"
                        disabled={committing || !commitMessage.trim()}
                        onClick={handleGitCommit}
                        className="px-3 py-1.5 rounded-lg bg-indigo-600 hover:bg-indigo-500 disabled:opacity-40 text-white text-xs font-medium shrink-0"
                      >
                        {committing ? "Committing..." : "Commit"}
                      </button>
                    </div>
                  </>
                )}
              </div>
            )}

            {!projectId ? (
              <p className="text-xs text-slate-500 text-center py-12">
                Chọn một dự án để xem lịch sử Git & Diff.
              </p>
            ) : gitLoading ? (
              <div className="flex items-center justify-center py-12 gap-2 text-xs text-slate-400">
                <Loader2 className="w-4 h-4 animate-spin" />
                Đang tải lịch sử Git...
              </div>
            ) : !isGitRepo || gitCommits.length === 0 ? (
              <div className="text-xs text-slate-500 p-4 rounded-xl border border-slate-800 bg-slate-950/60 text-center">
                Dự án này chưa khởi tạo Git repository hoặc chưa có commit nào.
              </div>
            ) : (
              <div className="space-y-2.5">
                {gitCommits.map((commit) => {
                  const isExpanded = selectedCommitDiff?.sha === commit.sha;
                  return (
                    <div
                      key={commit.sha}
                      className="rounded-xl border border-slate-800 bg-slate-950/75 overflow-hidden"
                    >
                      <div className="p-3 space-y-2">
                        <div className="flex items-start justify-between gap-2">
                          <div className="min-w-0 flex-1">
                            <p className="text-xs font-semibold text-slate-100 leading-snug">
                              {commit.message}
                            </p>
                            <p className="text-[11px] text-slate-400 mt-1">
                              {commit.author} · {new Date(commit.authored_at).toLocaleString("vi-VN")}
                            </p>
                          </div>
                          <span className="font-mono text-[10px] px-2 py-0.5 rounded bg-slate-900 border border-slate-800 text-indigo-300 shrink-0">
                            {commit.short_sha}
                          </span>
                        </div>

                        <div className="flex items-center justify-between gap-2 pt-1">
                          <div className="flex items-center gap-2 text-[11px] font-mono">
                            <span className="text-slate-400">{commit.files_changed} files</span>
                            <span className="text-emerald-400">+{commit.insertions}</span>
                            <span className="text-rose-400">-{commit.deletions}</span>
                          </div>
                          <div className="flex items-center gap-1.5">
                            <button
                              type="button"
                              onClick={() => handleInspectCommit(commit.sha)}
                              className="px-2 py-1 rounded-lg bg-slate-900 hover:bg-slate-800 border border-slate-800 text-[11px] text-slate-200 flex items-center gap-1"
                            >
                              <FileDiff className="w-3 h-3" />
                              {isExpanded ? "Ẩn Diff" : "Xem Diff"}
                            </button>
                            <button
                              type="button"
                              onClick={() =>
                                onTriggerPrompt(
                                  `Phân tích tác động và mục đích của commit ${commit.short_sha} ("${commit.message}") đối với kiến trúc hệ thống.`
                                )
                              }
                              className="px-2 py-1 rounded-lg bg-indigo-500/15 hover:bg-indigo-500/25 border border-indigo-500/30 text-[11px] text-indigo-300 flex items-center gap-1"
                            >
                              <Sparkles className="w-3 h-3" />
                              Phân tích
                            </button>
                          </div>
                        </div>
                      </div>

                      {isExpanded && (
                        <div className="border-t border-slate-800 bg-slate-900/50 p-3 space-y-2.5">
                          {commitDiffLoading ? (
                            <div className="flex items-center gap-2 text-xs text-slate-400">
                              <Loader2 className="w-3.5 h-3.5 animate-spin" />
                              Đang tải diff...
                            </div>
                          ) : selectedCommitDiff ? (
                            selectedCommitDiff.files.map((f) => (
                              <div
                                key={f.path}
                                className="rounded-lg border border-slate-800 bg-slate-950 overflow-hidden"
                              >
                                <div className="px-2.5 py-1.5 border-b border-slate-800 flex items-center justify-between gap-2 bg-slate-900/70">
                                  <button
                                    type="button"
                                    onClick={() => onJumpToCode(f.path)}
                                    className="text-[11px] font-mono text-indigo-300 hover:underline truncate text-left"
                                  >
                                    {f.path}
                                  </button>
                                  <span className="text-[10px] px-1.5 py-0.2 rounded bg-slate-800 text-slate-300 font-mono">
                                    {f.change_type}
                                  </span>
                                </div>
                                <pre className="p-2.5 text-[11px] font-mono overflow-x-auto max-h-56 leading-5">
                                  {(f.patch || "Binary or empty diff").split("\n").map((line, i) => {
                                    const cls = line.startsWith("+") && !line.startsWith("+++")
                                      ? "text-emerald-400"
                                      : line.startsWith("-") && !line.startsWith("---")
                                        ? "text-rose-400"
                                        : line.startsWith("@@")
                                          ? "text-cyan-400"
                                          : "text-slate-400";
                                    return (
                                      <div key={i} className={cls}>
                                        {line}
                                      </div>
                                    );
                                  })}
                                </pre>
                              </div>
                            ))
                          ) : null}
                        </div>
                      )}
                    </div>
                  );
                })}
              </div>
            )}
          </div>
        )}
        {/* TAB 6: CODEBASE AUDIT & AUTO ARCHITECTURE DOCS */}
        {activeTab === "audit" && (
          <div className="space-y-5">
            {/* Auto-Generate Architecture Docs */}
            <div className="p-3.5 rounded-xl border border-slate-800 bg-slate-950/75 space-y-3">
              <div className="flex items-center justify-between gap-2 flex-wrap">
                <div>
                  <h4 className="text-xs font-semibold text-slate-100 flex items-center gap-1.5">
                    <FileText className="w-3.5 h-3.5 text-indigo-400" />
                    Auto-Generate ARCHITECTURE.md
                  </h4>
                  <p className="text-[11px] text-slate-400 mt-0.5">
                    Tổng hợp tài liệu Onboarding, sơ đồ Mermaid và danh mục API từ AST Index.
                  </p>
                </div>
                <div className="flex items-center gap-2">
                  <button
                    type="button"
                    disabled={!projectId || docsLoading}
                    onClick={handleGenerateDocs}
                    className="px-3 py-1.5 rounded-lg bg-indigo-600 hover:bg-indigo-500 disabled:opacity-50 text-white text-xs font-medium flex items-center gap-1.5"
                  >
                    {docsLoading ? (
                      <Loader2 className="w-3.5 h-3.5 animate-spin" />
                    ) : (
                      <Sparkles className="w-3.5 h-3.5" />
                    )}
                    {docsLoading ? "Đang tạo..." : "Sinh tài liệu"}
                  </button>
                  {generatedDocs && (
                    <button
                      type="button"
                      onClick={handleDownloadDocs}
                      className="px-2.5 py-1.5 rounded-lg border border-slate-700 hover:bg-slate-800 text-xs text-slate-200 flex items-center gap-1"
                    >
                      <Download className="w-3.5 h-3.5" />
                      Tải .md
                    </button>
                  )}
                </div>
              </div>
              {generatedDocs && (
                <pre className="p-3 rounded-lg border border-slate-800 bg-slate-900/70 text-[11px] font-mono text-slate-300 max-h-60 overflow-auto whitespace-pre-wrap leading-relaxed">
                  {generatedDocs.markdown}
                </pre>
              )}
            </div>

            {/* Static Security & Architecture Audit */}
            <div className="space-y-3">
              <div className="flex items-center justify-between">
                <h4 className="text-xs font-semibold uppercase tracking-wider text-slate-400 flex items-center gap-1.5">
                  <ShieldCheck className="w-3.5 h-3.5 text-emerald-400" />
                  Codebase Health & Security Audit
                </h4>
                {auditReport && (
                  <span
                    className={`text-xs font-bold font-mono px-2.5 py-0.5 rounded-full border ${
                      auditReport.health_score >= 80
                        ? "bg-emerald-500/15 text-emerald-300 border-emerald-500/30"
                        : auditReport.health_score >= 55
                          ? "bg-amber-500/15 text-amber-300 border-amber-500/30"
                          : "bg-rose-500/15 text-rose-300 border-rose-500/30"
                    }`}
                  >
                    Score: {auditReport.health_score}/100
                  </span>
                )}
              </div>

              {!projectId ? (
                <p className="text-xs text-slate-500 text-center py-8">
                  Chọn một dự án để quét kiểm toán mã nguồn.
                </p>
              ) : auditLoading ? (
                <div className="flex items-center justify-center py-10 gap-2 text-xs text-slate-400">
                  <Loader2 className="w-4 h-4 animate-spin" />
                  Đang quét bảo mật, coupling & API bridge...
                </div>
              ) : auditReport ? (
                <>
                  <div className="grid grid-cols-3 gap-2">
                    <div className="p-2.5 rounded-xl border border-rose-500/30 bg-rose-500/10 text-center">
                      <div className="text-[10px] uppercase text-rose-300">Critical</div>
                      <div className="text-base font-bold font-mono text-rose-300">
                        {auditReport.summary.critical}
                      </div>
                    </div>
                    <div className="p-2.5 rounded-xl border border-amber-500/30 bg-amber-500/10 text-center">
                      <div className="text-[10px] uppercase text-amber-300">Warning</div>
                      <div className="text-base font-bold font-mono text-amber-300">
                        {auditReport.summary.warning}
                      </div>
                    </div>
                    <div className="p-2.5 rounded-xl border border-sky-500/30 bg-sky-500/10 text-center">
                      <div className="text-[10px] uppercase text-sky-300">Info / Debt</div>
                      <div className="text-base font-bold font-mono text-sky-300">
                        {auditReport.summary.info}
                      </div>
                    </div>
                  </div>

                  {auditReport.findings.length === 0 ? (
                    <div className="p-4 rounded-xl border border-emerald-500/30 bg-emerald-500/10 text-xs text-emerald-300 text-center">
                      Không phát hiện cảnh báo bảo mật hay coupling bất thường nào!
                    </div>
                  ) : (
                    <div className="space-y-2">
                      {auditReport.findings.map((fd) => {
                        const badgeCls =
                          fd.severity === "CRITICAL"
                            ? "bg-rose-500/15 text-rose-300 border-rose-500/35"
                            : fd.severity === "WARNING"
                              ? "bg-amber-500/15 text-amber-300 border-amber-500/35"
                              : "bg-sky-500/15 text-sky-300 border-sky-500/35";
                        return (
                          <div
                            key={fd.id}
                            className="p-3 rounded-xl border border-slate-800 bg-slate-950/75 space-y-1.5"
                          >
                            <div className="flex items-start justify-between gap-2">
                              <div className="flex items-center gap-1.5 flex-wrap">
                                <span
                                  className={`text-[10px] font-bold px-1.5 py-0.5 rounded border ${badgeCls}`}
                                >
                                  {fd.severity}
                                </span>
                                <span className="text-[10px] px-1.5 py-0.5 rounded bg-slate-800 text-slate-300">
                                  {fd.category}
                                </span>
                                <span className="text-xs font-semibold text-slate-100">
                                  {fd.title}
                                </span>
                              </div>
                              <button
                                type="button"
                                onClick={() =>
                                  onTriggerPrompt(
                                    `Phân tích cảnh báo "${fd.title}" tại ${fd.file_path}:L${fd.line_number} (${fd.description}) và đề xuất cách khắc phục an toàn.`
                                  )
                                }
                                className="px-2 py-0.5 rounded-lg bg-indigo-500/15 hover:bg-indigo-500/25 border border-indigo-500/30 text-[11px] text-indigo-300 shrink-0"
                              >
                                Đề xuất sửa
                              </button>
                            </div>
                            <p className="text-[11px] text-slate-400 leading-relaxed">
                              {fd.description}
                            </p>
                            <button
                              type="button"
                              onClick={() => onJumpToCode(fd.file_path, fd.line_number, fd.line_number)}
                              className="text-[11px] font-mono text-indigo-400 hover:underline"
                            >
                              {fd.file_path}:L{fd.line_number}
                            </button>
                          </div>
                        );
                      })}
                    </div>
                  )}
                </>
              ) : null}
            </div>
          </div>
        )}
      </div>
    </section>
  );
}
