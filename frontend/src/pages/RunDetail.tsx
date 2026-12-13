import { useQuery } from "@tanstack/react-query";
import { ArrowLeft, Check, X } from "lucide-react";
import { Link, useParams } from "react-router";
import { ErrorState, ResultBadge, Spinner, Stat } from "@/components/common";
import { Button } from "@/components/ui/button";
import { Alert, Card, PageHeader } from "@/components/ui/primitives";
import { api } from "@/lib/api";
import { useDocumentTitle, useProjectApi } from "@/lib/hooks";
import type { TestRun } from "@/lib/types";
import { cn, formatDate, formatDuration } from "@/lib/utils";

const show = (v: unknown) => (v === undefined ? "—" : typeof v === "string" ? v : JSON.stringify(v));

export default function RunDetail() {
  useDocumentTitle("Test run");
  const { runId } = useParams();
  const { p, key, projectId } = useProjectApi();
  const run = useQuery({ queryKey: key("run", runId), queryFn: () => api<TestRun>(p(`/runs/${runId}`)) });
  if (run.isLoading) return <Spinner />;
  if (run.isError) return <ErrorState error={run.error} retry={run.refetch} />;
  const r = run.data!;
  return (
    <>
      <Button variant="ghost" size="sm" asChild className="mb-2">
        <Link to={`/app/projects/${projectId}/tests`}>
          <ArrowLeft /> Tests
        </Link>
      </Button>
      <PageHeader title={r.name} description={`${formatDate(r.created_at)} · ${formatDuration(r.duration_ms)}`} actions={<ResultBadge status={r.status} />} />
      <Card className="grid grid-cols-2 gap-4 p-5 sm:grid-cols-5">
        <Stat label="Total" value={r.total} />
        <Stat label="Passed" value={<span className="text-success">{r.passed}</span>} />
        <Stat label="Failed" value={<span className="text-danger">{r.failed}</span>} />
        <Stat label="Errors" value={<span className="text-warning">{r.errored}</span>} />
        <Stat label="Skipped" value={r.skipped} />
      </Card>
      <div className="mt-6 space-y-3">
        {(r.results ?? []).map((res) => (
          <Card key={res.id} className="p-4">
            <div className="flex flex-wrap items-center gap-2">
              <ResultBadge status={res.status} />
              <span className="font-medium">{res.test_name}</span>
              <span className="text-xs text-muted-foreground">
                {res.status_code !== null ? `HTTP ${res.status_code}` : "no response"} · {formatDuration(res.duration_ms)}
              </span>
              {res.history_id && (
                <Link to={`/app/projects/${projectId}/assistant?task=explain_error&history=${res.history_id}`} className="ml-auto text-xs text-accent hover:underline">
                  Explain this result
                </Link>
              )}
            </div>
            {res.error && (
              <Alert tone={res.status === "skipped" ? "info" : "error"} className="mt-2">
                {res.error}
              </Alert>
            )}
            {res.assertion_results.length > 0 && (
              <ul className="mt-3 space-y-1 text-sm">
                {res.assertion_results.map((a) => (
                  <li key={a.index} className="flex items-start gap-2">
                    {a.passed ? <Check className="mt-0.5 size-4 shrink-0 text-success" aria-label="passed" /> : <X className="mt-0.5 size-4 shrink-0 text-danger" aria-label="failed" />}
                    <div className="min-w-0">
                      <p className={cn(!a.passed && "text-danger")}>{a.message}</p>
                      {!a.passed && (a.expected != null || a.actual != null) && (
                        <p className="break-all font-mono text-xs text-muted-foreground">
                          expected {show(a.expected)} · actual {show(a.actual)}
                        </p>
                      )}
                    </div>
                  </li>
                ))}
              </ul>
            )}
          </Card>
        ))}
      </div>
    </>
  );
}
