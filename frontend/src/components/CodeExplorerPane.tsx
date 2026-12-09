"use client";

import React, { useState } from "react";
import {
  ChevronDown,
  ChevronRight,
  Code,
  FileCode2,
  Folder,
  FolderOpen,
  Search,
} from "lucide-react";
import { FileSymbolItem, TreeNode } from "@/types/agent";
import { searchProjectSymbols } from "@/lib/api";

interface CodeExplorerPaneProps {
  projectId: string | null;
  tree: TreeNode[];
  selectedFilePath: string | null;
  onSelectFile: (filePath: string, startLine?: number, endLine?: number) => void;
}

const LAYER_BADGE: Record<string, string> = {
  frontend: "bg-sky-500/15 text-sky-300 border-sky-500/30",
  backend: "bg-indigo-500/15 text-indigo-300 border-indigo-500/30",
  database: "bg-emerald-500/15 text-emerald-300 border-emerald-500/30",
  test: "bg-purple-500/15 text-purple-300 border-purple-500/30",
  config: "bg-slate-700/40 text-slate-300 border-slate-600/40",
  shared: "bg-amber-500/15 text-amber-300 border-amber-500/30",
};

const LAYER_SHORT: Record<string, string> = {
  frontend: "FE",
  backend: "BE",
  database: "DB",
  test: "TEST",
  config: "CFG",
  shared: "SHR",
};

function TreeItemRow({
  node,
  depth,
  selectedFilePath,
  onSelectFile,
}: {
  node: TreeNode;
  depth: number;
  selectedFilePath: string | null;
  onSelectFile: (fp: string) => void;
}) {
  const [open, setOpen] = useState<boolean>(depth < 2);

  if (node.type === "folder") {
    return (
      <div>
        <button
          type="button"
          onClick={() => setOpen((o) => !o)}
          style={{ paddingLeft: `${depth * 12 + 8}px` }}
          className="w-full flex items-center gap-1.5 py-1 pr-2 text-xs text-slate-300 hover:bg-slate-800/70 rounded transition-colors text-left"
        >
          {open ? (
            <ChevronDown className="w-3.5 h-3.5 text-slate-500 shrink-0" />
          ) : (
            <ChevronRight className="w-3.5 h-3.5 text-slate-500 shrink-0" />
          )}
          {open ? (
            <FolderOpen className="w-3.5 h-3.5 text-amber-400/90 shrink-0" />
          ) : (
            <Folder className="w-3.5 h-3.5 text-amber-400/80 shrink-0" />
          )}
          <span className="truncate font-medium">{node.name}</span>
        </button>
        {open &&
          node.children?.map((child) => (
            <TreeItemRow
              key={child.path}
              node={child}
              depth={depth + 1}
              selectedFilePath={selectedFilePath}
              onSelectFile={onSelectFile}
            />
          ))}
      </div>
    );
  }

  const isSelected = selectedFilePath === node.path;
  const badgeStyle = LAYER_BADGE[node.layer || "shared"] || LAYER_BADGE.shared;

  return (
    <button
      type="button"
      onClick={() => onSelectFile(node.path)}
      style={{ paddingLeft: `${depth * 12 + 20}px` }}
      className={`w-full flex items-center justify-between gap-1.5 py-1 pr-2 text-xs rounded transition-colors text-left ${
        isSelected
          ? "bg-indigo-500/20 text-indigo-200 font-medium"
          : "text-slate-400 hover:bg-slate-800/60 hover:text-slate-200"
      }`}
    >
      <span className="flex items-center gap-1.5 min-w-0">
        <FileCode2 className="w-3.5 h-3.5 text-slate-500 shrink-0" />
        <span className="truncate">{node.name}</span>
      </span>
      {node.layer && (
        <span className={`text-[9px] px-1 py-0.2 rounded border shrink-0 ${badgeStyle}`}>
          {LAYER_SHORT[node.layer] || node.layer}
        </span>
      )}
    </button>
  );
}

export function CodeExplorerPane({
  projectId,
  tree,
  selectedFilePath,
  onSelectFile,
}: CodeExplorerPaneProps) {
  const [searchQuery, setSearchQuery] = useState("");
  const [searchMode, setSearchMode] = useState<"symbols" | "files">("symbols");
  const [searchResults, setSearchResults] = useState<FileSymbolItem[]>([]);
  const [searching, setSearching] = useState(false);

  async function handleSearch(q: string, mode: "symbols" | "files") {
    setSearchQuery(q);
    setSearchMode(mode);
    if (!projectId || q.trim().length < 2) {
      setSearchResults([]);
      return;
    }
    setSearching(true);
    try {
      const res = await searchProjectSymbols(projectId, q.trim(), mode);
      setSearchResults(res.results || []);
    } catch {
      setSearchResults([]);
    } finally {
      setSearching(false);
    }
  }

  return (
    <aside className="flex flex-col h-full bg-[#090C14]/95 border-r border-white/[0.07]">
      <div className="p-3.5 border-b border-white/[0.07] space-y-2.5">
        <div className="flex items-center justify-between">
          <span className="text-[11px] font-semibold uppercase tracking-widest text-slate-400">
            Explorer
          </span>
          <div className="flex rounded-lg bg-[#05070B] p-0.5 border border-white/[0.08] text-[10px]">
            <button
              type="button"
              onClick={() => handleSearch(searchQuery, "symbols")}
              className={`px-2 py-0.5 rounded-md font-medium transition-all ${
                searchMode === "symbols"
                  ? "bg-indigo-500/25 text-indigo-200 border border-indigo-500/30"
                  : "text-slate-400 hover:text-slate-200"
              }`}
            >
              Symbols
            </button>
            <button
              type="button"
              onClick={() => handleSearch(searchQuery, "files")}
              className={`px-2 py-0.5 rounded-md font-medium transition-all ${
                searchMode === "files"
                  ? "bg-indigo-500/25 text-indigo-200 border border-indigo-500/30"
                  : "text-slate-400 hover:text-slate-200"
              }`}
            >
              Files
            </button>
          </div>
        </div>

        <div className="relative">
          <Search className="w-3.5 h-3.5 text-slate-500 absolute left-3 top-2.5" />
          <input
            type="text"
            value={searchQuery}
            onChange={(e) => handleSearch(e.target.value, searchMode)}
            placeholder={
              searchMode === "symbols"
                ? "Tìm class, function, route..."
                : "Tìm file theo tên hoặc từ khóa..."
            }
            className="w-full pl-8 pr-3 py-2 text-xs rounded-xl bg-[#05070B] border border-white/[0.08] text-slate-200 placeholder-slate-500 focus:outline-none focus:border-indigo-500/60 transition-colors"
          />
        </div>
      </div>

      <div className="flex-1 overflow-y-auto p-2">
        {searchQuery.trim().length >= 2 ? (
          <div className="space-y-1">
            <div className="text-[11px] text-slate-500 px-2 py-1">
              {searching
                ? "Searching index..."
                : `${searchResults.length} indexed ${searchMode} matched`}
            </div>
            {searchResults.map((item, idx) => {
              const fp = item.relative_path || "";
              return (
                <button
                  key={`${fp}_${item.qualified_name}_${idx}`}
                  type="button"
                  onClick={() => onSelectFile(fp, item.start_line, item.end_line)}
                  className="w-full text-left p-2 rounded-lg hover:bg-slate-800/80 border border-transparent hover:border-slate-700/60 transition-colors"
                >
                  <div className="flex items-center justify-between gap-1">
                    <span className="text-xs font-mono font-medium text-indigo-300 truncate flex items-center gap-1">
                      <Code className="w-3 h-3 shrink-0" />
                      {item.qualified_name || fp.split("/").pop()}
                    </span>
                    {item.kind && (
                      <span className="text-[10px] px-1.5 py-0.2 rounded bg-slate-800 text-slate-400">
                        {item.kind}
                      </span>
                    )}
                  </div>
                  <div className="text-[11px] text-slate-500 truncate mt-0.5">
                    {fp}
                    {item.start_line ? `:L${item.start_line}` : ""}
                  </div>
                </button>
              );
            })}
          </div>
        ) : tree.length === 0 ? (
          <div className="text-xs text-slate-500 text-center py-10 px-4">
            Select or import a project to browse its AST-indexed directory tree.
          </div>
        ) : (
          <div className="space-y-0.5">
            {tree.map((node) => (
              <TreeItemRow
                key={node.path}
                node={node}
                depth={0}
                selectedFilePath={selectedFilePath}
                onSelectFile={(fp) => onSelectFile(fp)}
              />
            ))}
          </div>
        )}
      </div>
    </aside>
  );
}
