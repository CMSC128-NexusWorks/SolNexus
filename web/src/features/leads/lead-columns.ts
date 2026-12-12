/**
 * Column widths and cell spacing shared by every dashboard lead table (SNX-89). Kept apart from the cell components in
 * `lead-cells.tsx` so that file exports components only (React fast refresh).
 */

/** One width per column, in column order. The second column is Status, or Suggestion in Suggested follow-ups. */
export const LEAD_COLUMN_WIDTHS = ["w-[22%]", "w-[22%]", "w-[22%]", "w-[16%]", "w-[18%]"] as const;

/**
 * Every lead cell wraps its text inside the column instead of widening the table, and starts at the top of the row:
 * shadcn's TableCell sets align-middle on each td, which would float a one-line cell in the middle of a tall row.
 */
export const LEAD_CELL_CLASS = "px-3 py-4 align-top break-words whitespace-normal";
