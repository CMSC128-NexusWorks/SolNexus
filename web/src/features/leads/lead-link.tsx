import type { ReactNode } from "react";
import { Link } from "react-router";

import { type LeadDialogState, useLeadLocation } from "./lead-location";

/** A link that opens a lead's dialog over the current page. Use it wherever a clinic or contact links to its details. */
export function LeadLink({
  leadId,
  className,
  children,
}: {
  leadId: string;
  className?: string;
  children: ReactNode;
}) {
  const leadLocation = useLeadLocation();
  return (
    <Link
      className={className}
      to={leadLocation(leadId)}
      state={{ leadDialogOpenedInApp: true } satisfies LeadDialogState}
    >
      {children}
    </Link>
  );
}
