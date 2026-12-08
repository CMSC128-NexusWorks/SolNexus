import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import type { PipelineStatus } from "@/lib/api/types";
import { usePipelineStatus } from "./queries";

/**
 * Pipelines whose failure means lead data on these screens may be behind. AI enrichment and gold analytics are
 * left out: when they fail, lead rows are still current (only an AI summary or the analytics page lags), so staff
 * are not told that "new messages may be pending". Their failures still reach the team as alert emails (FR-18).
 */
const LEAD_DATA_PIPELINES: ReadonlySet<PipelineStatus["pipelines"][number]["pipeline"]> = new Set([
  "gmail_ingest",
  "calendar_ingest",
  "silver_publish",
]);

/** Failures and aged snapshots keep the last good data visible while making its limits explicit. */
export function PipelineWarning() {
  const pipeline = usePipelineStatus();
  if (pipeline.error)
    return (
      <Alert>
        <AlertTitle>Pipeline status unavailable</AlertTitle>
        <AlertDescription>
          Data freshness could not be checked.{" "}
          <Button variant="outline" onClick={() => void pipeline.refetch()}>
            Retry pipeline status
          </Button>
        </AlertDescription>
      </Alert>
    );
  const data = pipeline.data;
  if (!data) return null;
  const failed = data.pipelines.some(
    (row) =>
      LEAD_DATA_PIPELINES.has(row.pipeline) &&
      (row.last_run_status === "failed" || row.last_run_status === "retrying"),
  );
  if (!failed && !data.is_stale && data.published_at) return null;
  return (
    <Alert>
      <AlertTitle>
        {failed
          ? "A pipeline run failed"
          : data.is_stale
            ? "Lead data may be stale"
            : "No successful publication yet"}
      </AlertTitle>
      <AlertDescription>
        {failed
          ? "Showing the last successful publication. New messages or edits may still be pending."
          : data.is_stale
            ? `The last published snapshot is older than ${data.stale_after_minutes} minutes. Staff edits remain visible; new messages may be pending.`
            : "A successful Airflow publication is required before pipeline freshness can be confirmed."}
      </AlertDescription>
    </Alert>
  );
}
