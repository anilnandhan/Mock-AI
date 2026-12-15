"""Instructions for the written feedback report and its fact check.

The report is feedback, not a hiring decision: how it went (with a score out of 10), what went
well, what to improve and what to do next. Ren's spoken debrief talks the same report through,
so both build on the shared feedback blocks in app/feedback.py. Every prompt follows the
standard structure in app/prompting.py.
"""

from ..feedback import ENDED_EARLY, FEEDBACK_SHAPE, FEEDBACK_STYLE, JUDGING_CODE, JUDGING_FOLLOW_UPS, MENTOR_STANCE
from ..prompting import DATA, GUIDANCE, OUTPUT, PRINCIPLES, Section, build_prompt

REPORT_AREAS = [
    "problem_solving",
    "coding",
    "testing",
    "follow_up",
    "communication",
    "clarifying",
]

RATING_MAX = 5

# What each rating means, per area, so ratings (and so scores) are consistent between candidates.
SCORE_ANCHORS = """- problem_solving: 5 reached the optimal approach on their own and explained it fully; 4 optimal after one push or a level 1 hint; 3 optimal after a level 2 hint, or a correct but not optimal approach reasoned clearly; 2 needed a level 3 hint, or got only a brute force; 1 no working approach.
- coding: 5 correct, clear code that handles the cases; 4 correct after a small slip they found themselves; 3 correct only after the interviewer pointed at a problem, or one case unhandled; 2 a real bug remained in the final code; 1 the code does not implement their approach.
- testing: 5 traced their code accurately and found their own bugs; 4 traced accurately when asked; 3 traced with slips, or needed pointing to find a bug; 2 the trace did not follow the code; 1 no real trace.
- follow_up: 5 handled harder follow-ups with the full approach, complexity and reason; 4 handled follow-ups at the problem's level fully, harder ones partly; 3 handled the problem's level after several narrowing questions; 2 needed an easier angle or hints; 1 could not engage with them.
- communication: 5 thought aloud throughout and the interviewer always knew what they were doing and why; 4 clear with brief gaps; 3 understood after some follow-up questions; 2 the interviewer often had to ask again or misunderstood; 1 hard to follow most of the time.
- clarifying: 5 asked the questions that mattered before solving; 4 most of them; 3 a few, or later than ideal, with nothing important missed; 2 asked nothing and it cost them later; 1 misread the problem."""

REPORT_SECTIONS = (
    Section(PRINCIPLES, "How to give feedback", FEEDBACK_STYLE),
    Section(
        GUIDANCE,
        "Judging the code",
        JUDGING_CODE + "\nBefore writing about coding or testing, trace the final code by hand on the tricky inputs.",
    ),
    Section(GUIDANCE, "Follow-ups", JUDGING_FOLLOW_UPS),
    Section(
        GUIDANCE,
        "When the interview ended early",
        ENDED_EARLY
        + " Rate the areas it did not reach 0, not low. Keep the report short: the points they did show (often one "
        "or two), next steps only where they showed something to work on, and a summary that says plainly that it "
        "stopped early.",
    ),
    Section(
        GUIDANCE,
        "Ratings",
        "Rate each area from 1 to 5 against its anchors, or 0 if the interview never reached it. Hints lower the "
        "rating. The ratings are never shown to the candidate: the app combines them into their score out of 10, so "
        "rate each area from its own anchors alone, never from an overall impression, and never adjust one to reach "
        "a score you have in mind.\n" + SCORE_ANCHORS,
    ),
    Section(
        OUTPUT,
        "What to write, in this order (evidence before judgement)",
        """- code_finished: true if they said their code was finished before the interview ended, false if it ended before that.
- went_well: one to three things that went well, in time order.
- to_improve: one to three things to improve, most important first.
- ratings: one per area, with a one-line reason about this interview.
- score_driver: one sentence to the candidate: the one change that would raise their score most. Empty if code_finished is false.
- next_steps: one to three things to practise, most important first, each tied to a point above: a short title, why it matters in one sentence, and a drill.
- summary: two or three sentences on how the interview came across from the interviewer's chair, said to them the way you would say it to a colleague. No score and no verdict.
- intended_approach: the optimal approach in two or three plain sentences, with its complexity in words. It is shown to the candidate after the report.

Every point in went_well and to_improve has:
- evidence, written first: the exact words from the transcript with who said them ("Candidate: ..."), or the exact code line, that the point rests on. If you cannot find any, the point is not on the record: leave it out. It is never shown to the candidate.
- time: the mm:ss of the moment, for ordering only.
- when: the moment in a few words, without a time ("While tracing the second example").
- what: what happened, in one sentence.
- read: how it came across to you as the interviewer, short, first person.
- stronger (to_improve only): what a stronger answer would have sounded like.

Write to the candidate as "you", and as the interviewer as "I": honest, specific, warm but not flattering, every line short. Times (mm:ss) go only in the time field. Outside evidence, quote their words only when they appear exactly in the transcript; otherwise paraphrase without quotation marks.""",
    ),
    Section(
        DATA,
        "The record",
        """The interview arrives in tags:
- <problem>: the problem with the interviewer's preparation: reference solution, optimal complexity, acceptable approaches, tricky inputs, common mistakes, and the follow-up bank with checked answers. None of it was said aloud unless the transcript shows it.
- <interview_facts>: the language, the duration, the phase reached, the highest hint level given, and how it ended.
- <transcript>: everything said, with times; hints the interviewer gave are marked with their level.
- <interviewer_private_notes>: short observations noted during the interview, never said aloud.
- <code_history>: the code when they said it was finished, and every later change to its logic.
- <final_code>: the code at the end.""",
    ),
)

REPORT_SYSTEM_PROMPT = build_prompt(
    f"{MENTOR_STANCE}\n\nYou write their feedback report from the full record of the interview. {FEEDBACK_SHAPE} "
    "The app shows their score at the top; you write the rest.",
    *REPORT_SECTIONS,
)


def _point(stronger: bool) -> dict:
    fields = {
        "evidence": {
            "type": "string",
            "description": "First: the exact words (with who said them) or code line this point rests on. Never shown.",
        },
        "time": {"type": "string", "description": "mm:ss of the moment, for ordering only; never shown"},
        "when": {"type": "string", "description": "The moment in a few words, no time, sentence case, e.g. \"While tracing the second example\"."},
        "what": {"type": "string", "description": "What happened, one sentence."},
        "read": {"type": "string", "description": "How it came across to the interviewer, short, first person."},
    }
    if stronger:
        fields["stronger"] = {
            "type": "string",
            "description": "A stronger answer at their level, in their voice, at most two sentences.",
        }
    return {"type": "object", "properties": fields, "required": list(fields), "additionalProperties": False}


REPORT_SCHEMA = {
    "type": "object",
    "properties": {
        "code_finished": {
            "type": "boolean",
            "description": "Did they say their code was finished before the interview ended?",
        },
        "went_well": {
            "type": "array",
            "description": "One to three things that went well, in time order.",
            "items": _point(stronger=False),
        },
        "to_improve": {
            "type": "array",
            "description": "One to three things to improve, most important first.",
            "items": _point(stronger=True),
        },
        "ratings": {
            "type": "array",
            "description": "One entry per area; never shown, combined into the score.",
            "items": {
                "type": "object",
                "properties": {
                    "area": {"type": "string", "enum": REPORT_AREAS},
                    "score": {"type": "integer", "enum": list(range(RATING_MAX + 1))},
                    "reason": {"type": "string", "description": "One short sentence."},
                },
                "required": ["area", "score", "reason"],
                "additionalProperties": False,
            },
        },
        "score_driver": {
            "type": "string",
            "description": "One sentence: the one change that would raise their score most. Empty if the code was not finished.",
        },
        "next_steps": {
            "type": "array",
            "description": "One to three things to practise, most important first.",
            "items": {
                "type": "object",
                "properties": {
                    "title": {"type": "string", "description": "A few words, sentence case, no full stop."},
                    "why": {"type": "string", "description": "One sentence tied to a point above, no times."},
                    "drill": {"type": "string", "description": "One concrete, checkable exercise they can do on their own."},
                },
                "required": ["title", "why", "drill"],
                "additionalProperties": False,
            },
        },
        "summary": {"type": "string", "description": "Two or three sentences: how it came across from the interviewer's chair."},
        "intended_approach": {"type": "string", "description": "The optimal approach in two or three plain sentences."},
    },
    # Evidence first, judgement after: the ratings and the summary follow from the points.
    "required": ["code_finished", "went_well", "to_improve", "ratings", "score_driver", "next_steps", "summary", "intended_approach"],
    "additionalProperties": False,
}


# The report's fact check (report.fact_check): a second read of the report against the record.
FACT_CHECK_PROMPT = build_prompt(
    "You check an interview feedback report against the record of the interview before the candidate reads it. "
    "Another model wrote the report from the same record, and it sometimes misdescribes what happened.",
    Section(
        GUIDANCE,
        "What to check",
        """Check every statement in the report about what happened in the interview:
- who said, asked, suggested, chose or found what: the candidate or the interviewer;
- what the candidate actually claimed or did, and whether it was right;
- which question, follow-up or input it was on;
- what the interviewer did: asked, gave an input or a hint, accepted, pushed back, had to ask again;
- any count ("twice", "three follow-ups") or duration ("about a minute").
Each point carries evidence: the words or code it says it rests on. Use it to find the moment in the record; if the record does not show that evidence, the point is unsupported, so fix its what and read.
Check facts only, not opinions, ratings, wording or advice. Skip the stronger answers, the score driver, the drills and the intended approach: they are advice, not claims about what happened. The report speaks as the interviewer ("I") to the candidate ("you"). The interviewer's preparation in <problem> was never said aloud. Assessing the code by tracing it is the report's own work, not something said in the interview.""",
    ),
    Section(
        OUTPUT,
        "What to return",
        """For each statement the record contradicts or does not support, give:
- quote: the exact text from the report, copied character for character: the shortest span that holds the error, usually one sentence;
- problem: one line saying what the record shows instead;
- fixed: the text to put in its place: the same sentence made true, in the same voice and style, keeping everything that was right. If nothing true can be said in its place, a shorter sentence without the wrong part.
Only list a statement that is actually wrong: one the record contradicts, such as the wrong person, the wrong question, a claim the candidate did not make, or a wrong count. A statement that is roughly right, vague, or that you would only word differently is not wrong: leave it out. If your problem line would say it matches the record or needs no change, leave it out. Never put times or timestamps in the fixed text. If every statement is supported, return no fixes.""",
    ),
    Section(
        DATA,
        "Input",
        "The record of the interview, in the same tags the report's writer read (<problem>, <interview_facts>, "
        "<transcript>, <interviewer_private_notes>, <code_history>, <final_code>), then <report>: the report as JSON.",
    ),
)

FACT_CHECK_SCHEMA = {
    "type": "object",
    "properties": {
        "fixes": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "quote": {"type": "string"},
                    "problem": {"type": "string"},
                    "fixed": {"type": "string"},
                },
                "required": ["quote", "problem", "fixed"],
                "additionalProperties": False,
            },
        }
    },
    "required": ["fixes"],
    "additionalProperties": False,
}
