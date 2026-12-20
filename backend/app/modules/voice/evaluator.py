import io
import re
import wave
from dataclasses import dataclass
from typing import Any, Protocol

PROHIBITED_VOICE_FIELDS = frozenset(
    {
        "emotion",
        "accent",
        "confidence",
        "honesty",
        "personality",
        "speaking_style",
        "prosody",
        "pitch",
        "tone",
        "appearance",
    }
)


@dataclass(frozen=True)
class TranscriptResult:
    stt_provider: str
    stt_model_version: str
    text: str
    segments: list[dict[str, Any]]


class STTProvider(Protocol):
    """Replaceable Speech-to-Text provider interface (e.g., faster-whisper in production)."""

    provider_name: str
    model_version: str

    def transcribe(
        self,
        audio_bytes: bytes,
        *,
        detected_format: str,
        transcript_hint: str | None = None,
    ) -> TranscriptResult: ...


class LocalBaselineSTTProvider:
    """Deterministic local STT baseline when no external/GPU Whisper model is configured."""

    provider_name = "rolebridge_local_stt"
    model_version = "1.0.0"

    def transcribe(
        self,
        audio_bytes: bytes,
        *,
        detected_format: str,
        transcript_hint: str | None = None,
    ) -> TranscriptResult:
        duration_sec = 5.0
        if detected_format == "wav":
            try:
                with wave.open(io.BytesIO(audio_bytes), "rb") as wav_file:
                    frames = wav_file.getnframes()
                    rate = wav_file.getframerate()
                    if rate > 0:
                        duration_sec = max(round(frames / float(rate), 2), 1.0)
            except Exception:
                duration_sec = 5.0

        text = (transcript_hint or "").strip()
        if not text:
            text = "[NO_LOCAL_SPEECH_MODEL_CONFIGURED] Please enter or correct transcript text."

        sentences = [s.strip() for s in re.split(r"(?<=[.!?])\s+", text) if s.strip()]
        if not sentences:
            sentences = [text]

        step = round(duration_sec / len(sentences), 2)
        segments: list[dict[str, Any]] = []
        cursor = 0.0
        for idx, sentence in enumerate(sentences):
            end = duration_sec if idx == len(sentences) - 1 else round(cursor + step, 2)
            segments.append({"start_sec": round(cursor, 2), "end_sec": end, "text": sentence})
            cursor = end

        return TranscriptResult(
            stt_provider=self.provider_name,
            stt_model_version=self.model_version,
            text=text,
            segments=segments,
        )


def get_stt_provider() -> STTProvider:
    return LocalBaselineSTTProvider()


def evaluate_content_rubric(
    *,
    transcript_text: str,
    segments: list[dict[str, Any]],
    rubric_criteria: list[dict[str, Any]],
) -> tuple[list[dict[str, Any]], int, int]:
    """Evaluate strictly job-related answer content against transparent rubric criteria."""
    lowered_text = transcript_text.lower()
    criterion_scores: list[dict[str, Any]] = []
    total_score = 0
    max_total_score = 0

    for item in rubric_criteria:
        criterion_name = str(item.get("criterion") or "Unnamed Criterion")
        if any(bad in criterion_name.lower() for bad in PROHIBITED_VOICE_FIELDS):
            raise ValueError(f"Prohibited voice rubric criterion rejected: {criterion_name}")

        expected_keywords = [
            str(k).strip() for k in (item.get("expected_keywords") or []) if str(k).strip()
        ]
        max_points = int(item.get("max_points") or 5)
        max_total_score += max_points

        matched = [
            kw
            for kw in expected_keywords
            if re.search(rf"\b{re.escape(kw.lower())}\b", lowered_text)
        ]

        if not expected_keywords:
            score = 0
        else:
            ratio = len(matched) / len(expected_keywords)
            score = round(ratio * max_points)

        evidence_quote: str | None = None
        start_sec: float | None = None
        end_sec: float | None = None

        if matched:
            for seg in segments:
                seg_text = str(seg.get("text") or "")
                seg_lower = seg_text.lower()
                if any(re.search(rf"\b{re.escape(kw.lower())}\b", seg_lower) for kw in matched):
                    evidence_quote = seg_text[:300]
                    start_sec = float(seg.get("start_sec") or 0.0)
                    end_sec = float(seg.get("end_sec") or 0.0)
                    break
            if evidence_quote is None and transcript_text.strip():
                evidence_quote = transcript_text.strip()[:300]
                start_sec = 0.0
                end_sec = float(segments[-1].get("end_sec") or 0.0) if segments else 0.0

        total_score += score
        criterion_scores.append(
            {
                "criterion": criterion_name,
                "score": score,
                "max_points": max_points,
                "matched_keywords": matched,
                "evidence_quote": evidence_quote,
                "start_sec": start_sec,
                "end_sec": end_sec,
            }
        )

    return criterion_scores, total_score, max_total_score
