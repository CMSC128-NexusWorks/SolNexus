import { createBrowserRouter } from "react-router";

import { AppShell } from "@/components/layout/app-shell";
import { AnalyticsPage } from "@/features/analytics/analytics-page";
import { LoginPage } from "@/features/auth/login-page";
import { RequireAuth } from "@/features/auth/require-auth";
import { ImportPage } from "@/features/imports/import-page";
import { ImportResultPage } from "@/features/imports/import-result-page";
import { DashboardPage } from "@/features/leads/dashboard-page";
import { AddClinicPage } from "@/features/leads/add-clinic-page";
import { LeadRedirect } from "@/features/leads/lead-dialog";

import { NotFoundPage } from "./not-found-page";

// Add new screens here. Everything under RequireAuth needs a signed-in staff user.
export const routes = [
  { path: "/login", element: <LoginPage /> },
  {
    element: <RequireAuth />,
    children: [
      {
        element: <AppShell />,
        children: [
          { index: true, element: <DashboardPage /> },
          { path: "leads/new", element: <AddClinicPage /> },
          // Lead details open in a dialog (`?lead=<id>`); old detail-page links redirect to it.
          { path: "leads/:clinicId", element: <LeadRedirect /> },
          // FR-15: conversion and reply-speed analytics. Due today stays the landing page.
          { path: "analytics", element: <AnalyticsPage /> },
          { path: "imports", element: <ImportPage /> },
          { path: "imports/:batchId", element: <ImportResultPage /> },
          { path: "*", element: <NotFoundPage /> },
        ],
      },
    ],
  },
];

export function createAppRouter() {
  return createBrowserRouter(routes);
}
