"""LandingAI ADE document extraction (the single place that talks to LandingAI)."""
import asyncio
import logging
import os
from typing import Optional

import requests

logger = logging.getLogger(__name__)

URL = "https://api.va.landing.ai/v1/ade/parse"
MODEL = "dpt-2-latest"
CONNECT_TIMEOUT_S = 5
READ_TIMEOUT_S = 60
TOTAL_TIMEOUT_S = 75

# content type -> (magic bytes, file extension). Detected from the bytes, never
# from the client-supplied filename or Content-Type header.
_SIGNATURES = {
    "application/pdf": (b"%PDF-", "pdf"),
    "image/png": (b"\x89PNG\r\n\x1a\n", "png"),
    "image/jpeg": (b"\xff\xd8\xff", "jpg"),
}


class ExtractionError(Exception):
    """Raised with a message that is safe to show to the client."""

    def __init__(self, message: str, status_code: int = 502):
        super().__init__(message)
        self.status_code = status_code


def detect_content_type(data: bytes) -> Optional[str]:
    for content_type, (magic, _) in _SIGNATURES.items():
        if data.startswith(magic):
            return content_type
    return None


def _extract_sync(data: bytes, content_type: str) -> dict:
    api_key = os.getenv("LANDING_AI_API_KEY")
    if not api_key:
        logger.error("LANDING_AI_API_KEY is not set")
        raise ExtractionError("Document extraction is not configured", 503)

    extension = _SIGNATURES[content_type][1]
    try:
        response = requests.post(
            URL,
            files={"document": (f"document.{extension}", data, content_type)},
            data={"model": MODEL},
            headers={"Authorization": f"Bearer {api_key}"},
            timeout=(CONNECT_TIMEOUT_S, READ_TIMEOUT_S),
        )
    except requests.RequestException:
        logger.exception("LandingAI request failed")
        raise ExtractionError("Document extraction service is unavailable", 502)

    if response.status_code != 200:
        logger.error("LandingAI returned %s: %.200s", response.status_code, response.text)
        if response.status_code in (400, 422):
            raise ExtractionError("The document could not be processed", 422)
        raise ExtractionError("Document extraction failed", 502)

    try:
        parsed = response.json()
    except ValueError:
        logger.error("LandingAI returned non-JSON body: %.200s", response.text)
        raise ExtractionError("Document extraction returned an invalid response", 502)
    if not isinstance(parsed, dict):
        raise ExtractionError("Document extraction returned an invalid response", 502)
    return parsed


async def extract_document(data: bytes) -> dict:
    """Validate the bytes are a supported document, then extract them via LandingAI.

    Runs the blocking HTTP call in a worker thread so the event loop stays free.
    """
    content_type = detect_content_type(data)
    if content_type is None:
        raise ExtractionError("Unsupported file type; upload a PDF, PNG or JPEG", 415)
    try:
        return await asyncio.wait_for(
            asyncio.to_thread(_extract_sync, data, content_type), TOTAL_TIMEOUT_S
        )
    except asyncio.TimeoutError:
        raise ExtractionError("Document extraction timed out", 504)
