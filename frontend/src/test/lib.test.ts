import { describe, expect, it } from "vitest";
import { filenameFromDisposition } from "@/lib/api";
import {
  defaultAssertion,
  describeAssertion,
  emptyRequest,
  formatBytes,
  languageFor,
  normaliseRequest,
  prettyJson,
  splitQuery,
  statusTone,
  variablesIn,
} from "@/lib/request";
import { passwordProblems, safeNext } from "@/pages/Auth";
import { variableProblems } from "@/pages/Environments";

describe("request helpers", () => {
  it("splits a pasted URL into base and decoded query rows", () => {
    expect(splitQuery("https://api.example.com/items?page=2&q=a%20b&flag")).toEqual({
      url: "https://api.example.com/items",
      query: [
        { key: "page", value: "2", enabled: true },
        { key: "q", value: "a b", enabled: true },
        { key: "flag", value: "", enabled: true },
      ],
    });
    expect(splitQuery("https://api.example.com/items")).toBeNull();
  });

  it("keeps malformed percent escapes instead of throwing", () => {
    expect(splitQuery("https://x/y?a=%E0%A4%A")?.query[0].value).toBe("%E0%A4%A");
  });

  it("finds every {{variable}} used in a request", () => {
    const spec = emptyRequest();
    spec.url = "{{baseUrl}}/pets/{{ petId }}";
    spec.headers = [{ key: "X-Trace", value: "{{trace}}", enabled: true }];
    spec.auth = { ...spec.auth, type: "bearer", token: "{{token}}" };
    spec.body = { mode: "json", raw: '{"owner": "{{owner}}"}', form: [] };
    expect(variablesIn(spec).sort()).toEqual(["baseUrl", "owner", "petId", "token", "trace"]);
  });

  it("fills in missing request fields", () => {
    const spec = normaliseRequest({ method: "post" as never, url: "/x", auth: { type: "none" } as never });
    expect(spec.method).toBe("POST");
    expect(spec.query).toEqual([]);
    expect(spec.auth.location).toBe("header");
    expect(spec.body.mode).toBe("none");
    expect(spec.follow_redirects).toBe(true);
  });

  it("pretty-prints only valid JSON", () => {
    expect(prettyJson('{"a":1}')).toEqual({ text: '{\n  "a": 1\n}', ok: true });
    expect(prettyJson("not json")).toEqual({ text: "not json", ok: false });
  });

  it("chooses a highlighting language from the content type or body", () => {
    expect(languageFor("application/problem+json")).toBe("json");
    expect(languageFor("text/html; charset=utf-8")).toBe("xml");
    expect(languageFor("application/x-yaml")).toBe("yaml");
    expect(languageFor("", '{"ok":true}')).toBe("json");
    expect(languageFor("text/plain", "hello")).toBe("text");
  });

  it("formats sizes and status tones", () => {
    expect(formatBytes(512)).toBe("512 B");
    expect(formatBytes(2048)).toBe("2.0 KB");
    expect(formatBytes(3 * 1024 * 1024)).toBe("3.00 MB");
    expect(statusTone(204)).toBe("green");
    expect(statusTone(302)).toBe("blue");
    expect(statusTone(404)).toBe("amber");
    expect(statusTone(503)).toBe("red");
    expect(statusTone(null)).toBe("red");
  });

  it("describes assertions in plain language", () => {
    expect(describeAssertion({ type: "status", op: "in", values: [200, 201] })).toBe("Status is one of 200, 201");
    expect(describeAssertion({ type: "json_path", path: "$.id", op: "exists" })).toBe("$.id exists");
    expect(describeAssertion({ type: "auth", expect: "required" })).toBe("Rejects requests without credentials");
    for (const t of ["status", "header", "json_path", "body_contains", "schema", "response_time", "response_size", "auth"] as const) {
      expect(defaultAssertion(t).type).toBe(t);
    }
  });
});

describe("auth helpers", () => {
  it("only allows in-app redirects after sign-in", () => {
    expect(safeNext("/app/projects")).toBe("/app/projects");
    expect(safeNext("https://evil.example")).toBe("/app");
    expect(safeNext("//evil.example")).toBe("/app");
    expect(safeNext(null)).toBe("/app");
  });

  it("mirrors the server's password policy", () => {
    expect(passwordProblems("short")).toHaveLength(2);
    expect(passwordProblems("longenoughpassword")).toEqual(["3 of: lowercase, uppercase, digit, symbol"]);
    expect(passwordProblems("Long-enough-1")).toEqual([]);
  });

  it("reads download file names", () => {
    expect(filenameFromDisposition("attachment; filename*=UTF-8''pet%20store.yaml")).toBe("pet store.yaml");
    expect(filenameFromDisposition('attachment; filename="spec.json"')).toBe("spec.json");
    expect(filenameFromDisposition("inline")).toBeNull();
  });
});

describe("environment variables", () => {
  it("rejects invalid and duplicate names like the server", () => {
    expect(variableProblems([{ name: "baseUrl", value: "x", secret: false }])).toEqual([]);
    expect(variableProblems([{ name: "1bad", value: "", secret: false }])[0]).toMatch(/not a valid name/);
    expect(variableProblems([{ name: "", value: "", secret: false }])[0]).toMatch(/no name/);
    expect(
      variableProblems([
        { name: "a", value: "", secret: false },
        { name: "a", value: "", secret: true },
      ]),
    ).toEqual(["“a” is defined twice."]);
  });
});
