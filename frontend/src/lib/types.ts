export type Role = "owner" | "admin" | "member" | "viewer";

export interface User {
  id: string;
  email: string;
  full_name: string;
  last_workspace_id: string | null;
  created_at?: string;
}

export interface Workspace {
  id: string;
  name: string;
  role: Role;
  ai_enabled: boolean;
  created_at: string;
  usage?: { ai_requests_today: number; ai_requests_per_day: number };
}

export interface Member {
  id: string;
  user_id: string;
  email: string;
  full_name: string;
  role: Role;
  created_at: string;
}

export interface Project {
  id: string;
  name: string;
  description: string;
  visibility: "workspace" | "restricted";
  created_by: string | null;
  created_at: string;
  updated_at: string;
  can_manage?: boolean;
  counts: Partial<Record<"specs" | "endpoints" | "collections" | "requests" | "environments" | "tests" | "mocks" | "history", number>>;
}

export interface Share {
  id: string;
  user_id: string;
  email: string;
  full_name: string;
  created_at: string;
}

export interface Meta {
  ai: { configured: boolean; provider: string | null; model: string | null; available_providers: string[]; message: string };
  methods: HttpMethod[];
  assertion_types: { type: AssertionType; label: string }[];
  openapi_versions: string[];
  limits: Record<string, number>;
  network: {
    private_targets_allowed: boolean;
    allowlist_enabled: boolean;
    outbound_mode: "any_public" | "allowlist";
    outbound_hosts: string[];
  };
  mock_base_url: string;
}

// --------------------------------------------------------------------------- requests

export type HttpMethod = "GET" | "POST" | "PUT" | "PATCH" | "DELETE" | "HEAD" | "OPTIONS";
export type BodyMode = "none" | "json" | "text" | "xml" | "form_urlencoded" | "multipart";
export type AuthType = "none" | "bearer" | "basic" | "api_key";

export interface KeyValue {
  key: string;
  value: string;
  enabled: boolean;
}

export interface RequestAuth {
  type: AuthType;
  token: string;
  username: string;
  password: string;
  key_name: string;
  key_value: string;
  location: "header" | "query";
}

export interface RequestSpec {
  method: HttpMethod;
  url: string;
  query: KeyValue[];
  headers: KeyValue[];
  body: { mode: BodyMode; raw: string; form: KeyValue[] };
  auth: RequestAuth;
  timeout_ms: number | null;
  follow_redirects: boolean;
}

export interface ExecutionResult {
  method: string;
  url: string;
  final_url: string;
  status_code: number | null;
  reason: string;
  http_version: string;
  headers: [string, string][];
  content_type: string;
  body: string | null;
  is_binary: boolean;
  binary_preview: string;
  json_valid: boolean;
  size_bytes: number;
  truncated: boolean;
  duration_ms: number;
  redirects: { status: number; url: string; location: string }[];
  error: { type: string; message: string } | null;
  warnings: string[];
  request: { method: string; url: string; headers: [string, string][]; body: string; timeout_ms: number };
  mocked: boolean;
  history_id?: string;
}

export interface CollectionTree {
  id: string;
  name: string;
  description: string;
  position: number;
  folders: Folder[];
  requests: RequestSummary[];
}

export interface Folder {
  id: string;
  collection_id: string;
  parent_id: string | null;
  name: string;
  position: number;
}

export interface RequestSummary {
  id: string;
  folder_id: string | null;
  name: string;
  method: HttpMethod;
  url: string;
  position: number;
  endpoint_id: string | null;
}

export interface SavedRequest extends RequestSummary {
  collection_id: string;
  request: RequestSpec;
  updated_at: string;
}

export interface Variable {
  name: string;
  value: string;
  secret: boolean;
}

export interface Environment {
  id: string;
  name: string;
  variables: Variable[];
  updated_at: string;
}

export interface HistoryEntry {
  id: string;
  method: string;
  url: string;
  status_code: number | null;
  duration_ms: number;
  size_bytes: number;
  source: "manual" | "test";
  error: { type: string; message: string } | null;
  saved_request_id: string | null;
  environment_id: string | null;
  created_at: string;
  request?: { method: string; url: string; headers: [string, string][]; body: string; timeout_ms: number };
  response?: {
    reason: string;
    http_version: string;
    headers: [string, string][];
    content_type: string;
    body: string;
    body_clipped: boolean;
    is_binary: boolean;
    truncated: boolean;
  };
}

export interface Paged<T> {
  total: number;
  items: T[];
}

// --------------------------------------------------------------------------- OpenAPI

export interface Issue {
  level: "error" | "warning" | "info";
  code: string;
  message: string;
  pointer: string;
}

export interface SecurityScheme {
  name: string;
  type: string;
  scheme?: string;
  in?: string;
  param_name?: string;
  description?: string;
  note?: string;
}

export interface ApiSpec {
  id: string;
  name: string;
  source_format: "json" | "yaml";
  spec_version: string;
  title: string;
  api_version: string;
  endpoint_count: number;
  error_count: number;
  warning_count: number;
  size_bytes: number;
  sha256: string;
  created_at: string;
  description?: string;
  servers?: { url: string; description?: string }[];
  security_schemes?: SecurityScheme[];
  global_security?: Record<string, string[]>[];
  tags?: { name: string; description: string }[];
  issues?: Issue[];
}

export interface ValidationReport {
  spec_version: string;
  source_format: string;
  title: string;
  api_version: string;
  endpoint_count: number;
  error_count: number;
  warning_count: number;
  issues: Issue[];
  valid: boolean;
}

export interface EndpointSummary {
  id: string;
  spec_id: string;
  method: HttpMethod;
  path: string;
  operation_id: string;
  summary: string;
  tags: string[];
  deprecated: boolean;
}

export interface Parameter {
  name: string;
  in: "path" | "query" | "header" | "cookie";
  required?: boolean;
  description?: string;
  deprecated?: boolean;
  schema?: unknown;
  example?: unknown;
}

export interface MediaType {
  media_type: string;
  schema?: unknown;
  example?: unknown;
  examples?: { name: string; value: unknown }[];
}

export interface EndpointDetail extends EndpointSummary {
  description: string;
  parameters: Parameter[];
  request_body: { required: boolean; description?: string; content: MediaType[] } | null;
  responses: { status: string; description: string; content: MediaType[]; headers?: unknown[] }[];
  security: Record<string, string[]>[] | null;
  servers: { url: string }[];
  pointer: string;
  resolved: {
    parameters: { name: string; in: string; required: boolean; description: string; schema: unknown }[];
    requestBody: { required: boolean; content: { mediaType: string; schema: unknown }[] } | null;
    responses: { status: string; description: string; content: { mediaType: string; schema: unknown }[] }[];
  };
  issues: Issue[];
  spec: ApiSpec;
  security_schemes: SecurityScheme[];
  effective_security: Record<string, string[]>[];
}

export interface RequestDraft {
  name: string;
  request: RequestSpec;
  notes: string[];
  source: "specification";
}

// --------------------------------------------------------------------------- tests

export type AssertionType = "status" | "header" | "json_path" | "body_contains" | "schema" | "response_time" | "response_size" | "auth";

export interface Assertion {
  type: AssertionType;
  op?: string;
  value?: unknown;
  values?: number[];
  min?: number | null;
  max?: number | null;
  name?: string;
  path?: string;
  negate?: boolean;
  source?: "endpoint" | "inline";
  endpoint_id?: string | null;
  status?: string;
  media_type?: string | null;
  schema?: Record<string, unknown> | null;
  max_ms?: number;
  max_bytes?: number;
  expect?: "accepted" | "required";
}

export interface ApiTest {
  id: string;
  name: string;
  description: string;
  endpoint_id: string | null;
  request: RequestSpec;
  assertions: Assertion[];
  source: "manual" | "ai" | "rules" | "specification";
  last_status: TestStatus | null;
  last_run_at: string | null;
  updated_at: string;
}

export type TestStatus = "passed" | "failed" | "error" | "skipped";

export interface Suite {
  id: string;
  name: string;
  description: string;
  test_ids: string[];
  updated_at: string;
}

export interface AssertionResult {
  index: number;
  type: AssertionType;
  passed: boolean;
  message: string;
  expected: unknown;
  actual: unknown;
}

export interface TestRun {
  id: string;
  name: string;
  suite_id: string | null;
  environment_id: string | null;
  status: "passed" | "failed" | "error" | "running";
  total: number;
  passed: number;
  failed: number;
  errored: number;
  skipped: number;
  duration_ms: number;
  created_at: string;
  results?: {
    id: string;
    test_id: string | null;
    history_id: string | null;
    test_name: string;
    status: TestStatus;
    status_code: number | null;
    duration_ms: number;
    assertion_results: AssertionResult[];
    error: string;
  }[];
}

// --------------------------------------------------------------------------- mocks

export interface MockRoute {
  id: string;
  method: HttpMethod;
  path: string;
  status_code: number;
  headers: { key: string; value: string }[];
  body: unknown;
  schema: Record<string, unknown> | null;
  description: string;
  enabled: boolean;
  position: number;
  notes?: string[];
}

export interface MockServer {
  id: string;
  name: string;
  slug: string;
  enabled: boolean;
  url: string;
  created_at: string;
  route_count?: number;
  routes?: MockRoute[];
}

// --------------------------------------------------------------------------- AI

export type AiTask = "explain_endpoint" | "summarise_spec" | "example_requests" | "generate_tests" | "explain_error" | "doc_improvements" | "test_plan";

export interface AiFact {
  text: string;
  evidence: string;
}

export interface AiResult {
  task: AiTask;
  facts: AiFact[];
  warnings: string[];
  summary: string;
  items: Record<string, unknown>[];
  suggestions: { text: string; kind: string; target?: string; verified_target?: boolean }[];
  source: "ai" | "rules";
  provider: string;
  model: string;
  notice: string;
}

export interface AuditEvent {
  id: string;
  action: string;
  actor: string | null;
  target_type: string;
  target_id: string;
  details: Record<string, unknown>;
  ip_address: string;
  created_at: string;
}
