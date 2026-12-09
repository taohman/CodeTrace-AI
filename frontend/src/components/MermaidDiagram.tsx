"use client";

import React, { useEffect, useId, useState } from "react";
import { Check, Code2, Copy, RotateCcw, ZoomIn, ZoomOut } from "lucide-react";

interface MermaidDiagramProps {
  code: string;
  title?: string;
}

export function MermaidDiagram({ code, title }: MermaidDiagramProps) {
  const reactId = useId().replace(/[^a-zA-Z0-9]/g, "");
  const [svgHtml, setSvgHtml] = useState<string>("");
  const [renderError, setRenderError] = useState<string | null>(null);
  const [zoom, setZoom] = useState<number>(1);
  const [showRaw, setShowRaw] = useState<boolean>(false);
  const [copied, setCopied] = useState<boolean>(false);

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
          theme: "dark",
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
  }, [code, reactId]);

  async function handleCopy() {
    await navigator.clipboard.writeText(code);
    setCopied(true);
    setTimeout(() => setCopied(false), 1800);
  }

  return (
    <div className="rounded-xl border border-slate-800 bg-slate-950/90 overflow-hidden">
      <div className="flex items-center justify-between px-3.5 py-2 border-b border-slate-800 bg-slate-900/70">
        <span className="text-xs font-medium text-slate-300 truncate">
          {title || "Generated Mermaid Architecture & Execution Diagram"}
        </span>
        <div className="flex items-center gap-1">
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
        <div className="p-4 overflow-auto max-h-[430px] bg-[radial-gradient(#1e293b_1px,transparent_1px)] [background-size:16px_16px]">
          <div
            style={{ transform: `scale(${zoom})`, transformOrigin: "top left" }}
            className="inline-block min-w-full transition-transform duration-150"
            dangerouslySetInnerHTML={{ __html: svgHtml }}
          />
        </div>
      )}
    </div>
  );
}
