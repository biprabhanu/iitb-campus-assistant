"use client";
import { memo } from "react";
import { RotateCw, ThumbsDown, ThumbsUp } from "lucide-react";
import { AbstainCard, ClarifyCard, ErrorCard } from "@/components/answer-cards";
import { BrandMark } from "@/components/brand-mark";
import { CopyButton } from "@/components/copy-button";
import { DeadlineCards } from "@/components/deadline-cards";
import { Markdown } from "@/components/markdown";
import { PersonalCards } from "@/components/personal-cards";
import { SourcesRow } from "@/components/sources-row";
import { StepsTimeline } from "@/components/steps-timeline";
import { TraceView } from "@/components/trace-view";
import { Tooltip } from "@/components/ui/tooltip";
import { cn, prepareCitations } from "@/lib/utils";
import type { ChatMessage, SourceItem } from "@/lib/types";

/** The student's message: a right-aligned bubble. */
export function UserMessage({ message }: { message: ChatMessage }) {
  return (
    <div className="animate-fade-up flex justify-end">
      <p className="max-w-[85%] whitespace-pre-wrap break-words rounded-2xl rounded-br-md bg-muted px-4 py-2.5 text-[15px]">{message.content}</p>
    </div>
  );
}

/** Cited sources first (in the order they were cited), then the rest in their original order. */
function citedFirst(items: SourceItem[], citations: string[]): SourceItem[] {
  const rank = (s: SourceItem) => {
    const i = citations.indexOf(s.id);
    return i === -1 ? citations.length : i;
  };
  return [...items].sort((a, b) => rank(a) - rank(b)); // stable sort keeps the original order
}

/** Grey placeholder lines shown until the first word of the answer arrives. */
function AnswerSkeleton() {
  return (
    <div className="space-y-2.5 py-1" aria-hidden>
      <div className="skeleton h-3.5 w-full" />
      <div className="skeleton h-3.5 w-[92%]" />
      <div className="skeleton h-3.5 w-[64%]" />
    </div>
  );
}

interface AssistantProps {
  message: ChatMessage;
  streaming: boolean; // this very message is streaming now
  waking: boolean;
  busy: boolean; // any message is streaming (disables quick replies and regenerate)
  isLast: boolean;
  onQuickReply: (text: string) => void;
  onRegenerate: (id: string) => void;
  onFeedback: (id: string, value: "up" | "down") => void;
}

function AssistantMessageImpl({ message, streaming, waking, busy, isLast, onQuickReply, onRegenerate, onFeedback }: AssistantProps) {
  const { content, sources = [], steps = [], done, error } = message;
  const citations = done?.citations ?? []; // only validated ids ever become chips
  const deadlines = sources.filter((s) => s.kind === "moodle" && s.due_at);
  const kind = done?.answer_kind ?? "answer";
  // Document cards: hidden when the answer abstained (nothing searched was usable),
  // otherwise the cited ones come first, in citation order.
  const docSources =
    kind === "abstain" ? [] : citedFirst(sources.filter((s) => !(s.kind === "moodle" && s.due_at)), citations);
  const officeUrls = (done?.office_links ?? []).map((l) => l.url);
  const waitingForText = streaming && !content;
  const cards = message.cards ?? []; // v2 connector cards (local mode only)
  // "moodle" and "personal" answers are one template sentence from the server: the text comes first and
  // the cards it describes follow. No citation chips either way (done.citations is empty).
  const moodleFirst = (kind === "moodle" || kind === "personal") && deadlines.length > 0;
  const text = <Markdown text={content} citations={citations} sources={sources} extraUrls={officeUrls} />;

  let body: React.ReactNode = null;
  if (kind === "clarify" && done?.follow_up) {
    body = <ClarifyCard followUp={done.follow_up} onPick={onQuickReply} disabled={busy || !isLast} />;
  } else if (kind === "abstain") {
    body = <AbstainCard links={done?.office_links ?? []}>{text}</AbstainCard>;
  } else if (content) {
    body = text;
  }

  return (
    <article className={cn("animate-fade-up md:flex md:gap-3", streaming && "is-streaming")} aria-label="Assistant answer">
      {/* The CampusPilot mark sits left of the answer on wide screens, level with the steps line */}
      <BrandMark className="mt-0.5 hidden h-7 w-7 md:inline-flex" iconClassName="h-4 w-4" />
      <div className="min-w-0 flex-1 space-y-3">
        <StepsTimeline steps={steps} working={streaming} />

        {waking && waitingForText && (
          <p className="flex items-center gap-2.5 rounded-xl border border-warning/35 bg-card px-3.5 py-2.5 text-sm" role="status">
            <span className="h-2 w-2 shrink-0 animate-[pulse-dot_1.2s_ease-in-out_infinite] rounded-full bg-warning" aria-hidden />
            Waking up the model, about 10 s
          </p>
        )}

        <SourcesRow sources={docSources} citations={citations} />
        {/* A Moodle answer is one template sentence from the server, shown above the cards it describes. */}
        {!moodleFirst && <DeadlineCards items={deadlines} />}

        <div aria-live="polite" aria-busy={streaming} className="text-[15.5px] leading-relaxed">
          {waitingForText && <AnswerSkeleton />}
          {body}
        </div>
        {moodleFirst && <DeadlineCards items={deadlines} hideSummary />}
        <PersonalCards cards={cards} />
        {cards.length === 0 && message.cardsOmitted && (
          <p className="text-xs italic text-muted-foreground">
            The cards from your mail or ASC aren&apos;t kept in this browser. Ask again to see them.
          </p>
        )}

        {message.status === "stopped" && <p className="text-xs italic text-muted-foreground">Stopped.</p>}

        {error && <ErrorCard error={error} onRetry={() => onRegenerate(message.id)} disabled={busy} />}

        {done && done.freshness === "needs_review" && (
          <p className="rounded-lg border border-warning/30 px-3 py-2 text-xs text-muted-foreground">
            Some of these sources are over a year old. Check the official page before relying on them.
          </p>
        )}
        {done && done.limitations.length > 0 && (
          <ul className="list-disc space-y-0.5 pl-5 text-xs text-muted-foreground">
            {done.limitations.map((l) => (
              <li key={l}>{l}</li>
            ))}
          </ul>
        )}

        {!streaming && message.trace && <TraceView trace={message.trace} />}

        {!streaming && content && (
          <div
            className={cn(
              "-ml-2 flex items-center gap-0.5 transition-opacity duration-150",
              "[@media(hover:hover)]:opacity-0 [@media(hover:hover)]:group-hover/msg:opacity-100 [@media(hover:hover)]:focus-within:opacity-100",
              isLast && "[@media(hover:hover)]:opacity-100",
            )}
          >
            <CopyButton text={prepareCitations(content, [])} label="Copy answer" />
            <Tooltip content="Regenerate" side="top">
              <button
                type="button"
                aria-label="Regenerate answer"
                disabled={busy}
                onClick={() => onRegenerate(message.id)}
                className="inline-flex h-8 w-8 cursor-pointer items-center justify-center rounded-lg text-muted-foreground transition-colors hover:bg-muted hover:text-foreground disabled:cursor-not-allowed disabled:opacity-40"
              >
                <RotateCw className="h-4 w-4" />
              </button>
            </Tooltip>
            {(["up", "down"] as const).map((v) => {
              const Icon = v === "up" ? ThumbsUp : ThumbsDown;
              const on = message.feedback === v;
              return (
                <Tooltip key={v} content={v === "up" ? "Good answer" : "Not helpful"} side="top">
                  <button
                    type="button"
                    aria-label={v === "up" ? "Good answer" : "Not helpful"}
                    aria-pressed={on}
                    onClick={() => onFeedback(message.id, v)}
                    className={cn(
                      "inline-flex h-8 w-8 cursor-pointer items-center justify-center rounded-lg transition-colors hover:bg-muted",
                      on ? "text-accent-text" : "text-muted-foreground hover:text-foreground",
                    )}
                  >
                    <Icon className={cn("h-4 w-4", on && "fill-current")} />
                  </button>
                </Tooltip>
              );
            })}
          </div>
        )}
      </div>
    </article>
  );
}

export const AssistantMessage = memo(AssistantMessageImpl);
