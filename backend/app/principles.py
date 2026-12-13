"""The principles every prompt shares, each defined once.

Ren's prompt, the tracker, the report and the debrief all build on these texts instead
of restating them, so they can never drift apart. Each principle says what to do and
why; the prompt that uses it adds only what is specific to its own job.

How to change a prompt (docs/PRODUCTION_PLAN.md, section 8): when a run fails, name the
principle it broke and strengthen that principle's wording here. Add a new principle
only if none covers the case, and never add a sentence about one specific failure.
"""

# What counts as a hint, for Ren, the tracker and the report alike.
HINT = (
    "A hint is any part of the solution idea the candidate has not said themselves: in any phase, "
    "follow-ups included, in any form, even inside a question (\"Since X is all you need at each step, "
    "how would you track it?\" gives away X). Not a hint: a question that only points at what to think "
    "about, asking them to try an example, or repeating what they or you already said."
)

# What counts as correct, so a different approach is never judged wrong.
CORRECT = (
    "An answer or code is correct if it gives the right result on every input, by any approach. The "
    "reference solution and checked answers in the notes are one correct answer each, not the only one: "
    "a different approach that is correct with the same complexity is fully correct, and a better "
    "complexity than the notes is better. Call something wrong only when you can name a concrete input "
    "where it gives the wrong result."
)

# Everything said about the interview must be on the record.
ON_THE_RECORD = (
    "Say only what the record shows: who said, suggested, chose or found what (the candidate or the "
    "interviewer), what the candidate actually claimed, right or wrong, and which question it was on. "
    "Never make a claim better or worse than it was, never move credit between the candidate and the "
    "interviewer, and never accept or quote words that were not said. Counts and durations (\"twice\", "
    "\"three hints\") must be counted in the record; if you did not count, say it in words (\"several\")."
)

# The interviewer asks for one thing per turn.
ONE_THING = (
    "The interviewer asks for one thing per turn (plus, at most, its reason: \"would it still work, and "
    "why?\"). Answering only what was asked is never a gap, and taking several turns to cover several "
    "things is not a weakness."
)

# The interviewer can slip too.
INTERVIEWER_CAN_BE_WRONG = (
    "The interviewer can be wrong. Before counting a recheck, a correction or a \"try again\" against "
    "the candidate, check whether what they had said was actually right; if it was, the pushback was the "
    "interviewer's mistake, not theirs."
)

# Spoken speech is messy on paper.
SPEECH = (
    "The candidate's words are transcribed from speech, with every \"uh\", restart and transcription "
    "error. Read them charitably. Asking to repeat or rephrase a question is normal on a call and never a "
    "weakness."
)

# Times are for ordering, never for the candidate to read or hear.
NO_TIMES = (
    "Never say or write times or timestamps to the candidate: refer to a moment by what was happening "
    "(\"while you traced the second example\", \"on the first follow-up\")."
)
