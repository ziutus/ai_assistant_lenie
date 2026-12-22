import json
import logging
import math
import os
import re
import time
from urllib.parse import urlparse, parse_qs, urlencode, urlunparse

import assemblyai as aai
from youtube_transcript_api import YouTubeTranscriptApi, TranscriptsDisabled, NoTranscriptFound

from library.config_loader import load_config

from sqlalchemy.orm import Session

from library.db.models import Document, TranscriptionLog
from library.models.stalker_document_status import StalkerDocumentStatus
from library.models.stalker_document_status_error import StalkerDocumentStatusError
from library.models.stalker_document_type import StalkerDocumentType
from library.stalker_youtube_file import StalkerYoutubeFile
from library.text_detect_language import compare_language, text_language_detect
from library.text_transcript import youtube_titles_split_with_chapters, youtube_titles_to_text
from library.transcript import transcript_price, get_assemblyai_price_per_minute
from library.youtube_oembed import fetch_channel_name

logger = logging.getLogger(__name__)

_CHAPTER_LINE_RE = re.compile(r'^(\d+:)?\d{1,2}:\d{2}\s+\S')


def parse_chapters_from_description(description: str) -> str | None:
    """Extract chapter timestamps from YouTube video description.

    Matches lines like '0:00 Intro', '1:49 Topic', '1:01:36 Title'.
    Returns newline-joined chapter lines, or None if fewer than 2 found.
    """
    if not description:
        return None
    lines = [line.strip() for line in description.splitlines() if _CHAPTER_LINE_RE.match(line.strip())]
    return '\n'.join(lines) if len(lines) >= 2 else None


def _captions_error_code(exc: Exception) -> str:
    # YouTube answers a flagged IP with a redirect to google.com/sorry; the exception class is
    # then a generic ConnectionError, so name the cause explicitly.
    return "GoogleSorryBlock" if "/sorry" in str(exc) else type(exc).__name__


def _record_captions_event(*, via_proxy: bool, started: float, success: bool, error_code: str | None = None) -> None:
    """One row in external_service_events per captions attempt (shown on /service-status).

    Lets the owner judge from real numbers whether the Webshare proxy is worth paying for.
    """
    from library.external_service_events import record_external_service_event

    record_external_service_event(
        service="youtube_captions", operation="via_webshare_proxy" if via_proxy else "direct",
        success=success, error_code=error_code, latency_ms=int((time.monotonic() - started) * 1000),
    )


def clean_youtube_url(url: str) -> str:
    """Remove extra query parameters from YouTube URL, keeping only 'v'."""
    parsed = urlparse(url)
    params = parse_qs(parsed.query)
    if 'v' in params:
        clean_query = urlencode({'v': params['v'][0]})
        return urlunparse(parsed._replace(query=clean_query))
    return url


def _store_transcript_text(doc, text):
    """Correct newly received captions/STT before any consumer reads the document."""
    from library.transcript_corrections import apply_transcript_corrections

    doc.text, _ = apply_transcript_corrections(text, author=doc.byline)
    if doc.text_md:
        doc.text_md, _ = apply_transcript_corrections(doc.text_md, author=doc.byline)


def process_youtube_url(
    session: Session,
    youtube_url: str,
    language: str | None = None,
    chapter_list: str | None = None,
    note: str | None = None,
    source: str = "own",
    force_reprocess: bool = False,
    cache_dir: str | None = None,
    ai_summary_needed: bool = False,
    llm_model: str | None = None,
    skip_captions: bool = False,
    webshare_api_key: str | None = None,
) -> "Document":
    """Process a YouTube URL: fetch metadata, download captions/transcription, store in DB.

    If the URL already exists in the database, the existing document is updated.
    If not, a new document is created.

    The caller owns the session lifecycle — this function commits per-document
    but never closes the session.

    Returns the Document ORM instance with all processed data.
    """

    t_start = time.time()

    # Clean URL — remove playlist, timestamp and other extra params
    youtube_url = clean_youtube_url(youtube_url)

    # Config from caller or config fallback
    if not cache_dir:
        cfg = load_config()
        cache_dir = os.path.join(cfg.get("CACHE_DIR") or "tmp", "youtube_to_text")

    if not os.path.exists(cache_dir):
        os.makedirs(cache_dir)

    # Load or create document in DB
    web_document = Document.get_by_url(session, youtube_url)

    if web_document is None:
        # New document — create via ORM
        logger.info(f"New YouTube URL, creating document: {youtube_url}")
        web_document = Document(url=youtube_url)
        web_document.set_document_type("youtube")
        web_document.set_discovery_source(session, source)
        if language:
            web_document.language = language
        if chapter_list:
            web_document.chapter_list = chapter_list
        if note:
            web_document.note = note
        session.add(web_document)
        session.commit()
    else:
        logger.info(f"Document already exists in DB with ID: {web_document.id}")

    if not force_reprocess and web_document.id and web_document.processing_status == StalkerDocumentStatus.EMBEDDING_EXIST.name:
        logger.info(f"Document {web_document.id} already has embeddings, skipping.")
        return web_document

    # Create YouTube file object
    t0 = time.time()
    youtube_file = StalkerYoutubeFile(
        youtube_url=web_document.url, media_type="video", cache_directory=cache_dir
    )
    logger.info(f"StalkerYoutubeFile init: {time.time() - t0:.2f}s")
    youtube_file.chapters_string = web_document.chapter_list

    if not youtube_file.valid:
        logger.error(youtube_file.error)
        return web_document

    # Fetch metadata if URL_ADDED and yt-dlp could extract it
    if web_document.processing_status == StalkerDocumentStatus.URL_ADDED.name and youtube_file.metadata_available:
        logger.info("Updating document metadata from YouTube")
        if not (web_document.title or "").strip():
            web_document.title = youtube_file.title
        # A feed may provide an explicit, user-reviewed channel → creator
        # mapping.  Keep it instead of replacing it with provider metadata.
        if not (web_document.byline or "").strip():
            web_document.byline = youtube_file.author
        web_document.url = youtube_file.url
        web_document.original_id = youtube_file.video_id
        web_document.text = youtube_file.text
        web_document.text_raw = youtube_file.text
        web_document.document_type = StalkerDocumentType.youtube.name
        web_document.document_length = youtube_file.length_seconds
        if youtube_file.description:
            web_document.video_description = youtube_file.description
            if not web_document.chapter_list:
                parsed_chapters = parse_chapters_from_description(youtube_file.description)
                if parsed_chapters:
                    web_document.chapter_list = parsed_chapters
                    logger.info(f"Auto-parsed {len(parsed_chapters.splitlines())} chapters from description")
        session.commit()

    # A document that skipped the metadata step above (feed import already gave it a
    # title, or yt-dlp had no metadata) still needs its channel: byline-scoped
    # transcript corrections and the monologue speaker both depend on it.
    if not (web_document.byline or "").strip():
        channel = fetch_channel_name(web_document.url)
        if channel:
            web_document.byline = channel
            session.commit()

    from library.source_channels import apply_channel_paywall

    apply_channel_paywall(session, web_document)
    logger.info(f"Video ID: {youtube_file.video_id}")

    # Set status to NEED_TRANSCRIPTION
    logger.info("Setting status NEED_TRANSCRIPTION")
    web_document.processing_status = StalkerDocumentStatus.NEED_TRANSCRIPTION.name
    session.commit()

    # Default language
    if not web_document.language:
        default_lang = os.getenv("YOUTUBE_DEFAULT_LANGUAGE")
        logger.info(f"Setting language to '{default_lang}' as default for YouTube documents")
        web_document.language = default_lang

    # Try YouTube captions first
    if web_document.processing_status == StalkerDocumentStatus.NEED_TRANSCRIPTION.name and skip_captions:
        logger.info("Skipping YouTube captions (skip_captions=True, likely IP blocked)")
        web_document.processing_status = StalkerDocumentStatus.TEMPORARY_ERROR.name
        web_document.processing_error_code = StalkerDocumentStatusError.CAPTIONS_FETCH_ERROR.name
        session.commit()
        return web_document

    if web_document.processing_status == StalkerDocumentStatus.NEED_TRANSCRIPTION.name:
        t0 = time.time()
        logger.info("Trying to use captions from YouTube")
        captions_saved = False
        fetch_started, via_proxy, fetch_recorded = time.monotonic(), False, False
        try:
            yt_language = web_document.language
            if yt_language == 'pl-PL':
                yt_language = 'pl'

            if webshare_api_key:
                from youtube_transcript_api.proxies import WebshareProxyConfig
                from library.webshare_ip_auth import get_proxy_credentials
                creds = get_proxy_credentials(webshare_api_key)
                if creds:
                    proxy_config = WebshareProxyConfig(
                        proxy_username=creds[0],
                        proxy_password=creds[1],
                    )
                    ytt_api = YouTubeTranscriptApi(proxy_config=proxy_config)
                    via_proxy = True
                    logger.info("Using Webshare rotating residential proxy")
                else:
                    ytt_api = YouTubeTranscriptApi()
                    logger.warning("Webshare credentials unavailable — proceeding without proxy")
            else:
                ytt_api = YouTubeTranscriptApi()
            transcript_list = ytt_api.list(youtube_file.video_id)
            available_languages = [trans.language_code for trans in transcript_list]

            if yt_language not in available_languages:
                logger.warning(f"Language '{yt_language}' not found. Trying default language 'en' (English).")
                yt_language = 'en'

            srt = ytt_api.fetch(youtube_file.video_id, languages=[yt_language])
            _record_captions_event(via_proxy=via_proxy, started=fetch_started, success=True)
            fetch_recorded = True
            transcript_data = srt.to_raw_data()
            transcript_text = json.dumps(transcript_data)
            logger.info(f"Successfully retrieved transcript in language: {yt_language}")

            # Captions fetch succeeded — clear any stale error from a previous failed
            # attempt (e.g. CAPTIONS_FETCH_ERROR from a retry). See ADR-010 state-error
            # convention: processing_error_code must be reset on every successful transition,
            # not just left for the next terminal error to overwrite.
            web_document.processing_error_code = StalkerDocumentStatusError.NONE.name

            if transcript_text:
                logger.info("Checking if transcript language matches expected language")
                string_to_check = youtube_titles_to_text(transcript_text)
                language_detected = text_language_detect(string_to_check[0:600])
                logger.info(f"Detected language: {language_detected}")

                if not compare_language(language_detected, web_document.language):
                    logger.info(
                        f"Language detected >{language_detected}< differs from expected >{web_document.language}<, "
                        f"captions language mismatch"
                    )
                    _store_transcript_text(web_document, youtube_titles_to_text(transcript_text))
                    web_document.text_raw = transcript_text
                    web_document.language = language_detected
                    web_document.processing_status = StalkerDocumentStatus.ERROR.name
                    web_document.processing_error_code = StalkerDocumentStatusError.CAPTIONS_LANGUAGE_MISMATCH.name
                    session.commit()
                    return web_document
                else:
                    if transcript_text and web_document.chapter_list:
                        string_all = youtube_titles_split_with_chapters(
                            transcript_text, web_document.chapter_list
                        )
                        _store_transcript_text(web_document, string_all)
                        web_document.processing_status = StalkerDocumentStatus.NEED_MANUAL_REVIEW.name
                        session.commit()
                    elif transcript_text:
                        _store_transcript_text(web_document, youtube_titles_to_text(transcript_text))
                        web_document.processing_status = StalkerDocumentStatus.NEED_MANUAL_REVIEW.name
                        session.commit()

                # Store raw JSON (with start/duration timestamps) in text_raw.
                # text holds human-readable plain text; text_raw holds structured data
                # for tools that need per-segment timestamps (e.g. youtube_batch_analyze.py).
                web_document.text_raw = transcript_text
                session.commit()
                captions_saved = bool(transcript_data) and bool(string_to_check.strip())

        except (TranscriptsDisabled, NoTranscriptFound) as e:
            # Permanent: no captions, or none in the document language or English (e.g. only
            # Korean). Not a TEMPORARY_ERROR, which the caption loop would retry forever; the
            # NEED_TRANSCRIPTION branch below ends in NO_CAPTIONS_AVAILABLE unless paid
            # transcription was authorized.
            logger.info(f"The video at {web_document.url} has no usable captions ({type(e).__name__}).")
            # YouTube answered, so the proxy did its job: a success, with the reason noted.
            _record_captions_event(via_proxy=via_proxy, started=fetch_started, success=True,
                                   error_code=type(e).__name__)
            fetch_recorded = True
            web_document.youtube_captions = False
            session.commit()

        except Exception as e:
            logger.error(f"An unexpected error occurred while fetching captions: {e}")
            if not fetch_recorded:  # a later step (language check, DB) failing is not a proxy failure
                _record_captions_event(via_proxy=via_proxy, started=fetch_started, success=False,
                                       error_code=_captions_error_code(e))
            session.rollback()
            web_document.processing_status = StalkerDocumentStatus.TEMPORARY_ERROR.name
            web_document.processing_error_code = StalkerDocumentStatusError.CAPTIONS_FETCH_ERROR.name
            session.commit()
            return web_document

        # Captions are committed before this independent, fail-soft transaction.
        if captions_saved and web_document.processing_status == StalkerDocumentStatus.NEED_MANUAL_REVIEW.name:
            try:
                from library.document_countries import detect_channel_countries

                detect_channel_countries(session, web_document)
            except Exception:
                session.rollback()
                logger.exception("Channel country detection failed; saved captions are preserved")
            try:
                from library.channel_auto_analysis import enqueue_channel_auto_analysis

                enqueue_channel_auto_analysis(session, web_document)
            except Exception:
                session.rollback()
                logger.exception("Queueing the channel's automatic analysis failed; saved captions are preserved")

        logger.info(f"YouTube captions step: {time.time() - t0:.2f}s")

    # If still NEED_TRANSCRIPTION — check if paid transcription is authorized
    t0 = time.time()
    if web_document.processing_status == StalkerDocumentStatus.NEED_TRANSCRIPTION.name:
        if not web_document.transcript_needed:
            logger.info("YouTube captions not available and transcript_needed=False — skipping paid transcription")
            web_document.processing_status = StalkerDocumentStatus.ERROR.name
            web_document.processing_error_code = StalkerDocumentStatusError.NO_CAPTIONS_AVAILABLE.name
            session.commit()
            return web_document

        logger.info(f"Status: {web_document.processing_status}")
        logger.info(f"Title: {web_document.title}")
        logger.info(f"Description: {youtube_file.description}")
        logger.info(f"Length: {youtube_file.length_minutes} min ({youtube_file.length_seconds} seconds)")

        logger.info("Transcription cost estimates:")
        for provider, price in transcript_price(youtube_file.length_seconds).items():
            logger.info(f"{provider}: {price}$")

        if web_document.transcript_job_id:
            logger.info(f"Transcription job >{web_document.transcript_job_id}< exists, skipping download...")
        else:
            logger.info(f"Checking if local copy exists ({youtube_file.path})...")
            if os.path.exists(youtube_file.path):
                logger.info("Local copy exists, not downloading")
            else:
                logger.info("No local copy, starting download...")
                youtube_file.download_video()
                logger.info("[DONE]")

        # AssemblyAI is the sole transcription provider (ADR-011)
        logger.info("Using >assemblyai< as transcript source")
        aai.settings.api_key = os.getenv("ASSEMBLYAI")

        config = aai.TranscriptionConfig(language_code=web_document.language)

        if not web_document.transcript_job_id:
            transcriber = aai.Transcriber(config=config)
            logger.info("Making transcription...")
            transcript = transcriber.transcribe(youtube_file.path)
            web_document.transcript_job_id = transcript.id
            logger.info(f"[DONE] Transcript job ID: >{transcript.id}<")
            web_document.processing_status = StalkerDocumentStatus.TRANSCRIPTION_IN_PROGRESS.name
            session.commit()

        transcript = aai.Transcript.get_by_id(web_document.transcript_job_id)
        if transcript.status == aai.TranscriptStatus.error:
            error_msg = transcript.error or ""
            logger.error(f"Transcription failed: {error_msg}")
            web_document.processing_status = StalkerDocumentStatus.ERROR.name
            if "insufficient" in error_msg.lower() or "funds" in error_msg.lower():
                web_document.processing_error_code = StalkerDocumentStatusError.TRANSCRIPTION_INSUFFICIENT_FUNDS.name
                logger.warning("AssemblyAI: insufficient funds — check balance")
            else:
                web_document.processing_error_code = StalkerDocumentStatusError.TRANSCRIPTION_ERROR.name
            session.commit()
        elif transcript.status == "completed":
            text_raw = ""
            for paragraph in transcript.get_paragraphs():
                if paragraph.text and len(paragraph.text) > 0:
                    text_raw += paragraph.text + "\n\n"

            logger.debug(text_raw)
            web_document.text_raw = transcript.text
            _store_transcript_text(web_document, text_raw)
            web_document.processing_status = StalkerDocumentStatus.TRANSCRIPTION_DONE.name
            # Transcription succeeded — clear any stale error from an earlier failed
            # captions/transcription attempt (see ADR-010 state-error convention).
            web_document.processing_error_code = StalkerDocumentStatusError.NONE.name

            # Log transcription usage
            audio_duration = getattr(transcript, 'audio_duration', None) or 0
            speech_model_used = getattr(transcript, 'speech_model_used', None)
            cost = math.ceil(audio_duration / 60) * get_assemblyai_price_per_minute(speech_model_used)
            log_entry = TranscriptionLog(
                document_id=web_document.id,
                provider="assemblyai",
                speech_model=speech_model_used,
                audio_duration_seconds=audio_duration,
                cost_usd=round(cost, 4),
                transcript_job_id=web_document.transcript_job_id,
            )
            session.add(log_entry)
            logger.info(
                f"Transcription logged: {audio_duration}s, model={speech_model_used}, cost=${cost:.4f}"
            )

            session.commit()
        else:
            logger.info(f"Transcription status: {transcript.status}")

        logger.info(f"External transcription step: {time.time() - t0:.2f}s")

    logger.info(f"Total process_youtube_url: {time.time() - t_start:.2f}s")
    return web_document
