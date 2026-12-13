import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { FlaskConical, Layers, MoreHorizontal, Pencil, Play, Plus, Trash2 } from "lucide-react";
import { type FormEvent, useEffect, useState } from "react";
import { Link, useLocation, useNavigate } from "react-router";
import { toast } from "sonner";
import { AssertionEditor } from "@/components/AssertionEditor";
import { EnvironmentPicker, useActiveEnvironment } from "@/components/EnvironmentPicker";
import { ErrorState, MethodTag, Pagination, ResultBadge, Spinner, SuggestionLabel } from "@/components/common";
import { RequestEditor } from "@/components/RequestEditor";
import { Button } from "@/components/ui/button";
import {
  ConfirmDialog,
  Dialog,
  DialogContent,
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuTrigger,
  Tabs,
  TabsContent,
  TabsList,
  TabsTrigger,
} from "@/components/ui/overlay";
import { Card, EmptyState, Field, Input, PageHeader, Textarea } from "@/components/ui/primitives";
import { api, errorMessage } from "@/lib/api";
import { useDocumentTitle, useMeta, useProjectApi } from "@/lib/hooks";
import { describeAssertion, emptyRequest, normaliseRequest } from "@/lib/request";
import type { ApiTest, Assertion, Paged, RequestSpec, Suite, TestRun } from "@/lib/types";
import { formatDuration, timeAgo } from "@/lib/utils";

interface TestDraft {
  id?: string;
  name: string;
  description: string;
  endpoint_id: string | null;
  request: RequestSpec;
  assertions: Assertion[];
}

function TestDialog({ draft, onClose }: { draft: TestDraft | null; onClose: () => void }) {
  const { p, key } = useProjectApi();
  const qc = useQueryClient();
  const [value, setValue] = useState<TestDraft | null>(draft);
  useEffect(() => setValue(draft), [draft]);
  const save = useMutation({
    mutationFn: (t: TestDraft) =>
      t.id
        ? api<ApiTest>(p(`/tests/${t.id}`), { method: "PATCH", body: { name: t.name, description: t.description, request: t.request, assertions: t.assertions } })
        : api<ApiTest>(p("/tests"), { body: { name: t.name, description: t.description, endpoint_id: t.endpoint_id, request: t.request, assertions: t.assertions } }),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: key("tests") });
      onClose();
      toast.success("Test saved");
    },
    onError: (e) => toast.error(errorMessage(e)),
  });
  if (!value) return null;
  const submit = (e: FormEvent) => {
    e.preventDefault();
    save.mutate(value);
  };
  return (
    <Dialog open onOpenChange={(o) => !o && onClose()}>
      <DialogContent title={value.id ? "Edit test" : "New test"} className="max-w-4xl">
        <form onSubmit={submit} className="space-y-4">
          <div className="grid gap-3 sm:grid-cols-2">
            <Field label="Name" htmlFor="test-name">
              <Input id="test-name" value={value.name} onChange={(e) => setValue({ ...value, name: e.target.value })} maxLength={200} required />
            </Field>
            <Field label="Description" htmlFor="test-desc">
              <Textarea id="test-desc" value={value.description} onChange={(e) => setValue({ ...value, description: e.target.value })} maxLength={4000} className="min-h-9" />
            </Field>
          </div>
          <div>
            <h3 className="mb-2 text-sm font-semibold">Request</h3>
            <RequestEditor value={value.request} onChange={(request) => setValue({ ...value, request })} idPrefix="test" />
          </div>
          <div>
            <h3 className="mb-2 text-sm font-semibold">Assertions</h3>
            <AssertionEditor value={value.assertions} onChange={(assertions) => setValue({ ...value, assertions })} endpointId={value.endpoint_id} />
          </div>
          <div className="flex justify-end">
            <Button type="submit" loading={save.isPending} disabled={!value.name.trim() || !value.request.url.trim()}>
              Save test
            </Button>
          </div>
        </form>
      </DialogContent>
    </Dialog>
  );
}

function SuiteDialog({ suite, tests, onClose }: { suite: Suite | "new" | null; tests: ApiTest[]; onClose: () => void }) {
  const { p, key } = useProjectApi();
  const qc = useQueryClient();
  const [name, setName] = useState("");
  const [description, setDescription] = useState("");
  const [ids, setIds] = useState<string[]>([]);
  useEffect(() => {
    if (suite && suite !== "new") {
      setName(suite.name);
      setDescription(suite.description);
      setIds(suite.test_ids);
    } else {
      setName("");
      setDescription("");
      setIds([]);
    }
  }, [suite]);
  const save = useMutation({
    mutationFn: () =>
      suite && suite !== "new"
        ? api(p(`/suites/${suite.id}`), { method: "PATCH", body: { name, description, test_ids: ids } })
        : api(p("/suites"), { body: { name, description, test_ids: ids } }),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: key("suites") });
      onClose();
    },
    onError: (e) => toast.error(errorMessage(e)),
  });
  if (!suite) return null;
  return (
    <Dialog open onOpenChange={(o) => !o && onClose()}>
      <DialogContent title={suite === "new" ? "New suite" : "Edit suite"} description="Tests run in the order they are listed.">
        <form
          className="space-y-4"
          onSubmit={(e) => {
            e.preventDefault();
            save.mutate();
          }}
        >
          <Field label="Name" htmlFor="suite-name">
            <Input id="suite-name" value={name} onChange={(e) => setName(e.target.value)} maxLength={200} required />
          </Field>
          <Field label="Description" htmlFor="suite-desc">
            <Textarea id="suite-desc" value={description} onChange={(e) => setDescription(e.target.value)} maxLength={2000} />
          </Field>
          <fieldset className="max-h-64 space-y-1 overflow-y-auto rounded-md border border-border p-2">
            <legend className="px-1 text-sm font-medium">Tests</legend>
            {tests.map((t) => (
              <label key={t.id} className="flex items-center gap-2 text-sm">
                <input
                  type="checkbox"
                  className="size-4 accent-[color:var(--accent)]"
                  checked={ids.includes(t.id)}
                  onChange={(e) => setIds((cur) => (e.target.checked ? [...cur, t.id] : cur.filter((x) => x !== t.id)))}
                  aria-label={`Include ${t.name}`}
                />
                <MethodTag method={t.request.method} /> <span className="truncate">{t.name}</span>
              </label>
            ))}
            {tests.length === 0 && <p className="text-sm text-muted-foreground">Create tests first.</p>}
          </fieldset>
          <div className="flex justify-end">
            <Button type="submit" loading={save.isPending} disabled={!name.trim()}>
              Save suite
            </Button>
          </div>
        </form>
      </DialogContent>
    </Dialog>
  );
}

export default function Tests() {
  useDocumentTitle("Tests");
  const { p, key, can, projectId } = useProjectApi();
  const qc = useQueryClient();
  const meta = useMeta();
  const navigate = useNavigate();
  const location = useLocation();
  const [, envId, chooseEnv, environments] = useActiveEnvironment();
  const [editing, setEditing] = useState<TestDraft | null>(null);
  const [suiteEditing, setSuiteEditing] = useState<Suite | "new" | null>(null);
  const [deleting, setDeleting] = useState<{ kind: "test" | "suite" | "run"; id: string; name: string } | null>(null);
  const [selected, setSelected] = useState<string[]>([]);
  const [runOffset, setRunOffset] = useState(0);
  const tests = useQuery({ queryKey: key("tests"), queryFn: () => api<ApiTest[]>(p("/tests")) });
  const suites = useQuery({ queryKey: key("suites"), queryFn: () => api<Suite[]>(p("/suites")) });
  const runs = useQuery({
    queryKey: key("runs", runOffset),
    queryFn: () => api<Paged<TestRun>>(p(`/runs?limit=20&offset=${runOffset}`)),
    placeholderData: (prev) => prev,
  });
  const canEdit = can("member");

  // "Create test" from the request builder passes the request in navigation state.
  useEffect(() => {
    const state = location.state as { request?: RequestSpec; name?: string; endpointId?: string | null } | null;
    if (state?.request) {
      setEditing({
        name: state.name ?? "New test",
        description: "",
        endpoint_id: state.endpointId ?? null,
        request: normaliseRequest(state.request),
        assertions: [{ type: "status", op: "range", min: 200, max: 299 }],
      });
      navigate(location.pathname, { replace: true, state: null });
    }
  }, [location, navigate]);

  const afterRun = (run: TestRun) => {
    qc.invalidateQueries({ queryKey: key("tests") });
    qc.invalidateQueries({ queryKey: key("runs") });
    qc.invalidateQueries({ queryKey: key("history") });
    qc.setQueryData(key("run", run.id), run);
    navigate(`/app/projects/${projectId}/runs/${run.id}`);
  };
  const runTests = useMutation({
    mutationFn: (ids: string[]) => api<TestRun>(p("/runs"), { body: { test_ids: ids, environment_id: envId || null, name: ids.length === 1 ? "Single test" : "Selected tests" } }),
    onSuccess: afterRun,
    onError: (e) => toast.error(errorMessage(e)),
  });
  const runSuite = useMutation({
    mutationFn: (id: string) => api<TestRun>(p(`/suites/${id}/run`), { body: { environment_id: envId || null } }),
    onSuccess: afterRun,
    onError: (e) => toast.error(errorMessage(e)),
  });
  const remove = useMutation({
    mutationFn: (t: { kind: string; id: string }) => api(p(`/${t.kind === "test" ? "tests" : t.kind === "suite" ? "suites" : "runs"}/${t.id}`), { method: "DELETE" }),
    onSuccess: (_, t) => {
      qc.invalidateQueries({ queryKey: key(t.kind === "test" ? "tests" : t.kind === "suite" ? "suites" : "runs") });
      if (t.kind === "test") {
        qc.invalidateQueries({ queryKey: key("suites") });
        setSelected((s) => s.filter((x) => x !== t.id));
      }
      setDeleting(null);
    },
    onError: (e) => toast.error(errorMessage(e)),
  });
  const maxPerRun = meta.data?.limits.max_tests_per_run ?? 100;
  const testName = new Map((tests.data ?? []).map((t) => [t.id, t.name]));

  return (
    <>
      <PageHeader
        title="API tests"
        description="Requests with assertions. Results are only what the run recorded; a test that never ran shows “Not run”."
        actions={
          <>
            <EnvironmentPicker value={envId} onChange={chooseEnv} environments={environments} />
            {canEdit && (
              <Button onClick={() => setEditing({ name: "New test", description: "", endpoint_id: null, request: emptyRequest(), assertions: [{ type: "status", op: "equals", value: 200 }] })}>
                <Plus /> New test
              </Button>
            )}
          </>
        }
      />
      <Tabs defaultValue="tests">
        <TabsList>
          <TabsTrigger value="tests">Tests ({tests.data?.length ?? 0})</TabsTrigger>
          <TabsTrigger value="suites">Suites ({suites.data?.length ?? 0})</TabsTrigger>
          <TabsTrigger value="runs">Runs ({runs.data?.total ?? 0})</TabsTrigger>
        </TabsList>

        <TabsContent value="tests">
          {tests.isLoading ? (
            <Spinner />
          ) : tests.isError ? (
            <ErrorState error={tests.error} retry={tests.refetch} />
          ) : !tests.data?.length ? (
            <EmptyState
              icon={<FlaskConical />}
              title="No tests yet"
              description="Create one here, from a request in the request builder, or let the AI assistant suggest tests for an endpoint."
            />
          ) : (
            <Card className="p-2">
              {canEdit && (
                <div className="flex flex-wrap items-center gap-2 border-b border-border px-2 pb-2">
                  <label className="flex items-center gap-2 text-sm">
                    <input
                      type="checkbox"
                      className="size-4 accent-[color:var(--accent)]"
                      checked={selected.length === tests.data.length}
                      onChange={(e) => setSelected(e.target.checked ? tests.data.map((t) => t.id) : [])}
                      aria-label="Select all tests"
                    />
                    {selected.length ? `${selected.length} selected` : "Select all"}
                  </label>
                  <Button size="sm" onClick={() => runTests.mutate(selected)} disabled={!selected.length || selected.length > maxPerRun} loading={runTests.isPending}>
                    <Play /> Run selected
                  </Button>
                  {selected.length > maxPerRun && <span className="text-xs text-warning">At most {maxPerRun} tests per run.</span>}
                </div>
              )}
              <ul className="divide-y divide-border">
                {tests.data.map((t) => (
                  <li key={t.id} className="flex items-start gap-3 px-2 py-2.5">
                    {canEdit && (
                      <input
                        type="checkbox"
                        className="mt-1 size-4 accent-[color:var(--accent)]"
                        checked={selected.includes(t.id)}
                        onChange={(e) => setSelected((s) => (e.target.checked ? [...s, t.id] : s.filter((x) => x !== t.id)))}
                        aria-label={`Select ${t.name}`}
                      />
                    )}
                    <div className="min-w-0 flex-1">
                      <div className="flex flex-wrap items-center gap-2">
                        <MethodTag method={t.request.method} />
                        <span className="font-medium">{t.name}</span>
                        {(t.source === "ai" || t.source === "rules") && <SuggestionLabel source={t.source} />}
                      </div>
                      <p className="truncate font-mono text-xs text-muted-foreground" title={t.request.url}>
                        {t.request.url}
                      </p>
                      <p className="mt-0.5 text-xs text-muted-foreground">{t.assertions.map(describeAssertion).join(" · ") || "No assertions"}</p>
                    </div>
                    <div className="flex shrink-0 flex-col items-end gap-1">
                      <ResultBadge status={t.last_status} />
                      {t.last_run_at && <span className="text-xs text-muted-foreground">{timeAgo(t.last_run_at)}</span>}
                    </div>
                    {canEdit && (
                      <DropdownMenu>
                        <DropdownMenuTrigger asChild>
                          <Button variant="ghost" size="sm" aria-label={`Actions for ${t.name}`}>
                            <MoreHorizontal />
                          </Button>
                        </DropdownMenuTrigger>
                        <DropdownMenuContent align="end">
                          <DropdownMenuItem onSelect={() => runTests.mutate([t.id])}>
                            <Play /> Run
                          </DropdownMenuItem>
                          <DropdownMenuItem
                            onSelect={() =>
                              setEditing({ id: t.id, name: t.name, description: t.description, endpoint_id: t.endpoint_id, request: normaliseRequest(t.request), assertions: t.assertions })
                            }
                          >
                            <Pencil /> Edit
                          </DropdownMenuItem>
                          <DropdownMenuItem onSelect={() => setDeleting({ kind: "test", id: t.id, name: t.name })} className="text-danger">
                            <Trash2 /> Delete
                          </DropdownMenuItem>
                        </DropdownMenuContent>
                      </DropdownMenu>
                    )}
                  </li>
                ))}
              </ul>
            </Card>
          )}
        </TabsContent>

        <TabsContent value="suites" className="space-y-3">
          {canEdit && (
            <Button variant="outline" onClick={() => setSuiteEditing("new")}>
              <Plus /> New suite
            </Button>
          )}
          {suites.data?.length === 0 && <EmptyState icon={<Layers />} title="No suites yet" description="Group tests to run them together." />}
          {(suites.data ?? []).map((s) => (
            <Card key={s.id} className="flex flex-wrap items-center gap-3 p-4">
              <div className="min-w-0 flex-1">
                <p className="font-medium">{s.name}</p>
                <p className="text-xs text-muted-foreground">
                  {s.test_ids.length} tests{s.description && ` · ${s.description}`}
                </p>
                <p className="mt-1 truncate text-xs text-muted-foreground">{s.test_ids.map((id) => testName.get(id) ?? "(deleted)").join(", ")}</p>
              </div>
              {canEdit && (
                <>
                  <Button size="sm" onClick={() => runSuite.mutate(s.id)} disabled={!s.test_ids.length} loading={runSuite.isPending && runSuite.variables === s.id}>
                    <Play /> Run suite
                  </Button>
                  <Button size="sm" variant="outline" onClick={() => setSuiteEditing(s)}>
                    <Pencil /> Edit
                  </Button>
                  <Button size="sm" variant="ghost" onClick={() => setDeleting({ kind: "suite", id: s.id, name: s.name })} aria-label={`Delete ${s.name}`}>
                    <Trash2 />
                  </Button>
                </>
              )}
            </Card>
          ))}
        </TabsContent>

        <TabsContent value="runs">
          {runs.data?.items.length === 0 ? (
            <EmptyState icon={<Play />} title="No runs yet" />
          ) : (
            <Card className="p-2">
              <ul className="divide-y divide-border">
                {(runs.data?.items ?? []).map((r) => (
                  <li key={r.id} className="flex items-center gap-3 px-2 py-2 text-sm">
                    <Link to={`/app/projects/${projectId}/runs/${r.id}`} className="min-w-0 flex-1 hover:text-accent">
                      <span className="block truncate font-medium">{r.name}</span>
                      <span className="text-xs text-muted-foreground">
                        {r.passed} passed · {r.failed} failed · {r.errored} errors{r.skipped ? ` · ${r.skipped} skipped` : ""} · {formatDuration(r.duration_ms)} · {timeAgo(r.created_at)}
                      </span>
                    </Link>
                    <ResultBadge status={r.status} />
                    {canEdit && (
                      <Button variant="ghost" size="sm" onClick={() => setDeleting({ kind: "run", id: r.id, name: r.name })} aria-label="Delete run">
                        <Trash2 />
                      </Button>
                    )}
                  </li>
                ))}
              </ul>
              {runs.data && <Pagination total={runs.data.total} limit={20} offset={runOffset} onChange={setRunOffset} />}
            </Card>
          )}
        </TabsContent>
      </Tabs>
      <TestDialog draft={editing} onClose={() => setEditing(null)} />
      <SuiteDialog suite={suiteEditing} tests={tests.data ?? []} onClose={() => setSuiteEditing(null)} />
      <ConfirmDialog
        open={Boolean(deleting)}
        onOpenChange={(o) => !o && setDeleting(null)}
        title={`Delete ${deleting?.kind} “${deleting?.name}”?`}
        description={deleting?.kind === "test" ? "It is also removed from suites. Past run results keep their record." : "This cannot be undone."}
        onConfirm={() => deleting && remove.mutate(deleting)}
        loading={remove.isPending}
      />
      {runs.isError && <ErrorState error={runs.error} />}
    </>
  );
}
