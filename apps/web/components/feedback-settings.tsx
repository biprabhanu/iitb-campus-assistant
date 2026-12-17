"use client";
// Settings → Feedback (roadmap E2), in local and hosted mode. Ratings and notes stay in this browser;
// the student can save them as a JSON file and choose to share it. Nothing here makes a request.
import { useState } from "react";
import { Download } from "lucide-react";
import { Button } from "@/components/ui/button";
import { countFeedback, downloadFeedback } from "@/lib/feedback";
import type { Conversation } from "@/lib/types";

export function FeedbackSection({ conversations, hosted }: { conversations: Conversation[]; hosted: boolean }) {
  const [result, setResult] = useState<string | null>(null);
  const count = countFeedback(conversations);
  return (
    <section aria-labelledby="feedback-h">
      <h3 id="feedback-h" className="text-sm font-semibold">Feedback</h3>
      <p className="mt-1 text-sm text-muted-foreground">
        Thumbs and notes on answers stay in this browser and are never sent. To help the CampusPilot team, export them as a file and
        share it yourself. Answers from your Moodle, mail or ASC are exported as the rating and your note only, without their text.
      </p>
      <div className="mt-3 flex flex-wrap items-center gap-3">
        <Button
          variant="outline"
          size="sm"
          disabled={count === 0}
          onClick={() => setResult(downloadFeedback(conversations, hosted ? "hosted" : "local") ? "Saved the feedback file." : "Couldn't save the file in this browser.")}
        >
          <Download className="h-3.5 w-3.5" aria-hidden /> Export feedback
        </Button>
        <span className="text-sm text-muted-foreground" data-testid="feedback-count">
          {count === 0 ? "No rated answers yet" : count === 1 ? "1 rated answer" : `${count} rated answers`}
        </span>
      </div>
      {result && (
        <p role="status" className="mt-2 text-xs text-muted-foreground">
          {result}
        </p>
      )}
    </section>
  );
}
