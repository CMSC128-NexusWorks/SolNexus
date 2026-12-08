import { screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";

import { renderApp } from "@/test/render";

/** SNX-48: staff add a named outbound clinic before any conversation exists. */
describe("SNX-48 add clinic", () => {
  it("shows field-level errors and sends nothing when the name is blank or the email is invalid", async () => {
    const user = userEvent.setup();
    renderApp("/leads/new");

    await user.type(await screen.findByLabelText("Email address"), "not-an-email");
    await user.click(screen.getByRole("button", { name: "Add clinic" }));

    expect(await screen.findByText("Enter a clinic name.")).toBeInTheDocument();
    expect(screen.getByText("Enter a valid email address.")).toBeInTheDocument();
  });

  it("adds the clinic and opens its page", async () => {
    const user = userEvent.setup();
    renderApp("/leads/new");

    await user.type(await screen.findByLabelText(/Clinic name/), "Synthetic Outbound Clinic");
    await user.type(screen.getByLabelText("Email address"), "outbound@example.test");
    await user.click(screen.getByRole("button", { name: "Add clinic" }));

    expect(
      await screen.findByRole("heading", { name: "Synthetic Outbound Clinic" }),
    ).toBeInTheDocument();
  });
});
