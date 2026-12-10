import { render, screen, waitFor, within } from "@testing-library/react";
import { createMemoryRouter, RouterProvider } from "react-router";
import { expect } from "vitest";

import { AppProviders } from "@/app/providers";
import { routes } from "@/app/router";
import type { StaffUser } from "@/lib/api/types";
import { createQueryClient } from "@/lib/query-client";
import { MOCK_USER } from "@/mocks/data";
import { setMockSession } from "@/mocks/handlers";

interface RenderAppOptions {
  /** Start already signed in (default) or signed out. */
  user?: StaffUser | null;
}

/** Renders the real app at `path` with fresh providers. Use it for page-level tests. */
export function renderApp(path = "/", { user = MOCK_USER }: RenderAppOptions = {}) {
  setMockSession(user);
  const router = createMemoryRouter(routes, { initialEntries: [path] });
  const queryClient = createQueryClient();
  queryClient.setDefaultOptions({ queries: { retry: false } });

  return {
    router,
    queryClient,
    ...render(
      <AppProviders queryClient={queryClient}>
        <RouterProvider router={router} />
      </AppProviders>,
    ),
  };
}

/**
 * Opens a lead's details dialog over the dashboard, as a lead link does, and waits until the lead has loaded (its title
 * is no longer the "Lead detail" placeholder). Returns the dialog: query inside it, since the dashboard behind lists
 * the same lead too. The longer timeout covers the dashboard loading alongside the dialog on a busy test run.
 */
export async function renderLead(leadId: string, options?: RenderAppOptions) {
  const result = renderApp(`/?lead=${leadId}`, options);
  const dialog = await screen.findByRole("dialog", {}, { timeout: 5000 });
  await waitFor(
    () => expect(within(dialog).queryByRole("heading", { name: "Lead detail" })).toBeNull(),
    { timeout: 5000 },
  );
  return { ...result, dialog };
}
