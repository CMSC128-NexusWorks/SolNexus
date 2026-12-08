import { Link } from "react-router";

import { Badge } from "@/components/ui/badge";
import {
  LOST_REASON_LABELS,
  OBJECTION_LABELS,
  type AtRiskLead,
  type CoverageCheck,
  type LostReasonCount,
  type ObjectionCount,
} from "@/lib/api/types";

import { BarList, ChartCard, DataTable } from "./chart-card";
import { CHANNEL_LABELS, formatCount, formatDuration, formatPhp, STAGE_LABELS } from "./format";
import type { TimeMeasure } from "./response-trend-chart";

/**
 * Why we lose deals: staff-recorded lost reasons (D3) beside the objections the AI found in conversations (FR-13).
 * Both are ranked bars in one hue (nominal categories: a value ramp would double-encode length).
 */
export function LossReasons({
  lostReasons,
  objections,
}: {
  lostReasons: LostReasonCount[];
  objections: ObjectionCount[];
}) {
  return (
    <div className="grid gap-6 lg:grid-cols-2">
      <ChartCard
        title="Why we lose deals"
        description="Reasons staff recorded when closing a lead as lost, in this period."
        table={
          <DataTable
            caption="Lost reasons"
            columns={["Reason", "Leads"]}
            rows={lostReasons.map((row) => [
              reasonLabel(row.lost_reason),
              formatCount(row.journeys),
            ])}
          />
        }
      >
        {lostReasons.every((row) => row.journeys === 0) ? (
          <p role="status" className="text-muted-foreground">
            No leads were closed as lost in this period.
          </p>
        ) : (
          <BarList
            rows={lostReasons.map((row) => ({
              key: row.lost_reason ?? "unknown",
              label: reasonLabel(row.lost_reason),
              value: row.journeys,
              display: formatCount(row.journeys),
              detail: `${reasonLabel(row.lost_reason)}: ${formatCount(row.journeys)} leads lost`,
            }))}
          />
        )}
      </ChartCard>
      <ChartCard
        title="What holds clinics back"
        description={
          <>
            Concerns the AI found in lead conversations.{" "}
            <Badge variant="outline">AI suggestion · not staff-verified</Badge>
          </>
        }
        table={
          <DataTable
            caption="Objections found in conversations"
            columns={["Objection", "Leads", "Lost", "Won", "Still open"]}
            rows={objections.map((row) => [
              OBJECTION_LABELS[row.objection] ?? row.objection,
              formatCount(row.journeys),
              formatCount(row.lost_journeys),
              formatCount(row.won_journeys),
              formatCount(row.open_journeys),
            ])}
          />
        }
      >
        {/* Gold lists every objection code, with 0 until enrichment has run (e.g. no LLM key): zeros alone would read
            as "no clinic has concerns", which is not what an unsummarised conversation means. */}
        {objections.every((row) => row.journeys === 0) ? (
          <p role="status" className="text-muted-foreground">
            No AI insights yet. They appear once conversations have been summarised.
          </p>
        ) : (
          <BarList
            rows={objections.map((row) => ({
              key: row.objection,
              label: OBJECTION_LABELS[row.objection] ?? row.objection,
              value: row.journeys,
              display: formatCount(row.journeys),
              detail: `${OBJECTION_LABELS[row.objection] ?? row.objection}: raised by ${formatCount(row.journeys)} leads (${formatCount(row.won_journeys)} won, ${formatCount(row.lost_journeys)} lost, ${formatCount(row.open_journeys)} open)`,
            }))}
          />
        )}
      </ChartCard>
    </div>
  );
}

function reasonLabel(reason: LostReasonCount["lost_reason"]) {
  return reason ? LOST_REASON_LABELS[reason] : "No reason recorded";
}

/**
 * Leads at risk now: open leads whose latest message has waited on SolTech past the target, longest first, each
 * linking to the lead. The value is the illustrative deal value (D5), never a quoted price.
 */
export function LeadsAtRisk({ items, measure }: { items: AtRiskLead[]; measure: TimeMeasure }) {
  const total = items.reduce((sum, row) => sum + row.illustrative_value_php, 0);
  return (
    <ChartCard
      title="Leads waiting on us"
      description={
        items.length
          ? `${items.length} open lead${items.length === 1 ? "" : "s"} past the reply target · ${formatPhp(total)} illustrative value`
          : "Open leads whose last message has waited past the reply target."
      }
    >
      {items.length === 0 ? (
        <p role="status" className="text-muted-foreground">
          Nobody is waiting past the target right now.
        </p>
      ) : (
        <div className="overflow-x-auto">
          <table className="w-full text-left text-sm">
            <caption className="sr-only">Leads waiting on SolTech past the reply target</caption>
            <thead>
              <tr className="border-b text-muted-foreground">
                {["Lead", "Came in by", "Stage", "Waiting", "Value (illustrative)"].map(
                  (column) => (
                    <th key={column} scope="col" className="py-2 pr-4 font-medium">
                      {column}
                    </th>
                  ),
                )}
              </tr>
            </thead>
            <tbody>
              {items.map((row) => {
                const waited =
                  measure === "business" ? row.waited_business_seconds : row.waited_wall_seconds;
                return (
                  <tr key={row.lead_id} className="border-b last:border-0">
                    <td className="py-2 pr-4">
                      <Link
                        to={`/leads/${row.lead_id}`}
                        state={{ returnTo: "/analytics" }}
                        className="font-medium underline underline-offset-4"
                      >
                        {row.display_name ?? "Clinic name unknown"}
                      </Link>
                      {row.contact_person && (
                        <div className="text-muted-foreground">{row.contact_person}</div>
                      )}
                    </td>
                    <td className="py-2 pr-4">{CHANNEL_LABELS[row.channel]}</td>
                    <td className="py-2 pr-4">{STAGE_LABELS[row.current_stage]}</td>
                    <td className="py-2 pr-4 tabular-nums">
                      {formatDuration(waited)}
                      <div className="text-xs text-muted-foreground">
                        {formatDuration(row.waited_business_seconds - row.target_business_seconds)}{" "}
                        over target (business hours)
                      </div>
                    </td>
                    <td className="py-2 pr-4 tabular-nums">
                      {formatPhp(row.illustrative_value_php, false)}
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      )}
    </ChartCard>
  );
}

/**
 * What the numbers leave out (gold data_coverage): untimed messages, legacy closes with no outcome, imported leads with
 * no conversation, and how many lead conversations the AI has summarised. Honest numbers say what they don't count.
 */
export function CoverageNote({ checks }: { checks: CoverageCheck[] }) {
  if (!checks.length) return null;
  const threads = checks.find((check) => check.check_name === "lead_threads")?.affected;
  const missingAi = checks.find(
    (check) => check.check_name === "threads_without_ai_insight",
  )?.affected;
  const listed = checks.filter(
    (check) =>
      check.check_name !== "lead_threads" && check.check_name !== "threads_without_ai_insight",
  );
  return (
    <details className="rounded-xl p-4 text-sm ring-1 ring-foreground/10">
      <summary className="cursor-pointer font-medium">What these numbers leave out</summary>
      <ul className="mt-2 grid gap-1 text-muted-foreground">
        {listed.map((check) => (
          <li key={check.check_name}>
            <span className="font-medium text-foreground tabular-nums">
              {formatCount(check.affected)}
            </span>{" "}
            {check.description}
          </li>
        ))}
        {threads != null && missingAi != null && (
          <li>
            <span className="font-medium text-foreground tabular-nums">
              {formatCount(threads - missingAi)} of {formatCount(threads)}
            </span>{" "}
            lead conversations have an AI summary
          </li>
        )}
      </ul>
    </details>
  );
}
