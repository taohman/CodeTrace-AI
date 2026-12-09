"use client";

import React, { useEffect, useId, useRef, useState } from "react";
import { Check, Code2, Copy, Download, MousePointerClick, RotateCcw, ZoomIn, ZoomOut } from "lucide-react";
import { FlowNode } from "@/types/agent";

interface MermaidDiagramProps {
  code: string;
  title?: string;
  nodes?: FlowNode[];
  onNodeClick?: (node: FlowNode) => void;
}

const SEQ_LAYER_ORDER: Record<string, number> = {
  frontend: 0,
  backend: 1,
  database: 2,
  shared: 3,
  external: 4,
};

export function MermaidDiagram({ code, title, nodes, onNodeClick }: MermaidDiagramProps) {
  const reactId = useId().replace(/[^a-zA-Z0-9]/g, "");
  const svgContainerRef = useRef<HTMLDivElement | null>(null);
  const [svgHtml, setSvgHtml] = useState<string>("");
  const [renderError, setRenderError] = useState<string | null>(null);
  const [zoom, setZoom] = useState<number>(1);
  const [showRaw, setShowRaw] = useState<boolean>(false);
  const [copied, setCopied] = useState<boolean>(false);
  const [isDark, setIsDark] = useState<boolean>(true);

  useEffect(() => {
    const checkTheme = () => {
      setIsDark(document.documentElement.classList.contains("dark"));
    };
    checkTheme();
    const observer = new MutationObserver(checkTheme);
    observer.observe(document.documentElement, {
      attributes: true,
      attributeFilter: ["class"],
    });
    return () => observer.disconnect();
  }, []);

  useEffect(() => {
    let cancelled = false;

    async function renderGraph() {
      if (!code.trim()) {
        setSvgHtml("");
        return;
      }
      setRenderError(null);
      try {
        const mermaid = (await import("mermaid")).default;
        mermaid.initialize({
          startOnLoad: false,
          theme: isDark ? "dark" : "base",
          themeVariables: isDark
            ? undefined
            : {
                background: "#ffffff",
                primaryColor: "#eef2ff",
                primaryTextColor: "#0f172a",
                primaryBorderColor: "#6366f1",
                secondaryColor: "#f0fdf4",
                secondaryTextColor: "#0f172a",
                secondaryBorderColor: "#10b981",
                tertiaryColor: "#f8fafc",
                tertiaryTextColor: "#0f172a",
                tertiaryBorderColor: "#cbd5e1",
                lineColor: "#475569",
                textColor: "#0f172a",
                actorBkg: "#eef2ff",
                actorBorder: "#6366f1",
                actorTextColor: "#1e1b4b",
                signalColor: "#334155",
                signalTextColor: "#0f172a",
                noteBkgColor: "#fef3c7",
                noteTextColor: "#78350f",
                noteBorderColor: "#f59e0b",
              },
          securityLevel: "loose",
          fontFamily: "ui-sans-serif, system-ui, sans-serif",
          sequence: {
            useMaxWidth: false,
            actorMargin: 45,
            messageMargin: 36,
          },
          flowchart: {
            useMaxWidth: false,
            htmlLabels: true,
            curve: "basis",
          },
        });
        const uniqueDomId = `mmd_${reactId}_${Date.now()}`;
        const { svg } = await mermaid.render(uniqueDomId, code);
        if (!cancelled) {
          setSvgHtml(svg);
        }
      } catch (err: unknown) {
        if (!cancelled) {
          setRenderError(err instanceof Error ? err.message : "Failed to render Mermaid diagram");
        }
      }
    }

    renderGraph();
    return () => {
      cancelled = true;
    };
  }, [code, reactId, isDark]);

  // Attach interactive click-to-code handlers directly on Mermaid SVG nodes & sequence actors
  useEffect(() => {
    const container = svgContainerRef.current;
    if (!container || !svgHtml || !nodes || nodes.length === 0 || !onNodeClick) {
      return;
    }

    const isSequence = code.trim().startsWith("sequenceDiagram");
    const orderedNodes = isSequence
      ? [...nodes].sort((a, b) => {
          const la = SEQ_LAYER_ORDER[a.layer] ?? 9;
          const lb = SEQ_LAYER_ORDER[b.layer] ?? 9;
          if (la !== lb) return la - lb;
          if (a.file_path !== b.file_path) return a.file_path.localeCompare(b.file_path);
          return a.start_line - b.start_line;
        })
      : nodes;

    const cleanupFns: Array<() => void> = [];

    function bindClickable(el: Element, targetNode: FlowNode) {
      const htmlEl = el as HTMLElement;
      htmlEl.style.cursor = "pointer";
      htmlEl.setAttribute(
        "title",
        `Open ${targetNode.file_path}:L${targetNode.start_line}-L${targetNode.end_line}`
      );
      const onEnter = () => {
        htmlEl.style.filter = "brightness(1.25)";
      };
      const onLeave = () => {
        htmlEl.style.filter = "";
      };
      const onClick = (ev: Event) => {
        ev.stopPropagation();
        onNodeClick?.(targetNode);
      };
      htmlEl.addEventListener("mouseenter", onEnter);
      htmlEl.addEventListener("mouseleave", onLeave);
      htmlEl.addEventListener("click", onClick);
      cleanupFns.push(() => {
        htmlEl.removeEventListener("mouseenter", onEnter);
        htmlEl.removeEventListener("mouseleave", onLeave);
        htmlEl.removeEventListener("click", onClick);
      });
    }

    if (!isSequence) {
      // Flowchart / Architecture / Dependency nodes: g.node with id="flowchart-N1-..."
      const flowGroups = container.querySelectorAll("g.node");
      flowGroups.forEach((g) => {
        const idAttr = g.getAttribute("id") || "";
        const m = idAttr.match(/\bN(\d+)\b/);
        if (m) {
          const idx = parseInt(m[1], 10) - 1;
          if (idx >= 0 && idx < orderedNodes.length) {
            bindClickable(g, orderedNodes[idx]);
            return;
          }
        }
        const txt = (g.textContent || "").trim();
        const fallback = orderedNodes.find((n) => txt.includes(n.symbol_name));
        if (fallback) {
          bindClickable(g, fallback);
        }
      });
    } else {
      // SequenceDiagram actor boxes & labels (name="N1" or text content matching symbol)
      const namedActors = container.querySelectorAll('[name^="N"]');
      namedActors.forEach((el) => {
        const nameAttr = el.getAttribute("name") || "";
        const m = nameAttr.match(/^N(\d+)$/);
        if (m) {
          const idx = parseInt(m[1], 10) - 1;
          if (idx >= 0 && idx < orderedNodes.length) {
            bindClickable(el.parentElement?.tagName.toLowerCase() === "g" ? el.parentElement : el, orderedNodes[idx]);
          }
        }
      });

      const actorTexts = container.querySelectorAll("text.actor, g.actor, rect.actor");
      actorTexts.forEach((el) => {
        const txt = (el.textContent || "").trim();
        if (!txt) return;
        const matched = orderedNodes.find((n) => txt.includes(n.symbol_name));
        if (matched) {
          bindClickable(el, matched);
        }
      });
    }

    return () => {
      cleanupFns.forEach((fn) => fn());
    };
  }, [svgHtml, nodes, onNodeClick, code]);

  async function handleCopy() {
    await navigator.clipboard.writeText(code);
    setCopied(true);
    setTimeout(() => setCopied(false), 1800);
  }

  function handleDownloadSvg() {
    if (!svgHtml) return;
    const blob = new Blob([svgHtml], { type: "image/svg+xml;charset=utf-8" });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = `${(title || "architecture-diagram").toLowerCase().replace(/[^a-z0-9]+/g, "-")}.svg`;
    a.click();
    URL.revokeObjectURL(url);
  }

  return (
    <div className="rounded-xl border border-slate-800 bg-slate-950/90 overflow-hidden">
      <div className="flex items-center justify-between px-3.5 py-2 border-b border-slate-800 bg-slate-900/70 gap-2">
        <div className="min-w-0">
          <span className="text-xs font-medium text-slate-300 truncate block">
            {title || "Generated Mermaid Architecture & Execution Diagram"}
          </span>
          {nodes && nodes.length > 0 && onNodeClick && !showRaw && (
            <span className="text-[10px] text-indigo-300/90 flex items-center gap-1 mt-0.5">
              <MousePointerClick className="w-3 h-3" />
              Click any node inside the diagram to jump directly to source code
            </span>
          )}
        </div>
        <div className="flex items-center gap-1 shrink-0">
          <button
            type="button"
            onClick={() => setZoom((z) => Math.max(0.5, Number((z - 0.15).toFixed(2))))}
            className="p-1.5 rounded hover:bg-slate-800 text-slate-400 hover:text-slate-200"
            title="Zoom Out"
          >
            <ZoomOut className="w-3.5 h-3.5" />
          </button>
          <span className="text-[11px] text-slate-400 w-11 text-center">
            {Math.round(zoom * 100)}%
          </span>
          <button
            type="button"
            onClick={() => setZoom((z) => Math.min(2.2, Number((z + 0.15).toFixed(2))))}
            className="p-1.5 rounded hover:bg-slate-800 text-slate-400 hover:text-slate-200"
            title="Zoom In"
          >
            <ZoomIn className="w-3.5 h-3.5" />
          </button>
          <button
            type="button"
            onClick={() => setZoom(1)}
            className="p-1.5 rounded hover:bg-slate-800 text-slate-400 hover:text-slate-200"
            title="Reset Zoom"
          >
            <RotateCcw className="w-3.5 h-3.5" />
          </button>
          <button
            type="button"
            onClick={() => setShowRaw((s) => !s)}
            className={`p-1.5 rounded hover:bg-slate-800 ${
              showRaw ? "text-indigo-400 bg-slate-800" : "text-slate-400 hover:text-slate-200"
            }`}
            title="Toggle Mermaid Source"
          >
            <Code2 className="w-3.5 h-3.5" />
          </button>
          <button
            type="button"
            onClick={handleCopy}
            className="p-1.5 rounded hover:bg-slate-800 text-slate-400 hover:text-slate-200"
            title="Copy Mermaid Code"
          >
            {copied ? <Check className="w-3.5 h-3.5 text-emerald-400" /> : <Copy className="w-3.5 h-3.5" />}
          </button>
          {svgHtml && !showRaw && (
            <button
              type="button"
              onClick={handleDownloadSvg}
              className="p-1.5 rounded hover:bg-slate-800 text-slate-400 hover:text-slate-200"
              title="Download SVG Diagram"
            >
              <Download className="w-3.5 h-3.5" />
            </button>
          )}
        </div>
      </div>

      {showRaw || renderError ? (
        <div className="p-3 bg-slate-950 overflow-x-auto">
          {renderError && (
            <p className="text-xs text-amber-400 mb-2">
              Mermaid fallback raw view ({renderError})
            </p>
          )}
          <pre className="text-xs font-mono text-slate-300 leading-relaxed">{code}</pre>
        </div>
      ) : (
        <div className="p-4 overflow-auto max-h-[430px] bg-[radial-gradient(#e2e5ea_1px,transparent_1px)] dark:bg-[radial-gradient(#272930_1px,transparent_1px)] [background-size:16px_16px]">
          <div
            ref={svgContainerRef}
            style={{ transform: `scale(${zoom})`, transformOrigin: "top left" }}
            className="inline-block min-w-full transition-transform duration-150"
            dangerouslySetInnerHTML={{ __html: svgHtml }}
          />
        </div>
      )}
    </div>
  );
}
