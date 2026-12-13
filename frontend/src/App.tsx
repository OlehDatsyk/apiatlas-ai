import { Loader2 } from "lucide-react";
import { lazy, Suspense, type ReactNode } from "react";
import { Navigate, Route, Routes, useLocation } from "react-router";
import AppShell from "@/components/AppShell";
import { useAuth } from "@/lib/auth";
import { LoginPage, RegisterPage } from "@/pages/Auth";
import Landing from "@/pages/Landing";
import NotFound from "@/pages/NotFound";

const Dashboard = lazy(() => import("@/pages/Dashboard"));
const Projects = lazy(() => import("@/pages/Projects"));
const Requests = lazy(() => import("@/pages/Requests"));
const Explorer = lazy(() => import("@/pages/Explorer"));
const Environments = lazy(() => import("@/pages/Environments"));
const Tests = lazy(() => import("@/pages/Tests"));
const RunDetail = lazy(() => import("@/pages/RunDetail"));
const History = lazy(() => import("@/pages/History"));
const Mocks = lazy(() => import("@/pages/Mocks"));
const Assistant = lazy(() => import("@/pages/Assistant"));
const Settings = lazy(() => import("@/pages/Settings"));

function FullPageSpinner() {
  return (
    <div className="flex min-h-[50vh] items-center justify-center" role="status" aria-label="Loading">
      <Loader2 className="size-6 animate-spin text-muted-foreground" />
    </div>
  );
}

function RequireAuth({ children }: { children: ReactNode }) {
  const { status } = useAuth();
  const location = useLocation();
  if (status === "loading") return <FullPageSpinner />;
  if (status === "anonymous") return <Navigate to={`/login?next=${encodeURIComponent(location.pathname + location.search)}`} replace />;
  return <>{children}</>;
}

function GuestOnly({ children }: { children: ReactNode }) {
  const { status } = useAuth();
  if (status === "loading") return <FullPageSpinner />;
  if (status === "authenticated") return <Navigate to="/app" replace />;
  return <>{children}</>;
}

export default function App() {
  return (
    <Suspense fallback={<FullPageSpinner />}>
      <Routes>
        <Route path="/" element={<Landing />} />
        <Route path="/login" element={<GuestOnly><LoginPage /></GuestOnly>} />
        <Route path="/register" element={<GuestOnly><RegisterPage /></GuestOnly>} />
        <Route
          path="/app"
          element={
            <RequireAuth>
              <AppShell />
            </RequireAuth>
          }
        >
          <Route index element={<Dashboard />} />
          <Route path="projects" element={<Projects />} />
          <Route path="projects/:projectId" element={<Navigate to="requests" replace />} />
          <Route path="projects/:projectId/requests" element={<Requests />} />
          <Route path="projects/:projectId/explorer" element={<Explorer />} />
          <Route path="projects/:projectId/environments" element={<Environments />} />
          <Route path="projects/:projectId/tests" element={<Tests />} />
          <Route path="projects/:projectId/runs/:runId" element={<RunDetail />} />
          <Route path="projects/:projectId/history" element={<History />} />
          <Route path="projects/:projectId/mocks" element={<Mocks />} />
          <Route path="projects/:projectId/assistant" element={<Assistant />} />
          <Route path="settings" element={<Settings />} />
          <Route path="*" element={<NotFound inApp />} />
        </Route>
        <Route path="*" element={<NotFound />} />
      </Routes>
    </Suspense>
  );
}
