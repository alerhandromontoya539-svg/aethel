from __future__ import annotations

import time
import wave
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol


@dataclass(slots=True)
class Transcription:
    text: str
    language: str
    language_probability: float
    latency_seconds: float
    model: str


class SpeechRecognizer(Protocol):
    def transcribe(self, audio_path: Path) -> Transcription: ...


class TextToSpeech(Protocol):
    def synthesize(self, text: str, output_path: Path) -> Path: ...


class FasterWhisperRecognizer:
    def __init__(
        self,
        model_path: Path,
        cpu_threads: int = 4,
        compute_type: str = "int8",
    ) -> None:
        if not model_path.exists():
            raise FileNotFoundError("local faster-whisper model directory was not found")
        try:
            from faster_whisper import WhisperModel
        except ImportError as exc:
            raise RuntimeError("Install the optional speech extra to enable ASR.") from exc
        self.model_path = model_path
        self.model = WhisperModel(
            str(model_path),
            device="cpu",
            compute_type=compute_type,
            cpu_threads=max(1, cpu_threads),
            local_files_only=True,
        )

    def transcribe(self, audio_path: Path) -> Transcription:
        if not audio_path.is_file():
            raise FileNotFoundError("audio input does not exist")
        started = time.perf_counter()
        segments, info = self.model.transcribe(
            str(audio_path),
            language="pt",
            task="transcribe",
            vad_filter=True,
            condition_on_previous_text=False,
        )
        text = " ".join(segment.text.strip() for segment in segments).strip()
        return Transcription(
            text=text,
            language=info.language,
            language_probability=float(info.language_probability),
            latency_seconds=time.perf_counter() - started,
            model=self.model_path.name,
        )


class PiperSynthesizer:
    def __init__(self, voice_model: Path) -> None:
        if not voice_model.is_file():
            raise FileNotFoundError("local Piper voice model was not found")
        try:
            from piper import PiperVoice
        except ImportError as exc:
            raise RuntimeError("Install the optional speech extra to enable TTS.") from exc
        self.voice_model = voice_model
        self.voice = PiperVoice.load(str(voice_model), use_cuda=False)

    def synthesize(self, text: str, output_path: Path) -> Path:
        if not text.strip():
            raise ValueError("text must not be empty")
        output_path.parent.mkdir(parents=True, exist_ok=True)
        with wave.open(str(output_path), "wb") as wav_file:
            self.voice.synthesize_wav(text, wav_file)
        return output_path
