import { Bot, FileJson, FlaskConical, Send, Server, ShieldCheck } from "lucide-react";
import { Link } from "react-router";
import { Logo } from "@/components/AppShell";
import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/primitives";
import { useAuth } from "@/lib/auth";
import { useDocumentTitle, useMeta } from "@/lib/hooks";

const FEATURES = [
  { icon: FileJson, title: "OpenAPI import", text: "Swagger 2.0, OpenAPI 3.0 and 3.1 in JSON or YAML. Unsupported parts are reported, never silently dropped." },
  { icon: Send, title: "HTTP client", text: "Every common method, query, headers, JSON, form and XML bodies, auth, timeouts and redirects, with formatted responses." },
  { icon: FlaskConical, title: "API tests", text: "Assertions on status, headers, JSONPath, JSON Schema, response time, size and auth. Suites and run history." },
  { icon: Server, title: "Mock APIs", text: "Static routes with status codes, headers and JSON bodies, generated from documented examples or written by hand." },
  { icon: Bot, title: "AI assistant", text: "Explanations, examples, tests and test plans. Facts from the spec are kept apart from labelled AI suggestions." },
  { icon: ShieldCheck, title: "Safe by default", text: "Private networks, cloud metadata and DNS rebinding are blocked. Secrets are encrypted and redacted from logs." },
];

export default function Landing() {
  useDocumentTitle(undefined);
  const { status } = useAuth();
  const meta = useMeta();
  return (
    <div className="min-h-screen bg-background">
      <header className="mx-auto flex max-w-6xl items-center justify-between px-6 py-5">
        <Logo />
        <nav className="flex gap-2">
          {status === "authenticated" ? (
            <Button asChild>
              <Link to="/app">Open the app</Link>
            </Button>
          ) : (
            <>
              <Button variant="ghost" asChild>
                <Link to="/login">Sign in</Link>
              </Button>
              <Button asChild>
                <Link to="/register">Create account</Link>
              </Button>
            </>
          )}
        </nav>
      </header>
      <main className="mx-auto max-w-6xl px-6 pb-20">
        <section className="py-16 text-center sm:py-24">
          <h1 className="mx-auto max-w-3xl text-4xl font-semibold tracking-tight text-foreground sm:text-5xl">Understand, call and test any HTTP API</h1>
          <p className="mx-auto mt-5 max-w-2xl text-lg text-muted-foreground">
            Import an OpenAPI description, explore its endpoints, send real requests, write assertions and spin up mock servers — in a shared,
            access-controlled workspace.
          </p>
          <div className="mt-8 flex justify-center gap-3">
            <Button size="lg" asChild>
              <Link to={status === "authenticated" ? "/app" : "/register"}>Get started</Link>
            </Button>
          </div>
          {meta.data && (
            <p className="mt-6 text-sm text-muted-foreground">
              Supported specifications: OpenAPI {meta.data.openapi_versions.join(", ")}. AI: {meta.data.ai.configured ? `${meta.data.ai.provider} is configured` : "not configured on this server (rule-based help still works)"}.
            </p>
          )}
        </section>
        <section className="grid gap-4 sm:grid-cols-2 lg:grid-cols-3">
          {FEATURES.map(({ icon: Icon, title, text }) => (
            <Card key={title} className="p-5">
              <Icon className="size-5 text-accent" aria-hidden />
              <h2 className="mt-3 font-semibold text-foreground">{title}</h2>
              <p className="mt-1 text-sm text-muted-foreground">{text}</p>
            </Card>
          ))}
        </section>
      </main>
      <footer className="border-t border-border py-6 text-center text-xs text-muted-foreground">APIAtlas AI · MIT licensed</footer>
    </div>
  );
}
