"use client";

import React, { useEffect, useRef, useState } from "react";
import {
  AlertTriangle,
  Check,
  CheckCircle2,
  Copy,
  FileCode,
  FileDiff,
  Flame,
  GitBranch,
  GitCommit,
  Globe,
  Layers,
  Loader2,
  ShieldAlert,
  Sparkles,
} from "lucide-react";
import {
  ChangeImpactItem,
  ChangeImpactReport,
  ExecutionFlowGraph,
  FileDetailResponse,
  FlowNode,
  PreviewDiffResponse,
  ProjectInsightsResponse,
} from "@/types/agent";
import { previewFileDiff } from "@/lib/api";
import { MermaidDiagram } from "@/components/MermaidDiagram";

export type InspectorTab = "flow" | "impact" | "code" | "insights";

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
    <section className="flex flex-col h-full bg-[#090C14]/90 border-l border-white/[0.07]">
      <div className="flex items-center border-b border-white/[0.07] bg-[#06080E]/90 px-3 pt-2.5 gap-1.5">
        <button
          type="button"
          onClick={() => onTabChange("flow")}
          className={`flex items-center gap-1.5 px-3 py-2 text-xs font-medium rounded-t-xl border-b-2 transition-all ${
            activeTab === "flow"
              ? "border-indigo-400 text-white bg-white/[0.04]"
              : "border-transparent text-slate-400 hover:text-slate-200 hover:bg-white/[0.02]"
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
          className={`flex items-center gap-1.5 px-3 py-2 text-xs font-medium rounded-t-lg border-b-2 transition-colors ${
            activeTab === "insights"
              ? "border-amber-500 text-white bg-slate-900"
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
                      <span className="text-[10px] px-2 py-0.5 rounded bg-slate-800 text-slate-300 uppercase">
                        {activeFile.layer} · {activeFile.language}
                      </span>
                    </div>
                  </div>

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

        {/* TAB 4: API CATALOG, HOTSPOTS & RECENT GIT COMMITS */}
        {activeTab === "insights" && (
          <div className="space-y-5">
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
      </div>
    </section>
  );
}
