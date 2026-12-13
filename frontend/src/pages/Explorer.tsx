import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Bot, Download, FileJson, FileText, FolderPlus, RefreshCw, Search, Send, Server, Trash2, Upload } from "lucide-react";
import { type ChangeEvent, useEffect, useState } from "react";
import { useNavigate, useSearchParams } from "react-router";
import { toast } from "sonner";
import { CodeEditor } from "@/components/CodeEditor";
import { ErrorState, FactLabel, IssueList, MethodTag, Pagination, Spinner } from "@/components/common";
import { Button } from "@/components/ui/button";
import { ConfirmDialog, Dialog, DialogContent, Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/overlay";
import { Alert, Badge, Card, EmptyState, Field, Input, PageHeader, Select } from "@/components/ui/primitives";
import { api, ApiError, downloadFile, errorMessage } from "@/lib/api";
import { useDocumentTitle, useMeta, useProjectApi, useSpecs } from "@/lib/hooks";
import { downloadText, formatBytes, METHODS } from "@/lib/request";
import type { ApiSpec, EndpointDetail, EndpointSummary, Issue, MockServer, Paged, ValidationReport } from "@/lib/types";
import { cn, formatDate } from "@/lib/utils";

const PAGE = 100;

function ImportDialog({ open, onOpenChange, replace }: { open: boolean; onOpenChange: (o: boolean) => void; replace?: ApiSpec | null }) {
  const { p, key } = useProjectApi();
  const meta = useMeta();
  const qc = useQueryClient();
  const [name, setName] = useState("");
  const [content, setContent] = useState("");
  const [report, setReport] = useState<ValidationReport | null>(null);
  const [failure, setFailure] = useState<{ message: string; issues: Issue[] } | null>(null);
  useEffect(() => {
    if (open) {
      setName(replace?.name ?? "");
      setContent("");
      setReport(null);
      setFailure(null);
    }
  }, [open, replace]);
  const limit = meta.data?.limits.max_spec_bytes ?? 5 * 1024 * 1024;

  const fail = (e: unknown) => {
    if (e instanceof ApiError && e.detail && typeof e.detail === "object" && "issues" in e.detail) {
      setFailure(e.detail as { message: string; issues: Issue[] });
    } else setFailure({ message: errorMessage(e), issues: [] });
  };
  const validate = useMutation({
    mutationFn: () => api<ValidationReport>(p("/specs/validate"), { body: { content } }),
    onSuccess: (r) => {
      setReport(r);
      setFailure(null);
    },
    onError: fail,
  });
  const save = useMutation({
    mutationFn: () =>
      replace
        ? api<ApiSpec>(p(`/specs/${replace.id}`), { method: "PUT", body: { name, content } })
        : api<ApiSpec>(p("/specs"), { body: { name, content } }),
    onSuccess: (s) => {
      qc.invalidateQueries({ queryKey: key() });
      onOpenChange(false);
      toast.success(`Imported ${s.endpoint_count} endpoints from “${s.title || s.name}”`);
    },
    onError: fail,
  });
  const onFile = async (e: ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0];
    e.target.value = "";
    if (!file) return;
    if (file.size > limit) {
      toast.error(`The file is larger than the ${formatBytes(limit)} limit.`);
      return;
    }
    setContent(await file.text());
    if (!name) setName(file.name.replace(/\.(json|ya?ml)$/i, ""));
    setReport(null);
    setFailure(null);
  };
  const language = /^\s*[{[]/.test(content) ? "json" : "yaml";

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent
        title={replace ? `Re-import “${replace.name}”` : "Import an OpenAPI specification"}
        description={`OpenAPI ${meta.data?.openapi_versions.join(", ") ?? "2.0, 3.0.x, 3.1.x"} in JSON or YAML, up to ${formatBytes(limit)}. Remote $ref links are never fetched.`}
        className="max-w-3xl"
      >
        <div className="space-y-4">
          <div className="flex flex-wrap items-end gap-3">
            <Field label="Name" htmlFor="spec-name" className="min-w-48 flex-1">
              <Input id="spec-name" value={name} onChange={(e) => setName(e.target.value)} maxLength={200} placeholder="Defaults to the API title" />
            </Field>
            <label className="inline-flex h-9 cursor-pointer items-center gap-2 rounded-md border border-input bg-card px-3 text-sm font-medium hover:bg-muted">
              <Upload className="size-4" /> Choose file
              <input type="file" accept=".json,.yaml,.yml,application/json,application/yaml,text/yaml" className="sr-only" onChange={onFile} />
            </label>
          </div>
          <CodeEditor
            label="Specification text"
            value={content}
            onChange={(v) => {
              setContent(v);
              setReport(null);
            }}
            language={language}
            height="18rem"
            placeholder="Paste the specification here, or choose a file."
          />
          {failure && (
            <Alert tone="error" title="The specification could not be imported">
              <p>{failure.message}</p>
              {failure.issues.length > 0 && (
                <div className="mt-2 max-h-56 overflow-y-auto text-foreground">
                  <IssueList issues={failure.issues} />
                </div>
              )}
            </Alert>
          )}
          {report && (
            <div className="space-y-2">
              <Alert tone={report.error_count ? "warning" : "success"} title={report.title || "Untitled API"}>
                OpenAPI {report.spec_version} ({report.source_format.toUpperCase()}), {report.endpoint_count} endpoints, {report.error_count} errors, {report.warning_count} warnings.
                {report.error_count > 0 && " It can still be imported; the problems are stored with it."}
              </Alert>
              <div className="max-h-56 overflow-y-auto">
                <IssueList issues={report.issues} />
              </div>
            </div>
          )}
          <div className="flex justify-end gap-2">
            <Button variant="outline" onClick={() => validate.mutate()} loading={validate.isPending} disabled={!content.trim()}>
              Validate
            </Button>
            <Button onClick={() => save.mutate()} loading={save.isPending} disabled={!content.trim()}>
              {replace ? "Re-import" : "Import"}
            </Button>
          </div>
        </div>
      </DialogContent>
    </Dialog>
  );
}

function SchemaBlock({ schema, label }: { schema: unknown; label: string }) {
  if (!schema) return <p className="text-xs text-muted-foreground">No schema documented.</p>;
  return <CodeEditor label={label} value={JSON.stringify(schema, null, 2)} readOnly language="json" height="auto" className="max-h-80 overflow-y-auto" />;
}

function MockFromEndpointDialog({ endpoint, open, onOpenChange }: { endpoint: EndpointDetail; open: boolean; onOpenChange: (o: boolean) => void }) {
  const { p, key } = useProjectApi();
  const qc = useQueryClient();
  const mocks = useQuery({ queryKey: key("mocks"), queryFn: () => api<MockServer[]>(p("/mocks")), enabled: open });
  const [mockId, setMockId] = useState("");
  const [status, setStatus] = useState("");
  const create = useMutation({
    mutationFn: () => api<{ notes?: string[] }>(p(`/mocks/${mockId}/routes/from-endpoint`), { body: { endpoint_id: endpoint.id, status: status || null } }),
    onSuccess: (r) => {
      qc.invalidateQueries({ queryKey: key("mocks") });
      onOpenChange(false);
      toast.success("Mock route created", { description: r.notes?.join(" ") });
    },
    onError: (e) => toast.error(errorMessage(e)),
  });
  const statuses = endpoint.responses.map((r) => r.status).filter((s) => /^\d{3}$/.test(s));
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent title="Create a mock route" description={`${endpoint.method} ${endpoint.path}. The body comes from the documented example, or is built from the schema.`}>
        {mocks.data?.length === 0 ? (
          <Alert tone="warning">Create a mock server on the Mock servers page first.</Alert>
        ) : (
          <div className="space-y-4">
            <Field label="Mock server" htmlFor="mfe-mock">
              <Select id="mfe-mock" value={mockId} onChange={(e) => setMockId(e.target.value)}>
                <option value="">Choose…</option>
                {(mocks.data ?? []).map((m) => (
                  <option key={m.id} value={m.id}>
                    {m.name}
                  </option>
                ))}
              </Select>
            </Field>
            <Field label="Response" htmlFor="mfe-status">
              <Select id="mfe-status" value={status} onChange={(e) => setStatus(e.target.value)}>
                <option value="">First documented success response</option>
                {statuses.map((s) => (
                  <option key={s}>{s}</option>
                ))}
              </Select>
            </Field>
            <div className="flex justify-end">
              <Button onClick={() => create.mutate()} disabled={!mockId} loading={create.isPending}>
                Create route
              </Button>
            </div>
          </div>
        )}
      </DialogContent>
    </Dialog>
  );
}

function EndpointPanel({ endpointId }: { endpointId: string }) {
  const { p, key, can, projectId } = useProjectApi();
  const navigate = useNavigate();
  const [mocking, setMocking] = useState(false);
  const detail = useQuery({ queryKey: key("endpoint", endpointId), queryFn: () => api<EndpointDetail>(p(`/endpoints/${endpointId}`)) });
  if (detail.isLoading) return <Spinner />;
  if (detail.isError) return <ErrorState error={detail.error} retry={detail.refetch} />;
  const ep = detail.data!;
  const r = ep.resolved;
  const schemes = new Map(ep.security_schemes.map((s) => [s.name, s]));
  return (
    <div className="space-y-4">
      <div>
        <div className="flex flex-wrap items-center gap-2">
          <MethodTag method={ep.method} className="w-auto text-sm" />
          <code className="break-all text-sm font-semibold">{ep.path}</code>
          {ep.deprecated && <Badge tone="amber">Deprecated</Badge>}
          <FactLabel />
        </div>
        {ep.summary && <p className="mt-1 font-medium">{ep.summary}</p>}
        {ep.description && <p className="mt-1 whitespace-pre-wrap text-sm text-muted-foreground">{ep.description}</p>}
        <p className="mt-1 text-xs text-muted-foreground">
          {ep.operation_id && <>operationId <code>{ep.operation_id}</code> · </>}
          {ep.tags.length > 0 && <>tags {ep.tags.join(", ")} · </>}
          <span className="font-mono">{ep.pointer}</span>
        </p>
      </div>
      <div className="flex flex-wrap gap-2">
        {can("member") && (
          <Button size="sm" onClick={() => navigate(`/app/projects/${projectId}/requests?endpoint=${ep.id}`)}>
            <Send /> Try it
          </Button>
        )}
        {can("member") && (
          <Button size="sm" variant="outline" onClick={() => setMocking(true)}>
            <Server /> Mock it
          </Button>
        )}
        <Button size="sm" variant="outline" onClick={() => navigate(`/app/projects/${projectId}/assistant?task=explain_endpoint&endpoint=${ep.id}`)}>
          <Bot /> Explain
        </Button>
        <Button size="sm" variant="outline" onClick={() => navigate(`/app/projects/${projectId}/assistant?task=generate_tests&endpoint=${ep.id}`)}>
          <Bot /> Suggest tests
        </Button>
      </div>
      {ep.issues.length > 0 && (
        <div>
          <h3 className="mb-1 text-sm font-semibold">Problems in this operation</h3>
          <IssueList issues={ep.issues} />
        </div>
      )}
      <Tabs defaultValue="params">
        <TabsList>
          <TabsTrigger value="params">Parameters ({r.parameters.length})</TabsTrigger>
          <TabsTrigger value="body">Request body</TabsTrigger>
          <TabsTrigger value="responses">Responses ({r.responses.length})</TabsTrigger>
          <TabsTrigger value="auth">Auth</TabsTrigger>
        </TabsList>
        <TabsContent value="params">
          {r.parameters.length === 0 ? (
            <p className="text-sm text-muted-foreground">No parameters.</p>
          ) : (
            <table className="w-full text-left text-sm">
              <thead className="text-xs text-muted-foreground">
                <tr>
                  <th className="py-1 pr-2 font-medium">Name</th>
                  <th className="py-1 pr-2 font-medium">In</th>
                  <th className="py-1 pr-2 font-medium">Type</th>
                  <th className="py-1 font-medium">Description</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-border">
                {r.parameters.map((param) => {
                  const s = (param.schema ?? {}) as Record<string, unknown>;
                  return (
                    <tr key={`${param.in}:${param.name}`}>
                      <td className="py-1.5 pr-2 align-top font-mono text-xs">
                        {param.name}
                        {param.required && <span className="text-danger"> *</span>}
                      </td>
                      <td className="py-1.5 pr-2 align-top text-xs">{param.in}</td>
                      <td className="py-1.5 pr-2 align-top font-mono text-xs">
                        {String(s.type ?? "")}
                        {s.format ? ` (${String(s.format)})` : ""}
                        {Array.isArray(s.enum) ? ` · ${s.enum.slice(0, 8).join(" | ")}` : ""}
                      </td>
                      <td className="py-1.5 align-top text-xs text-muted-foreground">{param.description}</td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          )}
        </TabsContent>
        <TabsContent value="body" className="space-y-3">
          {!r.requestBody ? (
            <p className="text-sm text-muted-foreground">No request body is documented.</p>
          ) : (
            <>
              <p className="text-xs text-muted-foreground">{r.requestBody.required ? "Required." : "Optional."}</p>
              {r.requestBody.content.map((m) => (
                <div key={m.mediaType}>
                  <p className="mb-1 font-mono text-xs">{m.mediaType}</p>
                  <SchemaBlock schema={m.schema} label={`Request schema ${m.mediaType}`} />
                </div>
              ))}
            </>
          )}
        </TabsContent>
        <TabsContent value="responses" className="space-y-4">
          {r.responses.map((res) => (
            <div key={res.status}>
              <p className="text-sm">
                <Badge tone={res.status.startsWith("2") ? "green" : res.status.startsWith("4") || res.status.startsWith("5") ? "red" : "neutral"} className="font-mono">
                  {res.status}
                </Badge>{" "}
                {res.description}
              </p>
              {res.content.map((m) => (
                <div key={m.mediaType} className="mt-1">
                  <p className="mb-1 font-mono text-xs text-muted-foreground">{m.mediaType}</p>
                  <SchemaBlock schema={m.schema} label={`Response ${res.status} schema`} />
                </div>
              ))}
            </div>
          ))}
        </TabsContent>
        <TabsContent value="auth" className="space-y-2 text-sm">
          {!ep.effective_security?.length ? (
            <p className="text-muted-foreground">The specification declares no authentication for this operation.</p>
          ) : (
            <>
              <p className="text-muted-foreground">Any one of these requirement sets is accepted:</p>
              <ul className="space-y-2">
                {ep.effective_security.map((req, i) => (
                  <li key={i} className="rounded-md border border-border p-2">
                    {Object.keys(req).length === 0 ? (
                      <span>No authentication (anonymous access allowed)</span>
                    ) : (
                      Object.entries(req).map(([name, scopes]) => {
                        const s = schemes.get(name);
                        return (
                          <div key={name}>
                            <code className="font-semibold">{name}</code>
                            {s && (
                              <span className="text-muted-foreground">
                                {" "}
                                — {s.type}
                                {s.scheme ? ` ${s.scheme}` : ""}
                                {s.in ? ` in ${s.in} “${s.param_name}”` : ""}
                              </span>
                            )}
                            {scopes.length > 0 && <span className="text-xs text-muted-foreground"> · scopes: {scopes.join(", ")}</span>}
                            {s?.note && <p className="text-xs text-warning">{s.note}</p>}
                          </div>
                        );
                      })
                    )}
                  </li>
                ))}
              </ul>
            </>
          )}
        </TabsContent>
      </Tabs>
      {mocking && <MockFromEndpointDialog endpoint={ep} open onOpenChange={setMocking} />}
    </div>
  );
}

function SpecCard({ spec, onReimport, onDelete }: { spec: ApiSpec; onReimport: () => void; onDelete: () => void }) {
  const { p, key, can, projectId } = useProjectApi();
  const qc = useQueryClient();
  const navigate = useNavigate();
  const [showIssues, setShowIssues] = useState(false);
  const detail = useQuery({ queryKey: key("spec", spec.id), queryFn: () => api<ApiSpec>(p(`/specs/${spec.id}`)), enabled: showIssues });
  const collection = useMutation({
    mutationFn: () => api<{ id: string; name: string; requests: unknown[] }>(p(`/specs/${spec.id}/collection`), { method: "POST" }),
    onSuccess: (c) => {
      qc.invalidateQueries({ queryKey: key("collections") });
      toast.success(`Collection “${c.name}” created with ${c.requests.length} requests`, {
        action: { label: "Open", onClick: () => navigate(`/app/projects/${projectId}/requests`) },
      });
    },
    onError: (e) => toast.error(errorMessage(e)),
  });
  const docs = useMutation({
    mutationFn: () => api<{ filename: string; markdown: string }>(p(`/specs/${spec.id}/docs`)),
    onSuccess: (d) => downloadText(d.filename, d.markdown, "text/markdown"),
    onError: (e) => toast.error(errorMessage(e)),
  });
  return (
    <Card className="p-4">
      <div className="flex items-start gap-3">
        <FileJson className="mt-0.5 size-5 shrink-0 text-accent" aria-hidden />
        <div className="min-w-0 flex-1">
          <p className="truncate font-semibold" title={spec.title}>
            {spec.title || spec.name}
          </p>
          <p className="text-xs text-muted-foreground">
            {spec.name !== spec.title && `${spec.name} · `}OpenAPI {spec.spec_version} · {spec.source_format.toUpperCase()} · v{spec.api_version || "?"} · {formatBytes(spec.size_bytes)} · {formatDate(spec.created_at)}
          </p>
          <div className="mt-2 flex flex-wrap gap-1.5">
            <Badge tone="indigo">{spec.endpoint_count} endpoints</Badge>
            <button onClick={() => setShowIssues((s) => !s)} aria-expanded={showIssues}>
              <Badge tone={spec.error_count ? "red" : "green"}>{spec.error_count} errors</Badge>
            </button>
            <button onClick={() => setShowIssues((s) => !s)} aria-expanded={showIssues}>
              <Badge tone={spec.warning_count ? "amber" : "neutral"}>{spec.warning_count} warnings</Badge>
            </button>
          </div>
        </div>
      </div>
      <div className="mt-3 flex flex-wrap gap-1">
        {can("member") && (
          <Button size="sm" variant="outline" onClick={() => collection.mutate()} loading={collection.isPending}>
            <FolderPlus /> Make collection
          </Button>
        )}
        <Button size="sm" variant="ghost" onClick={() => docs.mutate()} loading={docs.isPending}>
          <FileText /> Docs
        </Button>
        <Button size="sm" variant="ghost" onClick={() => downloadFile(p(`/specs/${spec.id}/original`), `${spec.name}.${spec.source_format}`).catch((e) => toast.error(errorMessage(e)))}>
          <Download /> Original
        </Button>
        {can("member") && (
          <Button size="sm" variant="ghost" onClick={onReimport}>
            <RefreshCw /> Re-import
          </Button>
        )}
        {can("member") && (
          <Button size="sm" variant="ghost" onClick={onDelete} aria-label={`Delete ${spec.name}`}>
            <Trash2 />
          </Button>
        )}
      </div>
      {showIssues && (
        <div className="mt-3 max-h-80 overflow-y-auto">
          {detail.isLoading ? <Spinner /> : detail.data ? <IssueList issues={detail.data.issues ?? []} /> : detail.isError && <ErrorState error={detail.error} />}
        </div>
      )}
    </Card>
  );
}

export default function Explorer() {
  useDocumentTitle("OpenAPI explorer");
  const { p, key, can } = useProjectApi();
  const qc = useQueryClient();
  const specs = useSpecs();
  const [params, setParams] = useSearchParams();
  const [importing, setImporting] = useState(false);
  const [replace, setReplace] = useState<ApiSpec | null>(null);
  const [deleting, setDeleting] = useState<ApiSpec | null>(null);
  const [q, setQ] = useState("");
  const [method, setMethod] = useState("");
  const [specId, setSpecId] = useState("");
  const [tag, setTag] = useState("");
  const [offset, setOffset] = useState(0);
  const [debounced, setDebounced] = useState("");
  const selected = params.get("endpoint");
  useEffect(() => {
    const t = setTimeout(() => setDebounced(q), 250);
    return () => clearTimeout(t);
  }, [q]);
  useEffect(() => setOffset(0), [debounced, method, specId, tag]);

  const search = new URLSearchParams({ q: debounced, method, tag, limit: String(PAGE), offset: String(offset) });
  if (specId) search.set("spec_id", specId);
  const endpoints = useQuery({
    queryKey: key("endpoints", search.toString()),
    queryFn: () => api<Paged<EndpointSummary>>(p(`/endpoints?${search}`)),
    placeholderData: (prev) => prev,
  });
  const tagDetail = useQuery({
    queryKey: key("spec", specId || specs.data?.[0]?.id),
    queryFn: () => api<ApiSpec>(p(`/specs/${specId || specs.data?.[0]?.id}`)),
    enabled: Boolean(specId || specs.data?.length === 1),
  });
  const remove = useMutation({
    mutationFn: (s: ApiSpec) => api(p(`/specs/${s.id}`), { method: "DELETE" }),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: key() });
      setDeleting(null);
      setParams({});
    },
    onError: (e) => toast.error(errorMessage(e)),
  });

  return (
    <>
      <PageHeader
        title="OpenAPI explorer"
        description="Imported specifications, their validation reports, and every documented endpoint."
        actions={
          can("member") && (
            <Button
              onClick={() => {
                setReplace(null);
                setImporting(true);
              }}
            >
              <Upload /> Import specification
            </Button>
          )
        }
      />
      {specs.isLoading ? (
        <Spinner />
      ) : specs.isError ? (
        <ErrorState error={specs.error} retry={specs.refetch} />
      ) : !specs.data?.length ? (
        <EmptyState
          icon={<FileJson />}
          title="No specifications yet"
          description="Import an OpenAPI 3.0 / 3.1 or Swagger 2.0 document in JSON or YAML to explore its endpoints."
          action={can("member") && <Button onClick={() => setImporting(true)}>Import specification</Button>}
        />
      ) : (
        <>
          <div className="grid gap-4 md:grid-cols-2 xl:grid-cols-3">
            {specs.data.map((s) => (
              <SpecCard
                key={s.id}
                spec={s}
                onReimport={() => {
                  setReplace(s);
                  setImporting(true);
                }}
                onDelete={() => setDeleting(s)}
              />
            ))}
          </div>

          <div className="mt-6 grid gap-6 xl:grid-cols-[minmax(0,22rem)_minmax(0,1fr)]">
            <Card className="p-3">
              <div className="space-y-2">
                <div className="relative">
                  <Search className="absolute left-2.5 top-2.5 size-4 text-muted-foreground" aria-hidden />
                  <Input value={q} onChange={(e) => setQ(e.target.value)} placeholder="Search path, summary, operationId…" className="pl-8" aria-label="Search endpoints" />
                </div>
                <div className="grid grid-cols-2 gap-2">
                  <Select value={method} onChange={(e) => setMethod(e.target.value)} aria-label="Filter by method">
                    <option value="">All methods</option>
                    {METHODS.map((m) => (
                      <option key={m}>{m}</option>
                    ))}
                  </Select>
                  <Select
                    value={specId}
                    onChange={(e) => {
                      setSpecId(e.target.value);
                      setTag("");
                    }}
                    aria-label="Filter by specification"
                  >
                    <option value="">All specifications</option>
                    {specs.data.map((s) => (
                      <option key={s.id} value={s.id}>
                        {s.title || s.name}
                      </option>
                    ))}
                  </Select>
                </div>
                {(tagDetail.data?.tags?.length ?? 0) > 0 && (
                  <Select value={tag} onChange={(e) => setTag(e.target.value)} aria-label="Filter by tag">
                    <option value="">All tags</option>
                    {tagDetail.data!.tags!.map((t) => (
                      <option key={t.name}>{t.name}</option>
                    ))}
                  </Select>
                )}
              </div>
              <p className="mt-3 text-xs text-muted-foreground">{endpoints.data ? `${endpoints.data.total} endpoints` : " "}</p>
              <ul className="mt-1 max-h-[60vh] overflow-y-auto">
                {endpoints.data?.items.map((e) => (
                  <li key={e.id}>
                    <button
                      onClick={() => setParams({ endpoint: e.id })}
                      className={cn("flex w-full items-center gap-1 rounded-md px-2 py-1.5 text-left text-sm", selected === e.id ? "bg-accent/10" : "hover:bg-muted")}
                    >
                      <MethodTag method={e.method} />
                      <span className="min-w-0 flex-1">
                        <span className={cn("block truncate font-mono text-xs", e.deprecated && "line-through")}>{e.path}</span>
                        {e.summary && <span className="block truncate text-xs text-muted-foreground">{e.summary}</span>}
                      </span>
                    </button>
                  </li>
                ))}
                {endpoints.data?.items.length === 0 && <li className="px-2 py-4 text-sm text-muted-foreground">No endpoints match.</li>}
              </ul>
              {endpoints.data && <Pagination total={endpoints.data.total} limit={PAGE} offset={offset} onChange={setOffset} />}
            </Card>
            <Card className="min-w-0 p-4">
              {selected ? <EndpointPanel key={selected} endpointId={selected} /> : <EmptyState title="Choose an endpoint" description="Its parameters, request body, responses and authentication are shown here." />}
            </Card>
          </div>
        </>
      )}
      <ImportDialog open={importing} onOpenChange={setImporting} replace={replace} />
      <ConfirmDialog
        open={Boolean(deleting)}
        onOpenChange={(o) => !o && setDeleting(null)}
        title={`Delete “${deleting?.name}”?`}
        description="Its endpoints are removed. Saved requests, tests and mock routes made from it stay, but lose their link to the specification."
        onConfirm={() => deleting && remove.mutate(deleting)}
        loading={remove.isPending}
      />
    </>
  );
}
