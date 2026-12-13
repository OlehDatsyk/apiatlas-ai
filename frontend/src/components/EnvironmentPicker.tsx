import { Globe } from "lucide-react";
import { useEffect, useState } from "react";
import { Select } from "@/components/ui/primitives";
import { storedEnvironment, storeEnvironment, useEnvironments, useProjectApi } from "@/lib/hooks";
import type { Environment } from "@/lib/types";

/** The project's active environment, remembered per project (only its id is stored in the browser). */
export function useActiveEnvironment(): [Environment | null, string, (id: string) => void, Environment[]] {
  const { projectId } = useProjectApi();
  const environments = useEnvironments();
  const [id, setId] = useState(() => storedEnvironment(projectId));
  const list = environments.data ?? [];
  const current = list.find((e) => e.id === id) ?? null;
  useEffect(() => {
    // Forget an environment that was deleted.
    if (environments.isSuccess && id && !current) {
      setId("");
      storeEnvironment(projectId, "");
    }
  }, [environments.isSuccess, id, current, projectId]);
  const choose = (next: string) => {
    setId(next);
    storeEnvironment(projectId, next);
  };
  return [current, current ? id : "", choose, list];
}

export function EnvironmentPicker({ value, onChange, environments }: { value: string; onChange: (id: string) => void; environments: Environment[] }) {
  return (
    <label className="flex items-center gap-2 text-sm">
      <Globe className="size-4 text-muted-foreground" aria-hidden />
      <span className="sr-only">Environment</span>
      <Select value={value} onChange={(e) => onChange(e.target.value)} className="w-48" aria-label="Environment">
        <option value="">No environment</option>
        {environments.map((e) => (
          <option key={e.id} value={e.id}>
            {e.name}
          </option>
        ))}
      </Select>
    </label>
  );
}
