import { QueryClientProvider } from "@tanstack/react-query";
import { renderHook, waitFor } from "@testing-library/react";
import { http } from "msw";
import type { ReactNode } from "react";
import { describe, expect, it } from "vitest";

import { ApiError } from "@/lib/api/client";
import { createQueryClient } from "@/lib/query-client";
import { BOOKING_INQUIRY_ID, MOCK_LEADS, MOCK_USER } from "@/mocks/data";
import { setMockSession } from "@/mocks/handlers";
import { server } from "@/mocks/server";

import { useLeadUpdate } from "./queries";

/**
 * Closing records an outcome (gold-analytics-v1.md). An inquiry cannot be closed by PATCH, so the shared update hook
 * sends a close to POST /inquiries/{id}/close, and keeps PATCH for every other edit.
 */
describe("closing a lead through the shared update hook", () => {
  function wrapper({ children }: { children: ReactNode }) {
    return <QueryClientProvider client={createQueryClient()}>{children}</QueryClientProvider>;
  }

  it("closes an inquiry as lost through the close endpoint", async () => {
    setMockSession(MOCK_USER);
    const sent: { path: string; body: unknown }[] = [];
    server.use(
      http.all("*/api/v1/inquiries/*", async ({ request }) => {
        sent.push({ path: new URL(request.url).pathname, body: await request.clone().json() });
        // No response: the mock API's own handler answers.
      }),
    );
    const inquiry = MOCK_LEADS.find((row) => row.lead_id === BOOKING_INQUIRY_ID)!;
    const version = inquiry.version;
    let saved = false;
    const { result } = renderHook(() => useLeadUpdate(inquiry, () => (saved = true)), { wrapper });

    result.current.mutate({
      changes: { status_code: "closed", close_outcome: "lost", lost_reason: "no_response" },
      reason: "Accepted suggested follow-up: Consider closing",
    });

    await waitFor(() => expect(saved).toBe(true));
    expect(sent).toEqual([
      {
        path: `/api/v1/inquiries/${BOOKING_INQUIRY_ID}/close`,
        body: {
          version,
          lost_reason: "no_response",
          reason: "Accepted suggested follow-up: Consider closing",
        },
      },
    ]);
    // It stays a lead, closed as lost (SNX-83), rather than leaving the mock's records.
    const closed = MOCK_LEADS.find((row) => row.lead_id === BOOKING_INQUIRY_ID);
    expect([closed?.status_code, closed?.close_outcome, closed?.lost_reason]).toEqual([
      "closed",
      "lost",
      "no_response",
    ]);
  });

  it("refuses a clinic close without an outcome, as the API does", async () => {
    setMockSession(MOCK_USER);
    const clinic = MOCK_LEADS.find((row) => row.record_type === "clinic")!;
    const { result } = renderHook(() => useLeadUpdate(clinic, () => {}), { wrapper });

    result.current.mutate({ changes: { status_code: "closed" }, reason: "" });

    await waitFor(() => expect(result.current.isError).toBe(true));
    const error = result.current.error;
    expect(error instanceof ApiError && error.details.map((detail) => detail.field)).toEqual([
      "close_outcome",
    ]);
  });
});
