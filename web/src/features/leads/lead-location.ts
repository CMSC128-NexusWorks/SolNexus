import { useLocation, useNavigate } from "react-router";

/**
 * A lead's details open in a dialog over the page staff are on, instead of on their own page. The open lead lives in
 * the `?lead=<id>` search parameter, so the dialog survives a refresh, can be linked to, and the browser's Back button
 * closes it. The page underneath keeps its own parameters (the dashboard's search and status filter), so closing the
 * dialog returns staff to exactly the list they were working through.
 */
export const LEAD_PARAM = "lead";

/** Set on in-app links, so closing can step back through history instead of leaving a duplicate entry behind. */
export interface LeadDialogState {
  leadDialogOpenedInApp?: boolean;
}

/** Builds the location that opens `leadId`'s dialog over the current page, keeping its other search parameters. */
export function useLeadLocation() {
  const location = useLocation();
  return (leadId: string) => {
    const params = new URLSearchParams(location.search);
    params.set(LEAD_PARAM, leadId);
    return { pathname: location.pathname, search: `?${params}` };
  };
}

/** Replaces the open lead, e.g. an inquiry with the clinic it was confirmed as. Keeps how the dialog was opened. */
export function useSwitchLead() {
  const navigate = useNavigate();
  const location = useLocation();
  const leadLocation = useLeadLocation();
  return (leadId: string) =>
    navigate(leadLocation(leadId), { replace: true, state: location.state });
}
