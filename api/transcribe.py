"""
/api/transcribe.py
Receives raw audio blob from the browser, sends to Groq Whisper Large V3.
Handles multiple browser audio formats: webm (Chrome/Firefox), mp4 (Safari), ogg.
"""

from http.server import BaseHTTPRequestHandler
import json
import os
import tempfile
import cgi
import io
from groq import Groq

# Map browser MIME types to file extensions Whisper accepts
MIME_TO_EXT = {
    "audio/webm": ".webm",
    "audio/webm;codecs=opus": ".webm",
    "audio/mp4": ".mp4",
    "audio/mpeg": ".mp3",
    "audio/ogg": ".ogg",
    "audio/ogg;codecs=opus": ".ogg",
    "audio/wav": ".wav",
}


def get_extension(content_type: str) -> str:
    """Return file extension for the given MIME type, defaulting to .webm."""
    base = content_type.split(";")[0].strip().lower()
    return MIME_TO_EXT.get(base, ".webm")


def transcribe_audio(audio_bytes: bytes, api_key: str, mime_type: str = "audio/webm") -> str:
    client = Groq(api_key=api_key)
    ext = get_extension(mime_type)

    with tempfile.NamedTemporaryFile(suffix=ext, delete=False) as tmp:
        tmp.write(audio_bytes)
        tmp_path = tmp.name

    try:
        with open(tmp_path, "rb") as f:
            response = client.audio.transcriptions.create(
                model="whisper-large-v3",
                file=(f"audio{ext}", f, mime_type.split(";")[0]),
                response_format="text",
                language="en",  # explicit language = faster + more accurate
            )
        return response if isinstance(response, str) else response.text
    finally:
        os.unlink(tmp_path)


class handler(BaseHTTPRequestHandler):
    def do_POST(self):
        try:
            api_key = self.headers.get("X-Groq-Api-Key", "")
            if not api_key:
                self._respond(401, {"error": "Missing X-Groq-Api-Key header"})
                return

            content_type_header = self.headers.get("Content-Type", "")
            content_length = int(self.headers.get("Content-Length", 0))
            body = self.rfile.read(content_length)

            # Parse multipart form
            environ = {
                "REQUEST_METHOD": "POST",
                "CONTENT_TYPE": content_type_header,
                "CONTENT_LENGTH": str(content_length),
            }
            form = cgi.FieldStorage(
                fp=io.BytesIO(body),
                environ=environ,
                keep_blank_values=True,
            )

            if "audio" not in form:
                self._respond(400, {"error": "Missing 'audio' field in form data"})
                return

            audio_field = form["audio"]
            audio_bytes = audio_field.file.read()

            # Detect mime type from the file field or fall back to webm
            audio_mime = getattr(audio_field, "type", None) or "audio/webm"

            if len(audio_bytes) < 1000:
                self._respond(200, {"text": ""})  # too small — skip silently
                return

            text = transcribe_audio(audio_bytes, api_key, audio_mime)
            self._respond(200, {"text": text.strip()})

        except Exception as e:
            self._respond(500, {"error": str(e)})

    def _respond(self, status: int, data: dict):
        body = json.dumps(data).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Access-Control-Allow-Origin", "*")
        self.end_headers()
        self.wfile.write(body)

    def do_OPTIONS(self):
        self.send_response(200)
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type, X-Groq-Api-Key")
        self.end_headers()
