import { useMutation, useQueryClient } from "@tanstack/react-query";
import { Copy, Globe, KeyRound, Plus, Save, Trash2 } from "lucide-react";
import { useEffect, useState } from "react";
import { toast } from "sonner";
import { ErrorState, Spinner } from "@/components/common";
import { Button } from "@/components/ui/button";
import { ConfirmDialog } from "@/components/ui/overlay";
import { Alert, Card, EmptyState, Field, Input, PageHeader } from "@/components/ui/primitives";
import { api, errorMessage } from "@/lib/api";
import { useDocumentTitle, useEnvironments, useProjectApi } from "@/lib/hooks";
import { MASK } from "@/lib/request";
import type { Environment, Variable } from "@/lib/types";
import { cn, timeAgo } from "@/lib/utils";

const NAME = /^[A-Za-z_][A-Za-z0-9_.-]{0,63}$/;

export function variableProblems(vars: Variable[]): string[] {
  const problems: string[] = [];
  const seen = new Set<string>();
  vars.forEach((v, i) => {
    if (!v.name) problems.push(`Row ${i + 1} has no name.`);
    else if (!NAME.test(v.name)) problems.push(`“${v.name}” is not a valid name (letters, digits, _ . -; must not start with a digit).`);
    else if (seen.has(v.name)) problems.push(`“${v.name}” is defined twice.`);
    seen.add(v.name);
  });
  return problems;
}

function Editor({ env, canEdit }: { env: Environment; canEdit: boolean }) {
  const { p, key } = useProjectApi();
  const qc = useQueryClient();
  const [name, setName] = useState(env.name);
  const [vars, setVars] = useState<Variable[]>(env.variables);
  const [deleting, setDeleting] = useState(false);
  useEffect(() => {
    setName(env.name);
    setVars(env.variables);
  }, [env]);
  const problems = variableProblems(vars);
  const dirty = name !== env.name || JSON.stringify(vars) !== JSON.stringify(env.variables);
  const refresh = () => qc.invalidateQueries({ queryKey: key("environments") });
  const save = useMutation({
    mutationFn: () => api<Environment>(p(`/environments/${env.id}`), { method: "PATCH", body: { name, variables: vars } }),
    onSuccess: () => {
      refresh();
      toast.success("Environment saved");
    },
    onError: (e) => toast.error(errorMessage(e)),
  });
  const duplicate = useMutation({
    mutationFn: () => api<Environment>(p(`/environments/${env.id}/duplicate`), { method: "POST" }),
    onSuccess: () => {
      refresh();
      toast.success("Duplicated");
    },
    onError: (e) => toast.error(errorMessage(e)),
  });
  const remove = useMutation({
    mutationFn: () => api(p(`/environments/${env.id}`), { method: "DELETE" }),
    onSuccess: () => {
      refresh();
      setDeleting(false);
    },
    onError: (e) => toast.error(errorMessage(e)),
  });
  const update = (i: number, patch: Partial<Variable>) => setVars((vs) => vs.map((v, j) => (j === i ? { ...v, ...patch } : v)));

  return (
    <Card className="p-5">
      <div className="flex flex-wrap items-end gap-3">
        <Field label="Name" htmlFor={`env-${env.id}`} className="min-w-48 flex-1">
          <Input id={`env-${env.id}`} value={name} onChange={(e) => setName(e.target.value)} readOnly={!canEdit} maxLength={120} />
        </Field>
        {canEdit && (
          <>
            <Button onClick={() => save.mutate()} loading={save.isPending} disabled={!dirty || problems.length > 0 || !name.trim()}>
              <Save /> Save
            </Button>
            <Button variant="outline" onClick={() => duplicate.mutate()} loading={duplicate.isPending}>
              <Copy /> Duplicate
            </Button>
            <Button variant="ghost" onClick={() => setDeleting(true)} aria-label={`Delete ${env.name}`}>
              <Trash2 />
            </Button>
          </>
        )}
      </div>
      <p className="mt-1 text-xs text-muted-foreground">Updated {timeAgo(env.updated_at)}</p>
      <div className="mt-4 space-y-2" role="group" aria-label={`Variables of ${env.name}`}>
        <div className="hidden grid-cols-[1fr_1.5fr_6rem_2.25rem] gap-2 text-xs font-medium text-muted-foreground sm:grid">
          <span>Variable</span>
          <span>Value</span>
          <span>Secret</span>
          <span />
        </div>
        {vars.map((v, i) => (
          <div key={i} className="grid grid-cols-1 gap-2 sm:grid-cols-[1fr_1.5fr_6rem_2.25rem] sm:items-center">
            <Input value={v.name} onChange={(e) => update(i, { name: e.target.value })} readOnly={!canEdit} placeholder="baseUrl" className="font-mono text-xs" aria-label={`Variable ${i + 1} name`} />
            <Input
              value={v.value}
              type={v.secret ? "password" : "text"}
              autoComplete="off"
              onFocus={(e) => v.secret && v.value === MASK && e.target.select()}
              onChange={(e) => update(i, { value: e.target.value })}
              readOnly={!canEdit}
              className="font-mono text-xs"
              aria-label={`Variable ${i + 1} value`}
            />
            <label className="flex items-center gap-2 text-sm">
              <input
                type="checkbox"
                className="size-4 accent-[color:var(--accent)]"
                checked={v.secret}
                disabled={!canEdit}
                onChange={(e) => update(i, { secret: e.target.checked, value: !e.target.checked && v.value === MASK ? "" : v.value })}
              />
              <KeyRound className={cn("size-3.5", v.secret ? "text-accent" : "text-muted-foreground")} aria-hidden /> Secret
            </label>
            {canEdit && (
              <Button variant="ghost" size="icon" onClick={() => setVars((vs) => vs.filter((_, j) => j !== i))} aria-label={`Remove ${v.name || `variable ${i + 1}`}`}>
                <Trash2 />
              </Button>
            )}
          </div>
        ))}
        {vars.length === 0 && <p className="text-sm text-muted-foreground">No variables yet.</p>}
        {canEdit && vars.length < 100 && (
          <Button variant="outline" size="sm" onClick={() => setVars((vs) => [...vs, { name: "", value: "", secret: false }])}>
            <Plus /> Add variable
          </Button>
        )}
      </div>
      {problems.length > 0 && (
        <Alert tone="warning" className="mt-3">
          {problems.map((m) => (
            <p key={m}>{m}</p>
          ))}
        </Alert>
      )}
      <ConfirmDialog
        open={deleting}
        onOpenChange={setDeleting}
        title={`Delete “${env.name}”?`}
        description="Its variables, including encrypted secrets, are removed permanently."
        onConfirm={() => remove.mutate()}
        loading={remove.isPending}
      />
    </Card>
  );
}

export default function Environments() {
  useDocumentTitle("Environments");
  const { p, key, can } = useProjectApi();
  const qc = useQueryClient();
  const envs = useEnvironments();
  const create = useMutation({
    mutationFn: () =>
      api<Environment>(p("/environments"), {
        body: { name: `Environment ${(envs.data?.length ?? 0) + 1}`, variables: [{ name: "baseUrl", value: "https://api.example.com", secret: false }] },
      }),
    onSuccess: () => qc.invalidateQueries({ queryKey: key("environments") }),
    onError: (e) => toast.error(errorMessage(e)),
  });
  return (
    <>
      <PageHeader
        title="Environments"
        description={
          <>
            Variables replace <code>{"{{name}}"}</code> placeholders in URLs, headers, bodies and auth just before sending. Secret values are encrypted, never shown again, and
            redacted from history.
          </>
        }
        actions={
          can("member") && (
            <Button onClick={() => create.mutate()} loading={create.isPending}>
              <Plus /> New environment
            </Button>
          )
        }
      />
      {envs.isLoading ? (
        <Spinner />
      ) : envs.isError ? (
        <ErrorState error={envs.error} retry={envs.refetch} />
      ) : !envs.data?.length ? (
        <EmptyState icon={<Globe />} title="No environments yet" description="Create one for each place the API runs: local, staging, production." />
      ) : (
        <div className="space-y-4">
          {envs.data.map((e) => (
            <Editor key={e.id} env={e} canEdit={can("member")} />
          ))}
        </div>
      )}
    </>
  );
}
