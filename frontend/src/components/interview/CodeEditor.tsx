import Editor from '@monaco-editor/react'
import type { ReactNode } from 'react'

/** The shared editor. Its code is never run: Ren reads it. Overlays (join, choice, end) sit on top. */
export default function CodeEditor({ languageName, language, initialCode, readOnly, onChange, overlay }: {
  languageName: string
  language: string
  initialCode: string
  readOnly: boolean
  onChange: (code: string) => void
  overlay: ReactNode
}) {
  return (
    <section className="shared">
      <div className="pane-head">
        <span>{languageName} · shared editor</span>
        <span className="muted">Not compiled. Your interviewer reads it.</span>
      </div>
      <div className="editor-wrap">
        <Editor
          height="100%"
          defaultLanguage={language}
          defaultValue={initialCode}
          theme="vs-dark"
          onChange={(v) => onChange(v ?? '')}
          options={{
            fontSize: 14,
            minimap: { enabled: false },
            scrollBeyondLastLine: false,
            tabSize: 4,
            readOnly,
          }}
        />
        {overlay}
      </div>
    </section>
  )
}
