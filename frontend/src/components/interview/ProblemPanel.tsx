import type { Problem } from '../../lib/api'

/** The problem statement, examples and constraints. */
export default function ProblemPanel({ problem: p, onHide }: { problem: Problem; onHide: () => void }) {
  return (
    <aside className="side problem">
      <div className="side-head">
        <span>Problem</span>
        <button className="link" onClick={onHide} aria-label="Hide problem">✕</button>
      </div>
      <div className="side-body">
        <div className="problem-meta">
          <span className={`badge ${p.difficulty}`}>{p.difficulty}</span>
        </div>
        <h2>{p.title}</h2>
        <p className="statement">{p.statement}</p>
        {p.examples.map((ex, i) => (
          <div key={i} className="example">
            <div className="example-label">Example {i + 1}</div>
            <pre>
              <b>Input:</b> {ex.input}
              {'\n'}
              <b>Output:</b> {ex.output}
              {ex.explanation ? `\n${ex.explanation}` : ''}
            </pre>
          </div>
        ))}
        <div className="example-label">Constraints</div>
        <ul className="constraints">
          {p.constraints.map((c) => <li key={c}><code>{c}</code></li>)}
        </ul>
      </div>
    </aside>
  )
}
