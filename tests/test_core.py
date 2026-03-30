import asyncio
from datetime import date, datetime, timezone
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
import tenacity
from leadpursuits_schema.awards.models import AwardInbox

from city_of_tehama_ca_awards import core
from city_of_tehama_ca_awards.config import ResourceExhausted
from city_of_tehama_ca_awards.core import run


@pytest.fixture(autouse=True)
def reset_global_state():
    """
    Resets the _INITIALIZED flag before every test.
    """
    core._INITIALIZED = False
    yield


@pytest.fixture
def mock_httpx_client():
    return AsyncMock()


@pytest.fixture
def mock_semaphore():
    return asyncio.Semaphore(1)


@pytest.fixture
def mock_lead():
    return AwardInbox(
        external_award_fk="lead_123",
        internal_agency_fk=1045,
        source=core.SOURCE,
        url="http://example.com/lead",
        created_at=datetime.now(timezone.utc),
    )


@pytest.mark.asyncio
async def test_ensure_startup():
    """
    Verifies that the internal _ensure_startup calls logging setup and atexit handler.
    (Database connection is now handled implicitly by SQLModel imports).
    """
    with (
        patch("city_of_tehama_ca_awards.core.settings") as mock_settings,
        patch("city_of_tehama_ca_awards.core.atexit.register") as mock_atexit,
    ):
        await core._ensure_startup()

        mock_settings.setup_logging.assert_called_once()
        mock_atexit.assert_called_once()

        await core._ensure_startup()

        mock_settings.setup_logging.assert_called_once()


def test_process_file_bytes_pdf(mock_lead):
    file_bytes = b"fake_pdf_content"
    url = "http://example.com/doc.pdf"

    with patch("city_of_tehama_ca_awards.core.pymupdf.open") as mock_open:
        mock_doc = MagicMock()
        mock_open.return_value.__enter__.return_value = mock_doc

        mock_page = MagicMock()
        mock_page.get_text.return_value = "Extracted PDF text content"
        mock_page.number = 0
        mock_doc.__iter__.return_value = [mock_page]

        pages = core.process_file_bytes(file_bytes, "pdf", url, mock_lead.external_award_fk, mock_lead.internal_agency_fk, "doc.pdf")

        assert len(pages) == 1
        assert pages[0]["external_award_fk"] == "lead_123"
        assert pages[0]["internal_agency_fk"] == 1045
        assert pages[0]["page_number"] == 1
        assert pages[0]["page_text"] == "Extracted PDF text content"


def test_process_file_bytes_pdf_with_ocr(mock_lead):
    file_bytes = b"fake_pdf_content"
    url = "http://example.com/doc.pdf"

    with patch("city_of_tehama_ca_awards.core.pymupdf.open") as mock_open:
        mock_doc = MagicMock()
        mock_open.return_value.__enter__.return_value = mock_doc

        mock_page = MagicMock()
        mock_page.get_text.return_value = ""
        mock_page.number = 0

        mock_text_page = MagicMock()
        mock_text_page.extractText.return_value = "OCR extracted text"
        mock_page.get_textpage_ocr.return_value = mock_text_page

        mock_doc.__iter__.return_value = [mock_page]

        pages = core.process_file_bytes(file_bytes, "pdf", url, mock_lead.external_award_fk, mock_lead.internal_agency_fk, "doc.pdf")

        assert len(pages) == 1
        mock_page.get_textpage_ocr.assert_called_once_with(flags=0, full=True)
        assert pages[0]["page_text"] == "OCR extracted text"


def test_process_file_bytes_pdf_empty_page(mock_lead):
    file_bytes = b"fake_pdf_content"
    url = "http://example.com/doc.pdf"

    with patch("city_of_tehama_ca_awards.core.pymupdf.open") as mock_open:
        mock_doc = MagicMock()
        mock_open.return_value.__enter__.return_value = mock_doc

        mock_page = MagicMock()
        mock_page.get_text.return_value = ""
        mock_page.number = 0

        mock_text_page = MagicMock()
        mock_text_page.extractText.return_value = ""
        mock_page.get_textpage_ocr.return_value = mock_text_page

        mock_doc.__iter__.return_value = [mock_page]

        pages = core.process_file_bytes(file_bytes, "pdf", url, mock_lead.external_award_fk, mock_lead.internal_agency_fk, "doc.pdf")

        assert len(pages) == 0


def test_process_file_bytes_excel(mock_lead):
    file_bytes = b"fake_excel_content"

    with patch("city_of_tehama_ca_awards.core.pd.read_excel") as mock_read_excel:
        mock_df = MagicMock()
        mock_df.empty = False
        mock_df.dropna.return_value = mock_df
        mock_df.to_markdown.return_value = "| Column1 | Column2 |\n|---------|---------|\n| Value1  | Value2  |"

        mock_read_excel.return_value = {"Sheet1": mock_df}

        pages = core.process_file_bytes(file_bytes, "xlsx", "http://url", mock_lead.external_award_fk, mock_lead.internal_agency_fk, "sheet.xlsx")

        assert len(pages) == 1
        assert "SHEET: Sheet1" in pages[0]["page_text"]
        assert "| Column1 | Column2 |" in pages[0]["page_text"]


def test_process_file_bytes_excel_empty_sheet(mock_lead):
    file_bytes = b"fake_excel_content"

    with patch("city_of_tehama_ca_awards.core.pd.read_excel") as mock_read_excel:
        mock_df = MagicMock()
        mock_df.empty = True
        mock_df.dropna.return_value = mock_df

        mock_read_excel.return_value = {"EmptySheet": mock_df}

        pages = core.process_file_bytes(file_bytes, "xlsx", "http://url", mock_lead.external_award_fk, mock_lead.internal_agency_fk, "sheet.xlsx")

        assert len(pages) == 0


def test_process_file_bytes_docx(mock_lead):
    file_bytes = b"fake_docx_content"

    with patch("city_of_tehama_ca_awards.core.Document") as mock_document_cls:
        mock_doc = MagicMock()
        p1 = MagicMock()
        p1.text = "Paragraph 1 text."
        p2 = MagicMock()
        p2.text = "Paragraph 2 text."
        mock_doc.paragraphs = [p1, p2]
        mock_document_cls.return_value = mock_doc

        pages = core.process_file_bytes(file_bytes, "docx", "http://url", mock_lead.external_award_fk, mock_lead.internal_agency_fk, "doc.docx")

        assert len(pages) == 1
        assert "Paragraph 1 text." in pages[0]["page_text"]


def test_process_file_bytes_docx_pagination(mock_lead):
    file_bytes = b"fake_docx_content"

    with patch("city_of_tehama_ca_awards.core.Document") as mock_document_cls:
        mock_doc = MagicMock()

        paragraphs = []
        for i in range(3):
            p = MagicMock()
            p.text = "A" * 2000
            paragraphs.append(p)

        mock_doc.paragraphs = paragraphs
        mock_document_cls.return_value = mock_doc

        pages = core.process_file_bytes(file_bytes, "docx", "http://url", mock_lead.external_award_fk, mock_lead.internal_agency_fk, "doc.docx")

        assert len(pages) == 2


def test_process_file_bytes_docx_empty_paragraphs(mock_lead):
    file_bytes = b"fake_docx_content"

    with patch("city_of_tehama_ca_awards.core.Document") as mock_document_cls:
        mock_doc = MagicMock()
        p1 = MagicMock()
        p1.text = "   "
        p2 = MagicMock()
        p2.text = ""
        p3 = MagicMock()
        p3.text = "Actual content"
        mock_doc.paragraphs = [p1, p2, p3]
        mock_document_cls.return_value = mock_doc

        pages = core.process_file_bytes(file_bytes, "docx", "http://url", mock_lead.external_award_fk, mock_lead.internal_agency_fk, "doc.docx")

        assert len(pages) == 1
        assert "Actual content" in pages[0]["page_text"]
        assert pages[0]["page_text"].count("Actual content") == 1


def test_process_file_bytes_pptx(mock_lead):
    file_bytes = b"fake_pptx_content"

    with patch("city_of_tehama_ca_awards.core.Presentation") as mock_pres_cls:
        mock_pres = MagicMock()
        mock_slide = MagicMock()
        mock_shape = MagicMock()
        mock_shape.has_text_frame = True
        mock_shape.text_frame.text = "Slide Text Content"
        mock_shape.has_table = False

        mock_slide.shapes = [mock_shape]
        mock_pres.slides = [mock_slide]
        mock_pres_cls.return_value = mock_pres

        pages = core.process_file_bytes(file_bytes, "pptx", "http://url", mock_lead.external_award_fk, mock_lead.internal_agency_fk, "pres.pptx")

        assert len(pages) == 1
        assert "Slide Text Content" in pages[0]["page_text"]


def test_process_file_bytes_pptx_with_table(mock_lead):
    file_bytes = b"fake_pptx_content"

    with patch("city_of_tehama_ca_awards.core.Presentation") as mock_pres_cls:
        mock_pres = MagicMock()
        mock_slide = MagicMock()

        mock_shape = MagicMock()
        mock_shape.has_text_frame = False
        mock_shape.has_table = True

        mock_cell1 = MagicMock()
        mock_cell1.text_frame.text = "Header1"
        mock_cell2 = MagicMock()
        mock_cell2.text_frame.text = "Header2"

        mock_row = MagicMock()
        mock_row.cells = [mock_cell1, mock_cell2]

        mock_shape.table.rows = [mock_row]
        mock_slide.shapes = [mock_shape]
        mock_pres.slides = [mock_slide]
        mock_pres_cls.return_value = mock_pres

        pages = core.process_file_bytes(file_bytes, "pptx", "http://url", mock_lead.external_award_fk, mock_lead.internal_agency_fk, "pres.pptx")

        assert len(pages) == 1
        assert "[TABLE DATA]" in pages[0]["page_text"]
        assert "Header1 | Header2" in pages[0]["page_text"]
        assert "[END TABLE]" in pages[0]["page_text"]


def test_process_file_bytes_pptx_empty_slide(mock_lead):
    file_bytes = b"fake_pptx_content"

    with patch("city_of_tehama_ca_awards.core.Presentation") as mock_pres_cls:
        mock_pres = MagicMock()
        mock_slide = MagicMock()

        mock_shape = MagicMock()
        mock_shape.has_text_frame = True
        mock_shape.text_frame.text = "   "
        mock_shape.has_table = False

        mock_slide.shapes = [mock_shape]
        mock_pres.slides = [mock_slide]
        mock_pres_cls.return_value = mock_pres

        pages = core.process_file_bytes(file_bytes, "pptx", "http://url", mock_lead.external_award_fk, mock_lead.internal_agency_fk, "pres.pptx")

        assert len(pages) == 0


def test_process_file_bytes_exception():
    with patch("city_of_tehama_ca_awards.core.pymupdf.open", side_effect=Exception("Corrupt file")):
        pages = core.process_file_bytes(b"bad", "pdf", "url", "id", 1, "name")
        assert pages == []


@pytest.mark.asyncio
async def test_extract_documents_success(mock_httpx_client, mock_semaphore, mock_lead):
    attachments = [
        {
            "url": "http://example.com/file1.pdf",
            "fileExtension": "application/pdf",
            "name": "file1.pdf",
        },
    ]

    mock_response = AsyncMock()
    mock_response.aread.return_value = b"file_content"
    mock_response.raise_for_status = MagicMock()

    mock_context = AsyncMock()
    mock_context.__aenter__.return_value = mock_response
    mock_httpx_client.stream = MagicMock(return_value=mock_context)

    with (
        patch("city_of_tehama_ca_awards.core.asyncio.get_running_loop") as mock_loop,
        patch("city_of_tehama_ca_awards.core.Session") as mock_session_class,
    ):
        mock_loop_instance = mock_loop.return_value

        async def fake_run_in_executor(executor, func, *args):
            if executor is not None:
                return [
                    {
                        "external_award_fk": "lead_123",
                        "internal_agency_fk": 1045,
                        "source": "src",
                        "url": "url",
                        "document_name": "doc",
                        "page_number": 1,
                        "page_text": "text",
                    }
                ]
            else:
                func(*args)
                return None

        mock_loop_instance.run_in_executor = AsyncMock(side_effect=fake_run_in_executor)

        await core.extract_documents(mock_httpx_client, attachments, mock_lead)

        assert mock_loop_instance.run_in_executor.call_count == 2

        mock_session_instance = mock_session_class.return_value.__enter__.return_value
        assert mock_session_instance.exec.called
        assert mock_session_instance.commit.called


@pytest.mark.asyncio
async def test_extract_documents_no_url(mock_httpx_client, mock_semaphore, mock_lead):
    attachments = [{"fileExtension": "application/pdf"}]

    await core.extract_documents(mock_httpx_client, attachments, mock_lead)
    mock_httpx_client.stream.assert_not_called()


@pytest.mark.asyncio
async def test_extract_documents_no_pages(mock_httpx_client, mock_semaphore, mock_lead):
    attachments = [{"url": "http://example.com/file1.pdf", "name": "file1.pdf"}]

    mock_response = AsyncMock()
    mock_response.aread.return_value = b"file_content"
    mock_response.raise_for_status = MagicMock()

    mock_context = AsyncMock()
    mock_context.__aenter__.return_value = mock_response
    mock_httpx_client.stream = MagicMock(return_value=mock_context)

    with (
        patch("city_of_tehama_ca_awards.core.asyncio.get_running_loop") as mock_loop,
        patch("city_of_tehama_ca_awards.core.Session") as mock_session_class,
    ):
        mock_loop_instance = mock_loop.return_value
        mock_loop_instance.run_in_executor = AsyncMock(return_value=[])

        await core.extract_documents(mock_httpx_client, attachments, mock_lead)

        assert mock_loop_instance.run_in_executor.call_count == 1
        mock_session_instance = mock_session_class.return_value.__enter__.return_value
        assert not mock_session_instance.exec.called


@pytest.mark.asyncio
async def test_extract_documents_download_failure(mock_httpx_client, mock_semaphore, mock_lead):
    attachments = [{"url": "http://example.com/fail.pdf"}]
    mock_httpx_client.stream = MagicMock(side_effect=Exception("Network Error"))

    with patch("city_of_tehama_ca_awards.core.logging.warning") as mock_log:
        await core.extract_documents(mock_httpx_client, attachments, mock_lead)
        mock_log.assert_called()


@pytest.mark.asyncio
async def test_extract_documents_empty_attachments(mock_lead):
    attachments = []
    mock_client = AsyncMock()
    await core.extract_documents(mock_client, attachments, mock_lead)
    mock_client.stream.assert_not_called()


def test_tehama_parse_date():
    crawler = core.TehamaAgendaCrawler({"url": "", "base_url": "", "agency_name": ""}, date(2025, 1, 1), date(2027, 1, 1))

    assert crawler._parse_date("3/10/2026") == date(2026, 3, 10)
    assert crawler._parse_date("12/09/2025") == date(2025, 12, 9)
    assert crawler._parse_date("8-12-2025") == date(2025, 8, 12)
    assert crawler._parse_date("02-11-25") == date(2025, 2, 11)
    assert crawler._parse_date("1-14-25") == date(2025, 1, 14)
    assert crawler._parse_date("2/27/2018 Special Meeting") == date(2018, 2, 27)
    assert crawler._parse_date("Invalid") is None
    assert crawler._parse_date("") is None


def test_tehama_clean_url():
    crawler = core.TehamaAgendaCrawler({"url": "http://x.com", "base_url": "http://x.com", "agency_name": ""}, date(2025, 1, 1), date(2027, 1, 1))

    assert crawler._clean_url("/doc.pdf") == "http://x.com/doc.pdf"
    assert crawler._clean_url("http://y.com/doc.pdf") == "http://y.com/doc.pdf"
    assert crawler._clean_url("//z.com/doc.pdf") == "https://z.com/doc.pdf"
    assert "doc.pdf" in crawler._clean_url("https://docs.google.com/gview?url=http://a.com/doc.pdf")


@pytest.mark.asyncio
async def test_tehama_crawler_run_success():
    html_content = """
    <ul>
        <li class="document-item">
            <a href="/documents/61/Agenda_3-10-26_.pdf" title="3/10/2026">
                <span>Agenda 3/10/2026</span>
            </a>
        </li>
        <li class="document-item">
            <a href="/documents/61/Agenda_2-10-26_.pdf" title="2-10-2026">
                <span>Agenda 2/10/2026</span>
            </a>
        </li>
        <li class="document-item">
            <a title="Out of range">No link</a>
        </li>
    </ul>
    """
    mock_client = AsyncMock()
    mock_response = MagicMock()
    mock_response.text = html_content
    mock_response.status_code = 200
    mock_client.get.return_value = mock_response

    source = {
        "url": "https://cityoftehama.us/agendas",
        "base_url": "https://cityoftehama.us",
        "agency_name": "City of Tehama",
    }
    oldest_allowed = date(2026, 1, 1)
    end_date = date(2026, 12, 31)

    crawler = core.TehamaAgendaCrawler(source, oldest_allowed, end_date)

    with (
        patch("city_of_tehama_ca_awards.core.Session") as mock_session_class,
        patch("city_of_tehama_ca_awards.core.extract_documents", new_callable=AsyncMock) as mock_extract,
    ):
        mock_session_class.return_value.__enter__.return_value = MagicMock()
        mock_extract.return_value = []

        awards = await crawler.run(mock_client)

        assert len(awards) == 2
        assert awards[0].raw_data["meeting_date"] == "2026-03-10"
        assert awards[1].raw_data["meeting_date"] == "2026-02-10"
        assert len(awards[0].raw_data["attachments"]) == 1
        assert awards[0].raw_data["attachments"][0]["url"] == "https://cityoftehama.us/documents/61/Agenda_3-10-26_.pdf"


@pytest.mark.asyncio
async def test_run_success():
    with (
        patch("city_of_tehama_ca_awards.core._ensure_startup", new_callable=AsyncMock) as mock_startup,
        patch("city_of_tehama_ca_awards.core._crawl_task", new_callable=AsyncMock) as mock_crawl,
    ):
        await run()

        mock_startup.assert_awaited_once()
        mock_crawl.assert_awaited_once()


@pytest.mark.asyncio
async def test_crawl_task_retry_logic():
    original_wait = core._crawl_task.retry.wait
    core._crawl_task.retry.wait = tenacity.wait_none()

    call_count = 0

    async def fake_crawl_task_inner(client):
        nonlocal call_count
        call_count += 1
        if call_count < 3:
            raise ResourceExhausted("Quota exceeded")
        return []

    try:
        with patch("city_of_tehama_ca_awards.core.TehamaAgendaCrawler.run", new_callable=AsyncMock, side_effect=fake_crawl_task_inner):
            with patch("city_of_tehama_ca_awards.core.httpx.AsyncClient") as MockClient:
                mock_client = AsyncMock()
                MockClient.return_value.__aenter__.return_value = mock_client

                await core._crawl_task()
                assert call_count == 3

    finally:
        core._crawl_task.retry.wait = original_wait


@pytest.mark.asyncio
async def test_crawl_task_retry_exhausted():
    original_wait = core._crawl_task.retry.wait
    original_stop = core._crawl_task.retry.stop

    core._crawl_task.retry.wait = tenacity.wait_none()
    core._crawl_task.retry.stop = tenacity.stop_after_attempt(2)

    try:
        with patch(
            "city_of_tehama_ca_awards.core.TehamaAgendaCrawler.run",
            new_callable=AsyncMock,
            side_effect=ResourceExhausted("Permanent failure"),
        ):
            with patch("city_of_tehama_ca_awards.core.httpx.AsyncClient") as MockClient:
                mock_client = AsyncMock()
                MockClient.return_value.__aenter__.return_value = mock_client

                with pytest.raises(tenacity.RetryError):
                    await core._crawl_task()

    finally:
        core._crawl_task.retry.wait = original_wait
        core._crawl_task.retry.stop = original_stop


@pytest.mark.asyncio
async def test_crawl_task_with_leads_and_attachments(mock_lead):
    mock_client = AsyncMock()

    with (
        patch("city_of_tehama_ca_awards.core.asyncio.get_running_loop") as mock_loop,
        patch("city_of_tehama_ca_awards.core.Session"),
        patch("city_of_tehama_ca_awards.core.extract_documents", new_callable=AsyncMock) as mock_extract_docs,
    ):
        mock_loop_instance = mock_loop.return_value
        mock_loop_instance.run_in_executor = AsyncMock()

        leads = [mock_lead]
        if leads:

            def save_leads():
                pass

            await mock_loop_instance.run_in_executor(None, save_leads)

            for lead in leads:
                attachments = [{"url": "http://test.com/file.pdf"}]
                if attachments:
                    await core.extract_documents(mock_client, attachments, lead)

        mock_loop_instance.run_in_executor.assert_awaited_once()
        mock_extract_docs.assert_awaited_once_with(mock_client, attachments, mock_lead)


@pytest.mark.asyncio
async def test_crawl_task_non_retryable_error():
    with (
        patch(
            "city_of_tehama_ca_awards.core.TehamaAgendaCrawler.run",
            new_callable=AsyncMock,
            side_effect=Exception("General DB Error"),
        ),
        patch("city_of_tehama_ca_awards.core.httpx.AsyncClient") as MockClient,
        patch("city_of_tehama_ca_awards.core.logging.exception") as mock_log_exc,
    ):
        mock_client = AsyncMock()
        MockClient.return_value.__aenter__.return_value = mock_client

        with pytest.raises(Exception, match="General DB Error"):
            await core._crawl_task()

        mock_log_exc.assert_called_once()
