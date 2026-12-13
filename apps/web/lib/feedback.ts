// Pilot feedback (roadmap E2). A thumbs up or down, and an optional short comment, are kept on the
// answer itself, in this browser's localStorage with the chat. Nothing is sent anywhere. The student
// can export their feedback as a JSON file and choose to share it with the team; where opted-in
// feedback is collected is a team decision that is still open (docs/ROADMAP.md, E2).
import type { Conversation, ChatMessage } from "./types";

export const FEEDBACK_COMMENT_MAX = 500;
export const FEEDBACK_FORMAT = "campuspilot-feedback";
export const FEEDBACK_VERSION = 1;

/** Answers whose text comes from the student's own Moodle, mail or ASC data. Their text never leaves the browser. */
function isPersonal(m: ChatMessage): boolean {
  const kind = m.done?.answer_kind;
  return kind === "moodle" || kind === "personal" || !!m.cards?.length || !!m.cardsOmitted;
}

export interface FeedbackEntry {
  rating: "up" | "down";
  comment: string | null;
  answered_at: string; // ISO time of the answer
  answer_kind: string;
  /** null for personal answers (Moodle, mail, ASC): only the rating and the comment are exported. */
  question: string | null;
  answer: string | null;
  /** Public official sources the answer cited. Moodle deadlines are never listed. */
  cited_sources: { id: string; title: string; url: string }[];
  personal: boolean;
}

export interface FeedbackExport {
  format: typeof FEEDBACK_FORMAT;
  version: typeof FEEDBACK_VERSION;
  exported_at: string;
  mode: "local" | "hosted";
  entries: FeedbackEntry[];
}

/** Trim and cap a comment; an empty comment is stored as undefined. */
export function cleanComment(text: string): string | undefined {
  const t = text.trim().slice(0, FEEDBACK_COMMENT_MAX);
  return t || undefined;
}

/** Every rated assistant answer, oldest first. */
export function collectFeedback(conversations: Conversation[]): FeedbackEntry[] {
  const entries: FeedbackEntry[] = [];
  for (const c of conversations) {
    c.messages.forEach((m, i) => {
      if (m.role !== "assistant" || !m.feedback) return;
      const personal = isPersonal(m);
      const prev = c.messages[i - 1];
      const question = prev?.role === "user" ? prev.content : null;
      const cited = new Set(m.done?.citations ?? []);
      entries.push({
        rating: m.feedback,
        comment: m.feedbackComment ?? null,
        answered_at: new Date(m.createdAt).toISOString(),
        answer_kind: m.done?.answer_kind ?? "answer",
        question: personal ? null : question,
        answer: personal ? null : m.content,
        cited_sources: personal
          ? []
          : (m.sources ?? [])
              .filter((s) => s.kind !== "moodle" && cited.has(s.id))
              .map((s) => ({ id: s.id, title: s.title, url: s.url })),
        personal,
      });
    });
  }
  return entries.sort((a, b) => a.answered_at.localeCompare(b.answered_at));
}

export function countFeedback(conversations: Conversation[]): number {
  let n = 0;
  for (const c of conversations) for (const m of c.messages) if (m.role === "assistant" && m.feedback) n++;
  return n;
}

export function buildFeedbackExport(conversations: Conversation[], mode: "local" | "hosted", now = new Date()): FeedbackExport {
  return { format: FEEDBACK_FORMAT, version: FEEDBACK_VERSION, exported_at: now.toISOString(), mode, entries: collectFeedback(conversations) };
}

/** Save the export as a file through the browser's normal download. Nothing is uploaded. */
export function downloadFeedback(conversations: Conversation[], mode: "local" | "hosted", now = new Date()): boolean {
  try {
    const data = buildFeedbackExport(conversations, mode, now);
    const blob = new Blob([JSON.stringify(data, null, 2)], { type: "application/json" });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = `campuspilot-feedback-${now.toISOString().slice(0, 10)}.json`;
    document.body.appendChild(a);
    a.click();
    a.remove();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
    return true;
  } catch {
    return false;
  }
}
