import { Navigate, useLocation, useNavigate, useParams, useSearchParams } from "react-router";

import { Dialog, DialogContent, DialogHeader, DialogTitle } from "@/components/ui/dialog";

import { LeadDetail } from "./lead-detail";
import { LEAD_PARAM, type LeadDialogState } from "./lead-location";
import { useLead } from "./queries";

/**
 * Shows the lead named by `?lead=<id>` (see `lead-location.ts`). Mounted once in the app shell, so a lead link opens
 * the same dialog from the dashboard, analytics or imports.
 */
export function LeadDetailDialog() {
  const [params] = useSearchParams();
  const leadId = params.get(LEAD_PARAM);
  const location = useLocation();
  const navigate = useNavigate();

  function close() {
    // Opened by an in-app link: going back removes the entry the link pushed, so Back doesn't reopen the dialog.
    // Opened from a pasted URL or a redirect there is nothing of ours to go back to, so drop the parameter in place.
    if ((location.state as LeadDialogState | null)?.leadDialogOpenedInApp) {
      navigate(-1);
      return;
    }
    const next = new URLSearchParams(location.search);
    next.delete(LEAD_PARAM);
    const search = next.size ? `?${next}` : "";
    navigate({ pathname: location.pathname, search, hash: location.hash }, { replace: true });
  }

  return (
    <Dialog open={!!leadId} onOpenChange={(open) => !open && close()}>
      {leadId && (
        // No separate description: the title names the lead, and the body is the description.
        <DialogContent
          aria-describedby={undefined}
          className="max-h-[calc(100svh-2rem)] overflow-y-auto p-6 sm:max-w-4xl"
        >
          {/* Keyed by lead so a confirmation that switches to the new clinic starts with fresh form state. */}
          <LeadDialogBody key={leadId} leadId={leadId} />
        </DialogContent>
      )}
    </Dialog>
  );
}

function LeadDialogBody({ leadId }: { leadId: string }) {
  const lead = useLead(leadId);
  return (
    <>
      <DialogHeader className="pr-8">
        <DialogTitle className="text-2xl font-semibold">
          {lead.data?.clinic_name ??
            lead.data?.proposed_clinic_name ??
            (lead.data ? "Clinic name unknown" : "Lead detail")}
        </DialogTitle>
      </DialogHeader>
      <LeadDetail leadId={leadId} />
    </>
  );
}

/** Old `/leads/<id>` links and bookmarks open the same lead's dialog over the dashboard. */
export function LeadRedirect() {
  const { clinicId = "" } = useParams();
  const location = useLocation();
  const params = new URLSearchParams(location.search);
  params.set(LEAD_PARAM, clinicId);
  return <Navigate replace to={{ pathname: "/", search: `?${params}`, hash: location.hash }} />;
}
