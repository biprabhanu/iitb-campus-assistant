"use client";
import { useState } from "react";
import { AlertCircle, Bug, Check, ChevronDown } from "lucide-react";
import { cn } from "@/lib/utils";
import type { TraceChunk, TraceEvent, TraceRouting, TraceTool } from "@/lib/types";

const ROUTING_TEXT: Record<TraceRouting, string> = {
  model: "The model chose the tools",
  no_tools: "The model answered without a tool",
  forced_search: "The model skipped the search, so the server ran it",
  forced_mail: "The model skipped the mail tools, so the server ran one",
  forced_asc: "The model skipped the ASC tools, so the server ran one",
  clarify_precheck: "The clarification check asked a question first",
  cloud_asc_refusal: "Personal ASC question with a cloud model: fixed reply, no tools",
};

function formatArgs(args: TraceTool["arguments"]): string {
  const parts = Object.entries(args).map(([k, v]) => `${k}=${typeof v === "string" ? JSON.stringify(v) : String(v)}`);
  return parts.length ? parts.join(", ") : "no arguments";
}

function ToolRow({ tool, index }: { tool: TraceTool; index: number }) {
  return (
    <li className="py-1.5">
      <div className="flex flex-wrap items-center gap-x-2 gap-y-0.5">
        <span className="tabular-nums text-muted-foreground">{index + 1}.</span>
        {tool.state === "done" ? (
          <Check className="h-3.5 w-3.5 text-success" aria-label="done" />
        ) : (
          <AlertCircle className="h-3.5 w-3.5 text-danger" aria-label="failed" />
        )}
        <code className="font-mono text-foreground">{tool.name}</code>
        {tool.auto && <span className="rounded-md bg-muted px-1.5 py-px text-[11px] text-muted-foreground">added by server</span>}
        <span className="tabular-nums text-muted-foreground">{tool.duration_ms} ms</span>
        {tool.results != null && (
          <span className="tabular-nums text-muted-foreground">
            · {tool.results} {tool.kind === "doc" ? (tool.results === 1 ? "chunk" : "chunks") : tool.results === 1 ? "card" : "cards"}
          </span>
        )}
      </div>
      <p className="mt-0.5 break-words pl-5 font-mono text-[11px] text-muted-foreground">{formatArgs(tool.arguments)}</p>
    </li>
  );
}

function ChunkRow({ chunk, multipleSearches }: { chunk: TraceChunk; multipleSearches: boolean }) {
  return (
    <tr className="border-t align-top">
      <td className="py-1.5 pr-3 tabular-nums text-muted-foreground">
        {multipleSearches ? `${chunk.tool_index + 1}.${chunk.rank}` : chunk.rank}
      </td>
      <td className="whitespace-nowrap py-1.5 pr-3">
        {chunk.evidence_id ? (
          <span className={cn("inline-flex items-center gap-1 font-medium", chunk.cited ? "text-success" : "text-foreground")}>
            {chunk.evidence_id}
            {chunk.cited && <Check className="h-3 w-3" aria-label="cited" />}
          </span>
        ) : (
          <span className="text-muted-foreground">not shown</span>
        )}
      </td>
      <td className="py-1.5 pr-3 text-right tabular-nums">{chunk.score.toFixed(3)}</td>
      <td className="py-1.5 pr-3 tabular-nums text-muted-foreground">T{chunk.tier}</td>
      <td className="min-w-[11rem] py-1.5">
        <span className="font-medium text-foreground">{chunk.title}</span>
        {chunk.locator && <span className="text-muted-foreground"> · {chunk.locator}</span>}
        <span className="block font-mono text-[11px] text-muted-foreground">
          {chunk.source_id} #{chunk.chunk_id}
        </span>
        <span className="mt-0.5 line-clamp-2 text-muted-foreground" title={chunk.preview}>
          {chunk.preview}
        </span>
      </td>
    </tr>
  );
}

/**
 * Debug view of one answer (ROADMAP B3), drawn only when the server sent a `trace` event, which it
 * does in local mode when Settings → Developer → "Show debug trace" is on. Closed by default.
 */
export function TraceView({ trace }: { trace: TraceEvent }) {
  const [open, setOpen] = useState(false);
  const cited = trace.chunks.filter((c) => c.cited).length;
  const multipleSearches = new Set(trace.chunks.map((c) => c.tool_index)).size > 1;
  const summary = [
    `${trace.tools.length} ${trace.tools.length === 1 ? "tool" : "tools"}`,
    `${trace.chunks.length} ${trace.chunks.length === 1 ? "chunk" : "chunks"}`,
    ...(trace.chunks.length ? [`${cited} cited`] : []),
  ].join(" · ");

  return (
    <section aria-label="Debug trace" className="rounded-xl border border-dashed text-xs">
      <button
        type="button"
        onClick={() => setOpen((o) => !o)}
        aria-expanded={open}
        className="flex min-h-9 w-full cursor-pointer items-center gap-2 rounded-xl px-3 text-left text-muted-foreground transition-colors hover:text-foreground"
      >
        <Bug className="h-3.5 w-3.5 shrink-0" aria-hidden />
        <span className="font-medium">Debug trace</span>
        <span className="min-w-0 truncate">{summary}</span>
        <ChevronDown className={cn("ml-auto h-3.5 w-3.5 shrink-0 transition-transform duration-150", open && "rotate-180")} aria-hidden />
      </button>
      {open && (
        <div className="space-y-3 border-t px-3 pb-3 pt-2">
          <p>
            <span className="text-muted-foreground">Routing: </span>
            <span className="text-foreground">{ROUTING_TEXT[trace.routing] ?? trace.routing}</span>
          </p>

          <div>
            <h4 className="font-semibold text-foreground">Tools</h4>
            {trace.tools.length ? (
              <ol aria-label="Tools called" className="divide-y">
                {trace.tools.map((t, i) => (
                  <ToolRow key={i} tool={t} index={i} />
                ))}
              </ol>
            ) : (
              <p className="mt-1 text-muted-foreground">No tool ran.</p>
            )}
          </div>

          {trace.chunks.length > 0 && (
            <div>
              <h4 className="font-semibold text-foreground">Retrieved chunks</h4>
              <p className="mt-0.5 text-muted-foreground">In search order. Score: higher is better (BM25 with the tier-1 boost).</p>
              <div className="mt-1 overflow-x-auto">
                <table aria-label="Retrieved chunks" className="w-full border-collapse text-left">
                  <thead className="text-muted-foreground">
                    <tr>
                      <th scope="col" className="py-1 pr-3 font-medium">#</th>
                      <th scope="col" className="py-1 pr-3 font-medium">Evidence</th>
                      <th scope="col" className="py-1 pr-3 text-right font-medium">Score</th>
                      <th scope="col" className="py-1 pr-3 font-medium">Tier</th>
                      <th scope="col" className="py-1 font-medium">Document</th>
                    </tr>
                  </thead>
                  <tbody>
                    {trace.chunks.map((c) => (
                      <ChunkRow key={`${c.tool_index}-${c.rank}`} chunk={c} multipleSearches={multipleSearches} />
                    ))}
                  </tbody>
                </table>
              </div>
            </div>
          )}
        </div>
      )}
    </section>
  );
}
