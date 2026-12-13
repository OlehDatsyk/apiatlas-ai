import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Bot, History as HistoryIcon, RotateCcw, Trash2 } from "lucide-react";
import { useState } from "react";
import { useNavigate } from "react-router";
import { toast } from "sonner";
import { CodeEditor } from "@/components/CodeEditor";
import { ErrorState, MethodTag, Pagination, Spinner, StatusCode } from "@/components/common";
import { Button } from "@/components/ui/button";
import { ConfirmDialog, Dialog, DialogContent, Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/overlay";
import { Alert, Badge, Card, EmptyState, PageHeader, Select } from "@/components/ui/primitives";
import { api, errorMessage } from "@/lib/api";
import { useDocumentTitle, useProjectApi } from "@/lib/hooks";
import { formatBytes, languageFor, prettyJson } from "@/lib/request";
import type { HistoryEntry, Paged } from "@/lib/types";
import { formatDate, formatDuration, timeAgo } from "@/lib/utils";

const PAGE = 50;

function Headers({ rows }: { rows: [string, string][] }) {
  return (
    <table className="w-full text-left text-xs">
      <tbody className="divide-y divide-border">
        {rows.map(([k, v], i) => (
          <tr key={i}>
            <th scope="row" className="w-1/3 py-1 pr-3 font-mono font-medium">
              {k}
            </th>
            <td className="break-all py-1 font-mono">{v}</td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}

function Detail({ id, onClose }: { id: string; onClose: () => void }) {
  const { p, key, can, projectId } = useProjectApi();
  const navigate = useNavigate();
  const entry = useQuery({ queryKey: key("history", id), queryFn: () => api<HistoryEntry>(p(`/history/${id}`)) });
  const h = entry.data;
  const body = h?.response?.body ?? "";
  const lang = languageFor(h?.response?.content_type ?? "", body);
  return (
    <Dialog open onOpenChange={(o) => !o && onClose()}>
      <DialogContent title="Request details" className="max-w-3xl">
        {entry.isLoading ? (
          <Spinner />
        ) : entry.isError ? (
          <ErrorState error={entry.error} />
        ) : h ? (
          <div className="space-y-3">
            <p className="break-all font-mono text-sm">
              <span className="font-semibold">{h.method}</span> {h.url}
            </p>
            <div className="flex flex-wrap gap-2">
              <StatusCode code={h.status_code} reason={h.response?.reason} />
              <Badge>{formatDuration(h.duration_ms)}</Badge>
              <Badge>{formatBytes(h.size_bytes)}</Badge>
              <Badge>{h.source === "test" ? "Test run" : "Manual"}</Badge>
              <Badge>{formatDate(h.created_at)}</Badge>
            </div>
            {h.error && <Alert tone="error" title={h.error.type}>{h.error.message}</Alert>}
            <Tabs defaultValue="response">
              <TabsList>
                <TabsTrigger value="response">Response</TabsTrigger>
                <TabsTrigger value="request">Request</TabsTrigger>
              </TabsList>
              <TabsContent value="response" className="space-y-3">
                {h.response?.body_clipped && <Alert tone="info">Only the beginning of the body is kept in history.</Alert>}
                {h.response?.is_binary ? (
                  <p className="text-sm text-muted-foreground">Binary body (not stored).</p>
                ) : body ? (
                  <CodeEditor label="Stored response body" value={lang === "json" ? prettyJson(body).text : body} readOnly language={lang} height="16rem" />
                ) : (
                  <p className="text-sm text-muted-foreground">No body.</p>
                )}
                {h.response && <Headers rows={h.response.headers} />}
              </TabsContent>
              <TabsContent value="request" className="space-y-3">
                <p className="text-xs text-muted-foreground">Secret values and sensitive headers were redacted before storing.</p>
                {h.request && <Headers rows={h.request.headers} />}
                {h.request?.body && <CodeEditor label="Stored request body" value={h.request.body} readOnly height="10rem" language={languageFor("", h.request.body)} />}
              </TabsContent>
            </Tabs>
            <div className="flex flex-wrap justify-end gap-2">
              <Button variant="outline" onClick={() => navigate(`/app/projects/${projectId}/assistant?task=explain_error&history=${h.id}`)}>
                <Bot /> Explain this result
              </Button>
              {can("member") && (
                <Button onClick={() => navigate(`/app/projects/${projectId}/requests?${h.saved_request_id ? `request=${h.saved_request_id}` : `history=${h.id}`}`)}>
                  <RotateCcw /> {h.saved_request_id ? "Open saved request" : "Open in request builder"}
                </Button>
              )}
            </div>
          </div>
        ) : null}
      </DialogContent>
    </Dialog>
  );
}

export default function History() {
  useDocumentTitle("History");
  const { p, key, can } = useProjectApi();
  const qc = useQueryClient();
  const [offset, setOffset] = useState(0);
  const [source, setSource] = useState("");
  const [open, setOpen] = useState<string | null>(null);
  const [clearing, setClearing] = useState(false);
  const qs = new URLSearchParams({ limit: String(PAGE), offset: String(offset), source });
  const list = useQuery({
    queryKey: key("history", "list", qs.toString()),
    queryFn: () => api<Paged<HistoryEntry>>(p(`/history?${qs}`)),
    placeholderData: (prev) => prev,
  });
  const remove = useMutation({
    mutationFn: (id: string) => api(p(`/history/${id}`), { method: "DELETE" }),
    onSuccess: () => qc.invalidateQueries({ queryKey: key("history") }),
    onError: (e) => toast.error(errorMessage(e)),
  });
  const clear = useMutation({
    mutationFn: () => api(p("/history"), { method: "DELETE" }),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: key("history") });
      setClearing(false);
      setOffset(0);
      toast.success("History cleared");
    },
    onError: (e) => toast.error(errorMessage(e)),
  });
  return (
    <>
      <PageHeader
        title="Request history"
        description="Every request sent from this project, newest first. Secrets are redacted before anything is stored."
        actions={
          <>
            <Select
              value={source}
              onChange={(e) => {
                setSource(e.target.value);
                setOffset(0);
              }}
              className="w-40"
              aria-label="Filter by source"
            >
              <option value="">All sources</option>
              <option value="manual">Manual requests</option>
              <option value="test">Test runs</option>
            </Select>
            {can("member") && (
              <Button variant="outline" onClick={() => setClearing(true)} disabled={!list.data?.total}>
                <Trash2 /> Clear
              </Button>
            )}
          </>
        }
      />
      {list.isLoading ? (
        <Spinner />
      ) : list.isError ? (
        <ErrorState error={list.error} retry={list.refetch} />
      ) : !list.data?.items.length ? (
        <EmptyState icon={<HistoryIcon />} title="No requests yet" description="Requests you send and test runs appear here." />
      ) : (
        <Card className="p-2">
          <ul className="divide-y divide-border">
            {list.data.items.map((h) => (
              <li key={h.id} className="flex items-center gap-3 px-2 py-2 text-sm">
                <button className="flex min-w-0 flex-1 items-center gap-2 text-left hover:text-accent" onClick={() => setOpen(h.id)}>
                  <MethodTag method={h.method} />
                  <span className="min-w-0 flex-1 truncate font-mono text-xs" title={h.url}>
                    {h.url}
                  </span>
                </button>
                <StatusCode code={h.status_code} />
                <span className="hidden w-16 text-right text-xs tabular-nums text-muted-foreground sm:block">{formatDuration(h.duration_ms)}</span>
                <span className="hidden w-16 text-right text-xs tabular-nums text-muted-foreground md:block">{formatBytes(h.size_bytes)}</span>
                {h.source === "test" && <Badge>Test</Badge>}
                <span className="hidden w-24 text-right text-xs text-muted-foreground lg:block">{timeAgo(h.created_at)}</span>
                {can("member") && (
                  <Button variant="ghost" size="sm" onClick={() => remove.mutate(h.id)} aria-label="Delete entry">
                    <Trash2 />
                  </Button>
                )}
              </li>
            ))}
          </ul>
          <div className="px-2 pb-2">
            <Pagination total={list.data.total} limit={PAGE} offset={offset} onChange={setOffset} />
          </div>
        </Card>
      )}
      {open && <Detail id={open} onClose={() => setOpen(null)} />}
      <ConfirmDialog
        open={clearing}
        onOpenChange={setClearing}
        title="Clear the whole history?"
        description="Every stored request and response of this project is deleted. Test run summaries stay. This cannot be undone."
        confirmLabel="Clear history"
        onConfirm={() => clear.mutate()}
        loading={clear.isPending}
      />
    </>
  );
}
