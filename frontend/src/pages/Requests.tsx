import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { AlertTriangle, Copy, FilePlus2, FlaskConical, Save, Trash2 } from "lucide-react";
import { type FormEvent, useEffect, useMemo, useRef, useState } from "react";
import { useLocation, useNavigate, useSearchParams } from "react-router";
import { toast } from "sonner";
import { CollectionsSidebar } from "@/components/CollectionsSidebar";
import { ErrorState, Spinner } from "@/components/common";
import { EnvironmentPicker, useActiveEnvironment } from "@/components/EnvironmentPicker";
import { RequestEditor } from "@/components/RequestEditor";
import { ResponseViewer } from "@/components/ResponseViewer";
import { Button } from "@/components/ui/button";
import { ConfirmDialog, Dialog, DialogContent } from "@/components/ui/overlay";
import { Alert, Card, Field, Input, Select } from "@/components/ui/primitives";
import { api, errorMessage } from "@/lib/api";
import { useCollections, useDocumentTitle, useProject, useProjectApi } from "@/lib/hooks";
import { emptyRequest, normaliseRequest, variablesIn } from "@/lib/request";
import type { CollectionTree, ExecutionResult, HistoryEntry, RequestDraft, RequestSpec, SavedRequest } from "@/lib/types";

interface Draft {
  id: string | null;
  name: string;
  collectionId: string;
  folderId: string | null;
  endpointId: string | null;
  request: RequestSpec;
}

const blank = (collectionId = "", folderId: string | null = null): Draft => ({
  id: null,
  name: "New request",
  collectionId,
  folderId,
  endpointId: null,
  request: emptyRequest(),
});

function folderOptions(c: CollectionTree | undefined) {
  if (!c) return [];
  const out: { id: string; label: string }[] = [];
  const walk = (parent: string | null, prefix: string) => {
    for (const f of c.folders.filter((x) => x.parent_id === parent)) {
      out.push({ id: f.id, label: prefix + f.name });
      walk(f.id, `${prefix}${f.name} / `);
    }
  };
  walk(null, "");
  return out;
}

/** Choose name, collection and folder: used for "Save" of a new request and for renaming / moving. */
function SaveDialog({
  open,
  onOpenChange,
  draft,
  collections,
  onSave,
  saving,
}: {
  open: boolean;
  onOpenChange: (o: boolean) => void;
  draft: Draft;
  collections: CollectionTree[];
  onSave: (name: string, collectionId: string, folderId: string | null) => void;
  saving: boolean;
}) {
  const [name, setName] = useState(draft.name);
  const [collectionId, setCollectionId] = useState(draft.collectionId || collections[0]?.id || "");
  const [folderId, setFolderId] = useState<string | null>(draft.folderId);
  useEffect(() => {
    if (open) {
      setName(draft.name);
      setCollectionId(draft.collectionId || collections[0]?.id || "");
      setFolderId(draft.folderId);
    }
  }, [open, draft, collections]);
  const folders = folderOptions(collections.find((c) => c.id === collectionId));
  const submit = (e: FormEvent) => {
    e.preventDefault();
    onSave(name.trim(), collectionId, folderId);
  };
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent title={draft.id ? "Rename or move request" : "Save request"}>
        {collections.length === 0 ? (
          <Alert tone="warning">Create a collection in the sidebar first.</Alert>
        ) : (
          <form onSubmit={submit} className="space-y-4">
            <Field label="Name" htmlFor="save-name">
              <Input id="save-name" value={name} onChange={(e) => setName(e.target.value)} maxLength={200} required autoFocus />
            </Field>
            <Field label="Collection" htmlFor="save-collection">
              <Select
                id="save-collection"
                value={collectionId}
                onChange={(e) => {
                  setCollectionId(e.target.value);
                  setFolderId(null);
                }}
              >
                {collections.map((c) => (
                  <option key={c.id} value={c.id}>
                    {c.name}
                  </option>
                ))}
              </Select>
            </Field>
            <Field label="Folder" htmlFor="save-folder">
              <Select id="save-folder" value={folderId ?? ""} onChange={(e) => setFolderId(e.target.value || null)}>
                <option value="">(collection root)</option>
                {folders.map((f) => (
                  <option key={f.id} value={f.id}>
                    {f.label}
                  </option>
                ))}
              </Select>
            </Field>
            <div className="flex justify-end">
              <Button type="submit" loading={saving} disabled={!name.trim() || !collectionId}>
                Save
              </Button>
            </div>
          </form>
        )}
      </DialogContent>
    </Dialog>
  );
}

/** A history entry's sent request → an editable request (headers and body as they were sent; secrets stay masked). */
function fromHistory(h: HistoryEntry): RequestSpec {
  const sent = h.request;
  const spec = emptyRequest();
  if (!sent) return { ...spec, method: h.method as RequestSpec["method"], url: h.url };
  const contentType = sent.headers.find(([k]) => k.toLowerCase() === "content-type")?.[1] ?? "";
  spec.method = sent.method as RequestSpec["method"];
  spec.url = sent.url;
  spec.headers = sent.headers
    .filter(([k]) => !["host", "content-length", "user-agent", "accept-encoding", "connection"].includes(k.toLowerCase()))
    .map(([key, value]) => ({ key, value, enabled: true }));
  if (sent.body) {
    spec.body = {
      mode: contentType.includes("json") ? "json" : contentType.includes("xml") ? "xml" : "text",
      raw: sent.body,
      form: [],
    };
  }
  return spec;
}

export default function Requests() {
  useDocumentTitle("Requests");
  const { p, key, can, projectId } = useProjectApi();
  const project = useProject(projectId);
  const collections = useCollections();
  const qc = useQueryClient();
  const navigate = useNavigate();
  const location = useLocation();
  const [params, setParams] = useSearchParams();
  const [draft, setDraft] = useState<Draft>(blank());
  const [dirty, setDirty] = useState(false);
  const [result, setResult] = useState<ExecutionResult | null>(null);
  const [saveOpen, setSaveOpen] = useState(false);
  const [deleting, setDeleting] = useState(false);
  const [env, envId, chooseEnv, environments] = useActiveEnvironment();
  const canEdit = can("member");
  const requestId = params.get("request");

  const saved = useQuery({
    queryKey: key("request", requestId),
    queryFn: () => api<SavedRequest>(p(`/requests/${requestId}`)),
    enabled: Boolean(requestId),
  });

  const loadedId = useRef<string | null>(null);
  useEffect(() => {
    if (saved.data && saved.data.id === requestId) {
      // Keep the last response when the same request is re-saved; clear it when another one is opened.
      if (loadedId.current !== saved.data.id) setResult(null);
      loadedId.current = saved.data.id;
      setDraft({
        id: saved.data.id,
        name: saved.data.name,
        collectionId: saved.data.collection_id,
        folderId: saved.data.folder_id,
        endpointId: saved.data.endpoint_id,
        request: normaliseRequest(saved.data.request),
      });
      setDirty(false);
    }
  }, [saved.data, requestId]);

  // ?endpoint=<id>: start a new request from the specification; ?history=<id>: re-open a sent request.
  useEffect(() => {
    const endpoint = params.get("endpoint");
    const history = params.get("history");
    if (!endpoint && !history) return;
    const load = async () => {
      try {
        if (endpoint) {
          const d = await api<RequestDraft>(p(`/endpoints/${endpoint}/draft`));
          setDraft({ ...blank(), name: d.name, endpointId: endpoint, request: normaliseRequest(d.request) });
          if (d.notes.length) toast.info(d.notes.join(" "));
        } else if (history) {
          const h = await api<HistoryEntry>(p(`/history/${history}`));
          setDraft({ ...blank(), name: `${h.method} ${h.url}`.slice(0, 200), request: fromHistory(h) });
          toast.info("Loaded from history. Masked secret values must be entered again.");
        }
        setDirty(true);
        setResult(null);
      } catch (e) {
        toast.error(errorMessage(e));
      } finally {
        setParams({}, { replace: true });
      }
    };
    void load();
  }, [params, p, setParams]);

  // A request handed over from the AI assistant (navigation state, never stored in the URL).
  useEffect(() => {
    const state = location.state as { request?: RequestSpec; name?: string } | null;
    if (state?.request) {
      setDraft({ ...blank(), name: (state.name ?? "Suggested request").slice(0, 200), request: normaliseRequest(state.request) });
      setDirty(true);
      setResult(null);
      navigate(location.pathname, { replace: true, state: null });
    }
  }, [location, navigate]);

  const open = (id: string) => {
    if (dirty && !window.confirm("Discard unsaved changes to this request?")) return;
    setParams({ request: id });
  };
  const startNew = (collectionId?: string, folderId?: string | null) => {
    if (dirty && !window.confirm("Discard unsaved changes to this request?")) return;
    setParams({});
    setDraft(blank(collectionId ?? "", folderId ?? null));
    setDirty(false);
    setResult(null);
  };
  const edit = (request: RequestSpec) => {
    setDraft((d) => ({ ...d, request }));
    setDirty(true);
  };

  const send = useMutation({
    mutationFn: () =>
      api<ExecutionResult>(p("/execute"), {
        body: { request: draft.request, saved_request_id: draft.id, environment_id: envId || null },
      }),
    onSuccess: (r) => {
      setResult(r);
      qc.invalidateQueries({ queryKey: key("history") });
    },
    onError: (e) => toast.error(errorMessage(e)),
  });

  const save = useMutation({
    mutationFn: async (target?: { name: string; collectionId: string; folderId: string | null }) => {
      if (draft.id) {
        const body: Record<string, unknown> = { request: draft.request };
        if (target) {
          body.name = target.name;
          body.collection_id = target.collectionId;
          if (target.folderId) body.folder_id = target.folderId;
          else body.move_to_root = true;
        }
        return api<SavedRequest>(p(`/requests/${draft.id}`), { method: "PATCH", body });
      }
      if (!target) throw new Error("Choose where to save the request.");
      return api<SavedRequest>(p("/requests"), {
        body: { name: target.name, collection_id: target.collectionId, folder_id: target.folderId, endpoint_id: draft.endpointId, request: draft.request },
      });
    },
    onSuccess: (r) => {
      loadedId.current = r.id;
      setDraft({ id: r.id, name: r.name, collectionId: r.collection_id, folderId: r.folder_id, endpointId: r.endpoint_id, request: normaliseRequest(r.request) });
      setDirty(false);
      setSaveOpen(false);
      qc.invalidateQueries({ queryKey: key("collections") });
      qc.setQueryData(key("request", r.id), r);
      if (requestId !== r.id) setParams({ request: r.id }, { replace: true });
      toast.success("Saved");
    },
    onError: (e) => toast.error(errorMessage(e)),
  });

  const duplicate = useMutation({
    mutationFn: () => api<SavedRequest>(p(`/requests/${draft.id}/duplicate`), { method: "POST" }),
    onSuccess: (r) => {
      qc.invalidateQueries({ queryKey: key("collections") });
      setParams({ request: r.id });
    },
    onError: (e) => toast.error(errorMessage(e)),
  });
  const remove = useMutation({
    mutationFn: () => api(p(`/requests/${draft.id}`), { method: "DELETE" }),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: key("collections") });
      setDeleting(false);
      setDirty(false);
      startNew();
    },
    onError: (e) => toast.error(errorMessage(e)),
  });

  const missing = useMemo(() => {
    const defined = new Set((env?.variables ?? []).map((v) => v.name));
    return variablesIn(draft.request).filter((v) => !defined.has(v));
  }, [draft.request, env]);

  useEffect(() => {
    const warn = (e: BeforeUnloadEvent) => {
      if (dirty) e.preventDefault();
    };
    window.addEventListener("beforeunload", warn);
    return () => window.removeEventListener("beforeunload", warn);
  }, [dirty]);

  return (
    <div className="grid gap-6 xl:grid-cols-[16rem_minmax(0,1fr)]">
      <aside className="max-h-72 overflow-y-auto rounded-xl border border-border bg-card p-3 xl:sticky xl:top-6 xl:max-h-[calc(100vh-3rem)] xl:border-0 xl:bg-transparent xl:p-0">
        <p className="mb-3 truncate text-sm font-semibold" title={project.data?.name}>
          {project.data?.name ?? "Project"}
        </p>
        {canEdit && (
          <Button variant="outline" size="sm" className="mb-3 w-full" onClick={() => startNew()}>
            <FilePlus2 /> New request
          </Button>
        )}
        {collections.isLoading ? (
          <Spinner />
        ) : collections.isError ? (
          <ErrorState error={collections.error} retry={collections.refetch} />
        ) : (
          <CollectionsSidebar collections={collections.data ?? []} activeId={draft.id} onOpen={open} onNew={startNew} canEdit={canEdit} />
        )}
      </aside>

      <div className="min-w-0 space-y-4">
        <div className="flex flex-wrap items-center gap-2">
          <h1 className="min-w-0 basis-full truncate text-lg font-semibold 2xl:basis-0 2xl:flex-1" title={draft.name}>
            {draft.name}
            {dirty && <span className="ml-2 text-xs font-normal text-warning">unsaved</span>}
          </h1>
          <EnvironmentPicker value={envId} onChange={chooseEnv} environments={environments} />
          {canEdit && (
            <>
              <Button variant="outline" size="sm" onClick={() => (draft.id ? save.mutate(undefined) : setSaveOpen(true))} loading={save.isPending && !saveOpen}>
                <Save /> Save
              </Button>
              {draft.id && (
                <>
                  <Button variant="outline" size="sm" onClick={() => setSaveOpen(true)}>
                    Rename / move
                  </Button>
                  <Button variant="ghost" size="sm" onClick={() => duplicate.mutate()} aria-label="Duplicate request">
                    <Copy />
                  </Button>
                  <Button variant="ghost" size="sm" onClick={() => setDeleting(true)} aria-label="Delete request">
                    <Trash2 />
                  </Button>
                </>
              )}
              <Button
                variant="ghost"
                size="sm"
                onClick={() => navigate(`/app/projects/${projectId}/tests`, { state: { request: draft.request, name: draft.name, endpointId: draft.endpointId } })}
              >
                <FlaskConical /> Create test
              </Button>
            </>
          )}
        </div>
        {saved.isError && <ErrorState error={saved.error} />}
        {missing.length > 0 && (
          <Alert tone="warning">
            <span className="flex items-start gap-2">
              <AlertTriangle className="mt-0.5 size-4 shrink-0" aria-hidden />
              {env ? `The environment “${env.name}” does not define` : "No environment is selected, so these are not replaced:"} {missing.map((m) => `{{${m}}}`).join(", ")}.
            </span>
          </Alert>
        )}
        <Card className="p-4">
          <RequestEditor value={draft.request} onChange={edit} onSend={canEdit ? () => send.mutate() : undefined} sending={send.isPending} readOnly={!canEdit} />
        </Card>
        <Card className="p-4">
          <h2 className="mb-3 text-sm font-semibold">Response</h2>
          <ResponseViewer result={result} />
        </Card>
      </div>
      <SaveDialog
        open={saveOpen}
        onOpenChange={setSaveOpen}
        draft={draft}
        collections={collections.data ?? []}
        onSave={(name, collectionId, folderId) => save.mutate({ name, collectionId, folderId })}
        saving={save.isPending}
      />
      <ConfirmDialog
        open={deleting}
        onOpenChange={setDeleting}
        title={`Delete “${draft.name}”?`}
        description="The saved request is removed. Its history entries stay."
        onConfirm={() => remove.mutate()}
        loading={remove.isPending}
      />
    </div>
  );
}
