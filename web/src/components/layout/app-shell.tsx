import { Link, Outlet, useNavigate } from "react-router";
import { toast } from "sonner";
import { ChartNoAxesCombined, ClipboardList, FileSpreadsheet } from "lucide-react";

import { Avatar, AvatarFallback } from "@/components/ui/avatar";
import { Button } from "@/components/ui/button";
import { useAuth } from "@/features/auth/auth-provider";

import { SyncStatus } from "./sync-status";

/** Top bar shared by every signed-in screen (wireframes 02–08). */
export function AppShell() {
  const { user, signOut } = useAuth();
  const navigate = useNavigate();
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
        {/* Wraps on narrow screens: with Leads and Analytics links the nav no longer fits a phone-width row. */}
        <div className="mx-auto flex min-h-16 w-full flex-wrap items-center gap-x-4 gap-y-2 px-4 py-3 sm:px-6 md:grid md:h-16 md:grid-cols-[auto_1fr_auto] md:py-0 lg:px-10">
          <Link to="/" className="flex items-center gap-3 font-semibold text-white">
            {/* The logo is decorative: the "SolNexus" text beside it already names the link. */}
            <img src="/solnexus-mark.svg" alt="" className="h-6 w-auto" />
            SolNexus
          </Link>
          <div className="md:justify-self-center">
            <SyncStatus />
          </div>
          <div className="flex flex-wrap items-center justify-end gap-2 md:flex-nowrap">
            <Button
              variant="ghost"
              size="sm"
              className="text-white hover:bg-white/10 hover:text-white"
              asChild
            >
              <Link to="/">
                <ClipboardList aria-hidden="true" />
                Leads
              </Link>
            </Button>
            <Button
              variant="ghost"
              size="sm"
              className="text-white hover:bg-white/10 hover:text-white"
              asChild
            >
              <Link to="/analytics">
                <ChartNoAxesCombined aria-hidden="true" />
                Analytics
              </Link>
            </Button>
            <Button
              variant="ghost"
              size="sm"
              className="text-white hover:bg-white/10 hover:text-white"
              asChild
            >
              <Link to="/imports">
                <FileSpreadsheet aria-hidden="true" />
                Import workbook
              </Link>
            </Button>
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
    </div>
  );
}
