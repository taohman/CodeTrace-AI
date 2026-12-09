"use client";

import React, { useState } from "react";
import {
  ChevronDown,
  ChevronRight,
  Code,
  FileCode2,
  Folder,
  FolderOpen,
  History,
  MessageSquare,
  Plus,
  Search,
  Trash2,
} from "lucide-react";
import { ConversationSummary, FileSymbolItem, TreeNode } from "@/types/agent";
import { searchProjectSymbols } from "@/lib/api";

interface CodeExplorerPaneProps {
  projectId: string | null;
  tree: TreeNode[];
  selectedFilePath: string | null;
  onSelectFile: (filePath: string, startLine?: number, endLine?: number) => void;
  leftMode: "explorer" | "history";
  onLeftModeChange: (mode: "explorer" | "history") => void;
  conversations: ConversationSummary[];
  activeConversationId: string | null;
  onSelectConversation: (conversationId: string) => void;
  onDeleteConversation: (conversationId: string) => void;
  onNewConversation: () => void;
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
  leftMode,
  onLeftModeChange,
  conversations,
  activeConversationId,
  onSelectConversation,
  onDeleteConversation,
  onNewConversation,
}: CodeExplorerPaneProps) {
  const [searchQuery, setSearchQuery] = useState("");
  const [searchMode, setSearchMode] = useState<"symbols" | "files">("symbols");
  const [searchResults, setSearchResults] = useState<FileSymbolItem[]>([]);
  const [searching, setSearching] = useState(false);
  const [layerFilter, setLayerFilter] = useState<string>("ALL");
  const [historyFilter, setHistoryFilter] = useState<string>("");

  function filterTreeByLayer(nodes: TreeNode[], layer: string): TreeNode[] {
    if (layer === "ALL") return nodes;
    const result: TreeNode[] = [];
    for (const node of nodes) {
      if (node.type === "folder") {
        const filteredChildren = filterTreeByLayer(node.children || [], layer);
        if (filteredChildren.length > 0) {
          result.push({ ...node, children: filteredChildren });
        }
      } else if ((node.layer || "shared") === layer) {
        result.push(node);
      }
    }
    return result;
  }

  const displayedTree = filterTreeByLayer(tree, layerFilter);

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

  function groupConversations(items: ConversationSummary[]) {
    const filtered = historyFilter.trim()
      ? items.filter((c) => c.title.toLowerCase().includes(historyFilter.trim().toLowerCase()))
      : items;
    const now = Date.now();
    const oneDay = 86_400_000;
    const today: ConversationSummary[] = [];
    const week: ConversationSummary[] = [];
    const older: ConversationSummary[] = [];
    for (const c of filtered) {
      const ts = new Date(c.updated_at).getTime();
      const diff = now - ts;
      if (diff <= oneDay) today.push(c);
      else if (diff <= 7 * oneDay) week.push(c);
      else older.push(c);
    }
    return [
      { label: "Hôm nay", items: today },
      { label: "7 ngày qua", items: week },
      { label: "Trước đó", items: older },
    ].filter((g) => g.items.length > 0);
  }

  return (
    <aside className="flex flex-col h-full bg-[var(--ct-bg-panel)] border-r border-[var(--ct-border)]">
      {/* Top Mode Switcher: Explorer | History List */}
      <div className="px-3 pt-3 pb-2 border-b border-[var(--ct-border)] space-y-2.5">
        <div className="grid grid-cols-2 gap-1 rounded-xl bg-[var(--ct-bg-code)] p-1 border border-[var(--ct-border)]">
          <button
            type="button"
            onClick={() => onLeftModeChange("explorer")}
            className={`flex items-center justify-center gap-1.5 py-1.5 rounded-lg text-[11px] font-medium transition-all ${
              leftMode === "explorer"
                ? "bg-indigo-500/20 text-indigo-300 border border-indigo-500/30"
                : "text-slate-400 hover:text-slate-200 border border-transparent"
            }`}
          >
            <Folder className="w-3.5 h-3.5" />
            Explorer
          </button>
          <button
            type="button"
            onClick={() => onLeftModeChange("history")}
            className={`flex items-center justify-center gap-1.5 py-1.5 rounded-lg text-[11px] font-medium transition-all ${
              leftMode === "history"
                ? "bg-indigo-500/20 text-indigo-300 border border-indigo-500/30"
                : "text-slate-400 hover:text-slate-200 border border-transparent"
            }`}
          >
            <History className="w-3.5 h-3.5" />
            History
            {conversations.length > 0 && (
              <span className="text-[10px] px-1.5 rounded-full bg-slate-800 text-slate-300">
                {conversations.length}
              </span>
            )}
          </button>
        </div>

        {leftMode === "explorer" ? (
          <>
            <div className="flex items-center justify-between">
              <span className="text-[10px] font-semibold uppercase tracking-widest text-slate-400">
                Codebase Tree
              </span>
              <div className="flex rounded-lg bg-[var(--ct-bg-code)] p-0.5 border border-[var(--ct-border)] text-[10px]">
                <button
                  type="button"
                  onClick={() => handleSearch(searchQuery, "symbols")}
                  className={`px-2 py-0.5 rounded-md font-medium transition-all ${
                    searchMode === "symbols"
                      ? "bg-indigo-500/20 text-indigo-300 border border-indigo-500/30"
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
                      ? "bg-indigo-500/20 text-indigo-300 border border-indigo-500/30"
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
                className="w-full pl-8 pr-3 py-2 text-xs rounded-xl bg-[var(--ct-bg-code)] border border-[var(--ct-border)] text-slate-200 placeholder-slate-500 focus:outline-none focus:border-indigo-500/60 transition-colors"
              />
            </div>

            <div className="flex items-center gap-1 flex-wrap">
              {[
                { id: "ALL", label: "All" },
                { id: "frontend", label: "FE" },
                { id: "backend", label: "BE" },
                { id: "database", label: "DB" },
                { id: "test", label: "TEST" },
              ].map((item) => (
                <button
                  key={item.id}
                  type="button"
                  onClick={() => setLayerFilter(item.id)}
                  className={`px-2 py-0.5 rounded-md text-[10px] font-medium border transition-colors ${
                    layerFilter === item.id
                      ? "bg-indigo-500/20 text-indigo-300 border-indigo-500/35"
                      : "bg-transparent text-slate-400 border-[var(--ct-border)] hover:bg-slate-800/50"
                  }`}
                >
                  {item.label}
                </button>
              ))}
            </div>
          </>
        ) : (
          <div className="space-y-2">
            <button
              type="button"
              onClick={onNewConversation}
              className="w-full flex items-center justify-center gap-1.5 py-2 px-3 rounded-xl bg-indigo-600 hover:bg-indigo-500 text-white text-xs font-medium transition-colors"
            >
              <Plus className="w-3.5 h-3.5" />
              Cuộc phân tích mới
            </button>
            <div className="relative">
              <Search className="w-3.5 h-3.5 text-slate-500 absolute left-3 top-2.5" />
              <input
                type="text"
                value={historyFilter}
                onChange={(e) => setHistoryFilter(e.target.value)}
                placeholder="Tìm trong lịch sử hội thoại..."
                className="w-full pl-8 pr-3 py-1.5 text-xs rounded-xl bg-[var(--ct-bg-code)] border border-[var(--ct-border)] text-slate-200 placeholder-slate-500 focus:outline-none focus:border-indigo-500/60 transition-colors"
              />
            </div>
          </div>
        )}
      </div>

      <div className="flex-1 overflow-y-auto p-2">
        {leftMode === "history" ? (
          conversations.length === 0 ? (
            <div className="text-xs text-slate-500 text-center py-10 px-4">
              Chưa có lịch sử hội thoại nào cho dự án này.
            </div>
          ) : (
            <div className="space-y-4 px-0.5">
              {groupConversations(conversations).map((group) => (
                <div key={group.label} className="space-y-1">
                  <div className="px-2 text-[10px] font-semibold uppercase tracking-wider text-slate-500">
                    {group.label}
                  </div>
                  <div className="space-y-0.5">
                    {group.items.map((c) => {
                      const isActive = activeConversationId === c.id;
                      return (
                        <div
                          key={c.id}
                          className={`group flex items-center gap-1.5 px-2 py-2 rounded-xl transition-colors ${
                            isActive
                              ? "bg-indigo-500/20 text-indigo-200 border border-indigo-500/30"
                              : "hover:bg-slate-800/60 text-slate-300 border border-transparent"
                          }`}
                        >
                          <button
                            type="button"
                            onClick={() => onSelectConversation(c.id)}
                            className="flex-1 min-w-0 flex items-start gap-2 text-left"
                          >
                            <MessageSquare className="w-3.5 h-3.5 mt-0.5 text-slate-400 shrink-0" />
                            <div className="min-w-0 flex-1">
                              <div className="text-xs font-medium truncate leading-snug">
                                {c.title}
                              </div>
                              <div className="text-[10px] text-slate-500 mt-0.5">
                                {new Date(c.updated_at).toLocaleString("vi-VN", {
                                  hour: "2-digit",
                                  minute: "2-digit",
                                  day: "2-digit",
                                  month: "2-digit",
                                })}
                              </div>
                            </div>
                          </button>
                          <button
                            type="button"
                            onClick={() => onDeleteConversation(c.id)}
                            className="opacity-0 group-hover:opacity-100 p-1 rounded hover:bg-rose-500/20 text-slate-500 hover:text-rose-400 transition-all shrink-0"
                            title="Xóa hội thoại"
                          >
                            <Trash2 className="w-3.5 h-3.5" />
                          </button>
                        </div>
                      );
                    })}
                  </div>
                </div>
              ))}
            </div>
          )
        ) : searchQuery.trim().length >= 2 ? (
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
        ) : displayedTree.length === 0 ? (
          <div className="text-xs text-slate-500 text-center py-10 px-4">
            {tree.length === 0
              ? "Chọn hoặc import dự án để duyệt cây thư mục đã index AST."
              : "Không có file nào thuộc layer đã chọn."}
          </div>
        ) : (
          <div className="space-y-0.5">
            {displayedTree.map((node) => (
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
