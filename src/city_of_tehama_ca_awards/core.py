import asyncio
import atexit
import concurrent.futures
import csv
import gc
import io
import json
import logging
import mimetypes
import os
import re
import uuid
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any, Optional
from urllib.parse import parse_qs, unquote, urljoin, urlparse

import httpx
import pandas as pd
import pymupdf
from bs4 import BeautifulSoup
from docx import Document
from leadpursuits_schema.awards.models import AwardDocumentPageInbox, AwardInbox
from leadpursuits_schema.database import engine
from pptx import Presentation
from sqlalchemy import insert
from sqlmodel import Session
from tenacity import retry

from .config import settings

_INITIALIZED = False
PROCESS_POOL = concurrent.futures.ProcessPoolExecutor(max_workers=4)
SOURCE = "city_of_tehama_ca_awards"


async def _ensure_startup():
    global _INITIALIZED
    if _INITIALIZED:
        return
    settings.setup_logging()
    atexit.register(logging.shutdown)
    _INITIALIZED = True
    logging.info("System initialized.")


# ──────────────────────────────────────────────
# Document processing — kept exactly as template
# ──────────────────────────────────────────────


def process_file_bytes(
    file_bytes: bytes,
    file_type: str,
    url: str,
    external_award_fk: str,
    internal_agency_fk: int,
    attachment_name: str,
    external_agency_fk: str | None = None,
) -> list[dict]:
    pages: list[dict] = []

    def build_page_record(page_num: int, text: str) -> dict:
        return {
            "external_award_fk": external_award_fk,
            "internal_agency_fk": internal_agency_fk,
            "external_agency_fk": external_agency_fk,
            "source": SOURCE,
            "url": url,
            "document_name": attachment_name,
            "page_number": page_num,
            "page_text": text,
        }

    try:
        if file_type in ["pdf"]:
            with pymupdf.open(stream=file_bytes, filetype=file_type) as doc:
                for page in doc:
                    page_text = page.get_text()
                    if not page_text:
                        text_page = page.get_textpage_ocr(flags=0, full=True)
                        page_text = text_page.extractText()
                    if page_text:
                        pages.append(build_page_record(int(page.number or 0) + 1, str(page_text)))

        elif file_type in ["xlsx", "xls"]:
            sheets_dict = pd.read_excel(io.BytesIO(file_bytes), sheet_name=None)
            for i, (sheet_name, df) in enumerate(sheets_dict.items()):
                df = df.dropna(how="all").dropna(axis=1, how="all")
                if not df.empty:
                    markdown_text = f"## SHEET: {sheet_name}\n\n" + df.to_markdown(index=False)
                    pages.append(build_page_record(i + 1, markdown_text))

        elif file_type == "docx":
            doc = Document(io.BytesIO(file_bytes))
            CHARS_PER_PAGE = 4000
            buffer_text, buffer_len, page_counter = [], 0, 1
            for para in doc.paragraphs:
                text = para.text.strip()
                if not text:
                    continue
                buffer_text.append(text)
                buffer_len += len(text)
                if buffer_len >= CHARS_PER_PAGE:
                    pages.append(build_page_record(page_counter, "\n\n".join(buffer_text)))
                    buffer_text, buffer_len = [], 0
                    page_counter += 1
            if buffer_text:
                pages.append(build_page_record(page_counter, "\n\n".join(buffer_text)))

        elif file_type == "pptx":
            prs = Presentation(io.BytesIO(file_bytes))
            for i, slide in enumerate(prs.slides):
                texts = []
                for shape in slide.shapes:
                    s: Any = shape
                    if s.has_text_frame and s.text_frame.text.strip():
                        texts.append(s.text_frame.text.strip())
                    if s.has_table:
                        texts.append("\n[TABLE DATA]")
                        for row in s.table.rows:
                            row_cells = [c.text_frame.text.strip() for c in row.cells if c.text_frame and c.text_frame.text.strip()]
                            if row_cells:
                                texts.append(" | ".join(row_cells))
                        texts.append("[END TABLE]\n")
                if texts:
                    pages.append(build_page_record(i + 1, "\n".join(texts)))

    except Exception as e:
        logging.exception(f"Error processing file for {url}: {e}")
    finally:
        del file_bytes
        gc.collect()

    return pages


async def extract_documents(client: httpx.AsyncClient, attachments: list[dict[str, Any]], award: AwardInbox) -> list[dict]:
    """Download attachments, parse them, save AwardDocumentPageInbox to BigQuery."""
    loop = asyncio.get_running_loop()
    semaphore = asyncio.Semaphore(4)
    all_pages: list[dict] = []

    async def process_attachment(attachment):
        url = attachment.get("url")
        if not url:
            return

        async with semaphore:
            try:
                async with client.stream("GET", url) as response:
                    response.raise_for_status()
                    file_bytes = await response.aread()

                parsed_url = urlparse(url)
                _, ext = os.path.splitext(parsed_url.path)
                if not ext:
                    content_type = attachment.get("fileExtension", "")
                    guessed = mimetypes.guess_extension(content_type)
                    ext = guessed if guessed else ""

                file_type = ext.lower().lstrip(".")
                if not file_type or file_type == "bin":
                    att_name = attachment.get("name", "")
                    if att_name and "." in att_name:
                        file_type = att_name.rsplit(".", 1)[-1].lower()
                    if not file_type or file_type == "bin":
                        file_type = "pdf"

                name = attachment.get("name", f"{award.external_award_fk}_document_{int(datetime.now().timestamp())}")

                pages_data = await loop.run_in_executor(
                    PROCESS_POOL,
                    process_file_bytes,
                    file_bytes,
                    file_type,
                    url,
                    award.external_award_fk,
                    award.internal_agency_fk,
                    name,
                    award.external_agency_fk,
                )
                del file_bytes

                if pages_data:
                    all_pages.extend(pages_data)
                    documents = [AwardDocumentPageInbox(**data) for data in pages_data]

                    def save_documents():
                        with Session(engine) as session:
                            session.exec(insert(AwardDocumentPageInbox).values([d.model_dump() for d in documents]))
                            session.commit()

                    await loop.run_in_executor(None, save_documents)

            except concurrent.futures.process.BrokenProcessPool:
                logging.critical(f"Worker process crashed on file: {url}")
            except Exception as e:
                logging.warning(f"Failed to process attachment {url}: {e}")

    if attachments:
        await asyncio.gather(*(process_attachment(att) for att in attachments))

    return all_pages


# ──────────────────────────────────────────────
# Tehama Agenda Crawler
# ──────────────────────────────────────────────

TARGET_SOURCES = [
    {
        "url": "https://cityoftehama.us/agendas",
        "base_url": "https://cityoftehama.us",
        "agency_name": "City of Tehama",
        "external_agency_fk": "",
    }
]


class TehamaAgendaCrawler:
    """Crawls cityoftehama.us for City of Tehama meeting agendas."""

    def __init__(self, source: dict, oldest_allowed: date, end_date: date):
        self.url = source["url"]
        self.base_url = source["base_url"]
        self.agency_name = source["agency_name"]
        self.external_agency_fk = source.get("external_agency_fk")
        self.internal_agency_fk = settings.INTERNAL_AGENCY_FK
        self.oldest_allowed = oldest_allowed
        self.end_date = end_date

    # ── Helpers ──

    def _clean_url(self, href: str) -> str:
        raw = (href or "").strip().strip('"').strip("'")
        if not raw or raw.startswith("#") or raw.lower().startswith(("javascript:", "mailto:", "tel:")):
            return ""
        if "docs.google.com/gview" in raw:
            try:
                vals = parse_qs(urlparse(raw).query).get("url", [])
                if vals:
                    raw = vals[0]
            except Exception:
                pass
        if raw.startswith("//"):
            raw = f"https:{raw}"
        try:
            raw = unquote(raw)
        except Exception:
            pass
        if not raw.startswith(("http://", "https://")):
            base = self.base_url if self.base_url.endswith("/") else f"{self.base_url}/"
            raw = urljoin(base, raw)
        try:
            return urlparse(raw)._replace(fragment="").geturl()
        except Exception:
            return raw

    def _parse_date(self, text: str) -> Optional[date]:
        """Parse date from the title attribute of agenda links.

        Handles various formats found on the Tehama site:
          - '3/10/2026', '12/09/2025' (M/D/YYYY or MM/DD/YYYY)
          - '8-12-2025', '3-11-2025' (M-D-YYYY)
          - '02-11-25', '1-14-25' (M-DD-YY or MM-DD-YY)
          - '2/27/2018 Special Meeting' (date with extra text)
        """
        t = (text or "").strip()
        if not t:
            return None

        # Remove any trailing text after the date (e.g., "2/27/2018 Special Meeting")
        t = re.split(r"\s+[A-Za-z]", t, maxsplit=1)[0].strip()

        # Try slash-separated formats: M/D/YYYY, MM/DD/YYYY
        for fmt in ("%m/%d/%Y", "%m/%d/%y"):
            try:
                return datetime.strptime(t, fmt).date()
            except ValueError:
                continue

        # Try dash-separated formats: M-D-YYYY, M-DD-YY
        for fmt in ("%m-%d-%Y", "%m-%d-%y"):
            try:
                return datetime.strptime(t, fmt).date()
            except ValueError:
                continue

        return None

    def _keep_date(self, d: Optional[date]) -> bool:
        return d is not None and self.oldest_allowed <= d <= self.end_date

    def _dedupe_attachments(self, attachments: list[dict]) -> list[dict]:
        seen, out = set(), []
        for item in attachments:
            u = self._clean_url(item.get("url") or "")
            if u and u not in seen:
                seen.add(u)
                out.append({"name": (item.get("name") or "").strip() or "Document", "url": u})
        return out

    def _make_award(self, row: dict) -> AwardInbox:
        meeting_date = row.get("meeting_date") or ""
        meeting_name = row.get("meeting_name") or "Meeting"
        meeting_type = row.get("meeting_type") or ""

        external_award_fk = str(uuid.uuid4())

        return AwardInbox(
            external_award_fk=external_award_fk,
            external_agency_fk=self.external_agency_fk,
            internal_agency_fk=self.internal_agency_fk,
            source=SOURCE,
            url=self.url,
            raw_data={
                "meeting_date": meeting_date,
                "meeting_name": meeting_name,
                "meeting_type": meeting_type,
                "agency_name": self.agency_name,
                "source_page": self.url,
                "attachments": self._dedupe_attachments(row.get("attachments") or []),
            },
        )

    def dump_to_csv(self, awards: list[AwardInbox], output_dir: str = "output"):
        """Debug helper — comment out the call when done."""
        out = Path(output_dir)
        out.mkdir(parents=True, exist_ok=True)

        with open(out / "awards_inbox.csv", "w", newline="") as f:
            w = csv.writer(f)
            w.writerow(["id", "external_award_fk", "external_agency_fk", "internal_agency_fk", "source", "url", "created_at", "raw_data"])
            for a in awards:
                w.writerow(
                    [
                        a.id,
                        a.external_award_fk,
                        a.external_agency_fk,
                        a.internal_agency_fk,
                        a.source,
                        a.url,
                        a.created_at,
                        json.dumps(a.raw_data),
                    ]
                )
        logging.info("Dumped %s awards to %s/awards_inbox.csv", len(awards), out)

    # ── Main scraping logic ──

    async def run(self, client: httpx.AsyncClient) -> list[AwardInbox]:
        logging.info("Crawling: %s", self.url)

        r = await client.get(self.url)
        r.raise_for_status()
        soup = BeautifulSoup(r.text, "html.parser")

        # All agenda documents are in <li class="document-item"> elements
        # Each has an <a> with href (PDF path) and title (date string)
        doc_items = soup.select("li.document-item")

        meetings: list[dict] = []
        for item in doc_items:
            link = item.select_one("a[href]")
            if not link:
                continue

            href = link.get("href", "")
            title = link.get("title", "")
            doc_url = self._clean_url(href)
            if not doc_url:
                continue

            # Parse date from the title attribute
            meeting_date = self._parse_date(title)
            if not self._keep_date(meeting_date):
                continue

            # Build a descriptive name from the title
            doc_name = f"Agenda {title}" if title else "Agenda"

            meetings.append(
                {
                    "meeting_date": meeting_date.isoformat(),
                    "meeting_name": "City Council Meeting",
                    "meeting_type": "City Council Meeting",
                    "attachments": [{"name": doc_name, "url": doc_url}],
                }
            )

        logging.info("Meetings found: %s", len(meetings))

        # Build awards, dedupe by FK
        by_fk: dict[str, dict] = {}
        for row in meetings:
            award = self._make_award(row)
            fk = award.external_award_fk
            atts = self._dedupe_attachments(row.get("attachments") or [])
            if fk not in by_fk:
                by_fk[fk] = {"award": award, "attachments": atts}
            else:
                known = {x["url"] for x in by_fk[fk]["attachments"]}
                for att in atts:
                    if att["url"] not in known:
                        by_fk[fk]["attachments"].append(att)

        items = list(by_fk.values())
        award_objects = [i["award"] for i in items]
        logging.info("Awards: %s | Attachments: %s", len(award_objects), sum(len(i["attachments"]) for i in items))

        # Save to BigQuery
        if award_objects:
            loop = asyncio.get_running_loop()

            def save():
                with Session(engine) as session:
                    session.exec(insert(AwardInbox).values([a.model_dump() for a in award_objects]))
                    session.commit()

            await loop.run_in_executor(None, save)
            logging.info("Saved %s awards to BigQuery.", len(award_objects))

        # Extract documents
        all_doc_pages: list[dict] = []
        for item in items:
            if item["attachments"]:
                pages = await extract_documents(client, item["attachments"], item["award"])
                all_doc_pages.extend(pages)

        # Debug CSV dump
        # self.dump_to_csv(award_objects)

        # if all_doc_pages:
        #     out = Path("output")
        #     out.mkdir(parents=True, exist_ok=True)
        #     with open(out / "document_pages_inbox.csv", "w", newline="") as f:
        #         w = csv.writer(f)
        #         w.writerow(["external_award_fk", "document_name", "page_number", "url", "page_text"])
        #         for p in all_doc_pages:
        #             w.writerow([p.get("external_award_fk"), p.get("document_name"), p.get("page_number"), p.get("url"), p.get("page_text", "")])
        #     logging.info("Dumped %s document pages to output/document_pages_inbox.csv", len(all_doc_pages))

        return award_objects


# ──────────────────────────────────────────────
# Entry point
# ──────────────────────────────────────────────


@retry(**settings.retry_config)
async def _crawl_task():
    logging.info("Crawler starting.")

    headers = {
        "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/122.0.0.0 Safari/537.36",
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    }

    async with httpx.AsyncClient(timeout=90.0, follow_redirects=True, headers=headers, verify=False) as client:
        target_dates = [(datetime.now() - timedelta(days=i)).date() for i in settings.BACK_DAYS]
        oldest_allowed = min(target_dates)
        end_date = date.today()
        logging.info("Date range: %s -> %s", oldest_allowed, end_date)

        try:
            for src in TARGET_SOURCES:
                crawler = TehamaAgendaCrawler(src, oldest_allowed, end_date)
                awards = await crawler.run(client)
                logging.info("Done. Awards: %s", len(awards))
        except Exception as e:
            logging.exception("Error during crawl attempt")
            raise e


async def run():
    await _ensure_startup()
    await _crawl_task()
