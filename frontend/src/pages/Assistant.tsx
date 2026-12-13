import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { AlertTriangle, Bot, CheckCircle2, CircleAlert, FlaskConical, Send, Sparkles } from "lucide-react";
import { useEffect, useMemo, useState } from "react";
import { useNavigate, useSearchParams } from "react-router";
import { toast } from "sonner";
import { ErrorState, FactLabel, MethodTag, SuggestionLabel } from "@/components/common";
import { Button } from "@/components/ui/button";
import { Alert, Badge, Card, EmptyState, Field, Input, PageHeader, Select, Textarea } from "@/components/ui/primitives";
import { api, errorMessage } from "@/lib/api";
import { useWorkspace } from "@/lib/auth";
import { useDocumentTitle, useMeta, useProjectApi, useSpecs } from "@/lib/hooks";
import { describeAssertion, normaliseRequest } from "@/lib/request";
import type { AiResult, AiTask, Assertion, EndpointSummary, HistoryEntry, Paged, RequestSpec } from "@/lib/types";
import { cn, timeAgo } from "@/lib/utils";

const TASKS: { task: AiTask; title: string; text: string; needs: "endpoint" | "spec" | "history" | "plan" }[] = [
  { task: "explain_endpoint", title: "Explain an endpoint", text: "What it does, its inputs and responses, in plain language.", needs: "endpoint" },
  { task: "example_requests", title: "Example requests", text: "Ready-to-send requests, checked against the schema.", needs: "endpoint" },
  { task: "generate_tests", title: "Suggest tests", text: "Positive and negative tests with assertions you can save.", needs: "endpoint" },
  { task: "summarise_spec", title: "Summarise the API", text: "Main resources, authentication and notable points.", needs: "spec" },
  { task: "doc_improvements", title: "Improve the docs", text: "Gaps in descriptions, examples and error responses.", needs: "spec" },
  { task: "test_plan", title: "Requirements → test plan", text: "Turn plain-language requirements into a plan linked to real endpoints.", needs: "plan" },
  { task: "explain_error", title: "Explain a response", text: "Why a request failed or returned an unexpected status.", needs: "history" },
];

type Item = Record<string, unknown> & { validated?: boolean; problems?: string[] };

function Problems({ item }: { item: Item }) {
  if (item.validated === undefined) return null;
  return item.validated ? (
    <Badge tone="green" title="Checked against the specification">
      <CheckCircle2 aria-hidden /> Matches the specification
    </Badge>
  ) : (
    <div className="space-y-1">
      <Badge tone="red">
        <CircleAlert aria-hidden /> Does not match the specification
      </Badge>
      {(item.problems ?? []).map((p, i) => (
        <p key={i} className="text-xs text-danger">
          {p}
        </p>
      ))}
    </div>
  );
}

export default function Assistant() {
  useDocumentTitle("AI assistant");
  const { p, key, can, projectId } = useProjectApi();
  const { workspace } = useWorkspace();
  const meta = useMeta();
  const specs = useSpecs();
  const qc = useQueryClient();
  const navigate = useNavigate();
  const [params, setParams] = useSearchParams();
  const task = (params.get("task") as AiTask) || "explain_endpoint";
  const info = TASKS.find((t) => t.task === task) ?? TASKS[0];
  const [endpointId, setEndpointId] = useState(params.get("endpoint") ?? "");
  const [specId, setSpecId] = useState(params.get("spec") ?? "");
  const [historyId, setHistoryId] = useState(params.get("history") ?? "");
  const [requirements, setRequirements] = useState("");
  const [filter, setFilter] = useState("");
  const [useAi, setUseAi] = useState(true);
  const [result, setResult] = useState<AiResult | null>(null);

  useEffect(() => {
    if (!specId && specs.data?.length) setSpecId(specs.data[0].id);
  }, [specs.data, specId]);

  const endpoints = useQuery({
    queryKey: key("endpoints", "assistant"),
    queryFn: () => api<Paged<EndpointSummary>>(p("/endpoints?limit=500")),
    enabled: info.needs === "endpoint" || info.needs === "history",
  });
  const history = useQuery({
    queryKey: key("history", "assistant"),
    queryFn: () => api<Paged<HistoryEntry>>(p("/history?limit=50")),
    enabled: info.needs === "history",
  });
  const shown = useMemo(() => {
    const words = filter.toLowerCase().split(/\s+/).filter(Boolean);
    return (endpoints.data?.items ?? []).filter((e) => words.every((w) => `${e.method} ${e.path} ${e.summary} ${e.operation_id}`.toLowerCase().includes(w)));
  }, [endpoints.data, filter]);

  const choose = (t: AiTask) => {
    setResult(null);
    const next = new URLSearchParams(params);
    next.set("task", t);
    setParams(next, { replace: true });
  };

  const run = useMutation({
    mutationFn: () => {
      const body: Record<string, unknown> = { use_ai: useAi };
      if (info.needs === "endpoint") body.endpoint_id = endpointId;
      if (info.needs === "spec" || info.needs === "plan") body.spec_id = specId || null;
      if (info.needs === "plan") body.requirements = requirements;
      if (info.needs === "history") {
        body.history_id = historyId;
        if (endpointId) body.endpoint_id = endpointId;
      }
      return api<AiResult>(p(`/ai/${task}`), { body });
    },
    onSuccess: (r) => {
      setResult(r);
      qc.invalidateQueries({ queryKey: ["ws", workspace.id, "usage"] });
    },
    onError: (e) => toast.error(errorMessage(e)),
  });

  const saveTests = useMutation({
    mutationFn: (items: Item[]) =>
      api<unknown[]>(p("/tests/bulk"), {
        body: {
          tests: items.map((i) => ({
            name: String(i.name ?? "Suggested test"),
            description: String(i.description ?? ""),
            endpoint_id: endpointId || null,
            request: normaliseRequest(i.request as RequestSpec),
            assertions: (i.assertions as Assertion[]) ?? [],
            source: result?.source ?? "rules",
          })),
        },
      }),
    onSuccess: (saved) => {
      qc.invalidateQueries({ queryKey: key("tests") });
      toast.success(`${saved.length} test(s) saved`, { action: { label: "Open tests", onClick: () => navigate(`/app/projects/${projectId}/tests`) } });
    },
    onError: (e) => toast.error(errorMessage(e)),
  });

  const ready =
    info.needs === "endpoint" ? Boolean(endpointId) : info.needs === "history" ? Boolean(historyId) : info.needs === "plan" ? requirements.trim().length >= 10 && Boolean(specId) : Boolean(specId);
  const aiReady = meta.data?.ai.configured && workspace.ai_enabled;
  const items = (result?.items ?? []) as Item[];

  return (
    <>
      <PageHeader
        title="AI assistant"
        description="Facts come from the specification or the recorded request. Everything else is a labelled suggestion, checked against the specification where possible."
      />
      {!aiReady && (
        <Alert tone="info" className="mb-4">
          {!meta.data?.ai.configured ? meta.data?.ai.message : "AI is switched off for this workspace."} The assistant still works with rule-based output computed from the specification.
        </Alert>
      )}
      <div className="grid gap-6 lg:grid-cols-[18rem_minmax(0,1fr)]">
        <nav className="space-y-1" aria-label="Assistant tasks">
          {TASKS.map((t) => (
            <button
              key={t.task}
              onClick={() => choose(t.task)}
              className={cn("w-full rounded-lg border px-3 py-2 text-left", t.task === task ? "border-accent bg-accent/10" : "border-transparent hover:bg-muted")}
              aria-current={t.task === task ? "page" : undefined}
            >
              <span className="block text-sm font-medium">{t.title}</span>
              <span className="block text-xs text-muted-foreground">{t.text}</span>
            </button>
          ))}
        </nav>

        <div className="min-w-0 space-y-4">
          <Card className="space-y-4 p-5">
            {(info.needs === "endpoint" || info.needs === "history") && (
              <div className="grid gap-3 sm:grid-cols-[1fr_2fr]">
                <Field label="Filter endpoints" htmlFor="ai-filter">
                  <Input id="ai-filter" value={filter} onChange={(e) => setFilter(e.target.value)} placeholder="pets get" />
                </Field>
                <Field label={info.needs === "history" ? "Endpoint (optional, for the documented responses)" : "Endpoint"} htmlFor="ai-endpoint">
                  <Select id="ai-endpoint" value={endpointId} onChange={(e) => setEndpointId(e.target.value)}>
                    <option value="">{endpoints.data?.items.length === 0 ? "Import a specification first" : "Choose an endpoint…"}</option>
                    {shown.map((e) => (
                      <option key={e.id} value={e.id}>
                        {e.method} {e.path}
                        {e.summary ? ` — ${e.summary}` : ""}
                      </option>
                    ))}
                  </Select>
                </Field>
              </div>
            )}
            {(info.needs === "spec" || info.needs === "plan") && (
              <Field label="Specification" htmlFor="ai-spec">
                <Select id="ai-spec" value={specId} onChange={(e) => setSpecId(e.target.value)}>
                  {!specs.data?.length && <option value="">Import a specification first</option>}
                  {(specs.data ?? []).map((s) => (
                    <option key={s.id} value={s.id}>
                      {s.title || s.name}
                    </option>
                  ))}
                </Select>
              </Field>
            )}
            {info.needs === "plan" && (
              <Field label="Requirements" htmlFor="ai-req" hint="Plain language. Each sentence becomes one or more plan items.">
                <Textarea
                  id="ai-req"
                  value={requirements}
                  onChange={(e) => setRequirements(e.target.value)}
                  maxLength={8000}
                  className="min-h-32"
                  placeholder="A customer can create a pet and then fetch it by id. Deleting a pet requires an API key."
                />
              </Field>
            )}
            {info.needs === "history" && (
              <Field label="Request from history" htmlFor="ai-history">
                <Select id="ai-history" value={historyId} onChange={(e) => setHistoryId(e.target.value)}>
                  <option value="">{history.data?.items.length === 0 ? "Send a request first" : "Choose a request…"}</option>
                  {(history.data?.items ?? []).map((h) => (
                    <option key={h.id} value={h.id}>
                      {h.status_code ?? "ERR"} · {h.method} {h.url.slice(0, 90)} · {timeAgo(h.created_at)}
                    </option>
                  ))}
                </Select>
              </Field>
            )}
            <div className="flex flex-wrap items-center gap-4">
              <Button onClick={() => run.mutate()} loading={run.isPending} disabled={!ready || !can("member")}>
                <Sparkles /> {info.title}
              </Button>
              <label className="flex items-center gap-2 text-sm">
                <input type="checkbox" className="size-4 accent-[color:var(--accent)]" checked={useAi && Boolean(aiReady)} disabled={!aiReady} onChange={(e) => setUseAi(e.target.checked)} />
                Use AI ({meta.data?.ai.provider ?? "not configured"}) — otherwise rule-based only
              </label>
              {!can("member") && <span className="text-xs text-muted-foreground">Viewers cannot run the assistant.</span>}
            </div>
          </Card>

          {run.isError && <ErrorState error={run.error} />}
          {!result && !run.isPending && <EmptyState icon={<Bot />} title="Choose a task and run it" description="Results appear here, with facts and suggestions kept apart." />}
          {result && (
            <>
              {result.warnings.map((w, i) => (
                <Alert key={i} tone="warning">
                  <span className="flex items-start gap-2">
                    <AlertTriangle className="mt-0.5 size-4 shrink-0" aria-hidden /> {w}
                  </span>
                </Alert>
              ))}
              {result.facts.length > 0 && (
                <Card className="p-5">
                  <div className="mb-2 flex items-center gap-2">
                    <h2 className="text-sm font-semibold">Facts</h2>
                    <FactLabel source={task === "explain_error" ? "recorded" : "specification"} />
                  </div>
                  <ul className="space-y-1 text-sm">
                    {result.facts.map((f, i) => (
                      <li key={i} className="flex gap-2">
                        <span className="text-success">•</span>
                        <span className="min-w-0">
                          {f.text} <span className="font-mono text-xs text-muted-foreground">({f.evidence})</span>
                        </span>
                      </li>
                    ))}
                  </ul>
                </Card>
              )}
              <Card className="space-y-4 border-warning/40 p-5">
                <div className="flex flex-wrap items-center gap-2">
                  <h2 className="text-sm font-semibold">Suggestions</h2>
                  <SuggestionLabel source={result.source} />
                  {result.model && <span className="text-xs text-muted-foreground">{result.model}</span>}
                </div>
                <p className="text-xs text-muted-foreground">{result.notice}</p>
                {result.summary && <p className="whitespace-pre-wrap text-sm">{result.summary}</p>}

                {task === "example_requests" &&
                  items.map((it, i) => (
                    <div key={i} className="space-y-2 rounded-lg border border-border p-3">
                      <div className="flex flex-wrap items-center gap-2">
                        <span className="font-medium">{String(it.title)}</span>
                        <Problems item={it} />
                      </div>
                      {it.notes ? <p className="text-xs text-muted-foreground">{String(it.notes)}</p> : null}
                      <RequestPreview request={it.request as RequestSpec} />
                      {can("member") && (
                        <Button size="sm" variant="outline" onClick={() => navigate(`/app/projects/${projectId}/requests`, { state: { request: it.request, name: String(it.title) } })}>
                          <Send /> Open in request builder
                        </Button>
                      )}
                    </div>
                  ))}

                {task === "generate_tests" && (
                  <>
                    {can("member") && items.some((i) => i.validated) && (
                      <Button size="sm" onClick={() => saveTests.mutate(items.filter((i) => i.validated))} loading={saveTests.isPending}>
                        <FlaskConical /> Save all {items.filter((i) => i.validated).length} matching tests
                      </Button>
                    )}
                    {items.map((it, i) => (
                      <div key={i} className="space-y-2 rounded-lg border border-border p-3">
                        <div className="flex flex-wrap items-center gap-2">
                          <span className="font-medium">{String(it.name)}</span>
                          <Problems item={it} />
                        </div>
                        {it.description ? <p className="text-xs text-muted-foreground">{String(it.description)}</p> : null}
                        <RequestPreview request={it.request as RequestSpec} />
                        <ul className="text-xs text-muted-foreground">
                          {((it.assertions as Assertion[]) ?? []).map((a, j) => (
                            <li key={j}>✓ {describeAssertion(a)}</li>
                          ))}
                        </ul>
                        {can("member") && (
                          <Button size="sm" variant="outline" onClick={() => saveTests.mutate([it])}>
                            Save as test
                          </Button>
                        )}
                      </div>
                    ))}
                  </>
                )}

                {task === "test_plan" &&
                  items.map((it, i) => (
                    <div key={i} className="space-y-1 rounded-lg border border-border p-3 text-sm">
                      <div className="flex flex-wrap items-center gap-2">
                        <span className="font-medium">{String(it.title)}</span>
                        <Problems item={it} />
                      </div>
                      {it.endpoint ? (
                        <p className="font-mono text-xs">
                          {it.endpoint_id ? (
                            <button className="text-accent hover:underline" onClick={() => navigate(`/app/projects/${projectId}/explorer?endpoint=${String(it.endpoint_id)}`)}>
                              {String(it.endpoint)}
                            </button>
                          ) : (
                            <span className="text-danger line-through">{String(it.endpoint)}</span>
                          )}
                        </p>
                      ) : null}
                      {it.purpose ? <p className="text-xs text-muted-foreground">{String(it.purpose)}</p> : null}
                      {it.expected_outcome ? <p className="text-xs">Expected: {String(it.expected_outcome)}</p> : null}
                    </div>
                  ))}

                {task === "doc_improvements" && items.length > 0 && (
                  <div>
                    <div className="mb-1 flex items-center gap-2">
                      <h3 className="text-sm font-semibold">Findings</h3>
                      <SuggestionLabel source="rules" />
                    </div>
                    <ul className="space-y-1 text-sm">
                      {items.map((it, i) => (
                        <li key={i}>
                          <span className="font-mono text-xs text-muted-foreground">{String(it.endpoint)}</span> {String(it.text)}
                        </li>
                      ))}
                    </ul>
                  </div>
                )}

                {result.suggestions.length > 0 && (
                  <ul className="space-y-1 text-sm">
                    {result.suggestions.map((s, i) => (
                      <li key={i} className="flex flex-wrap items-start gap-2">
                        <Badge className="capitalize">{s.kind}</Badge>
                        {s.target && (
                          <span className={cn("font-mono text-xs", s.verified_target === false ? "text-danger line-through" : "text-muted-foreground")} title={s.verified_target === false ? "Not found in the specification" : undefined}>
                            {s.target}
                          </span>
                        )}
                        <span className="min-w-0 flex-1">{s.text}</span>
                      </li>
                    ))}
                  </ul>
                )}
                {!result.summary && !items.length && !result.suggestions.length && <p className="text-sm text-muted-foreground">No suggestions were produced.</p>}
              </Card>
            </>
          )}
        </div>
      </div>
    </>
  );
}

function RequestPreview({ request }: { request: RequestSpec | undefined }) {
  if (!request) return null;
  const r = normaliseRequest(request);
  const q = r.query.filter((x) => x.enabled && x.key);
  return (
    <div className="rounded-md bg-muted p-2 font-mono text-xs">
      <p className="break-all">
        <MethodTag method={r.method} className="w-auto" /> {r.url}
        {q.length > 0 && `?${q.map((x) => `${x.key}=${x.value}`).join("&")}`}
      </p>
      {r.headers.filter((h) => h.enabled && h.key).map((h, i) => (
        <p key={i} className="text-muted-foreground">
          {h.key}: {h.value}
        </p>
      ))}
      {r.auth.type !== "none" && <p className="text-muted-foreground">auth: {r.auth.type}</p>}
      {r.body.mode !== "none" && r.body.raw && <pre className="mt-1 max-h-40 overflow-auto whitespace-pre-wrap">{r.body.raw}</pre>}
    </div>
  );
}

