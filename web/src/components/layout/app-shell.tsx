import { Link, Outlet, useNavigate } from "react-router";
import { toast } from "sonner";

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
      <header className="border-b bg-muted/40">
        {/* Wraps on narrow screens: with Leads and Analytics links the nav no longer fits a phone-width row. */}
        <div className="mx-auto flex min-h-16 max-w-7xl flex-wrap items-center gap-x-4 gap-y-2 px-4 py-3 sm:px-6 md:grid md:h-16 md:grid-cols-[1fr_auto_1fr] md:py-0">
          <Link to="/" className="flex items-center gap-3 font-semibold">
            <span aria-hidden className="size-7 rounded-sm bg-muted-foreground/30" />
            SolNexus
          </Link>
          <SyncStatus />
          <div className="flex flex-wrap items-center justify-end gap-2">
            <Button variant="ghost" size="sm" asChild>
              <Link to="/">Leads</Link>
            </Button>
            <Button variant="ghost" size="sm" asChild>
              <Link to="/analytics">Analytics</Link>
            </Button>
            <Button variant="ghost" size="sm" asChild>
              <Link to="/imports">Import workbook</Link>
            </Button>
            <span className="hidden text-sm text-muted-foreground sm:inline">{user?.email}</span>
            <Button variant="ghost" size="sm" onClick={handleSignOut}>
              Sign out
            </Button>
            <Avatar>
              <AvatarFallback>{initials}</AvatarFallback>
            </Avatar>
          </div>
        </div>
      </header>
      <main className="mx-auto w-full max-w-7xl flex-1 px-4 py-8 sm:px-6">
        <Outlet />
      </main>
    </div>
  );
}
