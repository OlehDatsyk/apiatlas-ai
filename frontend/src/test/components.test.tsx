import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import type React from "react";
import { useState } from "react";
import { describe, expect, it, vi } from "vitest";
import { AssertionEditor } from "@/components/AssertionEditor";
import { FactLabel, ResultBadge, SuggestionLabel } from "@/components/common";
import { KeyValueEditor } from "@/components/KeyValueEditor";
import { RequestEditor } from "@/components/RequestEditor";
import { ResponseViewer } from "@/components/ResponseViewer";
import { emptyRequest } from "@/lib/request";
import type { Assertion, ExecutionResult, KeyValue, RequestSpec } from "@/lib/types";

function result(patch: Partial<ExecutionResult> = {}): ExecutionResult {
  return {
    method: "GET",
    url: "https://api.example.com/pets",
    final_url: "https://api.example.com/pets",
    status_code: 200,
    reason: "OK",
    http_version: "HTTP/1.1",
    headers: [["content-type", "application/json"]],
    content_type: "application/json",
    body: '{"id":1}',
    is_binary: false,
    binary_preview: "",
    json_valid: true,
    size_bytes: 8,
    truncated: false,
    duration_ms: 42,
    redirects: [],
    error: null,
    warnings: [],
    request: { method: "GET", url: "https://api.example.com/pets", headers: [["authorization", "********"]], body: "", timeout_ms: 30000 },
    mocked: false,
    ...patch,
  };
}

function ControlledRequest({ onSend, initial }: { onSend?: () => void; initial?: RequestSpec }) {
  const [value, setValue] = useState<RequestSpec>(initial ?? emptyRequest());
  return (
    <>
      <RequestEditor value={value} onChange={setValue} onSend={onSend} />
      <output data-testid="state">{JSON.stringify(value)}</output>
    </>
  );
}

const state = () => JSON.parse(screen.getByTestId("state").textContent ?? "{}") as RequestSpec;

describe("RequestEditor", () => {
  it("changes the method and moves a pasted query string into Params", async () => {
    const user = userEvent.setup();
    render(<ControlledRequest />);
    await user.selectOptions(screen.getByLabelText("HTTP method"), "DELETE");
    await user.click(screen.getByLabelText("Request URL"));
    await user.paste("https://api.example.com/pets?limit=5");
    expect(state().method).toBe("DELETE");
    expect(state().url).toBe("https://api.example.com/pets");
    expect(state().query).toEqual([{ key: "limit", value: "5", enabled: true }]);
  });

  it("sends with the Send button and is disabled without a URL", async () => {
    const user = userEvent.setup();
    const onSend = vi.fn();
    render(<ControlledRequest onSend={onSend} />);
    expect(screen.getByRole("button", { name: /send/i })).toBeDisabled();
    await user.type(screen.getByLabelText("Request URL"), "https://api.example.com");
    await user.click(screen.getByRole("button", { name: /send/i }));
    expect(onSend).toHaveBeenCalledOnce();
  });

  it("configures bearer auth with a password field", async () => {
    const user = userEvent.setup();
    render(<ControlledRequest />);
    await user.click(screen.getByRole("tab", { name: /auth/i }));
    await user.selectOptions(screen.getByLabelText("Type"), "bearer");
    const token = screen.getByLabelText("Token");
    expect(token).toHaveAttribute("type", "password");
    await user.type(token, "abc");
    expect(state().auth).toMatchObject({ type: "bearer", token: "abc" });
  });

  it("explains that a masked secret keeps the stored value", async () => {
    const user = userEvent.setup();
    const initial = emptyRequest();
    initial.auth = { ...initial.auth, type: "bearer", token: "********" };
    render(<ControlledRequest initial={initial} />);
    await user.click(screen.getByRole("tab", { name: /auth/i }));
    expect(screen.getByText(/leave the dots to keep the saved value/i)).toBeInTheDocument();
  });

  it("sets a timeout and switches redirects off", async () => {
    const user = userEvent.setup();
    render(<ControlledRequest />);
    await user.click(screen.getByRole("tab", { name: /settings/i }));
    await user.type(screen.getByLabelText(/timeout/i), "2500");
    await user.click(screen.getByLabelText(/follow redirects/i));
    expect(state().timeout_ms).toBe(2500);
    expect(state().follow_redirects).toBe(false);
  });
});

describe("KeyValueEditor", () => {
  it("adds, edits, disables and removes rows", async () => {
    const user = userEvent.setup();
    function Host() {
      const [rows, setRows] = useState<KeyValue[]>([]);
      return (
        <>
          <KeyValueEditor label="Headers" rows={rows} onChange={setRows} />
          <output data-testid="rows">{JSON.stringify(rows)}</output>
        </>
      );
    }
    render(<Host />);
    await user.click(screen.getByRole("button", { name: /add/i }));
    await user.type(screen.getByLabelText("Headers name 1"), "X-Id");
    await user.type(screen.getByLabelText("Headers value 1"), "7");
    await user.click(screen.getByLabelText("Send X-Id"));
    expect(JSON.parse(screen.getByTestId("rows").textContent!)).toEqual([{ key: "X-Id", value: "7", enabled: false }]);
    await user.click(screen.getByRole("button", { name: "Remove X-Id" }));
    expect(screen.getByTestId("rows").textContent).toBe("[]");
  });
});

describe("ResponseViewer", () => {
  it("shows status, time, size and the masked request", async () => {
    const user = userEvent.setup();
    render(<ResponseViewer result={result()} />);
    expect(screen.getByText("200 OK")).toBeInTheDocument();
    expect(screen.getByText("42 ms")).toBeInTheDocument();
    expect(screen.getByText("8 B")).toBeInTheDocument();
    await user.click(screen.getByRole("tab", { name: /request sent/i }));
    expect(screen.getByText("********")).toBeInTheDocument();
  });

  it("explains a blocked request and lists warnings", () => {
    render(
      <ResponseViewer
        result={result({ status_code: null, reason: "", body: null, error: { type: "blocked", message: "10.0.0.5 is a private address." }, warnings: ["Both auth tab and header set."] })}
      />,
    );
    expect(screen.getByText("Blocked by the network policy")).toBeInTheDocument();
    expect(screen.getByText("10.0.0.5 is a private address.")).toBeInTheDocument();
    expect(screen.getByText("Both auth tab and header set.")).toBeInTheDocument();
    expect(screen.getByText("No response")).toBeInTheDocument();
  });

  it("does not render binary bodies and flags truncation", () => {
    render(<ResponseViewer result={result({ is_binary: true, body: null, content_type: "image/png", truncated: true })} />);
    expect(screen.getByText("Binary response")).toBeInTheDocument();
    expect(screen.getByText(/truncated at the size limit/i)).toBeInTheDocument();
  });

  it("shows an empty state before the first request", () => {
    render(<ResponseViewer result={null} />);
    expect(screen.getByText("No response yet")).toBeInTheDocument();
  });
});

describe("AssertionEditor", () => {
  it("adds assertions of the chosen type and removes them", async () => {
    const user = userEvent.setup();
    function Host() {
      const [value, setValue] = useState<Assertion[]>([]);
      return (
        <>
          <AssertionEditor value={value} onChange={setValue} endpointId={null} />
          <output data-testid="a">{JSON.stringify(value)}</output>
        </>
      );
    }
    render(<Host />);
    await user.selectOptions(screen.getByLabelText("Assertion type"), "json_path");
    await user.click(screen.getByRole("button", { name: /add assertion/i }));
    await user.clear(screen.getByLabelText("JSONPath"));
    await user.type(screen.getByLabelText("JSONPath"), "$.name");
    expect(JSON.parse(screen.getByTestId("a").textContent!)).toEqual([{ type: "json_path", path: "$.name", op: "exists" }]);
    await user.click(screen.getByRole("button", { name: "Remove assertion 1" }));
    expect(screen.getByTestId("a").textContent).toBe("[]");
  });

  it("does not submit the surrounding form when adding or removing assertions", async () => {
    const user = userEvent.setup();
    const onSubmit = vi.fn((e: React.FormEvent) => e.preventDefault());
    function Host() {
      const [value, setValue] = useState<Assertion[]>([]);
      return (
        <form onSubmit={onSubmit}>
          <AssertionEditor value={value} onChange={setValue} endpointId={null} />
          <KeyValueEditor label="Headers" rows={[]} onChange={() => {}} />
        </form>
      );
    }
    render(<Host />);
    await user.click(screen.getByRole("button", { name: /add assertion/i }));
    await user.click(screen.getByRole("button", { name: "Remove assertion 1" }));
    await user.click(screen.getByRole("button", { name: /^add$/i }));
    expect(onSubmit).not.toHaveBeenCalled();
  });

  it("only offers the documented schema when an endpoint is linked", async () => {
    const user = userEvent.setup();
    render(<AssertionEditor value={[{ type: "schema", source: "inline", schema: { type: "object" } }]} onChange={() => {}} endpointId={null} />);
    const option = within(screen.getByLabelText("Schema source")).getByRole("option", { name: /documented response schema/i });
    expect(option).toBeDisabled();
    await user.click(screen.getByLabelText("Schema source"));
  });
});

describe("labels", () => {
  it("keeps facts and suggestions visibly different", () => {
    render(
      <>
        <FactLabel />
        <SuggestionLabel source="ai" />
        <SuggestionLabel source="rules" />
        <ResultBadge status={null} />
      </>,
    );
    expect(screen.getByText("From the specification")).toBeInTheDocument();
    expect(screen.getByText("AI-generated suggestion")).toBeInTheDocument();
    expect(screen.getByText("Rule-based suggestion")).toBeInTheDocument();
    expect(screen.getByText("Not run")).toBeInTheDocument();
  });
});
