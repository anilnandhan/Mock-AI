import { useEffect, useState } from "react";
import { navigate } from "../App";
import { api, type ReportData, type SessionData } from "../lib/api";
import BetaFeedbackForm from "../components/BetaFeedbackForm";

/**
 * Ren's written feedback, as the mentor who was the interviewer. It answers four questions:
 * how did it go (with the score), what went well, what to improve, and what to do next.
 * It is feedback, not a hiring decision. The debrief talks the same report through.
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

  const feedbackOn = session?.feedback_enabled;

  useEffect(() => {
    if (!feedbackOn) return; // wait for the session; never ask for a report while feedback is off
    setError(null);
    api
      .report(sessionId)
      .then(setReport)
      .catch((e) => setError(e.message));
  }, [sessionId, attempt, feedbackOn]);

  if (session && !feedbackOn) {
    return (
      <div className="center-page">
        <BetaFeedbackForm sessionId={sessionId} alreadyGiven={session.beta_feedback_given} />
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

  const problem = session?.problem;

  return (
    <div className="report">
      <button className="link" onClick={() => navigate("/")}>
        ← Home
      </button>

      <section className="card score-card">
        <div className="score-card-head">
          <div className="score-figure" aria-label={report.score === null ? "No score" : `Score ${report.score} out of 10`}>
            {report.score === null ? (
              <span className="score-none">Too short to score</span>
            ) : (
              <>
                <span className="score-value">{report.score}</span>
                <span className="score-max">/ 10</span>
              </>
            )}
          </div>
          {problem && (
            <div className="score-problem">
              <div className="muted">Your feedback</div>
              <div className="score-title">
                {problem.title}{" "}
                <span className={`badge ${problem.difficulty}`}>{problem.difficulty}</span>
              </div>
            </div>
          )}
        </div>
        <p className="summary">{report.summary}</p>
        {report.score !== null && report.score_driver && (
          <p className="score-driver">
            <b>To raise your score:</b> {report.score_driver}
          </p>
        )}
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
      </section>

      {report.went_well.length > 0 && (
        <section className="card">
          <h2>What went well</h2>
          <ul className="points">
            {report.went_well.map((p, i) => (
              <li key={i} className="good">
                <div className="point-when">{p.when}</div>
                <div>{p.what}</div>
                <div className="read">“{p.read}”</div>
              </li>
            ))}
          </ul>
        </section>
      )}

      {report.to_improve.length > 0 && (
        <section className="card">
          <h2>What to improve</h2>
          <ul className="points">
            {report.to_improve.map((p, i) => (
              <li key={i} className="improve">
                <div className="point-when">{p.when}</div>
                <div>{p.what}</div>
                <div className="read">“{p.read}”</div>
                {p.stronger && (
                  <div className="stronger">
                    <span>A stronger answer</span>
                    {p.stronger}
                  </div>
                )}
              </li>
            ))}
          </ul>
        </section>
      )}

      {report.next_steps.length > 0 && (
        <section className="card">
          <h2>Next steps</h2>
          <ol className="next-steps">
            {report.next_steps.map((s, i) => (
              <li key={i}>
                <b>{s.title}.</b> {s.why}
                <div className="drill">
                  <span>Try this:</span> {s.drill}
                </div>
              </li>
            ))}
          </ol>
        </section>
      )}

      {report.intended_approach && (
        <section className="card">
          <details className="approach">
            <summary>How to solve it</summary>
            <p>{report.intended_approach}</p>
          </details>
        </section>
      )}
    </div>
  );
}
