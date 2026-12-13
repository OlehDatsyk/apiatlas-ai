import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Globe, Pencil, Plus, RefreshCw, Server, Trash2 } from "lucide-react";
import { type FormEvent, useEffect, useState } from "react";
import { useSearchParams } from "react-router";
import { toast } from "sonner";
import { CodeEditor } from "@/components/CodeEditor";
import { CopyButton, ErrorState, MethodTag, Spinner } from "@/components/common";
import { KeyValueEditor } from "@/components/KeyValueEditor";
import { Button } from "@/components/ui/button";
import { ConfirmDialog, Dialog, DialogContent } from "@/components/ui/overlay";
import { Alert, Badge, Card, EmptyState, Field, Input, PageHeader, Select, Textarea } from "@/components/ui/primitives";
import { api, errorMessage } from "@/lib/api";
import { useDocumentTitle, useProjectApi } from "@/lib/hooks";
import { METHODS, prettyJson } from "@/lib/request";
import type { KeyValue, MockRoute, MockServer } from "@/lib/types";
import { cn } from "@/lib/utils";

type BodyKind = "json" | "text" | "none";

interface RouteDraft {
  id?: string;
  method: string;
  path: string;
  status_code: number;
  headers: KeyValue[];
  bodyKind: BodyKind;
  body: string;
  description: string;
  enabled: boolean;
}

const toDraft = (r?: MockRoute): RouteDraft =>
  r
    ? {
        id: r.id,
        method: r.method,
        path: r.path,
        status_code: r.status_code,
        headers: r.headers.map((h) => ({ ...h, enabled: true })),
        bodyKind: r.body === null || r.body === undefined ? "none" : typeof r.body === "string" ? "text" : "json",
        body: r.body === null || r.body === undefined ? "" : typeof r.body === "string" ? r.body : JSON.stringify(r.body, null, 2),
        description: r.description,
        enabled: r.enabled,
      }
    : { method: "GET", path: "/items", status_code: 200, headers: [], bodyKind: "json", body: '{\n  "items": []\n}', description: "", enabled: true };

function RouteDialog({ mock, draft, onClose }: { mock: MockServer; draft: RouteDraft | null; onClose: () => void }) {
  const { p, key } = useProjectApi();
  const qc = useQueryClient();
  const [v, setV] = useState<RouteDraft | null>(draft);
  useEffect(() => setV(draft), [draft]);
  const jsonError = v?.bodyKind === "json" && v.body.trim() && !prettyJson(v.body).ok;
  const save = useMutation({
    mutationFn: (d: RouteDraft) => {
      const headers = d.headers.filter((h) => h.enabled && h.key).map(({ key: k, value }) => ({ key: k, value }));
      if (d.bodyKind === "text" && !headers.some((h) => h.key.toLowerCase() === "content-type")) headers.push({ key: "Content-Type", value: "text/plain" });
      const body = d.bodyKind === "none" ? null : d.bodyKind === "text" ? d.body : d.body.trim() ? JSON.parse(d.body) : null;
      const payload = { method: d.method, path: d.path, status_code: d.status_code, headers, body, description: d.description, enabled: d.enabled };
      return d.id ? api(p(`/mocks/${mock.id}/routes/${d.id}`), { method: "PATCH", body: payload }) : api(p(`/mocks/${mock.id}/routes`), { body: payload });
    },
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: key("mocks") });
      onClose();
    },
    onError: (e) => toast.error(errorMessage(e)),
  });
  if (!v) return null;
  const submit = (e: FormEvent) => {
    e.preventDefault();
    save.mutate(v);
  };
  return (
    <Dialog open onOpenChange={(o) => !o && onClose()}>
      <DialogContent title={v.id ? "Edit route" : "New route"} description="Mock routes return the stored response exactly. No code runs." className="max-w-2xl">
        <form onSubmit={submit} className="space-y-4">
          <div className="grid gap-3 sm:grid-cols-[8rem_1fr_7rem]">
            <Field label="Method" htmlFor="route-method">
              <Select id="route-method" value={v.method} onChange={(e) => setV({ ...v, method: e.target.value })}>
                {METHODS.filter((m) => m !== "HEAD").map((m) => (
                  <option key={m}>{m}</option>
                ))}
              </Select>
            </Field>
            <Field label="Path" htmlFor="route-path" hint="Use {id} for a path segment that matches anything.">
              <Input id="route-path" value={v.path} onChange={(e) => setV({ ...v, path: e.target.value })} className="font-mono text-xs" required />
            </Field>
            <Field label="Status" htmlFor="route-status">
              <Input id="route-status" type="number" min={100} max={599} value={v.status_code} onChange={(e) => setV({ ...v, status_code: Number(e.target.value) })} />
            </Field>
          </div>
          <div>
            <p className="mb-1 text-sm font-medium text-foreground/80">Headers</p>
            <KeyValueEditor label="Response headers" rows={v.headers} onChange={(headers) => setV({ ...v, headers })} max={30} />
          </div>
          <div className="space-y-2">
            <div className="flex items-center gap-3">
              <p className="text-sm font-medium text-foreground/80">Body</p>
              <Select value={v.bodyKind} onChange={(e) => setV({ ...v, bodyKind: e.target.value as BodyKind })} className="w-32" aria-label="Body type">
                <option value="json">JSON</option>
                <option value="text">Text</option>
                <option value="none">None</option>
              </Select>
            </div>
            {v.bodyKind !== "none" && (
              <CodeEditor label="Mock response body" value={v.body} onChange={(body) => setV({ ...v, body })} language={v.bodyKind === "json" ? "json" : "text"} height="12rem" />
            )}
            {jsonError && <p className="text-xs text-danger">The body is not valid JSON.</p>}
          </div>
          <Field label="Description" htmlFor="route-desc">
            <Textarea id="route-desc" value={v.description} onChange={(e) => setV({ ...v, description: e.target.value })} maxLength={2000} className="min-h-9" />
          </Field>
          <label className="flex items-center gap-2 text-sm">
            <input type="checkbox" className="size-4 accent-[color:var(--accent)]" checked={v.enabled} onChange={(e) => setV({ ...v, enabled: e.target.checked })} />
            Enabled
          </label>
          <div className="flex justify-end">
            <Button type="submit" loading={save.isPending} disabled={Boolean(jsonError) || !v.path.trim()}>
              Save route
            </Button>
          </div>
        </form>
      </DialogContent>
    </Dialog>
  );
}

function MockDetail({ mockId, canEdit }: { mockId: string; canEdit: boolean }) {
  const { p, key } = useProjectApi();
  const qc = useQueryClient();
  const mock = useQuery({ queryKey: key("mocks", mockId), queryFn: () => api<MockServer>(p(`/mocks/${mockId}`)) });
  const [route, setRoute] = useState<RouteDraft | null>(null);
  const [deleting, setDeleting] = useState<MockRoute | null>(null);
  const [rotating, setRotating] = useState(false);
  const [renaming, setRenaming] = useState(false);
  const [name, setName] = useState("");
  const refresh = () => qc.invalidateQueries({ queryKey: key("mocks") });
  const patch = useMutation({
    mutationFn: (body: Partial<MockServer>) => api(p(`/mocks/${mockId}`), { method: "PATCH", body }),
    onSuccess: () => {
      refresh();
      setRenaming(false);
    },
    onError: (e) => toast.error(errorMessage(e)),
  });
  const rotate = useMutation({
    mutationFn: () => api(p(`/mocks/${mockId}/rotate-url`), { method: "POST" }),
    onSuccess: () => {
      refresh();
      setRotating(false);
      toast.success("New URL created. The old URL no longer works.");
    },
    onError: (e) => toast.error(errorMessage(e)),
  });
  const env = useMutation({
    mutationFn: () => api<{ name: string }>(p(`/mocks/${mockId}/environment`), { method: "POST" }),
    onSuccess: (e) => {
      qc.invalidateQueries({ queryKey: key("environments") });
      toast.success(`Environment “${e.name}” created with {{baseUrl}} pointing at this mock`);
    },
    onError: (e) => toast.error(errorMessage(e)),
  });
  const toggleRoute = useMutation({
    mutationFn: (r: MockRoute) => api(p(`/mocks/${mockId}/routes/${r.id}`), { method: "PATCH", body: { enabled: !r.enabled } }),
    onSuccess: refresh,
    onError: (e) => toast.error(errorMessage(e)),
  });
  const removeRoute = useMutation({
    mutationFn: (r: MockRoute) => api(p(`/mocks/${mockId}/routes/${r.id}`), { method: "DELETE" }),
    onSuccess: () => {
      refresh();
      setDeleting(null);
    },
    onError: (e) => toast.error(errorMessage(e)),
  });
  if (mock.isLoading) return <Spinner />;
  if (mock.isError) return <ErrorState error={mock.error} retry={mock.refetch} />;
  const m = mock.data!;
  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center gap-2">
        {renaming ? (
          <form
            className="flex gap-2"
            onSubmit={(e) => {
              e.preventDefault();
              patch.mutate({ name });
            }}
          >
            <Input value={name} onChange={(e) => setName(e.target.value)} maxLength={120} aria-label="Mock server name" autoFocus />
            <Button type="submit" size="sm" loading={patch.isPending}>
              Save
            </Button>
          </form>
        ) : (
          <h2 className="text-lg font-semibold">{m.name}</h2>
        )}
        <Badge tone={m.enabled ? "green" : "neutral"}>{m.enabled ? "Live" : "Paused"}</Badge>
        {canEdit && !renaming && (
          <Button
            variant="ghost"
            size="sm"
            onClick={() => {
              setName(m.name);
              setRenaming(true);
            }}
            aria-label="Rename mock server"
          >
            <Pencil />
          </Button>
        )}
      </div>
      <div className="flex flex-wrap items-center gap-2 rounded-md bg-muted px-3 py-2">
        <code className="min-w-0 flex-1 break-all text-xs">{m.url}</code>
        <CopyButton text={m.url} label="Copy URL" />
      </div>
      <p className="text-xs text-muted-foreground">
        Anyone with this URL can call the mock, so do not put real data in responses. Calls are rate limited. Rotate the URL to revoke access.
      </p>
      {canEdit && (
        <div className="flex flex-wrap gap-2">
          <Button size="sm" onClick={() => setRoute(toDraft())}>
            <Plus /> New route
          </Button>
          <Button size="sm" variant="outline" onClick={() => patch.mutate({ enabled: !m.enabled })}>
            {m.enabled ? "Pause" : "Resume"}
          </Button>
          <Button size="sm" variant="outline" onClick={() => env.mutate()} loading={env.isPending}>
            <Globe /> Create environment
          </Button>
          <Button size="sm" variant="outline" onClick={() => setRotating(true)}>
            <RefreshCw /> Rotate URL
          </Button>
        </div>
      )}
      {m.routes?.length === 0 ? (
        <EmptyState title="No routes yet" description="Add one here, or use “Mock it” on an endpoint in the OpenAPI explorer." />
      ) : (
        <ul className="divide-y divide-border rounded-lg border border-border">
          {(m.routes ?? []).map((r) => (
            <li key={r.id} className={cn("flex items-center gap-3 px-3 py-2 text-sm", !r.enabled && "opacity-60")}>
              <MethodTag method={r.method} />
              <code className="min-w-0 flex-1 truncate text-xs" title={r.path}>
                {r.path}
              </code>
              <Badge tone={r.status_code < 300 ? "green" : r.status_code < 400 ? "blue" : "red"} className="font-mono">
                {r.status_code}
              </Badge>
              {canEdit && (
                <>
                  <label className="flex items-center gap-1 text-xs">
                    <input type="checkbox" className="size-3.5 accent-[color:var(--accent)]" checked={r.enabled} onChange={() => toggleRoute.mutate(r)} />
                    on
                  </label>
                  <Button variant="ghost" size="sm" onClick={() => setRoute(toDraft(r))} aria-label={`Edit ${r.method} ${r.path}`}>
                    <Pencil />
                  </Button>
                  <Button variant="ghost" size="sm" onClick={() => setDeleting(r)} aria-label={`Delete ${r.method} ${r.path}`}>
                    <Trash2 />
                  </Button>
                </>
              )}
            </li>
          ))}
        </ul>
      )}
      <RouteDialog mock={m} draft={route} onClose={() => setRoute(null)} />
      <ConfirmDialog
        open={Boolean(deleting)}
        onOpenChange={(o) => !o && setDeleting(null)}
        title={`Delete ${deleting?.method} ${deleting?.path}?`}
        description="The route stops responding immediately."
        onConfirm={() => deleting && removeRoute.mutate(deleting)}
        loading={removeRoute.isPending}
      />
      <ConfirmDialog
        open={rotating}
        onOpenChange={setRotating}
        title="Rotate the mock URL?"
        description="A new secret URL is created and the current one stops working. Update environments that use it."
        confirmLabel="Rotate"
        onConfirm={() => rotate.mutate()}
        loading={rotate.isPending}
      />
    </div>
  );
}

export default function Mocks() {
  useDocumentTitle("Mock servers");
  const { p, key, can } = useProjectApi();
  const qc = useQueryClient();
  const [params, setParams] = useSearchParams();
  const [deleting, setDeleting] = useState<MockServer | null>(null);
  const mocks = useQuery({ queryKey: key("mocks"), queryFn: () => api<MockServer[]>(p("/mocks")) });
  const selected = params.get("mock") ?? mocks.data?.[0]?.id ?? null;
  const create = useMutation({
    mutationFn: () => api<MockServer>(p("/mocks"), { body: { name: `Mock server ${(mocks.data?.length ?? 0) + 1}` } }),
    onSuccess: (m) => {
      qc.invalidateQueries({ queryKey: key("mocks") });
      setParams({ mock: m.id });
    },
    onError: (e) => toast.error(errorMessage(e)),
  });
  const remove = useMutation({
    mutationFn: (m: MockServer) => api(p(`/mocks/${m.id}`), { method: "DELETE" }),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: key("mocks") });
      setDeleting(null);
      setParams({});
    },
    onError: (e) => toast.error(errorMessage(e)),
  });
  return (
    <>
      <PageHeader
        title="Mock servers"
        description="Static fake APIs with their own URL, for front-end work and tests without the real backend."
        actions={
          can("member") && (
            <Button onClick={() => create.mutate()} loading={create.isPending}>
              <Plus /> New mock server
            </Button>
          )
        }
      />
      {mocks.isLoading ? (
        <Spinner />
      ) : mocks.isError ? (
        <ErrorState error={mocks.error} retry={mocks.refetch} />
      ) : !mocks.data?.length ? (
        <EmptyState icon={<Server />} title="No mock servers yet" />
      ) : (
        <div className="grid gap-6 lg:grid-cols-[16rem_minmax(0,1fr)]">
          <Card className="h-fit p-2">
            <ul>
              {mocks.data.map((m) => (
                <li key={m.id} className="group flex items-center">
                  <button
                    onClick={() => setParams({ mock: m.id })}
                    className={cn("flex min-w-0 flex-1 items-center gap-2 rounded-md px-2 py-2 text-left text-sm", selected === m.id ? "bg-accent/10 text-accent" : "hover:bg-muted")}
                  >
                    <Server className="size-4 shrink-0" aria-hidden />
                    <span className="truncate">{m.name}</span>
                    <span className="ml-auto text-xs text-muted-foreground">{m.route_count ?? 0}</span>
                  </button>
                  {can("member") && (
                    <Button variant="ghost" size="sm" onClick={() => setDeleting(m)} aria-label={`Delete ${m.name}`}>
                      <Trash2 />
                    </Button>
                  )}
                </li>
              ))}
            </ul>
          </Card>
          <Card className="min-w-0 p-5">{selected ? <MockDetail key={selected} mockId={selected} canEdit={can("member")} /> : null}</Card>
        </div>
      )}
      <Alert tone="info" className="mt-6">
        Requests from the request builder or tests to a mock URL are answered inside APIAtlas, so mocks work even where outbound network access is restricted.
      </Alert>
      <ConfirmDialog
        open={Boolean(deleting)}
        onOpenChange={(o) => !o && setDeleting(null)}
        title={`Delete “${deleting?.name}”?`}
        description="All its routes are deleted and its URL stops working."
        onConfirm={() => deleting && remove.mutate(deleting)}
        loading={remove.isPending}
      />
    </>
  );
}
