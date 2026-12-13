import { useEffect, useState } from "react";
import { navigate } from "../App";
import {
  api,
  type ReportData,
  type SessionData,
  type Verdict,
} from "../lib/api";
import { REPORTS_ENABLED } from "../lib/features";

const VERDICTS: Record<Verdict, { label: string; cls: string }> = {
  no_hire: { label: "No hire", cls: "bad" },
  lean_no_hire: { label: "Lean no hire", cls: "warn" },
  lean_hire: { label: "Lean hire", cls: "good" },
  hire: { label: "Hire", cls: "good" },
  not_enough: { label: "Not enough to judge", cls: "neutral" },
};

const AREAS: Record<string, string> = {
  problem_solving: "Problem solving",
  coding: "Coding",
  testing: "Testing",
  follow_up: "Follow-up",
  communication: "Communication",
  clarifying: "Clarifying",
};
const AREA_ORDER = Object.keys(AREAS);
const SCORE_MAX = 5;

/**
 * Ren's written feedback, as the mentor who was the interviewer: how an interviewer
 * would see this interview, then what to practise. The debrief uses the same assessment.
 */
export default function Report({ sessionId }: { sessionId: string }) {
  const [session, setSession] = useState<SessionData | null>(null);
  const [report, setReport] = useState<ReportData | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [attempt, setAttempt] = useState(0);

  useEffect(() => {
    api
      .session(sessionId)
      .then(setSession)
      .catch(() => {});
  }, [sessionId]);

  useEffect(() => {
    if (!REPORTS_ENABLED) return;
    setError(null);
    api
      .report(sessionId)
      .then(setReport)
      .catch((e) => setError(e.message));
  }, [sessionId, attempt]);

  if (!REPORTS_ENABLED) {
    return (
      <div className="center-page">
        <p>Reports are turned off while we test the conversation.</p>
        <p className="muted">
          Set VITE_ENABLE_REPORTS=true in frontend/.env.local and restart the
          frontend to turn them back on.
        </p>
        <button onClick={() => navigate("/")}>Home</button>
      </div>
    );
  }

  if (error) {
    return (
      <div className="center-page">
        <p className="notice error">{error}</p>
        <div className="row">
          <button onClick={() => setAttempt((a) => a + 1)}>Try again</button>
          <button onClick={() => navigate("/")}>Home</button>
        </div>
      </div>
    );
  }

  if (!report) {
    return (
      <div className="center-page">
        <div className="spinner" />
        <p>Ren is reviewing your interview…</p>
        <p className="muted">This usually takes under a minute.</p>
      </div>
    );
  }

  const v = VERDICTS[report.verdict] ?? VERDICTS.lean_no_hire;
  const scores = [...report.scores].sort(
    (a, b) => AREA_ORDER.indexOf(a.area) - AREA_ORDER.indexOf(b.area),
  );

  return (
    <div className="report">
      <button className="link" onClick={() => navigate("/")}>
        ← Home
      </button>
      <header className="report-head">
        <div className="muted">
          Your feedback{session ? ` · ${session.problem.title}` : ""}
        </div>
      </header>

      <section className="card">
        <h2>How an interviewer would see it</h2>
        <p className="verdict-line">
          <span className={`pill ${v.cls}`}>{v.label}</span>{" "}
          {report.verdict_line}
        </p>
        <p className="summary">{report.summary}</p>

        {report.corrections && report.corrections.length > 0 && (
          <div className="corrections">
            <h3>Corrected when we talked</h3>
            <ul>
              {report.corrections.map((c, i) => (
                <li key={i}>
                  <span className="muted">{c.point}:</span> {c.correction}
                </li>
              ))}
            </ul>
          </div>
        )}

        {report.moments.length > 0 && <h3>The moments that mattered</h3>}
        <ul className="moments">
          {report.moments.map((m, i) => (
            <li key={i} className={m.kind}>
              <div>
                {m.when && <div className="moment-when">{m.when}</div>}
                <div>{m.what}</div>
                <div className="read">“{m.read}”</div>
                {m.kind === "concern" && m.stronger && (
                  <div className="stronger">
                    <b>Stronger:</b> {m.stronger}
                  </div>
                )}
              </div>
            </li>
          ))}
        </ul>

        <h3>Scores</h3>
        <div className="score-rows">
          {scores.map((s) => (
            <div key={s.area} className="score-row">
              <span className="score-area">{AREAS[s.area] ?? s.area}</span>
              {s.score ? (
                <span
                  className="score-bar"
                  aria-label={`${s.score} out of ${SCORE_MAX}`}
                >
                  {Array.from({ length: SCORE_MAX }, (_, n) => (
                    <i
                      key={n}
                      className={n < s.score ? `on s${s.score}` : ""}
                    />
                  ))}
                </span>
              ) : (
                <span className="muted small-cap">Not reached</span>
              )}
              <span className="muted">{s.reason}</span>
            </div>
          ))}
        </div>
      </section>

      {report.practise.length > 0 && (
        <section className="card">
          <h2>What to practise</h2>
          <ol className="practise">
            {report.practise.map((p, i) => (
              <li key={i}>
                <b>{p.title}.</b> {p.why}
                <div className="drill">
                  <span>Drill:</span> {p.drill}
                </div>
              </li>
            ))}
          </ol>
        </section>
      )}
    </div>
  );
}
