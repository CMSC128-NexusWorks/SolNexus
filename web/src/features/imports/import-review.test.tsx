import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { http, HttpResponse } from "msw";
import { describe, expect, it } from "vitest";

import { decideImportRows } from "@/lib/api/imports";
import type { ImportResult } from "@/lib/api/types";
import { MOCK_IMPORT_RESULT } from "@/mocks/data";
import { server } from "@/mocks/server";
import { renderApp } from "@/test/render";

const BATCH = MOCK_IMPORT_RESULT.batch_id;
const PAGE = `/imports/${BATCH}`;
// The two synthetic Harborview rows held as one review group (Jacks row 2, Ljs row 1).
const [JACKS_ROW, LJS_ROW] = MOCK_IMPORT_RESULT.rows
  .filter((row) => row.result === "needs_review")
  .map((row) => row.import_row_id);
const HARBORVIEW = "10000000-0000-4000-8000-000000000001";

/** Record every write to the import API; the mock API's own handlers still answer. */
function recordWrites() {
  const sent: { path: string; body: unknown }[] = [];
  server.use(
    http.post("*/api/v1/imports/*", async ({ request }) => {
      sent.push({ path: new URL(request.url).pathname, body: await request.clone().json() });
    }),
  );
  return sent;
}

/** Serve the batch with one change made to it, for cases the default synthetic batch does not hold. */
function serveBatch(change: (batch: ImportResult) => void) {
  const batch = structuredClone(MOCK_IMPORT_RESULT);
  change(batch);
  server.use(http.get(`*/api/v1/imports/${BATCH}`, () => HttpResponse.json(batch)));
}

async function decide(user: ReturnType<typeof userEvent.setup>, choice: string, reason: string) {
  // The first lookup waits for the batch to load; role queries over the whole page are slow under jsdom.
  const form = await screen.findByRole("form", { name: "Decide group 1" }, { timeout: 3000 });
  await user.click(within(form).getByRole("radio", { name: new RegExp(choice) }));
  await user.type(within(form).getByLabelText("Reason"), reason);
  return form;
}

/** SNX-66: deciding held rows and resolving field reviews from the import results page, against the mock API. */
describe("SNX-66 import review", () => {
  it("decides the Harborview group as one clinic, resolves its phone, and completes the import", async () => {
    const sent = recordWrites();
    const user = userEvent.setup();
    renderApp(PAGE);

    const form = await decide(user, "The same clinic, new to SolNexus", "Same name and email");
    await user.click(within(form).getByRole("button", { name: "Save decision" }));

    expect(await screen.findByText("Group 1: created as one new clinic.")).toBeInTheDocument();
    expect(sent[0]).toEqual({
      path: `/api/v1/imports/${BATCH}/decisions`,
      // The rows agree on the name, so none is sent.
      body: {
        import_row_ids: [JACKS_ROW, LJS_ROW],
        action: "create_clinic",
        reason: "Same name and email",
      },
    });
    expect(screen.queryByRole("form", { name: "Decide group 1" })).toBeNull();

    // The rows gave two phones, so the new clinic's phone is a field conflict.
    const phone = await screen.findByRole("form", { name: "Resolve Phone" });
    await user.click(
      within(phone).getByRole("radio", { name: /0917 000 0101 \(Ljs Calling Sheet row 1\)/ }),
    );
    await user.type(within(phone).getByLabelText("Reason"), "Ljs has the newer number");
    await user.click(within(phone).getByRole("button", { name: "Save phone" }));

    expect(await screen.findByText("Import complete.")).toBeInTheDocument();
    expect(screen.getByText("Phone saved as 0917 000 0101.")).toBeInTheDocument();
    expect(sent[1]).toMatchObject({
      body: { value: "0917 000 0101", reason: "Ljs has the newer number", clinic_version: 1 },
    });
  });

  it("asks for a choice and a reason before sending anything", async () => {
    const sent = recordWrites();
    const user = userEvent.setup();
    renderApp(PAGE);

    const form = await screen.findByRole("form", { name: "Decide group 1" });
    await user.click(within(form).getByRole("button", { name: "Save decision" }));

    expect(within(form).getByText("Choose what these rows are")).toBeInTheDocument();
    expect(within(form).getByText("Say why")).toBeInTheDocument();
    expect(sent).toHaveLength(0);
  });

  it("asks which name to use when the rows spell the clinic differently", async () => {
    serveBatch((batch) => {
      batch.rows.find((row) => row.import_row_id === LJS_ROW)!.proposed_fields!.clinic_name =
        "Harborview Clinic Inc.";
    });
    const sent = recordWrites();
    const user = userEvent.setup();
    renderApp(PAGE);

    const form = await decide(user, "The same clinic, new to SolNexus", "Same email");
    expect(within(form).getByRole("radio", { name: "Harborview Clinic Inc." })).toBeInTheDocument();
    await user.click(within(form).getByRole("radio", { name: "Another name" }));
    await user.click(within(form).getByRole("button", { name: "Save decision" }));
    expect(within(form).getByText("Choose or type the clinic name")).toBeInTheDocument();
    await user.type(within(form).getByLabelText("Clinic name"), "Harborview Medical Clinic");
    await user.click(within(form).getByRole("button", { name: "Save decision" }));

    // Wait for the answer, not just the request: a mock reply landing after the test would decide the next
    // test's freshly reset batch.
    expect(await screen.findByText("Group 1: created as one new clinic.")).toBeInTheDocument();
    expect(sent[0].body).toMatchObject({
      action: "create_clinic",
      clinic_name: "Harborview Medical Clinic",
    });
  });

  it("links a group to the existing clinic its rows match", async () => {
    serveBatch((batch) => {
      batch.rows
        .find((row) => row.import_row_id === JACKS_ROW)!
        .candidates.push({
          import_row_id: null,
          sheet: null,
          row: null,
          clinic_id: HARBORVIEW,
          clinic_name: "Harborview Clinic",
          basis: ["prior_import"],
        });
    });
    const sent = recordWrites();
    const user = userEvent.setup();
    renderApp(PAGE);

    const form = await decide(user, "The same clinic, already in SolNexus", "Imported last month");
    expect(
      within(form).getByRole("radio", { name: /Harborview Clinic \(imported before\)/ }),
    ).toBeChecked();
    await user.click(within(form).getByRole("button", { name: "Save decision" }));

    expect(await screen.findByText("Group 1: linked to the existing clinic.")).toBeInTheDocument();
    expect(sent[0].body).toEqual({
      import_row_ids: [JACKS_ROW, LJS_ROW],
      action: "link_clinic",
      clinic_id: HARBORVIEW,
      reason: "Imported last month",
    });
  });

  it("creates one clinic per row when they are different clinics", async () => {
    const sent = recordWrites();
    const user = userEvent.setup();
    renderApp(PAGE);

    const form = await decide(user, "Different clinics", "Two branches");
    await user.click(within(form).getByRole("button", { name: "Save decision" }));

    // Two requests in turn, each with the mock API's delay, so allow longer than the default second.
    expect(
      await screen.findByText("Group 1: created as separate clinics.", {}, { timeout: 3000 }),
    ).toBeInTheDocument();
    expect(sent.map((s) => s.body)).toEqual([
      { import_row_ids: [JACKS_ROW], action: "create_clinic", reason: "Two branches" },
      { import_row_ids: [LJS_ROW], action: "create_clinic", reason: "Two branches" },
    ]);
  });

  it("says another staff member decided first and shows the reloaded import", async () => {
    const user = userEvent.setup();
    renderApp(PAGE);
    const form = await decide(user, "Not a lead", "Duplicate rows");

    // The other SolTech staff member decides the same rows first.
    await decideImportRows(BATCH, {
      import_row_ids: [JACKS_ROW, LJS_ROW],
      action: "create_clinic",
      reason: "Same clinic",
    });
    await user.click(within(form).getByRole("button", { name: "Save decision" }));

    // The alert follows a request and a reload; role queries over the whole page are slow under jsdom.
    expect(await screen.findByRole("alert", {}, { timeout: 3000 })).toHaveTextContent(
      "Another staff member decided some of these rows first",
    );
    await waitFor(() => expect(screen.queryByRole("form", { name: "Decide group 1" })).toBeNull());
    expect(screen.getByRole("form", { name: "Resolve Phone" })).toBeInTheDocument();
  });

  it("refuses a field choice once the clinic was edited since, and reloads", async () => {
    const user = userEvent.setup();
    renderApp(PAGE);
    const form = await decide(user, "The same clinic, new to SolNexus", "Same clinic");
    await user.click(within(form).getByRole("button", { name: "Save decision" }));
    const phone = await screen.findByRole("form", { name: "Resolve Phone" });
    server.use(
      http.post("*/api/v1/imports/field-reviews/:id/resolve", () =>
        HttpResponse.json(
          { error: { code: "version_conflict", message: "This row changed.", details: [] } },
          { status: 409 },
        ),
      ),
    );

    await user.type(within(phone).getByLabelText("Reason"), "Jacks is right");
    await user.click(within(phone).getByRole("button", { name: "Save phone" }));

    // The alert follows a request and a reload; role queries over the whole page are slow under jsdom.
    expect(await screen.findByRole("alert", {}, { timeout: 3000 })).toHaveTextContent(
      "This clinic was edited after the review opened",
    );
  });
});
