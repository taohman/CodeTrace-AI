"use client";

import React from "react";

interface MarkdownRendererProps {
  content: string;
  onOpenFileRef?: (filePath: string, startLine?: number, endLine?: number) => void;
}

const FILE_REF_REGEX = /^([A-Za-z0-9_./-]+\.(?:py|ts|tsx|js|jsx|rs|go|java|sql|prisma|toml|xml|md|json))(?::L(\d+)(?:-L?(\d+))?)?$/;

export function MarkdownRenderer({ content, onOpenFileRef }: MarkdownRendererProps) {
  const lines = content.split("\n");

  function renderInline(text: string): React.ReactNode[] {
    const tokens = text.split(/(`[^`]+`|\*\*[^*]+\*\*|\*[^*]+\*)/g);
    return tokens.map((tok, i) => {
      if (tok.startsWith("`") && tok.endsWith("`") && tok.length > 2) {
        const inner = tok.slice(1, -1);
        const match = inner.match(FILE_REF_REGEX);
        if (match && onOpenFileRef) {
          const fp = match[1];
          const sl = match[2] ? parseInt(match[2], 10) : undefined;
          const el = match[3] ? parseInt(match[3], 10) : sl;
          return (
            <button
              key={i}
              type="button"
              onClick={() => onOpenFileRef(fp, sl, el)}
              className="inline-flex items-center px-1.5 py-0.5 mx-0.5 rounded bg-indigo-500/15 text-indigo-300 border border-indigo-500/30 hover:bg-indigo-500/25 font-mono text-[12px] transition-colors"
              title="Open in Source Code Viewer"
            >
              {inner}
            </button>
          );
        }
        return (
          <code
            key={i}
            className="px-1.5 py-0.5 rounded bg-slate-800/90 text-emerald-300 font-mono text-[12px]"
          >
            {inner}
          </code>
        );
      }
      if (tok.startsWith("**") && tok.endsWith("**") && tok.length > 4) {
        return (
          <strong key={i} className="font-semibold text-slate-100">
            {renderInline(tok.slice(2, -2))}
          </strong>
        );
      }
      if (tok.startsWith("*") && tok.endsWith("*") && tok.length > 2) {
        return (
          <em key={i} className="italic text-slate-300">
            {tok.slice(1, -1)}
          </em>
        );
      }
      return <React.Fragment key={i}>{tok}</React.Fragment>;
    });
  }

  return (
    <div className="space-y-2 text-sm text-slate-200 leading-relaxed">
      {lines.map((line, idx) => {
        const trimmed = line.trim();
        if (!trimmed) return <div key={idx} className="h-1" />;

        if (trimmed.startsWith("### ")) {
          return (
            <h3 key={idx} className="text-base font-semibold text-white pt-1">
              {renderInline(trimmed.slice(4))}
            </h3>
          );
        }
        if (trimmed.startsWith("#### ")) {
          return (
            <h4
              key={idx}
              className="text-xs font-semibold uppercase tracking-wider text-indigo-300 pt-2"
            >
              {renderInline(trimmed.slice(5))}
            </h4>
          );
        }
        if (trimmed.startsWith("- ")) {
          return (
            <div key={idx} className="flex items-start gap-2 pl-1">
              <span className="text-indigo-400 mt-1 text-xs">•</span>
              <div className="flex-1">{renderInline(trimmed.slice(2))}</div>
            </div>
          );
        }
        const numMatch = trimmed.match(/^(\d+)\.\s+(.*)$/);
        if (numMatch) {
          return (
            <div key={idx} className="flex items-start gap-2 pl-1">
              <span className="text-xs font-mono text-indigo-400 mt-0.5 min-w-[18px]">
                {numMatch[1]}.
              </span>
              <div className="flex-1">{renderInline(numMatch[2])}</div>
            </div>
          );
        }
        return <p key={idx}>{renderInline(line)}</p>;
      })}
    </div>
  );
}
