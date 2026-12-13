import { Plus, Trash2 } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/primitives";
import type { KeyValue } from "@/lib/types";

/** Editable rows of key/value pairs with an "enabled" checkbox (query, headers, form fields). */
export function KeyValueEditor({
  rows,
  onChange,
  label,
  keyPlaceholder = "Name",
  valuePlaceholder = "Value",
  readOnly = false,
  max = 100,
}: {
  rows: KeyValue[];
  onChange: (rows: KeyValue[]) => void;
  label: string;
  keyPlaceholder?: string;
  valuePlaceholder?: string;
  readOnly?: boolean;
  max?: number;
}) {
  const update = (i: number, patch: Partial<KeyValue>) => onChange(rows.map((r, j) => (j === i ? { ...r, ...patch } : r)));
  return (
    <div className="space-y-2" role="group" aria-label={label}>
      {rows.length === 0 && <p className="text-sm text-muted-foreground">No {label.toLowerCase()} yet.</p>}
      {rows.map((row, i) => (
        <div key={i} className="flex items-center gap-2">
          <input
            type="checkbox"
            className="size-4 accent-[color:var(--accent)]"
            checked={row.enabled}
            disabled={readOnly}
            onChange={(e) => update(i, { enabled: e.target.checked })}
            aria-label={`Send ${row.key || `row ${i + 1}`}`}
          />
          <Input
            value={row.key}
            placeholder={keyPlaceholder}
            readOnly={readOnly}
            onChange={(e) => update(i, { key: e.target.value })}
            aria-label={`${label} name ${i + 1}`}
            className="font-mono text-xs"
          />
          <Input
            value={row.value}
            placeholder={valuePlaceholder}
            readOnly={readOnly}
            onChange={(e) => update(i, { value: e.target.value })}
            aria-label={`${label} value ${i + 1}`}
            className="font-mono text-xs"
          />
          {!readOnly && (
            <Button variant="ghost" size="icon" onClick={() => onChange(rows.filter((_, j) => j !== i))} aria-label={`Remove ${row.key || `row ${i + 1}`}`}>
              <Trash2 />
            </Button>
          )}
        </div>
      ))}
      {!readOnly && rows.length < max && (
        <Button variant="outline" size="sm" onClick={() => onChange([...rows, { key: "", value: "", enabled: true }])}>
          <Plus /> Add
        </Button>
      )}
    </div>
  );
}
