import type { Assertion, BodyMode, HttpMethod, KeyValue, RequestSpec } from "./types";

export const METHODS: HttpMethod[] = ["GET", "POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS"];

/** Shown by the server instead of a stored secret. Sending it back keeps the stored value. */
export const MASK = "********";

export function emptyRequest(): RequestSpec {
  return {
    method: "GET",
    url: "",
    query: [],
    headers: [],
    body: { mode: "none", raw: "", form: [] },
    auth: { type: "none", token: "", username: "", password: "", key_name: "", key_value: "", location: "header" },
    timeout_ms: null,
    follow_redirects: true,
  };
}

/** Fill in any field missing from a stored or AI-generated request, so editors always get a full object. */
export function normaliseRequest(raw: Partial<RequestSpec> | null | undefined): RequestSpec {
  const base = emptyRequest();
  if (!raw) return base;
  return {
    ...base,
    ...raw,
    method: (raw.method?.toUpperCase() as HttpMethod) || "GET",
    query: raw.query ?? [],
    headers: raw.headers ?? [],
    body: { ...base.body, ...(raw.body ?? {}) },
    auth: { ...base.auth, ...(raw.auth ?? {}) },
    timeout_ms: raw.timeout_ms ?? null,
    follow_redirects: raw.follow_redirects ?? true,
  };
}

export const BODY_MODES: { value: BodyMode; label: string; contentType?: string }[] = [
  { value: "none", label: "None" },
  { value: "json", label: "JSON", contentType: "application/json" },
  { value: "text", label: "Text", contentType: "text/plain" },
  { value: "xml", label: "XML", contentType: "application/xml" },
  { value: "form_urlencoded", label: "Form (URL-encoded)", contentType: "application/x-www-form-urlencoded" },
  { value: "multipart", label: "Multipart form", contentType: "multipart/form-data" },
];

/** Split "https://x/y?a=1&b=2" into the URL and query rows (used when the user pastes a full URL). */
export function splitQuery(url: string): { url: string; query: KeyValue[] } | null {
  const i = url.indexOf("?");
  if (i < 0) return null;
  const base = url.slice(0, i);
  const rest = url.slice(i + 1).split("#")[0];
  const query: KeyValue[] = [];
  for (const part of rest.split("&")) {
    if (!part) continue;
    const [k, ...v] = part.split("=");
    const decode = (s: string) => {
      try {
        return decodeURIComponent(s.replace(/\+/g, " "));
      } catch {
        return s;
      }
    };
    query.push({ key: decode(k), value: decode(v.join("=")), enabled: true });
  }
  return { url: base, query };
}

const VAR = /\{\{\s*([A-Za-z_][A-Za-z0-9_.-]{0,63})\s*\}\}/g;

/** Every {{variable}} used anywhere in a request. */
export function variablesIn(spec: RequestSpec): string[] {
  const found = new Set<string>();
  const scan = (s: string) => {
    for (const m of s.matchAll(VAR)) found.add(m[1]);
  };
  scan(spec.url);
  [...spec.query, ...spec.headers, ...spec.body.form].forEach((kv) => {
    scan(kv.key);
    scan(kv.value);
  });
  scan(spec.body.raw);
  Object.values(spec.auth).forEach((v) => typeof v === "string" && scan(v));
  return [...found];
}

export function formatBytes(n: number | null | undefined): string {
  if (n === null || n === undefined) return "—";
  if (n < 1024) return `${n} B`;
  if (n < 1024 * 1024) return `${(n / 1024).toFixed(1)} KB`;
  return `${(n / 1024 / 1024).toFixed(2)} MB`;
}

/** Pretty-print JSON when the text parses; otherwise return it unchanged. */
export function prettyJson(text: string): { text: string; ok: boolean } {
  try {
    return { text: JSON.stringify(JSON.parse(text), null, 2), ok: true };
  } catch {
    return { text, ok: false };
  }
}

export function languageFor(contentType: string, body?: string): "json" | "xml" | "yaml" | "text" {
  const ct = contentType.toLowerCase();
  if (ct.includes("json")) return "json";
  if (ct.includes("xml") || ct.includes("html")) return "xml";
  if (ct.includes("yaml")) return "yaml";
  if (body && /^\s*[[{]/.test(body) && prettyJson(body).ok) return "json";
  return "text";
}

export type Tone = "neutral" | "indigo" | "green" | "amber" | "red" | "blue";

export function statusTone(code: number | null | undefined): Tone {
  if (!code) return "red";
  if (code < 300) return "green";
  if (code < 400) return "blue";
  if (code < 500) return "amber";
  return "red";
}

export const METHOD_COLOR: Record<string, string> = {
  GET: "text-success",
  POST: "text-warning",
  PUT: "text-accent",
  PATCH: "text-[color:var(--chart-7)]",
  DELETE: "text-danger",
  HEAD: "text-muted-foreground",
  OPTIONS: "text-muted-foreground",
};

/** One-line description of an assertion for lists and results. */
export function describeAssertion(a: Assertion): string {
  switch (a.type) {
    case "status":
      if (a.op === "in") return `Status is one of ${(a.values ?? []).join(", ")}`;
      if (a.op === "range") return `Status between ${a.min ?? "?"} and ${a.max ?? "?"}`;
      return `Status ${a.op === "not_equals" ? "is not" : "is"} ${a.value ?? 200}`;
    case "header":
      return `Header ${a.name} ${String(a.op ?? "exists").replace("_", " ")}${a.op && !["exists", "not_exists"].includes(a.op) ? ` "${a.value}"` : ""}`;
    case "json_path":
      return `${a.path} ${String(a.op ?? "exists").replace("_", " ")}${a.op && !["exists", "not_exists"].includes(a.op) ? ` ${JSON.stringify(a.value)}` : ""}`;
    case "body_contains":
      return `Body ${a.negate ? "does not contain" : "contains"} "${a.value}"`;
    case "schema":
      return a.source === "endpoint" ? `Body matches the documented ${a.status} schema` : "Body matches the JSON Schema";
    case "response_time":
      return `Responds within ${a.max_ms} ms`;
    case "response_size":
      return `Body is at most ${formatBytes(a.max_bytes ?? 0)}`;
    case "auth":
      return a.expect === "required" ? "Rejects requests without credentials" : "Accepts the configured credentials";
    default:
      return a.type;
  }
}

export function defaultAssertion(type: Assertion["type"]): Assertion {
  switch (type) {
    case "status":
      return { type, op: "equals", value: 200 };
    case "header":
      return { type, name: "Content-Type", op: "contains", value: "json" };
    case "json_path":
      return { type, path: "$.id", op: "exists" };
    case "body_contains":
      return { type, value: "", negate: false };
    case "schema":
      return { type, source: "inline", status: "200", schema: { type: "object" } };
    case "response_time":
      return { type, max_ms: 1000 };
    case "response_size":
      return { type, max_bytes: 1024 * 1024 };
    case "auth":
      return { type, expect: "accepted" };
  }
}

/** Copy text; returns false when the clipboard is unavailable (insecure context, permission). */
export async function copyText(text: string): Promise<boolean> {
  try {
    await navigator.clipboard.writeText(text);
    return true;
  } catch {
    return false;
  }
}

export function downloadText(filename: string, text: string, type = "text/plain") {
  const url = URL.createObjectURL(new Blob([text], { type }));
  const a = document.createElement("a");
  a.href = url;
  a.download = filename;
  document.body.appendChild(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 10_000);
}
