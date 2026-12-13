import { json } from "@codemirror/lang-json";
import { xml } from "@codemirror/lang-xml";
import { yaml } from "@codemirror/lang-yaml";
import { EditorView } from "@codemirror/view";
import { githubDark, githubLight } from "@uiw/codemirror-theme-github";
import CodeMirror from "@uiw/react-codemirror";
import { useMemo } from "react";
import { useActiveTheme } from "@/lib/theme";
import { cn } from "@/lib/utils";

export type CodeLanguage = "json" | "yaml" | "xml" | "text";

/** Syntax-highlighted code editor (CodeMirror 6). Read-only mode is used by the response viewer. */
export function CodeEditor({
  value,
  onChange,
  language = "text",
  readOnly = false,
  height = "16rem",
  label,
  className,
  placeholder,
}: {
  value: string;
  onChange?: (value: string) => void;
  language?: CodeLanguage;
  readOnly?: boolean;
  height?: string;
  label: string;
  className?: string;
  placeholder?: string;
}) {
  const theme = useActiveTheme();
  const extensions = useMemo(() => {
    const ext = [EditorView.lineWrapping, EditorView.contentAttributes.of({ "aria-label": label })];
    if (language === "json") ext.push(json());
    else if (language === "yaml") ext.push(yaml());
    else if (language === "xml") ext.push(xml());
    return ext;
  }, [language, label]);
  return (
    <div className={cn("overflow-hidden rounded-md border border-input text-[13px]", className)}>
      <CodeMirror
        value={value}
        onChange={onChange}
        readOnly={readOnly}
        editable={!readOnly}
        height={height}
        theme={theme === "dark" ? githubDark : githubLight}
        extensions={extensions}
        placeholder={placeholder}
        basicSetup={{ foldGutter: true, highlightActiveLine: !readOnly, autocompletion: false, searchKeymap: true }}
      />
    </div>
  );
}
