import { useQuery } from "@tanstack/react-query";
import { useEffect } from "react";
import { useParams } from "react-router";
import { api } from "./api";
import { useWorkspace } from "./auth";
import type { ApiSpec, CollectionTree, Environment, Meta, Project } from "./types";

export function usePublicConfig() {
  return useQuery({
    queryKey: ["public-config"],
    queryFn: () => api<{ registration_enabled: boolean }>("/api/auth/config", { auth: false }),
    staleTime: Infinity,
  });
}

/** Server capabilities: AI configuration, methods, assertion types, limits and network policy. */
export function useMeta() {
  return useQuery({ queryKey: ["meta"], queryFn: () => api<Meta>("/api/meta", { auth: false }), staleTime: 5 * 60_000 });
}

export function useDocumentTitle(title: string | undefined) {
  useEffect(() => {
    document.title = title ? `${title} · APIAtlas AI` : "APIAtlas AI";
  }, [title]);
}

/** The project in the URL (/app/projects/:projectId/...). */
export function useProjectId(): string {
  const { projectId } = useParams();
  if (!projectId) throw new Error("No project in the URL");
  return projectId;
}

/** Workspace + project scoped API paths and query keys. */
export function useProjectApi(projectId?: string) {
  const fromUrl = useParams().projectId;
  const pid = projectId ?? fromUrl;
  if (!pid) throw new Error("No project selected");
  const ws = useWorkspace();
  return {
    ...ws,
    projectId: pid,
    p: (path: string) => ws.path(`/projects/${pid}${path}`),
    key: (...parts: unknown[]) => ["ws", ws.id, "project", pid, ...parts],
  };
}

export function useProject(projectId: string | undefined) {
  const { id, path } = useWorkspace();
  return useQuery({
    queryKey: ["ws", id, "project", projectId],
    queryFn: () => api<Project>(path(`/projects/${projectId}`)),
    enabled: Boolean(projectId),
  });
}

export function useProjects() {
  const { id, path } = useWorkspace();
  return useQuery({ queryKey: ["ws", id, "projects"], queryFn: () => api<Project[]>(path("/projects")) });
}

export function useCollections() {
  const { p, key } = useProjectApi();
  return useQuery({ queryKey: key("collections"), queryFn: () => api<CollectionTree[]>(p("/collections")) });
}

export function useEnvironments() {
  const { p, key } = useProjectApi();
  return useQuery({ queryKey: key("environments"), queryFn: () => api<Environment[]>(p("/environments")) });
}

export function useSpecs() {
  const { p, key } = useProjectApi();
  return useQuery({ queryKey: key("specs"), queryFn: () => api<ApiSpec[]>(p("/specs")) });
}

const LAST_PROJECT = "aa.lastProject.";
const ACTIVE_ENV = "aa.environment.";

export function rememberProject(workspaceId: string, projectId: string) {
  try {
    localStorage.setItem(LAST_PROJECT + workspaceId, projectId);
  } catch {
    /* storage unavailable */
  }
}

export function lastProject(workspaceId: string): string | null {
  try {
    return localStorage.getItem(LAST_PROJECT + workspaceId);
  } catch {
    return null;
  }
}

/** The environment chosen for a project. Only the id is stored, never variable values. */
export function storedEnvironment(projectId: string): string {
  try {
    return localStorage.getItem(ACTIVE_ENV + projectId) ?? "";
  } catch {
    return "";
  }
}

export function storeEnvironment(projectId: string, environmentId: string) {
  try {
    if (environmentId) localStorage.setItem(ACTIVE_ENV + projectId, environmentId);
    else localStorage.removeItem(ACTIVE_ENV + projectId);
  } catch {
    /* storage unavailable */
  }
}
