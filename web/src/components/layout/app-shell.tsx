import type { ReactNode } from "react";
import { Link, Outlet, useLocation, useNavigate } from "react-router";
import { toast } from "sonner";
import { ChartNoAxesCombined, ClipboardList, FileSpreadsheet, type LucideIcon } from "lucide-react";

import { Avatar, AvatarFallback } from "@/components/ui/avatar";
import { Button } from "@/components/ui/button";
import { useAuth } from "@/features/auth/auth-provider";
import { LeadDetailDialog } from "@/features/leads/lead-dialog";
import { cn } from "@/lib/utils";

import { SyncStatus } from "./sync-status";

/** Top bar shared by every signed-in screen (wireframes 02–08). */
export function AppShell() {
  const { user, signOut } = useAuth();
  const navigate = useNavigate();
  const location = useLocation();
  const initials = user?.email.slice(0, 2).toUpperCase() ?? "?";

  async function handleSignOut() {
    try {
      await signOut();
    } catch {
      // The session is still live on the server, so stay on the page and say so.
      toast.error("Couldn't sign out. Check your connection and try again.");
      return;
    }
    navigate("/login", { replace: true });
  }

  return (
    <div className="flex min-h-svh flex-col">
      <header className="border-b border-header-border bg-header text-white">
        {/* Brand and sync status on the left, navigation and account on the right; wraps on narrow screens. */}
        <div className="mx-auto flex min-h-16 w-full flex-wrap items-center justify-between gap-x-4 gap-y-2 px-4 py-3 sm:px-6 md:flex-nowrap md:py-0 lg:px-10">
          <div className="flex items-center gap-3">
            <Link to="/" className="flex items-center gap-3 font-semibold text-white">
              {/* The logo is decorative: the "SolNexus" text beside it already names the link. */}
              <img src="/solnexus-mark.svg" alt="" className="h-6 w-auto" />
              SolNexus
            </Link>
            <SyncStatus />
          </div>
          <div className="flex flex-wrap items-center justify-end gap-2 md:flex-nowrap">
            <nav aria-label="Main" className="flex flex-wrap items-center gap-1">
              {NAV_ITEMS.map(({ to, label, icon: Icon, isActive }) => (
                <NavItem key={to} to={to} active={isActive(location.pathname)}>
                  <Icon aria-hidden="true" />
                  {label}
                </NavItem>
              ))}
            </nav>
            <span className="hidden text-sm text-white/70 xl:inline">{user?.email}</span>
            <Button
              variant="ghost"
              size="sm"
              className="text-white hover:bg-white/10 hover:text-white"
              onClick={handleSignOut}
            >
              Sign out
            </Button>
            <Avatar>
              <AvatarFallback>{initials}</AvatarFallback>
            </Avatar>
          </div>
        </div>
      </header>
      <main className="mx-auto w-full flex-1 px-4 py-8 sm:px-6 lg:px-10">
        <Outlet />
      </main>
      <LeadDetailDialog />
    </div>
  );
}

/** True on `base` and on any page below it, e.g. `/imports` and `/imports/<batch>`. */
function isUnder(pathname: string, base: string) {
  return pathname === base || pathname.startsWith(`${base}/`);
}

/**
 * Top-bar tabs. Each says which pages belong to it, so the tab stays highlighted on its sub-pages: Leads also covers
 * Add clinic (`/leads/new`), and Import workbook covers an import's results.
 */
const NAV_ITEMS: {
  to: string;
  label: string;
  icon: LucideIcon;
  isActive: (pathname: string) => boolean;
}[] = [
  {
    to: "/",
    label: "Leads",
    icon: ClipboardList,
    isActive: (pathname) => pathname === "/" || isUnder(pathname, "/leads"),
  },
  {
    to: "/analytics",
    label: "Analytics",
    icon: ChartNoAxesCombined,
    isActive: (pathname) => isUnder(pathname, "/analytics"),
  },
  {
    to: "/imports",
    label: "Import workbook",
    icon: FileSpreadsheet,
    isActive: (pathname) => isUnder(pathname, "/imports"),
  },
];

/**
 * One top-bar tab. The current tab gets a lighter background and an accent underline, and `aria-current="page"` so
 * screen readers announce it too: the highlight never relies on colour alone.
 */
function NavItem({ to, active, children }: { to: string; active: boolean; children: ReactNode }) {
  return (
    <Button
      variant="ghost"
      size="sm"
      className={cn(
        "text-white/80 hover:bg-white/10 hover:text-white",
        active &&
          "bg-white/15 font-semibold text-white shadow-[inset_0_-2px_0_var(--color-header-accent)]",
      )}
      asChild
    >
      <Link to={to} aria-current={active ? "page" : undefined}>
        {children}
      </Link>
    </Button>
  );
}
