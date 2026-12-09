"use client";

import React, { useState } from "react";
import { Archive, FolderGit2, GitBranch, KeyRound, Sparkles, X } from "lucide-react";
import {
  createGitProject,
  createLocalProject,
  importSampleProject,
  saveLLMSettings,
  uploadZipProject,
} from "@/lib/api";
import { LLMSettingsStatus, ProjectRecord } from "@/types/agent";

interface ImportProjectModalProps {
  open: boolean;
  onClose: () => void;
  onImported: (project: ProjectRecord) => void;
}

export function ImportProjectModal({ open, onClose, onImported }: ImportProjectModalProps) {
  const [tab, setTab] = useState<"sample" | "zip" | "local" | "git">("sample");
  const [name, setName] = useState("");
  const [localPath, setLocalPath] = useState("");
  const [gitUrl, setGitUrl] = useState("");
  const [gitBranch, setGitBranch] = useState("");
  const [zipFile, setZipFile] = useState<File | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  if (!open) return null;

  async function handleSubmit(e: React.FormEvent) {
    e.preventDefault();
    setLoading(true);
    setError(null);
    try {
      let proj: ProjectRecord;
      if (tab === "sample") {
        proj = await importSampleProject();
      } else if (tab === "local") {
        proj = await createLocalProject(name, localPath);
      } else if (tab === "git") {
        proj = await createGitProject(gitUrl, name, gitBranch);
      } else {
        if (!zipFile) throw new Error("Please select a .zip source archive");
        proj = await uploadZipProject(zipFile, name);
      }
      onImported(proj);
      onClose();
    } catch (err: unknown) {
      setError(err instanceof Error ? err.message : "Failed to import codebase");
    } finally {
      setLoading(false);
    }
  }

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/70 backdrop-blur-sm p-4">
      <div className="w-full max-w-lg rounded-2xl border border-slate-800 bg-slate-900 shadow-2xl overflow-hidden">
        <div className="flex items-center justify-between px-5 py-3.5 border-b border-slate-800">
          <h3 className="text-sm font-semibold text-white">Import & Index Codebase</h3>
          <button
            type="button"
            onClick={onClose}
            className="p-1 rounded hover:bg-slate-800 text-slate-400"
          >
            <X className="w-4 h-4" />
          </button>
        </div>

        <div className="grid grid-cols-4 gap-1 p-2 bg-slate-950/60 border-b border-slate-800 text-xs">
          {[
            { id: "sample", label: "Sample App", icon: Sparkles },
            { id: "zip", label: "Upload ZIP", icon: Archive },
            { id: "local", label: "Local Folder", icon: FolderGit2 },
            { id: "git", label: "Git Repo URL", icon: GitBranch },
          ].map(({ id, label, icon: Icon }) => (
            <button
              key={id}
              type="button"
              onClick={() => setTab(id as typeof tab)}
              className={`flex items-center justify-center gap-1.5 py-2 rounded-lg font-medium transition-colors ${
                tab === id
                  ? "bg-indigo-600 text-white"
                  : "text-slate-400 hover:bg-slate-800 hover:text-slate-200"
              }`}
            >
              <Icon className="w-3.5 h-3.5" />
              {label}
            </button>
          ))}
        </div>

        <form onSubmit={handleSubmit} className="p-5 space-y-4">
          {tab === "sample" && (
            <div className="p-3.5 rounded-xl bg-indigo-500/10 border border-indigo-500/30 text-xs text-slate-200 space-y-1.5">
              <div className="font-semibold text-indigo-300">
                ShopFlow Commerce Fullstack (React/TSX + FastAPI + SQLAlchemy)
              </div>
              <p className="text-slate-300 leading-relaxed">
                Includes realistic Authentication, User Profile, and Order Checkout flows across Frontend, Backend, and Database with Git commit history — ready to test all 4 Use Cases immediately.
              </p>
            </div>
          )}

          {tab !== "sample" && (
            <div>
              <label className="block text-xs text-slate-400 mb-1">Project Display Name</label>
              <input
                type="text"
                value={name}
                onChange={(e) => setName(e.target.value)}
                placeholder="Optional project name"
                className="w-full px-3 py-2 text-xs rounded-lg bg-slate-950 border border-slate-800 text-white"
              />
            </div>
          )}

          {tab === "zip" && (
            <div>
              <label className="block text-xs text-slate-400 mb-1">Source Code Archive (.zip)</label>
              <input
                type="file"
                accept=".zip"
                onChange={(e) => setZipFile(e.target.files?.[0] || null)}
                required
                className="w-full text-xs text-slate-300 file:mr-3 file:py-1.5 file:px-3 file:rounded-lg file:border-0 file:bg-indigo-600 file:text-white"
              />
            </div>
          )}

          {tab === "local" && (
            <div>
              <label className="block text-xs text-slate-400 mb-1">Absolute Local Folder Path</label>
              <input
                type="text"
                value={localPath}
                onChange={(e) => setLocalPath(e.target.value)}
                placeholder="/home/user/projects/my-fullstack-app"
                required
                className="w-full px-3 py-2 text-xs font-mono rounded-lg bg-slate-950 border border-slate-800 text-white"
              />
            </div>
          )}

          {tab === "git" && (
            <>
              <div>
                <label className="block text-xs text-slate-400 mb-1">Git Repository URL</label>
                <input
                  type="text"
                  value={gitUrl}
                  onChange={(e) => setGitUrl(e.target.value)}
                  placeholder="https://github.com/org/repo.git"
                  required
                  className="w-full px-3 py-2 text-xs font-mono rounded-lg bg-slate-950 border border-slate-800 text-white"
                />
              </div>
              <div>
                <label className="block text-xs text-slate-400 mb-1">Branch (Optional)</label>
                <input
                  type="text"
                  value={gitBranch}
                  onChange={(e) => setGitBranch(e.target.value)}
                  placeholder="main"
                  className="w-full px-3 py-2 text-xs font-mono rounded-lg bg-slate-950 border border-slate-800 text-white"
                />
              </div>
            </>
          )}

          {error && (
            <div className="p-2.5 rounded-lg bg-rose-500/15 border border-rose-500/40 text-xs text-rose-200">
              {error}
            </div>
          )}

          <div className="flex justify-end gap-2 pt-2">
            <button
              type="button"
              onClick={onClose}
              className="px-3.5 py-2 text-xs rounded-lg border border-slate-700 text-slate-300 hover:bg-slate-800"
            >
              Cancel
            </button>
            <button
              type="submit"
              disabled={loading}
              className="px-4 py-2 text-xs font-medium rounded-lg bg-indigo-600 hover:bg-indigo-500 disabled:opacity-50 text-white"
            >
              {loading ? "Scanning & Building AST Index..." : "Import & Build Index"}
            </button>
          </div>
        </form>
      </div>
    </div>
  );
}

interface LLMSettingsModalProps {
  open: boolean;
  initialStatus: LLMSettingsStatus | null;
  onClose: () => void;
  onSaved: (status: LLMSettingsStatus) => void;
}

export function LLMSettingsModal({
  open,
  initialStatus,
  onClose,
  onSaved,
}: LLMSettingsModalProps) {
  const [provider, setProvider] = useState(initialStatus?.provider || "auto");
  const [geminiKey, setGeminiKey] = useState("");
  const [geminiModel, setGeminiModel] = useState(initialStatus?.gemini_model || "gemini-3.5-flash-lite");
  const [openaiKey, setOpenaiKey] = useState("");
  const [openaiBaseUrl, setOpenaiBaseUrl] = useState(initialStatus?.openai_base_url || "");
  const [openaiModel, setOpenaiModel] = useState(initialStatus?.openai_model || "gpt-4o-mini");
  const [saving, setSaving] = useState(false);

  if (!open) return null;

  async function handleSave(e: React.FormEvent) {
    e.preventDefault();
    setSaving(true);
    try {
      const updated = await saveLLMSettings({
        provider,
        gemini_api_key: geminiKey || undefined,
        gemini_model: geminiModel,
        openai_api_key: openaiKey || undefined,
        openai_base_url: openaiBaseUrl || undefined,
        openai_model: openaiModel,
      });
      onSaved(updated);
      onClose();
    } finally {
      setSaving(false);
    }
  }

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/70 backdrop-blur-sm p-4">
      <div className="w-full max-w-md rounded-2xl border border-slate-800 bg-slate-900 shadow-2xl overflow-hidden">
        <div className="flex items-center justify-between px-5 py-3.5 border-b border-slate-800">
          <h3 className="text-sm font-semibold text-white flex items-center gap-2">
            <KeyRound className="w-4 h-4 text-indigo-400" />
            AI Agent LLM Synthesis Settings
          </h3>
          <button
            type="button"
            onClick={onClose}
            className="p-1 rounded hover:bg-slate-800 text-slate-400"
          >
            <X className="w-4 h-4" />
          </button>
        </div>

        <form onSubmit={handleSave} className="p-5 space-y-3.5 text-xs">
          <div>
            <label className="block text-slate-400 mb-1">Active Reasoning Provider</label>
            <select
              value={provider}
              onChange={(e) => setProvider(e.target.value)}
              className="w-full px-3 py-2 rounded-lg bg-slate-950 border border-slate-800 text-white"
            >
              <option value="auto">Auto (Gemini / OpenAI if key set, else Deterministic AST Graph)</option>
              <option value="gemini">Google Gemini</option>
              <option value="openai">OpenAI / Compatible Endpoint</option>
            </select>
          </div>

          <div className="p-3 rounded-xl bg-slate-950/70 border border-slate-800 space-y-2">
            <div className="font-semibold text-slate-300">
              Google Gemini{" "}
              {initialStatus?.gemini_configured && (
                <span className="text-emerald-400 font-normal">(Key Configured)</span>
              )}
            </div>
            <input
              type="password"
              value={geminiKey}
              onChange={(e) => setGeminiKey(e.target.value)}
              placeholder="GEMINI_API_KEY (leave blank to keep current)"
              className="w-full px-2.5 py-1.5 rounded bg-slate-900 border border-slate-800 text-white"
            />
            <input
              type="text"
              value={geminiModel}
              onChange={(e) => setGeminiModel(e.target.value)}
              placeholder="gemini-3.5-flash-lite"
              className="w-full px-2.5 py-1.5 rounded bg-slate-900 border border-slate-800 text-white font-mono"
            />
          </div>

          <div className="p-3 rounded-xl bg-slate-950/70 border border-slate-800 space-y-2">
            <div className="font-semibold text-slate-300">
              OpenAI / Compatible{" "}
              {initialStatus?.openai_configured && (
                <span className="text-emerald-400 font-normal">(Key Configured)</span>
              )}
            </div>
            <input
              type="password"
              value={openaiKey}
              onChange={(e) => setOpenaiKey(e.target.value)}
              placeholder="OPENAI_API_KEY (leave blank to keep current)"
              className="w-full px-2.5 py-1.5 rounded bg-slate-900 border border-slate-800 text-white"
            />
            <input
              type="text"
              value={openaiModel}
              onChange={(e) => setOpenaiModel(e.target.value)}
              placeholder="gpt-4o-mini"
              className="w-full px-2.5 py-1.5 rounded bg-slate-900 border border-slate-800 text-white font-mono"
            />
            <input
              type="text"
              value={openaiBaseUrl}
              onChange={(e) => setOpenaiBaseUrl(e.target.value)}
              placeholder="Optional Base URL"
              className="w-full px-2.5 py-1.5 rounded bg-slate-900 border border-slate-800 text-white font-mono"
            />
          </div>

          <div className="flex justify-end gap-2 pt-2">
            <button
              type="button"
              onClick={onClose}
              className="px-3.5 py-2 rounded-lg border border-slate-700 text-slate-300"
            >
              Cancel
            </button>
            <button
              type="submit"
              disabled={saving}
              className="px-4 py-2 font-medium rounded-lg bg-indigo-600 hover:bg-indigo-500 text-white"
            >
              {saving ? "Saving..." : "Save Configuration"}
            </button>
          </div>
        </form>
      </div>
    </div>
  );
}
