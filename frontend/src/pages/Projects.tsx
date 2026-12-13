import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { FolderKanban, Lock, MoreHorizontal, Pencil, Plus, Trash2, Users } from "lucide-react";
import { type FormEvent, useEffect, useState } from "react";
import { Link, useNavigate } from "react-router";
import { toast } from "sonner";
import { ErrorState, Spinner } from "@/components/common";
import { Button } from "@/components/ui/button";
import { ConfirmDialog, Dialog, DialogContent, DropdownMenu, DropdownMenuContent, DropdownMenuItem, DropdownMenuTrigger } from "@/components/ui/overlay";
import { Badge, Card, EmptyState, Field, Input, PageHeader, Select, Textarea } from "@/components/ui/primitives";
import { api, errorMessage } from "@/lib/api";
import { useWorkspace } from "@/lib/auth";
import { useDocumentTitle, useProjects } from "@/lib/hooks";
import type { Member, Project, Share } from "@/lib/types";
import { timeAgo } from "@/lib/utils";

export function ProjectDialog({ open, onOpenChange, project }: { open: boolean; onOpenChange: (o: boolean) => void; project?: Project }) {
  const { id, path } = useWorkspace();
  const qc = useQueryClient();
  const navigate = useNavigate();
  const [name, setName] = useState("");
  const [description, setDescription] = useState("");
  const [visibility, setVisibility] = useState<Project["visibility"]>("workspace");
  useEffect(() => {
    if (open) {
      setName(project?.name ?? "");
      setDescription(project?.description ?? "");
      setVisibility(project?.visibility ?? "workspace");
    }
  }, [open, project]);
  const save = useMutation({
    mutationFn: () =>
      project
        ? api<Project>(path(`/projects/${project.id}`), { method: "PATCH", body: { name, description, visibility } })
        : api<Project>(path("/projects"), { body: { name, description, visibility } }),
    onSuccess: (p) => {
      qc.invalidateQueries({ queryKey: ["ws", id] });
      onOpenChange(false);
      toast.success(project ? "Project saved" : "Project created");
      if (!project) navigate(`/app/projects/${p.id}/explorer`);
    },
    onError: (e) => toast.error(errorMessage(e)),
  });
  const submit = (e: FormEvent) => {
    e.preventDefault();
    save.mutate();
  };
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent title={project ? "Edit project" : "New project"} description="A project groups the specifications, requests, tests and mocks for one API.">
        <form onSubmit={submit} className="space-y-4">
          <Field label="Name" htmlFor="project-name">
            <Input id="project-name" value={name} onChange={(e) => setName(e.target.value)} maxLength={120} required autoFocus />
          </Field>
          <Field label="Description" htmlFor="project-desc">
            <Textarea id="project-desc" value={description} onChange={(e) => setDescription(e.target.value)} maxLength={2000} />
          </Field>
          <Field
            label="Visibility"
            htmlFor="project-vis"
            hint={visibility === "restricted" ? "Only admins, the creator and members you share it with can open it." : "Every workspace member can open it."}
          >
            <Select id="project-vis" value={visibility} onChange={(e) => setVisibility(e.target.value as Project["visibility"])}>
              <option value="workspace">Everyone in the workspace</option>
              <option value="restricted">Restricted</option>
            </Select>
          </Field>
          <div className="flex justify-end">
            <Button type="submit" loading={save.isPending} disabled={!name.trim()}>
              {project ? "Save" : "Create project"}
            </Button>
          </div>
        </form>
      </DialogContent>
    </Dialog>
  );
}

export function ShareDialog({ project, open, onOpenChange }: { project: Project; open: boolean; onOpenChange: (o: boolean) => void }) {
  const { id, path } = useWorkspace();
  const qc = useQueryClient();
  const key = ["ws", id, "project", project.id, "shares"];
  const shares = useQuery({ queryKey: key, queryFn: () => api<Share[]>(path(`/projects/${project.id}/shares`)), enabled: open });
  const members = useQuery({ queryKey: ["ws", id, "members"], queryFn: () => api<Member[]>(path("/members")), enabled: open });
  const [userId, setUserId] = useState("");
  const add = useMutation({
    mutationFn: () => api(path(`/projects/${project.id}/shares`), { body: { user_id: userId } }),
    onSuccess: () => {
      setUserId("");
      qc.invalidateQueries({ queryKey: key });
      toast.success("Shared");
    },
    onError: (e) => toast.error(errorMessage(e)),
  });
  const remove = useMutation({
    mutationFn: (shareId: string) => api(path(`/projects/${project.id}/shares/${shareId}`), { method: "DELETE" }),
    onSuccess: () => qc.invalidateQueries({ queryKey: key }),
    onError: (e) => toast.error(errorMessage(e)),
  });
  const sharedIds = new Set((shares.data ?? []).map((s) => s.user_id));
  const candidates = (members.data ?? []).filter((m) => !sharedIds.has(m.user_id));
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent
        title={`Share “${project.name}”`}
        description={
          project.visibility === "workspace"
            ? "This project is visible to the whole workspace. Shares matter only after you make it restricted."
            : "Only workspace members can be added. Admins and owners always have access."
        }
      >
        <form
          className="flex gap-2"
          onSubmit={(e) => {
            e.preventDefault();
            if (userId) add.mutate();
          }}
        >
          <Select value={userId} onChange={(e) => setUserId(e.target.value)} aria-label="Workspace member">
            <option value="">Choose a member…</option>
            {candidates.map((m) => (
              <option key={m.user_id} value={m.user_id}>
                {m.full_name ? `${m.full_name} (${m.email})` : m.email}
              </option>
            ))}
          </Select>
          <Button type="submit" disabled={!userId} loading={add.isPending}>
            Share
          </Button>
        </form>
        <ul className="mt-4 divide-y divide-border text-sm">
          {(shares.data ?? []).map((s) => (
            <li key={s.id} className="flex items-center justify-between py-2">
              <span>{s.full_name ? `${s.full_name} (${s.email})` : s.email}</span>
              <Button variant="ghost" size="sm" onClick={() => remove.mutate(s.id)} aria-label={`Remove ${s.email}`}>
                <Trash2 />
              </Button>
            </li>
          ))}
          {shares.data?.length === 0 && <li className="py-2 text-muted-foreground">Not shared with anyone yet.</li>}
        </ul>
      </DialogContent>
    </Dialog>
  );
}

export default function Projects() {
  useDocumentTitle("Projects");
  const { id, path, can } = useWorkspace();
  const projects = useProjects();
  const qc = useQueryClient();
  const [creating, setCreating] = useState(false);
  const [editing, setEditing] = useState<Project | null>(null);
  const [sharing, setSharing] = useState<Project | null>(null);
  const [deleting, setDeleting] = useState<Project | null>(null);
  const remove = useMutation({
    mutationFn: (p: Project) => api(path(`/projects/${p.id}`), { method: "DELETE" }),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ["ws", id] });
      setDeleting(null);
      toast.success("Project deleted");
    },
    onError: (e) => toast.error(errorMessage(e)),
  });

  return (
    <>
      <PageHeader
        title="Projects"
        description="Each project holds one API: its specifications, collections, environments, tests and mocks."
        actions={
          can("member") && (
            <Button onClick={() => setCreating(true)}>
              <Plus /> New project
            </Button>
          )
        }
      />
      {projects.isLoading ? (
        <Spinner />
      ) : projects.isError ? (
        <ErrorState error={projects.error} retry={projects.refetch} />
      ) : !projects.data?.length ? (
        <EmptyState icon={<FolderKanban />} title="No projects yet" action={can("member") && <Button onClick={() => setCreating(true)}>Create a project</Button>} />
      ) : (
        <div className="grid gap-4 sm:grid-cols-2 xl:grid-cols-3">
          {projects.data.map((p) => (
            <Card key={p.id} className="flex flex-col p-5">
              <div className="flex items-start gap-2">
                <Link to={`/app/projects/${p.id}/requests`} className="min-w-0 flex-1 hover:text-accent">
                  <h2 className="truncate font-semibold">{p.name}</h2>
                </Link>
                {p.visibility === "restricted" && (
                  <Badge>
                    <Lock /> Restricted
                  </Badge>
                )}
                {can("member") && (
                  <DropdownMenu>
                    <DropdownMenuTrigger asChild>
                      <Button variant="ghost" size="sm" aria-label={`Actions for ${p.name}`}>
                        <MoreHorizontal />
                      </Button>
                    </DropdownMenuTrigger>
                    <DropdownMenuContent align="end">
                      <DropdownMenuItem onSelect={() => setEditing(p)}>
                        <Pencil /> Edit
                      </DropdownMenuItem>
                      <DropdownMenuItem onSelect={() => setSharing(p)}>
                        <Users /> Share
                      </DropdownMenuItem>
                      <DropdownMenuItem onSelect={() => setDeleting(p)} className="text-danger">
                        <Trash2 /> Delete
                      </DropdownMenuItem>
                    </DropdownMenuContent>
                  </DropdownMenu>
                )}
              </div>
              <p className="mt-1 line-clamp-2 flex-1 text-sm text-muted-foreground">{p.description || "No description."}</p>
              <dl className="mt-4 grid grid-cols-3 gap-2 text-center text-xs">
                {(["endpoints", "requests", "tests"] as const).map((k) => (
                  <div key={k} className="rounded-md bg-muted py-2">
                    <dt className="capitalize text-muted-foreground">{k}</dt>
                    <dd className="text-base font-semibold tabular-nums">{p.counts[k] ?? 0}</dd>
                  </div>
                ))}
              </dl>
              <p className="mt-3 text-xs text-muted-foreground">Updated {timeAgo(p.updated_at)}</p>
            </Card>
          ))}
        </div>
      )}
      <ProjectDialog open={creating} onOpenChange={setCreating} />
      <ProjectDialog open={Boolean(editing)} onOpenChange={(o) => !o && setEditing(null)} project={editing ?? undefined} />
      {sharing && <ShareDialog project={sharing} open onOpenChange={(o) => !o && setSharing(null)} />}
      <ConfirmDialog
        open={Boolean(deleting)}
        onOpenChange={(o) => !o && setDeleting(null)}
        title={`Delete “${deleting?.name}”?`}
        description="This permanently deletes its specifications, collections, environments, tests, run history and mock servers. It cannot be undone."
        onConfirm={() => deleting && remove.mutate(deleting)}
        loading={remove.isPending}
      />
    </>
  );
}
