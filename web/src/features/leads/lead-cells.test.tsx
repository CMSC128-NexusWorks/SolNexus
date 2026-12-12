import { render, screen, within } from "@testing-library/react";
import type { ReactNode } from "react";
import { MemoryRouter } from "react-router";
import { describe, expect, it } from "vitest";

import { Table } from "@/components/ui/table";
import type { LeadRow } from "@/lib/api/types";

import { ClinicContactCell, LeadTableHeader, NextCell } from "./lead-cells";
import { LEAD_COLUMN_WIDTHS } from "./lead-columns";

/** A lead row with only what these cells read; the cast is safe because the cells read nothing else. */
function lead(fields: Partial<LeadRow>): LeadRow {
  return {
    lead_id: "10000000-0000-4000-8000-0000000000aa",
    record_type: "clinic",
    clinic_name: "Synthetic Test Clinic",
    clinic_name_state: "confirmed",
    status_code: "contacted",
    next_action_date: null,
    version: 1,
    ...fields,
  } as LeadRow;
}

/** Cells render inside a real table row, and the clinic link needs a router. */
function inRow(cell: ReactNode) {
  return render(
    <MemoryRouter>
      <table>
        <tbody>
          <tr>{cell}</tr>
        </tbody>
      </table>
    </MemoryRouter>,
  );
}

describe("ClinicContactCell (SNX-89)", () => {
  it("shows a placeholder line for every missing contact value", () => {
    inRow(
      <ClinicContactCell row={lead({ contact_person: null, contact_number: null, email: null })} />,
    );
    expect(screen.getByText("No contact person")).toBeInTheDocument();
    expect(screen.getByText("No phone")).toBeInTheDocument();
    expect(screen.getByText("No email")).toBeInTheDocument();
  });

  it("shows the contact values when present", () => {
    inRow(
      <ClinicContactCell
        row={lead({
          contact_person: "Dr. Example Person",
          contact_number: "0917 000 0000",
          email: "person@example.test",
        })}
      />,
    );
    expect(screen.getByText("Dr. Example Person")).toBeInTheDocument();
    expect(screen.getByText("0917 000 0000")).toBeInTheDocument();
    expect(screen.getByText("person@example.test")).toBeInTheDocument();
    expect(screen.queryByText("No email")).toBeNull();
  });
});

describe("NextCell (SNX-89)", () => {
  it("marks an overdue follow-up on its date line", () => {
    inRow(<NextCell row={lead({ next_action_date: "2000-01-01" })} />);
    const line = screen.getByText(/2000-01-01/).closest("[data-line]");
    expect(line).not.toBeNull();
    expect(within(line as HTMLElement).getByText("Overdue")).toBeInTheDocument();
  });

  it("does not mark a closed lead's old date as overdue", () => {
    inRow(
      <NextCell
        row={lead({ status_code: "closed", close_outcome: "won", next_action_date: "2000-01-01" })}
      />,
    );
    expect(screen.getByText(/2000-01-01/)).toBeInTheDocument();
    expect(screen.queryByText("Overdue")).toBeNull();
  });

  it("shows placeholders in Next", () => {
    inRow(
      <NextCell row={lead({ next_action_date: null, next_step: null, next_meeting_at: null })} />,
    );
    expect(screen.getByText("Not scheduled")).toBeInTheDocument();
    expect(screen.getByText("No next step")).toBeInTheDocument();
    expect(screen.getByText("No meeting booked")).toBeInTheDocument();
  });
});

describe("LeadTableHeader (SNX-89)", () => {
  it("uses the same column widths in every table", () => {
    for (const second of ["Status", "Suggestion"] as const) {
      const { unmount } = render(
        <Table>
          <LeadTableHeader second={second} />
        </Table>,
      );
      const headers = screen.getAllByRole("columnheader");
      expect(headers.map((h) => h.textContent)).toEqual([
        "Clinic / contact",
        second,
        "Next",
        "Last contact",
        "Actions",
      ]);
      headers.forEach((header, i) => expect(header.className).toContain(LEAD_COLUMN_WIDTHS[i]));
      unmount();
    }
  });
});

describe("lead table cell alignment (SNX-89 review)", () => {
  // shadcn's TableCell sets align-middle on every td, which beats align-top on the row; the shared cell class must
  // put each cell's first line at the top so the columns' first lines line up across a tall row.
  it("aligns every lead cell to the top of its row", () => {
    inRow(<ClinicContactCell row={lead({})} />);
    expect(screen.getByRole("cell").className).toContain("align-top");
  });
});

describe("IconLine wrapping (SNX-89 render check)", () => {
  // At 768px a long email inside a flex/grid line kept its full width and pushed 44px past the cell: break-words
  // does not lower a flex or grid item's minimum width, overflow-wrap:anywhere does. jsdom has no layout, so this
  // pins the utility; the browser check at 768px is the behavioural proof.
  it("lets a long unbroken value wrap inside a narrow column", () => {
    inRow(
      <ClinicContactCell row={lead({ email: "a-very-long-synthetic-address@example.test" })} />,
    );
    const value = screen.getByText("a-very-long-synthetic-address@example.test");
    expect(value.className).toContain("wrap-anywhere");
    expect(value.closest("[data-line]")?.className).toContain("min-w-0");
  });
});
