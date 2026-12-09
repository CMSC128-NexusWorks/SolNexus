import { Sparkles } from "lucide-react";

import { Badge } from "@/components/ui/badge";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { formatDateTime } from "@/lib/format";
import { OBJECTION_LABELS, type InsightUrgency, type LeadInsight } from "@/lib/api/types";

// FR-13 (conversation-enrichment-v1.md): the AI's read of a lead's latest email thread. Everywhere it appears it is
// labelled as an AI suggestion, never staff-verified, and it never changes the lead's own fields.
const AI_LABEL = "AI suggestion · not staff-verified";

const URGENCY_LABELS: Record<InsightUrgency, string> = {
  high: "High urgency",
  medium: "Medium urgency",
  low: "Low urgency",
};

/** A small urgency badge for lead rows. Text, not colour, carries the level; the tooltip says where it came from. */
export function UrgencyBadge({ insight }: { insight?: LeadInsight | null }) {
  if (!insight?.urgency) return null;
  return (
    <Badge
      variant={insight.urgency === "high" ? "destructive" : "outline"}
      title={`${AI_LABEL}: ${insight.summary}`}
      // Wraps inside a narrow table column (768px, SNX-45) instead of spilling over the next one.
      className="h-auto whitespace-normal"
    >
      <Sparkles aria-hidden />
      {URGENCY_LABELS[insight.urgency]} (AI)
    </Badge>
  );
}

/** The "AI summary" card on lead detail: summary, urgency, concerns, pain points, the suggested next step, lineage. */
export function InsightCard({ insight }: { insight?: LeadInsight | null }) {
  if (!insight) return null;
  return (
    <Card>
      <CardHeader>
        <CardTitle>
          <h2 className="flex items-center gap-2 text-lg font-semibold">
            <Sparkles aria-hidden className="size-4" />
            AI summary
          </h2>
        </CardTitle>
        <CardDescription className="flex flex-wrap items-center gap-2">
          <Badge variant="outline">{AI_LABEL}</Badge>
          <UrgencyBadge insight={insight} />
        </CardDescription>
      </CardHeader>
      <CardContent className="grid gap-3">
        <p className="text-base">{insight.summary}</p>
        <dl className="grid gap-2 sm:grid-cols-[10rem_1fr]">
          {insight.objections.length > 0 && (
            <>
              <dt className="text-muted-foreground">Concerns</dt>
              <dd className="flex flex-wrap gap-1">
                {insight.objections.map((objection) => (
                  <Badge key={objection} variant="secondary">
                    {OBJECTION_LABELS[objection] ?? objection}
                  </Badge>
                ))}
              </dd>
            </>
          )}
          {insight.pain_points.length > 0 && (
            <>
              <dt className="text-muted-foreground">Pain points</dt>
              <dd>{insight.pain_points.join(" · ")}</dd>
            </>
          )}
          {insight.suggested_next_step && (
            <>
              <dt className="text-muted-foreground">Suggested next step</dt>
              <dd>{insight.suggested_next_step}</dd>
            </>
          )}
        </dl>
        <p className="text-xs text-muted-foreground">
          Written by {insight.provider ?? "an AI model"}
          {insight.model ? ` (${insight.model}` : ""}
          {insight.prompt_version
            ? `, instructions ${insight.prompt_version})`
            : insight.model
              ? ")"
              : ""}
          {insight.generated_at ? ` on ${formatDateTime(insight.generated_at)}` : ""}.
        </p>
      </CardContent>
    </Card>
  );
}
