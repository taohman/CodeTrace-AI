import {
  AgentAnalysisResponse,
  ConversationMessageRecord,
  ConversationSummary,
  FileDetailResponse,
  FileSymbolItem,
  GeneratedDocsResponse,
  GeneratedTestResponse,
  GitCommitDiffResponse,
  GitCommitResult,
  GitHistoryResponse,
  GitStatusResponse,
  LLMSettingsStatus,
  PlanStep,
  PreviewDiffResponse,
  ProjectAuditResponse,
  ProjectInsightsResponse,
  ProjectRecord,
  ToolExecutionRecord,
  TreeNode,
} from "@/types/agent";

const API_BASE = process.env.NEXT_PUBLIC_API_BASE_URL || "http://localhost:8000/api";

async function handleJson<T>(res: Response): Promise<T> {
  if (!res.ok) {
    const errText = await res.text();
    throw new Error(errText || `HTTP ${res.status}`);
  }
  return res.json() as Promise<T>;
}

export async function fetchProjects(): Promise<ProjectRecord[]> {
  const data = await handleJson<{ projects: ProjectRecord[] }>(await fetch(`${API_BASE}/projects`));
  return data.projects;
}

export async function importSampleProject(): Promise<ProjectRecord> {
  const data = await handleJson<{ project: ProjectRecord }>(
    await fetch(`${API_BASE}/projects/sample`, { method: "POST" })
  );
  return data.project;
}

export async function createLocalProject(name: string, local_path: string): Promise<ProjectRecord> {
  const data = await handleJson<{ project: ProjectRecord }>(
    await fetch(`${API_BASE}/projects/local`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ name, local_path }),
    })
  );
  return data.project;
}

export async function createGitProject(
  git_url: string,
  name?: string,
  branch?: string
): Promise<ProjectRecord> {
  const data = await handleJson<{ project: ProjectRecord }>(
    await fetch(`${API_BASE}/projects/git`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ git_url, name: name || undefined, branch: branch || undefined }),
    })
  );
  return data.project;
}

export async function uploadZipProject(file: File, name?: string): Promise<ProjectRecord> {
  const form = new FormData();
  form.append("file", file);
  if (name) form.append("name", name);
  const data = await handleJson<{ project: ProjectRecord }>(
    await fetch(`${API_BASE}/projects/upload-zip`, {
      method: "POST",
      body: form,
    })
  );
  return data.project;
}

export async function reindexProject(projectId: string, forceFull = false): Promise<ProjectRecord> {
  const data = await handleJson<{ project: ProjectRecord }>(
    await fetch(`${API_BASE}/projects/${projectId}/reindex?force_full=${forceFull}`, {
      method: "POST",
    })
  );
  return data.project;
}

export async function deleteProject(projectId: string): Promise<void> {
  await handleJson(await fetch(`${API_BASE}/projects/${projectId}`, { method: "DELETE" }));
}

export async function fetchProjectTree(
  projectId: string
): Promise<{ tree: TreeNode[]; files: Array<{ relative_path: string; layer: string; language: string }> }> {
  return handleJson(await fetch(`${API_BASE}/projects/${projectId}/tree`));
}

export async function fetchProjectInsights(
  projectId: string
): Promise<ProjectInsightsResponse> {
  return handleJson(await fetch(`${API_BASE}/projects/${projectId}/insights`));
}

export async function fetchProjectGitHistory(
  projectId: string,
  limit = 20
): Promise<GitHistoryResponse> {
  return handleJson(await fetch(`${API_BASE}/projects/${projectId}/git-history?limit=${limit}`));
}

export async function fetchProjectGitDiff(
  projectId: string,
  commitSha: string
): Promise<GitCommitDiffResponse> {
  return handleJson(
    await fetch(
      `${API_BASE}/projects/${projectId}/git-diff?commit_sha=${encodeURIComponent(commitSha)}`
    )
  );
}

export async function fetchProjectAudit(
  projectId: string
): Promise<ProjectAuditResponse> {
  return handleJson(await fetch(`${API_BASE}/projects/${projectId}/audit`));
}

export async function generateProjectDocs(
  projectId: string
): Promise<GeneratedDocsResponse> {
  return handleJson(
    await fetch(`${API_BASE}/projects/${projectId}/generate-docs`, {
      method: "POST",
    })
  );
}

export async function fetchProjectGitStatus(
  projectId: string
): Promise<GitStatusResponse> {
  return handleJson(await fetch(`${API_BASE}/projects/${projectId}/git-status`));
}

export async function commitProjectChanges(
  projectId: string,
  payload: { message: string; files?: string[] }
): Promise<GitCommitResult> {
  return handleJson(
    await fetch(`${API_BASE}/projects/${projectId}/git-commit`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    })
  );
}

export async function generateFileTests(
  projectId: string,
  filePath: string
): Promise<GeneratedTestResponse> {
  return handleJson(
    await fetch(`${API_BASE}/projects/${projectId}/generate-tests`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ file_path: filePath }),
    })
  );
}

export async function fetchProjectFile(projectId: string, path: string): Promise<FileDetailResponse> {
  return handleJson(
    await fetch(`${API_BASE}/projects/${projectId}/file?path=${encodeURIComponent(path)}`)
  );
}

export async function searchProjectSymbols(
  projectId: string,
  query: string,
  mode: "symbols" | "files" = "symbols"
): Promise<{ results: FileSymbolItem[] }> {
  return handleJson(
    await fetch(
      `${API_BASE}/projects/${projectId}/search?q=${encodeURIComponent(query)}&mode=${mode}`
    )
  );
}

export async function fetchLLMSettings(): Promise<LLMSettingsStatus> {
  return handleJson(await fetch(`${API_BASE}/settings/llm`));
}

export async function saveLLMSettings(payload: {
  provider: string;
  gemini_api_key?: string;
  gemini_model?: string;
  openai_api_key?: string;
  openai_base_url?: string;
  openai_model?: string;
}): Promise<LLMSettingsStatus> {
  return handleJson(
    await fetch(`${API_BASE}/settings/llm`, {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    })
  );
}

export async function fetchProjectConversations(
  projectId: string
): Promise<ConversationSummary[]> {
  const data = await handleJson<{ conversations: ConversationSummary[] }>(
    await fetch(`${API_BASE}/projects/${projectId}/conversations`)
  );
  return data.conversations;
}

export async function fetchConversationDetail(
  conversationId: string
): Promise<{ conversation: ConversationSummary; messages: ConversationMessageRecord[] }> {
  return handleJson(await fetch(`${API_BASE}/conversations/${conversationId}`));
}

export async function deleteConversation(conversationId: string): Promise<void> {
  await handleJson(
    await fetch(`${API_BASE}/conversations/${conversationId}`, { method: "DELETE" })
  );
}

export async function previewFileDiff(
  projectId: string,
  payload: {
    file_path: string;
    symbol_name?: string | null;
    start_line?: number | null;
    end_line?: number | null;
    requirement: string;
    proposed_change: string;
  }
): Promise<PreviewDiffResponse> {
  return handleJson(
    await fetch(`${API_BASE}/projects/${projectId}/preview-diff`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    })
  );
}

export async function streamAgentQuery(
  params: {
    project_id: string;
    query: string;
    conversation_id?: string | null;
  },
  callbacks: {
    onStatus?: (stage: string, message: string) => void;
    onPlan?: (plan: PlanStep[]) => void;
    onToolCall?: (toolCall: ToolExecutionRecord) => void;
    onToken?: (delta: string) => void;
    onComplete?: (response: AgentAnalysisResponse) => void;
    onError?: (err: string) => void;
  }
): Promise<void> {
  const res = await fetch(`${API_BASE}/chat/stream`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(params),
  });

  if (!res.ok || !res.body) {
    throw new Error(`Stream request failed (${res.status})`);
  }

  const reader = res.body.getReader();
  const decoder = new TextDecoder("utf-8");
  let buffer = "";

  while (true) {
    const { done, value } = await reader.read();
    if (done) break;
    buffer += decoder.decode(value, { stream: true });

    const parts = buffer.split("\n\n");
    buffer = parts.pop() || "";

    for (const block of parts) {
      const line = block.trim();
      if (!line.startsWith("data:")) continue;
      const jsonStr = line.slice(5).trim();
      if (!jsonStr) continue;
      try {
        const evt = JSON.parse(jsonStr);
        if (evt.type === "status") {
          callbacks.onStatus?.(evt.stage, evt.message);
        } else if (evt.type === "plan") {
          callbacks.onPlan?.(evt.plan);
        } else if (evt.type === "tool_call") {
          callbacks.onToolCall?.(evt.tool_call);
        } else if (evt.type === "token") {
          callbacks.onToken?.(evt.delta || "");
        } else if (evt.type === "complete") {
          callbacks.onComplete?.(evt.response);
        } else if (evt.type === "error") {
          callbacks.onError?.(evt.message || "Unknown agent error");
        }
      } catch {
        // Ignore malformed partial chunk
      }
    }
  }
}
