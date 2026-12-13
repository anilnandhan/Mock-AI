"""The three services in Ren's pipeline: speech-to-text, the model (Ren), and her voice."""

import re

from pipecat.utils.text.base_text_aggregator import Aggregation, TextType
from pipecat.utils.text.simple_text_aggregator import SimpleTextAggregator, _LookaheadState

from .. import tts
from ..config import settings
from ..interview.reasoning import interviewer_model, ren_reasoning

def make_stt(keyterms: list[str]):
    if settings.stt_provider == "deepgram":
        from pipecat.services.deepgram.flux.stt import DeepgramFluxSTTService

        return DeepgramFluxSTTService(
            api_key=settings.deepgram_api_key,
            settings=DeepgramFluxSTTService.Settings(model="flux-general-en", keyterm=keyterms),
        )
    from pipecat.services.assemblyai.stt import AssemblyAISTTService

    return AssemblyAISTTService(
        api_key=settings.assemblyai_api_key,
        # AssemblyAI's own model decides when the candidate went quiet.
        vad_force_turn_endpoint=False,
        settings=AssemblyAISTTService.Settings(keyterms_prompt=keyterms),
    )


def llm_reasoning_settings(model: str, phase: str):
    from pipecat.services.anthropic.llm import AnthropicLLMService

    r = ren_reasoning(model, phase)
    if not r:
        return {}
    return {"thinking": AnthropicLLMService.ThinkingConfig(**r["thinking"]), "effort": r["effort"]}


def make_llm(system: str, phase: str):
    model = interviewer_model()
    from pipecat.services.anthropic.llm import AnthropicLLMService

    return AnthropicLLMService(
        api_key=settings.anthropic_api_key,
        settings=AnthropicLLMService.Settings(
            model=model,
            system_instruction=system,
            enable_prompt_caching=True,
            **llm_reasoning_settings(model, phase),
        ),
    )


# The first clause of a reply, once something follows it: "Right, you make one buy" -> "Right,"
# (at least 4 characters, so a stray "I," or "So," isn't a piece of its own).
FIRST_CLAUSE = re.compile(r"^([\s\S]{4,}?[,;:])\s+\S$")


class FirstClauseAggregator(SimpleTextAggregator):
    """Hands Ren's first clause to the voice as soon as it is written.

    Kokoro makes each piece of text in one go, so the wait before Ren starts talking
    grows with her first sentence (about 0.3 s for a short one, 1.5 s for a long one).
    Speaking the first clause on its own starts her voice sooner; the rest is made
    while it plays. After that, text is cut at sentence ends as usual.
    """

    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self._first_sent = False

    async def aggregate(self, text: str):
        if self._aggregation_type == TextType.TOKEN or self._first_sent:
            async for piece in super().aggregate(text):
                yield piece
            return
        for char in text:
            self._text += char
            result = await self._check_sentence_with_lookahead(char)
            if result:
                self._first_sent = True
                yield result
            elif not self._first_sent and (match := FIRST_CLAUSE.match(self._text)):
                self._first_sent = True
                self._text = self._text[match.end(1):].lstrip()
                self._lookahead_state = _LookaheadState.IDLE
                yield Aggregation(text=match.group(1).strip(), type=TextType.SENTENCE)

    async def flush(self):
        self._first_sent = False  # end of a reply: the next one starts fresh
        return await super().flush()

    async def handle_interruption(self):
        self._first_sent = False
        await super().handle_interruption()

    async def reset(self):
        self._first_sent = False
        await super().reset()


def make_tts():
    from pipecat.transcriptions.language import Language

    from .voice_timing import TimedKokoroTTSService as KokoroTTSService

    voice_settings = {"voice": settings.tts_voice, "speed": settings.tts_speed}
    if settings.tts_voice.startswith("b"):  # British voices
        voice_settings["language"] = Language.EN_GB
    service = KokoroTTSService(
        model_path=str(tts.model_path()),
        voices_path=str(tts.voices_path()),
        settings=KokoroTTSService.Settings(**voice_settings),
    )
    # Pipecat has no option for this yet, so swap in our aggregator (pipecat-ai==1.17.0).
    service._text_aggregator = FirstClauseAggregator(
        aggregation_type=TextType.SENTENCE, language=service._text_aggregator.language
    )
    return service
