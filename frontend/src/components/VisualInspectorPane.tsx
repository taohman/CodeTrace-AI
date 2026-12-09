"use client";

import React, { useEffect, useRef } from "react";
import {
  AlertTriangle,
  CheckCircle2,
  FileCode,
  GitBranch,
  Layers,
  ShieldAlert,
} from "lucide-react";
import {
  ChangeImpactReport,
  ExecutionFlowGraph,
  FileDetailResponse,
  FlowNode,
} from "@/types/agent";
import { MermaidDiagram } from "@/components/MermaidDiagram";

export type InspectorTab = "flow" | "impact" | "code";

interface VisualInspectorPaneProps {
  activeTab: InspectorTab;
  onTabChange: (tab: InspectorTab) => void;
  executionFlow: ExecutionFlowGraph | null;
  changeImpact: ChangeImpactReport | null;
  activeFile: FileDetailResponse | null;
  highlightRange: { start: number; end: number } | null;
  onJumpToCode: (filePath: string, startLine?: number, endLine?: number) => void;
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

export function VisualInspectorPane({
  activeTab,
  onTabChange,
  executionFlow,
  changeImpact,
  activeFile,
  highlightRange,
  onJumpToCode,
}: VisualInspectorPaneProps) {
  const highlightedLineRef = useRef<HTMLDivElement | null>(null);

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
    <section className="flex flex-col h-full bg-slate-900/50 border-l border-slate-800">
      <div className="flex items-center border-b border-slate-800 bg-slate-950/60 px-2 pt-2 gap-1">
        <button
          type="button"
          onClick={() => onTabChange("flow")}
          className={`flex items-center gap-1.5 px-3 py-2 text-xs font-medium rounded-t-lg border-b-2 transition-colors ${
            activeTab === "flow"
              ? "border-indigo-500 text-white bg-slate-900"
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
                  {changeImpact.items.map((item, idx) => (
                    <div
                      key={`${item.file_path}_${idx}`}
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
                        <span className="text-[10px] uppercase px-1.5 py-0.5 rounded bg-slate-800 text-slate-400">
                          {item.layer}
                        </span>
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
                    </div>
                  ))}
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
                  <div className="flex items-center justify-between gap-2">
                    <span className="text-xs font-mono font-semibold text-indigo-300 break-all">
                      {activeFile.relative_path}
                    </span>
                    <span className="text-[10px] px-2 py-0.5 rounded bg-slate-800 text-slate-300 uppercase shrink-0">
                      {activeFile.layer} · {activeFile.language}
                    </span>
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
      </div>
    </section>
  );
}
