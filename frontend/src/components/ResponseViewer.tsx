import { AlertTriangle, Clock, HardDrive, ShieldAlert } from "lucide-react";
import { useState } from "react";
import { CodeEditor } from "@/components/CodeEditor";
import { CopyButton, StatusCode } from "@/components/common";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/overlay";
import { Alert, Badge, EmptyState } from "@/components/ui/primitives";
import { formatBytes, languageFor, prettyJson } from "@/lib/request";
import type { ExecutionResult } from "@/lib/types";
import { cn, formatDuration } from "@/lib/utils";

function HeaderTable({ headers }: { headers: [string, string][] }) {
  if (!headers.length) return <p className="text-sm text-muted-foreground">No headers.</p>;
  return (
    <table className="w-full text-left text-xs">
      <tbody className="divide-y divide-border">
        {headers.map(([k, v], i) => (
          <tr key={i}>
            <th scope="row" className="w-1/3 py-1.5 pr-3 align-top font-mono font-medium text-foreground/80">
              {k}
            </th>
            <td className="break-all py-1.5 font-mono text-foreground">{v}</td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}

const ERROR_TITLE: Record<string, string> = {
  blocked: "Blocked by the network policy",
  invalid_url: "Invalid URL",
  invalid_request: "Invalid request",
  timeout: "Timed out",
  connection_failed: "Could not connect",
  tls_error: "TLS problem",
  too_many_redirects: "Too many redirects",
  decoding_error: "Could not decode the response",
  protocol_error: "Protocol error",
  network_error: "Network error",
  busy: "Server busy",
  not_found: "Mock route not found",
};

/** Status, timing, size, body (pretty / raw), headers, redirects and what was actually sent. */
export function ResponseViewer({ result, emptyHint }: { result: ExecutionResult | null; emptyHint?: string }) {
  const [view, setView] = useState<"pretty" | "raw">("pretty");
  if (!result) {
    return <EmptyState icon={<Clock />} title="No response yet" description={emptyHint ?? "Send the request to see the status, headers and body here."} />;
  }
  const body = result.body ?? "";
  const language = languageFor(result.content_type, body);
  const pretty = language === "json" ? prettyJson(body) : { text: body, ok: false };
  const shown = view === "pretty" && pretty.ok ? pretty.text : body;
  const error = result.error;

  return (
    <div className="space-y-3">
      <div className="flex flex-wrap items-center gap-2 text-sm">
        <StatusCode code={result.status_code} reason={result.reason} />
        <Badge>
          <Clock aria-hidden /> {formatDuration(result.duration_ms)}
        </Badge>
        <Badge>
          <HardDrive aria-hidden /> {formatBytes(result.size_bytes)}
        </Badge>
        {result.http_version && <Badge className="font-mono">{result.http_version}</Badge>}
        {result.mocked && <Badge tone="indigo">Served by an APIAtlas mock</Badge>}
        {result.truncated && <Badge tone="amber">Truncated at the size limit</Badge>}
      </div>

      {error && (
        <Alert tone="error" title={ERROR_TITLE[error.type] ?? "Request failed"}>
          <span className="flex items-start gap-2">
            {error.type === "blocked" && <ShieldAlert className="mt-0.5 size-4 shrink-0" aria-hidden />}
            {error.message}
          </span>
        </Alert>
      )}
      {result.warnings.map((w, i) => (
        <Alert key={i} tone="warning">
          <span className="flex items-start gap-2">
            <AlertTriangle className="mt-0.5 size-4 shrink-0" aria-hidden /> {w}
          </span>
        </Alert>
      ))}

      <Tabs defaultValue="body">
        <TabsList>
          <TabsTrigger value="body">Body</TabsTrigger>
          <TabsTrigger value="headers">Headers ({result.headers.length})</TabsTrigger>
          <TabsTrigger value="request">Request sent</TabsTrigger>
          {result.redirects.length > 0 && <TabsTrigger value="redirects">Redirects ({result.redirects.length})</TabsTrigger>}
        </TabsList>
        <TabsContent value="body" className="space-y-2">
          {result.is_binary ? (
            <Alert tone="info" title="Binary response">
              {result.content_type || "Unknown type"}, {formatBytes(result.size_bytes)}. Binary bodies are not displayed.
              {result.binary_preview && <pre className="mt-2 overflow-x-auto font-mono text-xs">{result.binary_preview}</pre>}
            </Alert>
          ) : body ? (
            <>
              <div className="flex flex-wrap items-center gap-2">
                <div className="inline-flex rounded-md border border-input p-0.5 text-xs" role="radiogroup" aria-label="Body view">
                  {(["pretty", "raw"] as const).map((v) => (
                    <button
                      key={v}
                      role="radio"
                      aria-checked={view === v}
                      onClick={() => setView(v)}
                      className={cn("rounded px-2 py-0.5 capitalize", view === v ? "bg-muted font-medium" : "text-muted-foreground")}
                    >
                      {v}
                    </button>
                  ))}
                </div>
                <span className="text-xs text-muted-foreground">{result.content_type || "no Content-Type"}</span>
                {language === "json" && !result.json_valid && <Badge tone="amber">Not valid JSON</Badge>}
                <CopyButton text={shown} className="ml-auto" />
              </div>
              <CodeEditor label="Response body" value={shown} readOnly language={view === "pretty" ? language : "text"} height="22rem" />
            </>
          ) : (
            <p className="text-sm text-muted-foreground">{error ? "No body: the request failed." : "The response has no body."}</p>
          )}
        </TabsContent>
        <TabsContent value="headers">
          <HeaderTable headers={result.headers} />
        </TabsContent>
        <TabsContent value="request" className="space-y-3">
          <p className="break-all font-mono text-xs">
            <span className="font-semibold">{result.request.method}</span> {result.request.url}
          </p>
          <p className="text-xs text-muted-foreground">Secret values are masked. Timeout: {formatDuration(result.request.timeout_ms)}.</p>
          <HeaderTable headers={result.request.headers} />
          {result.request.body && <CodeEditor label="Request body sent" value={result.request.body} readOnly height="10rem" language={languageFor("", result.request.body)} />}
        </TabsContent>
        <TabsContent value="redirects">
          <ol className="space-y-1 font-mono text-xs">
            {result.redirects.map((r, i) => (
              <li key={i} className="break-all">
                {i + 1}. <span className="font-semibold">{r.status}</span> {r.url} → {r.location}
              </li>
            ))}
            <li className="break-all text-muted-foreground">Final: {result.final_url}</li>
          </ol>
        </TabsContent>
      </Tabs>
    </div>
  );
}
