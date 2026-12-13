import { useMutation, useQueryClient } from "@tanstack/react-query";
import { ChevronDown, ChevronRight, Copy, Folder as FolderIcon, FolderPlus, MoreHorizontal, Pencil, Plus, Trash2 } from "lucide-react";
import { type FormEvent, useState } from "react";
import { toast } from "sonner";
import { MethodTag } from "@/components/common";
import { Button } from "@/components/ui/button";
import { ConfirmDialog, Dialog, DialogContent, DropdownMenu, DropdownMenuContent, DropdownMenuItem, DropdownMenuTrigger } from "@/components/ui/overlay";
import { Field, Input, Textarea } from "@/components/ui/primitives";
import { api, errorMessage } from "@/lib/api";
import { useProjectApi } from "@/lib/hooks";
import type { CollectionTree, Folder, RequestSummary } from "@/lib/types";
import { cn } from "@/lib/utils";

type NameTarget =
  | { kind: "collection"; id?: string; name: string; description: string }
  | { kind: "folder"; id?: string; name: string; collectionId: string; parentId: string | null };

type DeleteTarget = { kind: "collection" | "folder" | "request"; id: string; name: string };

function NameDialog({ target, onClose }: { target: NameTarget | null; onClose: () => void }) {
  const { p, key } = useProjectApi();
  const qc = useQueryClient();
  const [name, setName] = useState(target?.name ?? "");
  const [description, setDescription] = useState(target?.kind === "collection" ? target.description : "");
  const save = useMutation({
    mutationFn: () => {
      if (!target) return Promise.resolve();
      if (target.kind === "collection") {
        return target.id
          ? api(p(`/collections/${target.id}`), { method: "PATCH", body: { name, description } })
          : api(p("/collections"), { body: { name, description } });
      }
      return target.id
        ? api(p(`/folders/${target.id}`), { method: "PATCH", body: { name } })
        : api(p(`/collections/${target.collectionId}/folders`), { body: { name, parent_id: target.parentId } });
    },
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: key("collections") });
      onClose();
    },
    onError: (e) => toast.error(errorMessage(e)),
  });
  const submit = (e: FormEvent) => {
    e.preventDefault();
    save.mutate();
  };
  const title = `${target?.id ? "Rename" : "New"} ${target?.kind ?? ""}`;
  return (
    <Dialog open={Boolean(target)} onOpenChange={(o) => !o && onClose()}>
      <DialogContent title={title}>
        <form onSubmit={submit} className="space-y-4">
          <Field label="Name" htmlFor="node-name">
            <Input id="node-name" value={name} onChange={(e) => setName(e.target.value)} maxLength={120} required autoFocus />
          </Field>
          {target?.kind === "collection" && (
            <Field label="Description" htmlFor="node-desc">
              <Textarea id="node-desc" value={description} onChange={(e) => setDescription(e.target.value)} maxLength={2000} />
            </Field>
          )}
          <div className="flex justify-end">
            <Button type="submit" loading={save.isPending} disabled={!name.trim()}>
              Save
            </Button>
          </div>
        </form>
      </DialogContent>
    </Dialog>
  );
}

function RequestRow({
  r,
  active,
  depth,
  onOpen,
  onDuplicate,
  onDelete,
  canEdit,
}: {
  r: RequestSummary;
  active: boolean;
  depth: number;
  onOpen: () => void;
  onDuplicate: () => void;
  onDelete: () => void;
  canEdit: boolean;
}) {
  return (
    <div className={cn("group flex items-center rounded-md pr-1 text-sm", active ? "bg-accent/10 text-accent" : "hover:bg-muted")} style={{ paddingLeft: depth * 12 + 4 }}>
      <button className="flex min-w-0 flex-1 items-center gap-1 py-1 text-left" onClick={onOpen} title={r.url}>
        <MethodTag method={r.method} className="w-11" />
        <span className="truncate">{r.name}</span>
      </button>
      {canEdit && (
        <DropdownMenu>
          <DropdownMenuTrigger asChild>
            <button className="rounded p-0.5 opacity-0 hover:bg-card group-hover:opacity-100 focus:opacity-100" aria-label={`Actions for ${r.name}`}>
              <MoreHorizontal className="size-4" />
            </button>
          </DropdownMenuTrigger>
          <DropdownMenuContent align="end">
            <DropdownMenuItem onSelect={onDuplicate}>
              <Copy /> Duplicate
            </DropdownMenuItem>
            <DropdownMenuItem onSelect={onDelete} className="text-danger">
              <Trash2 /> Delete
            </DropdownMenuItem>
          </DropdownMenuContent>
        </DropdownMenu>
      )}
    </div>
  );
}

/** Collections → nested folders → saved requests, with create / rename / duplicate / delete. */
export function CollectionsSidebar({
  collections,
  activeId,
  onOpen,
  onNew,
  canEdit,
}: {
  collections: CollectionTree[];
  activeId: string | null;
  onOpen: (id: string) => void;
  onNew: (collectionId?: string, folderId?: string | null) => void;
  canEdit: boolean;
}) {
  const { p, key } = useProjectApi();
  const qc = useQueryClient();
  const [closed, setClosed] = useState<Set<string>>(new Set());
  const [naming, setNaming] = useState<NameTarget | null>(null);
  const [deleting, setDeleting] = useState<DeleteTarget | null>(null);
  const toggle = (id: string) =>
    setClosed((s) => {
      const next = new Set(s);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });
  const refresh = () => qc.invalidateQueries({ queryKey: key("collections") });
  const duplicate = useMutation({
    mutationFn: (id: string) => api<{ id: string }>(p(`/requests/${id}/duplicate`), { method: "POST" }),
    onSuccess: (r) => {
      refresh();
      onOpen(r.id);
    },
    onError: (e) => toast.error(errorMessage(e)),
  });
  const remove = useMutation({
    mutationFn: (t: DeleteTarget) => api(p(`/${t.kind === "collection" ? "collections" : t.kind === "folder" ? "folders" : "requests"}/${t.id}`), { method: "DELETE" }),
    onSuccess: () => {
      refresh();
      setDeleting(null);
    },
    onError: (e) => toast.error(errorMessage(e)),
  });

  const renderFolder = (c: CollectionTree, f: Folder, depth: number) => {
    const open = !closed.has(f.id);
    const children = c.folders.filter((x) => x.parent_id === f.id);
    const requests = c.requests.filter((r) => r.folder_id === f.id);
    return (
      <div key={f.id}>
        <div className="group flex items-center rounded-md pr-1 text-sm hover:bg-muted" style={{ paddingLeft: depth * 12 }}>
          <button className="flex min-w-0 flex-1 items-center gap-1 py-1 text-left" onClick={() => toggle(f.id)} aria-expanded={open}>
            {open ? <ChevronDown className="size-3.5 shrink-0" /> : <ChevronRight className="size-3.5 shrink-0" />}
            <FolderIcon className="size-3.5 shrink-0 text-muted-foreground" />
            <span className="truncate">{f.name}</span>
          </button>
          {canEdit && (
            <DropdownMenu>
              <DropdownMenuTrigger asChild>
                <button className="rounded p-0.5 opacity-0 hover:bg-card group-hover:opacity-100 focus:opacity-100" aria-label={`Actions for folder ${f.name}`}>
                  <MoreHorizontal className="size-4" />
                </button>
              </DropdownMenuTrigger>
              <DropdownMenuContent align="end">
                <DropdownMenuItem onSelect={() => onNew(c.id, f.id)}>
                  <Plus /> New request here
                </DropdownMenuItem>
                <DropdownMenuItem onSelect={() => setNaming({ kind: "folder", name: "", collectionId: c.id, parentId: f.id })}>
                  <FolderPlus /> New subfolder
                </DropdownMenuItem>
                <DropdownMenuItem onSelect={() => setNaming({ kind: "folder", id: f.id, name: f.name, collectionId: c.id, parentId: f.parent_id })}>
                  <Pencil /> Rename
                </DropdownMenuItem>
                <DropdownMenuItem onSelect={() => setDeleting({ kind: "folder", id: f.id, name: f.name })} className="text-danger">
                  <Trash2 /> Delete
                </DropdownMenuItem>
              </DropdownMenuContent>
            </DropdownMenu>
          )}
        </div>
        {open && (
          <>
            {children.map((child) => renderFolder(c, child, depth + 1))}
            {requests.map((r) => (
              <RequestRow
                key={r.id}
                r={r}
                depth={depth + 1}
                active={r.id === activeId}
                onOpen={() => onOpen(r.id)}
                onDuplicate={() => duplicate.mutate(r.id)}
                onDelete={() => setDeleting({ kind: "request", id: r.id, name: r.name })}
                canEdit={canEdit}
              />
            ))}
          </>
        )}
      </div>
    );
  };

  return (
    <div className="space-y-1">
      <div className="flex items-center justify-between pb-1">
        <h2 className="text-xs font-semibold uppercase tracking-wide text-muted-foreground">Collections</h2>
        {canEdit && (
          <Button variant="ghost" size="sm" onClick={() => setNaming({ kind: "collection", name: "", description: "" })}>
            <Plus /> New
          </Button>
        )}
      </div>
      {collections.length === 0 && <p className="px-1 text-sm text-muted-foreground">No collections yet. Create one, or generate one from a specification in the OpenAPI explorer.</p>}
      {collections.map((c) => {
        const open = !closed.has(c.id);
        return (
          <div key={c.id}>
            <div className="group flex items-center rounded-md pr-1 text-sm font-medium hover:bg-muted">
              <button className="flex min-w-0 flex-1 items-center gap-1 py-1.5 text-left" onClick={() => toggle(c.id)} aria-expanded={open}>
                {open ? <ChevronDown className="size-3.5 shrink-0" /> : <ChevronRight className="size-3.5 shrink-0" />}
                <span className="truncate">{c.name}</span>
                <span className="ml-1 text-xs font-normal text-muted-foreground">{c.requests.length}</span>
              </button>
              {canEdit && (
                <DropdownMenu>
                  <DropdownMenuTrigger asChild>
                    <button className="rounded p-0.5 opacity-0 hover:bg-card group-hover:opacity-100 focus:opacity-100" aria-label={`Actions for collection ${c.name}`}>
                      <MoreHorizontal className="size-4" />
                    </button>
                  </DropdownMenuTrigger>
                  <DropdownMenuContent align="end">
                    <DropdownMenuItem onSelect={() => onNew(c.id, null)}>
                      <Plus /> New request here
                    </DropdownMenuItem>
                    <DropdownMenuItem onSelect={() => setNaming({ kind: "folder", name: "", collectionId: c.id, parentId: null })}>
                      <FolderPlus /> New folder
                    </DropdownMenuItem>
                    <DropdownMenuItem onSelect={() => setNaming({ kind: "collection", id: c.id, name: c.name, description: c.description })}>
                      <Pencil /> Rename
                    </DropdownMenuItem>
                    <DropdownMenuItem onSelect={() => setDeleting({ kind: "collection", id: c.id, name: c.name })} className="text-danger">
                      <Trash2 /> Delete
                    </DropdownMenuItem>
                  </DropdownMenuContent>
                </DropdownMenu>
              )}
            </div>
            {open && (
              <div>
                {c.folders.filter((f) => !f.parent_id).map((f) => renderFolder(c, f, 1))}
                {c.requests
                  .filter((r) => !r.folder_id)
                  .map((r) => (
                    <RequestRow
                      key={r.id}
                      r={r}
                      depth={1}
                      active={r.id === activeId}
                      onOpen={() => onOpen(r.id)}
                      onDuplicate={() => duplicate.mutate(r.id)}
                      onDelete={() => setDeleting({ kind: "request", id: r.id, name: r.name })}
                      canEdit={canEdit}
                    />
                  ))}
              </div>
            )}
          </div>
        );
      })}
      {naming && <NameDialog key={`${naming.kind}-${naming.id ?? "new"}`} target={naming} onClose={() => setNaming(null)} />}
      <ConfirmDialog
        open={Boolean(deleting)}
        onOpenChange={(o) => !o && setDeleting(null)}
        title={`Delete ${deleting?.kind} “${deleting?.name}”?`}
        description={deleting?.kind === "request" ? "The saved request is removed. Its history entries stay." : "Everything inside it is deleted as well. This cannot be undone."}
        onConfirm={() => deleting && remove.mutate(deleting)}
        loading={remove.isPending}
      />
    </div>
  );
}
