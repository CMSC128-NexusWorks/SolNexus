import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { http, HttpResponse } from "msw";
import { describe, expect, it } from "vitest";

import { mockOverview } from "@/mocks/analytics";
import { setMockScenario } from "@/mocks/scenarios";
import { server } from "@/mocks/server";
import { renderApp } from "@/test/render";

/**
 * The analytics page (FR-15) against the mock API's synthetic gold. These follow what a SolTech owner sees: the
 * headline numbers, the funnel's leak, the speed-to-win finding, who is waiting, and honest empty/error states.
 */
describe("analytics page", () => {
  it("leads with the KPI tiles and their change, labelled as synthetic demo data", async () => {
    renderApp("/analytics");

    expect(await screen.findByRole("heading", { name: "How are we doing?" })).toBeInTheDocument();
    expect(await screen.findByText("Demo data (synthetic)")).toBeInTheDocument();
    const tiles = screen.getByRole("region", { name: /Key numbers/ });
    const newLeads = within(tiles).getByText("New leads").closest("li")!;
    expect(within(newLeads).getByText("31")).toBeInTheDocument();
    expect(newLeads).toHaveTextContent("+5 better vs previous 30 days");
    // Lower is better for reply time: a drop reads as "better", in words as well as colour.
    const reply = within(tiles).getByText("Median first reply").closest("li")!;
    expect(reply).toHaveTextContent("1.4 h");
    expect(reply).toHaveTextContent("−5.4 h better");
  });

  it("names the funnel's biggest leak and the speed-to-win finding in plain words", async () => {
    renderApp("/analytics");

    expect(await screen.findByText("Biggest leak:")).toBeInTheDocument();
    expect(screen.getByLabelText(/^Contacted: \d+ leads, 100% of all leads$/)).toBeInTheDocument();
    expect(
      screen.getByText(
        "Leads answered within an hour won 3.4× as often as leads that waited over a business day.",
      ),
    ).toBeInTheDocument();
  });

  it("re-scopes every section when the period changes", async () => {
    renderApp("/analytics");
    const contacted = await screen.findByLabelText(/^Contacted: /);
    const sixMonths = contacted.getAttribute("aria-label");

    await userEvent.click(screen.getByRole("radio", { name: "12 months" }));

    expect(await screen.findByText(/first contacted in the last 12 months/)).toBeInTheDocument();
    await waitFor(() =>
      expect(screen.getByLabelText(/^Contacted: /).getAttribute("aria-label")).not.toBe(sixMonths),
    );
  });

  it("reads the reply-time trend from the keyboard", async () => {
    renderApp("/analytics");
    const chart = await screen.findByRole("img", { name: /Median reply time per week/ });

    chart.focus();
    await userEvent.keyboard("{ArrowLeft}");

    const readout = await screen.findByText(/^Week of /);
    expect(readout.parentElement).toHaveTextContent(/median.*within target.*unanswered/);
  });

  it("lists leads waiting past the target and opens one", async () => {
    renderApp("/analytics");
    const card = (await screen.findByRole("heading", { name: "Leads waiting on us" })).closest(
      "[data-slot=card]",
    ) as HTMLElement;

    expect(card).toHaveTextContent("2 open leads past the reply target");
    await userEvent.click(within(card).getByRole("link", { name: "Lakeside Diagnostics" }));

    expect(
      await screen.findByRole("heading", { name: "Lakeside Diagnostics" }),
    ).toBeInTheDocument();
  });

  it("says analytics aren't built yet instead of showing zeros", async () => {
    setMockScenario("analytics-empty");
    renderApp("/analytics");

    expect(await screen.findByText("Analytics aren't built yet")).toBeInTheDocument();
    expect(screen.queryByText("New leads")).toBeNull();
  });

  it("says when there is too little data for reliable rates", async () => {
    setMockScenario("analytics-insufficient");
    renderApp("/analytics");

    expect(await screen.findByText(/only 2 leads in this period/)).toBeInTheDocument();
    expect(screen.queryByText("Biggest leak:")).toBeNull();
    expect(screen.getByText(/Not enough data yet: no lead has been open/)).toBeInTheDocument();
  });

  it("says AI insights are missing instead of listing zero concerns", async () => {
    // Gold lists every objection code with 0 until enrichment has run (e.g. no LLM key configured).
    const overview = mockOverview(6, new Date(), "normal");
    overview.objections = overview.objections.map((row) => ({
      ...row,
      journeys: 0,
      lost_journeys: 0,
    }));
    server.use(http.get("*/api/v1/analytics/overview", () => HttpResponse.json(overview)));
    renderApp("/analytics");

    expect(await screen.findByText(/No AI insights yet/)).toBeInTheDocument();
  });

  it("offers a retry when the analytics can't be loaded", async () => {
    setMockScenario("api-error");
    renderApp("/analytics");

    expect((await screen.findAllByText(/Couldn’t load data/)).length).toBeGreaterThan(0);
    expect(screen.getAllByRole("button", { name: "Retry" }).length).toBeGreaterThan(0);
  });

  it("is reachable from the top bar, and Leads goes back to Due today", async () => {
    const { router } = renderApp("/");

    await userEvent.click(await screen.findByRole("link", { name: "Analytics" }));
    expect(await screen.findByRole("heading", { name: "How are we doing?" })).toBeInTheDocument();
    await userEvent.click(screen.getByRole("link", { name: "Leads" }));

    await waitFor(() => expect(router.state.location.pathname).toBe("/"));
    expect(await screen.findByRole("region", { name: "Due today" })).toBeInTheDocument();
  });

  it("sends a signed-out visitor to sign in", async () => {
    const { router } = renderApp("/analytics", { user: null });

    expect(await screen.findByRole("heading", { name: "Sign in" })).toBeInTheDocument();
    expect(router.state.location.pathname).toBe("/login");
  });
});
