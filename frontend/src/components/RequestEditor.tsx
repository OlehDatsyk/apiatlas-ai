import type React from "react";
import { Send } from "lucide-react";
import type { ReactNode } from "react";
import { CodeEditor } from "@/components/CodeEditor";
import { KeyValueEditor } from "@/components/KeyValueEditor";
import { Button } from "@/components/ui/button";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/overlay";
import { Field, Input, Select } from "@/components/ui/primitives";
import { BODY_MODES, MASK, METHODS, prettyJson, splitQuery } from "@/lib/request";
import type { AuthType, BodyMode, HttpMethod, RequestSpec } from "@/lib/types";
import { cn } from "@/lib/utils";

const count = (n: number) => (n ? <span className="rounded bg-muted px-1 text-[10px] tabular-nums">{n}</span> : null);

/** Method + URL bar and the Params / Headers / Body / Auth / Settings tabs. Fully controlled. */
export function RequestEditor({
  value,
  onChange,
  onSend,
  sending,
  readOnly = false,
  actions,
  idPrefix = "req",
}: {
  value: RequestSpec;
  onChange: (next: RequestSpec) => void;
  onSend?: () => void;
  sending?: boolean;
  readOnly?: boolean;
  actions?: ReactNode;
  idPrefix?: string;
}) {
  const set = (patch: Partial<RequestSpec>) => onChange({ ...value, ...patch });
  const setBody = (patch: Partial<RequestSpec["body"]>) => set({ body: { ...value.body, ...patch } });
  const setAuth = (patch: Partial<RequestSpec["auth"]>) => set({ auth: { ...value.auth, ...patch } });
  const enabled = (rows: { enabled: boolean; key: string }[]) => rows.filter((r) => r.enabled && r.key).length;
  const secretHint = "Stored securely. Leave the dots to keep the saved value, or type a new one.";

  const onUrl = (url: string) => {
    const split = splitQuery(url);
    // Pasting a full URL moves its query string into the Params rows, so it is edited in one place.
    if (split && split.query.length && /[?&][^=]+=/.test(url) && !url.includes("{{")) {
      set({ url: split.url, query: [...value.query, ...split.query] });
    } else set({ url });
  };

  return (
    <div className="space-y-3">
      {/* Only a stand-alone editor (with Send) is a form: embedded in another form it must not nest one. */}
      <UrlBar
        asForm={!!onSend}
        onSubmit={() => onSend?.()}
      >
        <Select
          value={value.method}
          disabled={readOnly}
          onChange={(e) => set({ method: e.target.value as HttpMethod })}
          className="w-full font-mono font-semibold sm:w-32"
          aria-label="HTTP method"
        >
          {METHODS.map((m) => (
            <option key={m}>{m}</option>
          ))}
        </Select>
        <Input
          value={value.url}
          readOnly={readOnly}
          onChange={(e) => onUrl(e.target.value)}
          placeholder="https://api.example.com/v1/items or {{baseUrl}}/items"
          className="flex-1 font-mono text-xs"
          aria-label="Request URL"
          spellCheck={false}
        />
        {onSend && (
          <Button type="submit" loading={sending} disabled={!value.url.trim()}>
            <Send /> Send
          </Button>
        )}
        {actions}
      </UrlBar>

      <Tabs defaultValue="params">
        <TabsList>
          <TabsTrigger value="params">Params {count(enabled(value.query))}</TabsTrigger>
          <TabsTrigger value="headers">Headers {count(enabled(value.headers))}</TabsTrigger>
          <TabsTrigger value="body">Body {value.body.mode !== "none" && count(1)}</TabsTrigger>
          <TabsTrigger value="auth">Auth {value.auth.type !== "none" && count(1)}</TabsTrigger>
          <TabsTrigger value="settings">Settings</TabsTrigger>
        </TabsList>

        <TabsContent value="params">
          <KeyValueEditor label="Query parameters" rows={value.query} onChange={(query) => set({ query })} readOnly={readOnly} max={200} />
        </TabsContent>

        <TabsContent value="headers">
          <KeyValueEditor label="Headers" rows={value.headers} onChange={(headers) => set({ headers })} readOnly={readOnly} keyPlaceholder="Header" />
          <p className="mt-2 text-xs text-muted-foreground">
            Host, Content-Length, Connection and proxy headers are set by the server and cannot be overridden.
          </p>
        </TabsContent>

        <TabsContent value="body" className="space-y-3">
          <div className="flex flex-wrap gap-1" role="radiogroup" aria-label="Body type">
            {BODY_MODES.map((m) => (
              <button
                key={m.value}
                type="button"
                role="radio"
                aria-checked={value.body.mode === m.value}
                disabled={readOnly}
                onClick={() => setBody({ mode: m.value as BodyMode })}
                className={cn(
                  "rounded-md border px-2.5 py-1 text-xs font-medium",
                  value.body.mode === m.value ? "border-accent bg-accent/10 text-accent" : "border-input text-foreground/80 hover:bg-muted",
                )}
              >
                {m.label}
              </button>
            ))}
          </div>
          {["json", "text", "xml"].includes(value.body.mode) && (
            <>
              <CodeEditor
                label="Request body"
                value={value.body.raw}
                onChange={readOnly ? undefined : (raw) => setBody({ raw })}
                readOnly={readOnly}
                language={value.body.mode === "json" ? "json" : value.body.mode === "xml" ? "xml" : "text"}
                height="14rem"
              />
              {value.body.mode === "json" && !readOnly && (
                <div className="flex items-center gap-3">
                  <Button
                    variant="outline"
                    size="sm"
                    type="button"
                    onClick={() => {
                      const p = prettyJson(value.body.raw);
                      if (p.ok) setBody({ raw: p.text });
                    }}
                  >
                    Format JSON
                  </Button>
                  {value.body.raw.trim() && !value.body.raw.includes("{{") && !prettyJson(value.body.raw).ok && (
                    <span className="text-xs text-warning">This is not valid JSON.</span>
                  )}
                </div>
              )}
            </>
          )}
          {(value.body.mode === "form_urlencoded" || value.body.mode === "multipart") && (
            <KeyValueEditor label="Form fields" rows={value.body.form} onChange={(form) => setBody({ form })} readOnly={readOnly} max={200} />
          )}
          {value.body.mode === "multipart" && <p className="text-xs text-muted-foreground">Multipart bodies send text fields only; file uploads are not supported.</p>}
          {value.body.mode === "none" && <p className="text-sm text-muted-foreground">This request has no body.</p>}
        </TabsContent>

        <TabsContent value="auth" className="space-y-3">
          <Field label="Type" htmlFor={`${idPrefix}-auth-type`} className="max-w-xs">
            <Select id={`${idPrefix}-auth-type`} value={value.auth.type} disabled={readOnly} onChange={(e) => setAuth({ type: e.target.value as AuthType })}>
              <option value="none">No auth</option>
              <option value="bearer">Bearer token</option>
              <option value="basic">Basic (username and password)</option>
              <option value="api_key">API key</option>
            </Select>
          </Field>
          {value.auth.type === "bearer" && (
            <Field label="Token" htmlFor={`${idPrefix}-auth-token`} hint={value.auth.token === MASK ? secretHint : "Use {{variable}} to take it from the environment."}>
              <Input id={`${idPrefix}-auth-token`} type="password" autoComplete="off" value={value.auth.token} readOnly={readOnly} onChange={(e) => setAuth({ token: e.target.value })} className="font-mono text-xs" />
            </Field>
          )}
          {value.auth.type === "basic" && (
            <div className="grid gap-3 sm:grid-cols-2">
              <Field label="Username" htmlFor={`${idPrefix}-auth-user`}>
                <Input id={`${idPrefix}-auth-user`} autoComplete="off" value={value.auth.username} readOnly={readOnly} onChange={(e) => setAuth({ username: e.target.value })} />
              </Field>
              <Field label="Password" htmlFor={`${idPrefix}-auth-pass`} hint={value.auth.password === MASK ? secretHint : undefined}>
                <Input id={`${idPrefix}-auth-pass`} type="password" autoComplete="off" value={value.auth.password} readOnly={readOnly} onChange={(e) => setAuth({ password: e.target.value })} />
              </Field>
            </div>
          )}
          {value.auth.type === "api_key" && (
            <div className="grid gap-3 sm:grid-cols-3">
              <Field label="Key name" htmlFor={`${idPrefix}-auth-kn`}>
                <Input id={`${idPrefix}-auth-kn`} value={value.auth.key_name} readOnly={readOnly} onChange={(e) => setAuth({ key_name: e.target.value })} placeholder="X-API-Key" />
              </Field>
              <Field label="Value" htmlFor={`${idPrefix}-auth-kv`} hint={value.auth.key_value === MASK ? secretHint : undefined}>
                <Input id={`${idPrefix}-auth-kv`} type="password" autoComplete="off" value={value.auth.key_value} readOnly={readOnly} onChange={(e) => setAuth({ key_value: e.target.value })} />
              </Field>
              <Field label="Send in" htmlFor={`${idPrefix}-auth-loc`}>
                <Select id={`${idPrefix}-auth-loc`} value={value.auth.location} disabled={readOnly} onChange={(e) => setAuth({ location: e.target.value as "header" | "query" })}>
                  <option value="header">Header</option>
                  <option value="query">Query parameter</option>
                </Select>
              </Field>
            </div>
          )}
          {value.auth.type !== "none" && (
            <p className="text-xs text-muted-foreground">
              Credentials are encrypted at rest, masked in responses and history, and removed when a redirect leaves the original host.
            </p>
          )}
        </TabsContent>

        <TabsContent value="settings" className="grid gap-4 sm:grid-cols-2">
          <Field label="Timeout (ms)" htmlFor={`${idPrefix}-timeout`} hint="Empty uses the server default.">
            <Input
              id={`${idPrefix}-timeout`}
              type="number"
              min={100}
              max={600000}
              step={100}
              value={value.timeout_ms ?? ""}
              readOnly={readOnly}
              onChange={(e) => set({ timeout_ms: e.target.value ? Number(e.target.value) : null })}
            />
          </Field>
          <label className="flex items-center gap-2 self-center text-sm">
            <input
              type="checkbox"
              className="size-4 accent-[color:var(--accent)]"
              checked={value.follow_redirects}
              disabled={readOnly}
              onChange={(e) => set({ follow_redirects: e.target.checked })}
            />
            Follow redirects (each hop is checked against the network policy)
          </label>
        </TabsContent>
      </Tabs>
    </div>
  );
}

function UrlBar({ asForm, onSubmit, children }: { asForm: boolean; onSubmit: () => void; children: React.ReactNode }) {
  const className = "flex flex-col gap-2 sm:flex-row";
  if (!asForm) return <div className={className}>{children}</div>;
  return (
    <form
      className={className}
      onSubmit={(e) => {
        e.preventDefault();
        onSubmit();
      }}
    >
      {children}
    </form>
  );
}
