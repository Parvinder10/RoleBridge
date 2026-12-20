import hashlib
import tempfile
from dataclasses import dataclass
from pathlib import Path

from fastapi import UploadFile

from app.modules.resumes.validator import sanitize_display_filename

ALLOWED_AUDIO_EXTENSIONS = frozenset({"wav", "webm", "ogg", "mp3", "m4a"})
ALLOWED_AUDIO_MIMES = {
    "audio/wav": "wav",
    "audio/x-wav": "wav",
    "audio/wave": "wav",
    "audio/webm": "webm",
    "video/webm": "webm",
    "audio/ogg": "ogg",
    "application/ogg": "ogg",
    "audio/mpeg": "mp3",
    "audio/mp3": "mp3",
    "audio/mp4": "m4a",
    "audio/x-m4a": "m4a",
    "application/octet-stream": "",
}


class AudioValidationError(Exception):
    def __init__(self, code: str, message: str, status_code: int = 422) -> None:
        self.code = code
        self.message = message
        self.status_code = status_code
        super().__init__(message)


@dataclass(frozen=True)
class ValidatedAudioUpload:
    temp_path: Path
    original_filename: str
    detected_format: str
    file_size_bytes: int
    sha256_checksum: str


def _detect_audio_magic(header: bytes) -> str | None:
    if len(header) >= 12 and header[:4] == b"RIFF" and header[8:12] == b"WAVE":
        return "wav"
    if header.startswith(b"OggS"):
        return "ogg"
    if header.startswith(b"\x1a\x45\xdf\xa3"):
        return "webm"
    if header.startswith(b"ID3") or (
        len(header) >= 2 and header[0] == 0xFF and (header[1] & 0xE0) == 0xE0
    ):
        return "mp3"
    if len(header) >= 8 and header[4:8] == b"ftyp":
        return "m4a"
    return None


async def stream_and_validate_audio(
    upload: UploadFile,
    *,
    max_bytes: int,
) -> ValidatedAudioUpload:
    safe_name = sanitize_display_filename(upload.filename or "audio.wav")
    ext = Path(safe_name).suffix.lower().lstrip(".")
    if ext not in ALLOWED_AUDIO_EXTENSIONS:
        raise AudioValidationError(
            "UNSUPPORTED_AUDIO_FORMAT",
            "Only WAV, WebM, OGG, MP3, and M4A audio files are supported.",
            status_code=415,
        )

    declared_mime = (
        (upload.content_type or "application/octet-stream").split(";")[0].strip().lower()
    )
    if declared_mime not in ALLOWED_AUDIO_MIMES:
        raise AudioValidationError(
            "UNSUPPORTED_AUDIO_MIME",
            "Unsupported audio MIME type.",
            status_code=415,
        )

    hasher = hashlib.sha256()
    total_bytes = 0
    header = bytearray()

    tmp = tempfile.NamedTemporaryFile(delete=False, suffix=f".{ext}")
    tmp_path = Path(tmp.name)
    try:
        while True:
            chunk = await upload.read(65536)
            if not chunk:
                break
            total_bytes += len(chunk)
            if total_bytes > max_bytes:
                raise AudioValidationError(
                    "AUDIO_TOO_LARGE",
                    f"Audio file exceeds the {max_bytes} byte limit.",
                    status_code=413,
                )
            if len(header) < 32:
                header.extend(chunk[: 32 - len(header)])
            hasher.update(chunk)
            tmp.write(chunk)
        tmp.close()

        if total_bytes == 0:
            raise AudioValidationError("EMPTY_AUDIO_FILE", "Uploaded audio file is empty.", 422)

        detected = _detect_audio_magic(bytes(header))
        if detected is None or detected != ext:
            raise AudioValidationError(
                "INVALID_AUDIO_SIGNATURE",
                "Audio file contents do not match the declared audio format.",
                422,
            )

        return ValidatedAudioUpload(
            temp_path=tmp_path,
            original_filename=safe_name,
            detected_format=detected,
            file_size_bytes=total_bytes,
            sha256_checksum=hasher.hexdigest(),
        )
    except Exception:
        tmp.close()
        tmp_path.unlink(missing_ok=True)
        raise
