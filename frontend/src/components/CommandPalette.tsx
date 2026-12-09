"use client";

import React, { useEffect, useRef, useState } from "react";
import { Code, FileCode2, Search, Sparkles, X } from "lucide-react";
import { searchProjectSymbols } from "@/lib/api";
import { FileSymbolItem } from "@/types/agent";

interface CommandPaletteProps {
  open: boolean;
  projectId: string | null;
  onClose: () => void;
  onSelectFile: (filePath: string, startLine?: number, endLine?: number) => void;
  onTriggerPrompt: (prompt: string) => void;
}

const QUICK_AI_ACTIONS = [
  {
    label: "Tổng quan kiến trúc & mục tiêu dự án",
    prompt: "Dự án này đang làm về cái gì? Phân tích kiến trúc tổng thể và các luồng chính.",
  },
  {
    label: "Truy vết luồng xử lý chính (Frontend → Backend → Database)",
    prompt: "Truy vết luồng xử lý chính của hệ thống từ Frontend đến Backend và Database.",
  },
  {
    label: "Phân tích các module có rủi ro tác động cao",
    prompt: "Những module hoặc service nào quan trọng nhất và có nhiều thành phần phụ thuộc nhất trong dự án?",
  },
];

export function CommandPalette({
  open,
  projectId,
  onClose,
  onSelectFile,
  onTriggerPrompt,
}: CommandPaletteProps) {
  const inputRef = useRef<HTMLInputElement | null>(null);
  const [query, setQuery] = useState("");
  const [symbols, setSymbols] = useState<FileSymbolItem[]>([]);
  const [files, setFiles] = useState<FileSymbolItem[]>([]);
  const [loading, setLoading] = useState(false);

  useEffect(() => {
    if (open) {
      setQuery("");
      setSymbols([]);
      setFiles([]);
      setTimeout(() => inputRef.current?.focus(), 40);
    }
  }, [open]);

  useEffect(() => {
    if (!open || !projectId || query.trim().length < 2) {
      setSymbols([]);
      setFiles([]);
      return;
    }
    const timer = setTimeout(async () => {
      setLoading(true);
      try {
        const [symRes, fileRes] = await Promise.all([
          searchProjectSymbols(projectId, query.trim(), "symbols"),
          searchProjectSymbols(projectId, query.trim(), "files"),
        ]);
        setSymbols((symRes.results || []).slice(0, 6));
        setFiles((fileRes.results || []).slice(0, 5));
      } catch {
        // Ignore transient search error
      } finally {
        setLoading(false);
      }
    }, 180);
    return () => clearTimeout(timer);
  }, [query, open, projectId]);

  if (!open) return null;

  return (
    <div
      className="fixed inset-0 z-50 flex items-start justify-center pt-[12vh] bg-black/75 backdrop-blur-md p-4"
      onClick={onClose}
    >
      <div
        className="w-full max-w-2xl rounded-2xl border border-slate-700/80 bg-slate-900/95 shadow-2xl shadow-indigo-950/50 overflow-hidden"
        onClick={(e) => e.stopPropagation()}
      >
        <div className="flex items-center gap-3 px-4 py-3 border-b border-slate-800">
          <Search className="w-4 h-4 text-indigo-400 shrink-0" />
          <input
            ref={inputRef}
            type="text"
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            placeholder="Tìm nhanh file, class, function, route hoặc chạy phân tích AI..."
            className="flex-1 bg-transparent text-sm text-white placeholder-slate-500 focus:outline-none"
          />
          <button
            type="button"
            onClick={onClose}
            className="p-1 rounded hover:bg-slate-800 text-slate-400"
          >
            <X className="w-4 h-4" />
          </button>
        </div>

        <div className="max-h-[55vh] overflow-y-auto p-3 space-y-4">
          {query.trim().length < 2 ? (
            <div className="space-y-2">
              <div className="text-[10px] font-semibold uppercase tracking-wider text-slate-400 px-2">
                Quick AI Investigations
              </div>
              {QUICK_AI_ACTIONS.map((act, idx) => (
                <button
                  key={idx}
                  type="button"
                  onClick={() => {
                    onTriggerPrompt(act.prompt);
                    onClose();
                  }}
                  className="w-full text-left px-3 py-2.5 rounded-xl hover:bg-indigo-500/15 border border-transparent hover:border-indigo-500/30 flex items-center gap-2.5 transition-colors"
                >
                  <Sparkles className="w-4 h-4 text-indigo-400 shrink-0" />
                  <span className="text-xs text-slate-200">{act.label}</span>
                </button>
              ))}
            </div>
          ) : (
            <>
              {loading && (
                <div className="text-xs text-slate-400 px-2 py-2">
                  Searching AST & Hybrid Codebase Index...
                </div>
              )}

              {symbols.length > 0 && (
                <div className="space-y-1">
                  <div className="text-[10px] font-semibold uppercase tracking-wider text-slate-400 px-2">
                    Symbols ({symbols.length})
                  </div>
                  {symbols.map((s, idx) => (
                    <button
                      key={`${s.qualified_name}_${idx}`}
                      type="button"
                      onClick={() => {
                        if (s.relative_path) {
                          onSelectFile(s.relative_path, s.start_line, s.end_line);
                        }
                        onClose();
                      }}
                      className="w-full text-left px-3 py-2 rounded-xl hover:bg-slate-800/80 flex items-center justify-between gap-2"
                    >
                      <div className="min-w-0">
                        <div className="text-xs font-mono font-semibold text-indigo-300 flex items-center gap-1.5 truncate">
                          <Code className="w-3.5 h-3.5 shrink-0" />
                          {s.qualified_name}
                        </div>
                        <div className="text-[11px] text-slate-400 truncate">
                          {s.relative_path}:L{s.start_line}
                        </div>
                      </div>
                      <span className="text-[10px] px-2 py-0.5 rounded bg-slate-800 text-slate-300 shrink-0">
                        {s.kind}
                      </span>
                    </button>
                  ))}
                </div>
              )}

              {files.length > 0 && (
                <div className="space-y-1">
                  <div className="text-[10px] font-semibold uppercase tracking-wider text-slate-400 px-2">
                    Files ({files.length})
                  </div>
                  {files.map((f, idx) => {
                    const fp = f.relative_path || "";
                    return (
                      <button
                        key={`${fp}_${idx}`}
                        type="button"
                        onClick={() => {
                          onSelectFile(fp);
                          onClose();
                        }}
                        className="w-full text-left px-3 py-2 rounded-xl hover:bg-slate-800/80 flex items-center justify-between gap-2"
                      >
                        <span className="text-xs font-mono text-slate-200 flex items-center gap-1.5 truncate">
                          <FileCode2 className="w-3.5 h-3.5 text-emerald-400 shrink-0" />
                          {fp}
                        </span>
                        {f.layer && (
                          <span className="text-[10px] uppercase px-1.5 py-0.5 rounded bg-slate-800 text-slate-400">
                            {f.layer}
                          </span>
                        )}
                      </button>
                    );
                  })}
                </div>
              )}

              {!loading && symbols.length === 0 && files.length === 0 && (
                <div className="text-xs text-slate-500 text-center py-6">
                  No indexed files or symbols matched &ldquo;{query}&rdquo;.
                </div>
              )}
            </>
          )}
        </div>
      </div>
    </div>
  );
}
