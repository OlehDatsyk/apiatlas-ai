import { Plus, Trash2 } from "lucide-react";
import { useState } from "react";
import { CodeEditor } from "@/components/CodeEditor";
import { Button } from "@/components/ui/button";
import { Input, Select } from "@/components/ui/primitives";
import { defaultAssertion } from "@/lib/request";
import type { Assertion, AssertionType } from "@/lib/types";

const TYPES: { type: AssertionType; label: string }[] = [
  { type: "status", label: "Status code" },
  { type: "header", label: "Response header" },
  { type: "json_path", label: "JSONPath value" },
  { type: "body_contains", label: "Body contains text" },
  { type: "schema", label: "JSON Schema" },
  { type: "response_time", label: "Response time" },
  { type: "response_size", label: "Response size" },
  { type: "auth", label: "Authentication" },
];

const JSON_OPS = ["exists", "not_exists", "equals", "not_equals", "contains", "not_contains", "matches", "gt", "gte", "lt", "lte", "type", "length_equals", "in"];
const NO_VALUE = new Set(["exists", "not_exists"]);

/** Parse a typed value: JSON when it parses (numbers, true, null, arrays), otherwise the raw text. */
function parseValue(text: string): unknown {
  try {
    return JSON.parse(text);
  } catch {
    return text;
  }
}

const show = (v: unknown) => (v === undefined || v === null ? "" : typeof v === "string" ? v : JSON.stringify(v));

function SchemaField({ value, onChange }: { value: Assertion; onChange: (a: Assertion) => void }) {
  const [text, setText] = useState(() => JSON.stringify(value.schema ?? { type: "object" }, null, 2));
  const [error, setError] = useState<string | null>(null);
  return (
    <div className="w-full space-y-1">
      <CodeEditor
        label="JSON Schema"
        value={text}
        language="json"
        height="9rem"
        onChange={(t) => {
          setText(t);
          try {
            const parsed = JSON.parse(t);
            if (typeof parsed !== "object" || Array.isArray(parsed) || parsed === null) throw new Error("A schema must be a JSON object.");
            setError(null);
            onChange({ ...value, schema: parsed });
          } catch (e) {
            setError(e instanceof Error ? e.message : "Invalid JSON");
          }
        }}
      />
      {error && <p className="text-xs text-danger">{error}</p>}
    </div>
  );
}

function Row({ value, onChange, endpointId }: { value: Assertion; onChange: (a: Assertion) => void; endpointId: string | null }) {
  const a = value;
  const set = (patch: Partial<Assertion>) => onChange({ ...a, ...patch });
  switch (a.type) {
    case "status":
      return (
        <>
          <Select value={a.op ?? "equals"} onChange={(e) => set({ op: e.target.value })} className="w-36" aria-label="Status comparison">
            <option value="equals">equals</option>
            <option value="not_equals">does not equal</option>
            <option value="in">is one of</option>
            <option value="range">is between</option>
          </Select>
          {a.op === "in" ? (
            <Input
              value={(a.values ?? []).join(", ")}
              onChange={(e) => set({ values: e.target.value.split(/[,\s]+/).filter(Boolean).map(Number).filter((n) => n >= 100 && n <= 599) })}
              placeholder="200, 201, 204"
              className="w-44"
              aria-label="Status codes"
            />
          ) : a.op === "range" ? (
            <>
              <Input type="number" min={100} max={599} value={a.min ?? ""} onChange={(e) => set({ min: e.target.value ? Number(e.target.value) : null })} className="w-24" aria-label="Minimum status" />
              <Input type="number" min={100} max={599} value={a.max ?? ""} onChange={(e) => set({ max: e.target.value ? Number(e.target.value) : null })} className="w-24" aria-label="Maximum status" />
            </>
          ) : (
            <Input type="number" min={100} max={599} value={Number(a.value ?? 200)} onChange={(e) => set({ value: Number(e.target.value) })} className="w-24" aria-label="Status code" />
          )}
        </>
      );
    case "header":
      return (
        <>
          <Input value={a.name ?? ""} onChange={(e) => set({ name: e.target.value })} placeholder="Content-Type" className="w-44 font-mono text-xs" aria-label="Header name" />
          <Select value={a.op ?? "exists"} onChange={(e) => set({ op: e.target.value })} className="w-32" aria-label="Header comparison">
            {["exists", "not_exists", "equals", "contains", "matches"].map((o) => (
              <option key={o} value={o}>
                {o.replace("_", " ")}
              </option>
            ))}
          </Select>
          {!NO_VALUE.has(a.op ?? "exists") && <Input value={String(a.value ?? "")} onChange={(e) => set({ value: e.target.value })} className="min-w-32 flex-1" aria-label="Expected header value" />}
        </>
      );
    case "json_path":
      return (
        <>
          <Input value={a.path ?? ""} onChange={(e) => set({ path: e.target.value })} placeholder="$.data[0].id" className="w-44 font-mono text-xs" aria-label="JSONPath" />
          <Select value={a.op ?? "exists"} onChange={(e) => set({ op: e.target.value })} className="w-36" aria-label="JSONPath comparison">
            {JSON_OPS.map((o) => (
              <option key={o} value={o}>
                {o.replace("_", " ")}
              </option>
            ))}
          </Select>
          {!NO_VALUE.has(a.op ?? "exists") && (
            <Input
              defaultValue={show(a.value)}
              onChange={(e) => set({ value: a.op === "matches" || a.op === "contains" || a.op === "not_contains" ? e.target.value : parseValue(e.target.value) })}
              placeholder={a.op === "type" ? "string | number | boolean | array | object | null" : a.op === "in" ? '["a", "b"]' : "value (JSON or text)"}
              className="min-w-32 flex-1 font-mono text-xs"
              aria-label="Expected value"
            />
          )}
        </>
      );
    case "body_contains":
      return (
        <>
          <Select value={a.negate ? "no" : "yes"} onChange={(e) => set({ negate: e.target.value === "no" })} className="w-40" aria-label="Contains or not">
            <option value="yes">contains</option>
            <option value="no">does not contain</option>
          </Select>
          <Input value={String(a.value ?? "")} onChange={(e) => set({ value: e.target.value })} className="min-w-32 flex-1" aria-label="Text" />
        </>
      );
    case "schema":
      return (
        <div className="flex w-full flex-col gap-2">
          <div className="flex flex-wrap gap-2">
            <Select value={a.source ?? "inline"} onChange={(e) => set({ source: e.target.value as "inline" | "endpoint", endpoint_id: endpointId })} className="w-56" aria-label="Schema source">
              <option value="inline">Schema written here</option>
              <option value="endpoint" disabled={!endpointId}>
                Documented response schema{endpointId ? "" : " (link an endpoint)"}
              </option>
            </Select>
            {a.source === "endpoint" && <Input value={a.status ?? "200"} onChange={(e) => set({ status: e.target.value })} className="w-24" aria-label="Documented status" placeholder="200" />}
          </div>
          {a.source !== "endpoint" && <SchemaField value={a} onChange={onChange} />}
        </div>
      );
    case "response_time":
      return (
        <label className="flex items-center gap-2 text-sm">
          at most
          <Input type="number" min={1} max={600000} value={a.max_ms ?? 1000} onChange={(e) => set({ max_ms: Number(e.target.value) })} className="w-28" aria-label="Maximum milliseconds" /> ms
        </label>
      );
    case "response_size":
      return (
        <label className="flex items-center gap-2 text-sm">
          at most
          <Input type="number" min={0} value={a.max_bytes ?? 0} onChange={(e) => set({ max_bytes: Number(e.target.value) })} className="w-32" aria-label="Maximum bytes" /> bytes
        </label>
      );
    case "auth":
      return (
        <Select value={a.expect ?? "accepted"} onChange={(e) => set({ expect: e.target.value as "accepted" | "required" })} className="w-80" aria-label="Authentication expectation">
          <option value="accepted">The configured credentials are accepted (not 401/403)</option>
          <option value="required">Requests without credentials are rejected (sends a 2nd request)</option>
        </Select>
      );
  }
}

export function AssertionEditor({ value, onChange, endpointId }: { value: Assertion[]; onChange: (a: Assertion[]) => void; endpointId: string | null }) {
  const [type, setType] = useState<AssertionType>("status");
  return (
    <div className="space-y-2" role="group" aria-label="Assertions">
      {value.length === 0 && <p className="text-sm text-muted-foreground">No assertions: the test passes when any response arrives.</p>}
      {value.map((a, i) => (
        <div key={i} className="flex flex-wrap items-center gap-2 rounded-md border border-border p-2">
          <span className="w-32 shrink-0 text-xs font-medium text-muted-foreground">{TYPES.find((t) => t.type === a.type)?.label}</span>
          <Row value={a} onChange={(next) => onChange(value.map((x, j) => (j === i ? next : x)))} endpointId={endpointId} />
          <Button variant="ghost" size="icon" className="ml-auto" onClick={() => onChange(value.filter((_, j) => j !== i))} aria-label={`Remove assertion ${i + 1}`}>
            <Trash2 />
          </Button>
        </div>
      ))}
      {value.length < 50 && (
        <div className="flex gap-2">
          <Select value={type} onChange={(e) => setType(e.target.value as AssertionType)} className="w-52" aria-label="Assertion type">
            {TYPES.map((t) => (
              <option key={t.type} value={t.type}>
                {t.label}
              </option>
            ))}
          </Select>
          <Button variant="outline" onClick={() => onChange([...value, defaultAssertion(type)])}>
            <Plus /> Add assertion
          </Button>
        </div>
      )}
    </div>
  );
}
