import { useQuery } from "@tanstack/react-query";
import { ArrowRight, Bot, FolderKanban, Plus, ShieldCheck } from "lucide-react";
import { useState } from "react";
import { Link } from "react-router";
import { ErrorState, Spinner, Stat } from "@/components/common";
import { Button } from "@/components/ui/button";
import { Alert, Badge, Card, CardContent, CardDescription, CardHeader, CardTitle, EmptyState, PageHeader, Progress } from "@/components/ui/primitives";
import { api } from "@/lib/api";
import { useAuth, useWorkspace } from "@/lib/auth";
import { useDocumentTitle, useMeta, useProjects } from "@/lib/hooks";
import { formatBytes } from "@/lib/request";
import { timeAgo } from "@/lib/utils";
import { ProjectDialog } from "./Projects";

export default function Dashboard() {
  useDocumentTitle("Dashboard");
  const { user } = useAuth();
  const { workspace, id, path, can } = useWorkspace();
  const projects = useProjects();
  const meta = useMeta();
  const usage = useQuery({
    queryKey: ["ws", id, "usage"],
    queryFn: () => api<{ ai_requests_today: number; ai_requests_per_day: number }>(path("/usage")),
  });
  const [creating, setCreating] = useState(false);
  const totals = (projects.data ?? []).reduce(
    (acc, p) => {
      for (const [k, v] of Object.entries(p.counts)) acc[k] = (acc[k] ?? 0) + (v ?? 0);
      return acc;
    },
    {} as Record<string, number>,
  );

  return (
    <>
      <PageHeader
        title={`Welcome${user?.full_name ? `, ${user.full_name.split(" ")[0]}` : ""}`}
        description={`Workspace “${workspace.name}” · your role: ${workspace.role}`}
        actions={
          can("member") && (
            <Button onClick={() => setCreating(true)}>
              <Plus /> New project
            </Button>
          )
        }
      />
      <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
        <Card className="p-5">
          <Stat label="Projects" value={projects.data?.length ?? "—"} />
        </Card>
        <Card className="p-5">
          <Stat label="Endpoints imported" value={totals.endpoints ?? 0} hint={`${totals.specs ?? 0} specifications`} />
        </Card>
        <Card className="p-5">
          <Stat label="Saved requests" value={totals.requests ?? 0} hint={`${totals.collections ?? 0} collections`} />
        </Card>
        <Card className="p-5">
          <Stat label="API tests" value={totals.tests ?? 0} hint={`${totals.mocks ?? 0} mock servers`} />
        </Card>
      </div>

      <div className="mt-6 grid gap-6 lg:grid-cols-3">
        <Card className="lg:col-span-2">
          <CardHeader className="flex-row items-center justify-between">
            <div>
              <CardTitle>Recent projects</CardTitle>
              <CardDescription>Most recently updated first.</CardDescription>
            </div>
            <Button variant="ghost" size="sm" asChild>
              <Link to="/app/projects">
                All projects <ArrowRight />
              </Link>
            </Button>
          </CardHeader>
          <CardContent>
            {projects.isLoading ? (
              <Spinner />
            ) : projects.isError ? (
              <ErrorState error={projects.error} retry={projects.refetch} />
            ) : !projects.data?.length ? (
              <EmptyState
                icon={<FolderKanban />}
                title="No projects yet"
                description="A project holds the specifications, requests, environments, tests and mocks for one API."
                action={can("member") && <Button onClick={() => setCreating(true)}>Create a project</Button>}
              />
            ) : (
              <ul className="divide-y divide-border">
                {projects.data.slice(0, 6).map((p) => (
                  <li key={p.id}>
                    <Link to={`/app/projects/${p.id}/requests`} className="flex items-center gap-3 py-3 hover:text-accent">
                      <span className="min-w-0 flex-1">
                        <span className="block truncate font-medium">{p.name}</span>
                        <span className="block truncate text-xs text-muted-foreground">
                          {p.counts.endpoints ?? 0} endpoints · {p.counts.requests ?? 0} requests · {p.counts.tests ?? 0} tests · updated {timeAgo(p.updated_at)}
                        </span>
                      </span>
                      {p.visibility === "restricted" && <Badge>Restricted</Badge>}
                      <ArrowRight className="size-4 text-muted-foreground" />
                    </Link>
                  </li>
                ))}
              </ul>
            )}
          </CardContent>
        </Card>

        <div className="space-y-6">
          <Card>
            <CardHeader>
              <CardTitle className="flex items-center gap-2">
                <Bot className="size-4" /> AI assistant
              </CardTitle>
              <CardDescription>{meta.data?.ai.message ?? "Loading…"}</CardDescription>
            </CardHeader>
            <CardContent className="space-y-2 text-sm">
              {!workspace.ai_enabled && <Alert tone="warning">AI is switched off for this workspace. Rule-based help is still available.</Alert>}
              {usage.data && (
                <>
                  <div className="flex justify-between text-muted-foreground">
                    <span>AI requests today</span>
                    <span className="tabular-nums">
                      {usage.data.ai_requests_today} / {usage.data.ai_requests_per_day}
                    </span>
                  </div>
                  <Progress
                    label="AI requests used today"
                    value={usage.data.ai_requests_per_day ? usage.data.ai_requests_today / usage.data.ai_requests_per_day : 0}
                    tone={usage.data.ai_requests_today >= usage.data.ai_requests_per_day ? "red" : "indigo"}
                  />
                </>
              )}
            </CardContent>
          </Card>
          <Card>
            <CardHeader>
              <CardTitle className="flex items-center gap-2">
                <ShieldCheck className="size-4" /> Network policy
              </CardTitle>
            </CardHeader>
            <CardContent className="space-y-1 text-sm text-muted-foreground">
              {meta.data ? (
                <>
                  <p>
                    Private and internal addresses:{" "}
                    <strong className="text-foreground">{meta.data.network.private_targets_allowed ? "allowed (development only)" : "blocked"}</strong>
                  </p>
                  {meta.data.network.allowlist_enabled && <p>An administrator allow-list of extra hosts is active.</p>}
                  <p>
                    Public hosts:{" "}
                    <strong className="text-foreground">
                      {meta.data.network.outbound_mode === "allowlist"
                        ? meta.data.network.outbound_hosts.length
                          ? `only ${meta.data.network.outbound_hosts.join(", ")} (and mock APIs)`
                          : "none - only this server's mock APIs"
                        : "any public host"}
                    </strong>
                  </p>
                  <p>Response limit: {formatBytes(meta.data.limits.max_response_bytes)}</p>
                  <p>Max timeout: {Math.round(meta.data.limits.request_timeout_max_ms / 1000)} s</p>
                  <p>Requests per minute (you): {meta.data.limits.requests_per_minute_per_user}</p>
                </>
              ) : (
                <p>Loading…</p>
              )}
            </CardContent>
          </Card>
        </div>
      </div>
      <ProjectDialog open={creating} onOpenChange={setCreating} />
    </>
  );
}
