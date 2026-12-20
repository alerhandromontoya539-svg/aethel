from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from aethel.agent import AethelAgent
from aethel.speech import SpeechRecognizer, TextToSpeech, Transcription


@dataclass(slots=True)
class VoiceTurn:
    transcription: Transcription
    response: str
    audio_output: Path
    response_mode: str


class VoiceConversation:
    """File-based ASR → Aethel → TTS pipeline; no microphone or audio device is opened."""

    def __init__(self, agent: AethelAgent, recognizer: SpeechRecognizer, synthesizer: TextToSpeech) -> None:
        self.agent = agent
        self.recognizer = recognizer
        self.synthesizer = synthesizer

    def process_file(self, input_audio: Path, output_audio: Path, thread_id: str = "voice") -> VoiceTurn:
        transcription = self.recognizer.transcribe(input_audio)
        if not transcription.text.strip():
            raise ValueError("speech recognition returned empty text")
        result = self.agent.respond(transcription.text, thread_id)
        self.synthesizer.synthesize(result["text"], output_audio)
        return VoiceTurn(transcription, result["text"], output_audio, result["mode"])
