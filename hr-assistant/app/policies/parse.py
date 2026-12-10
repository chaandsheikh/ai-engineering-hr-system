"""File -> blocks -> chunks. Runs in its own process (python -m app.policies.parse), so a
hostile or huge file can be stopped without touching the service."""

import io
import json
import re
import subprocess
import sys
import zipfile
from collections import Counter
from collections.abc import Iterator
from dataclasses import asdict, dataclass, field
from datetime import datetime
from pathlib import Path

from langchain_core.document_loaders import BaseLoader
from langchain_core.documents import Document
from langchain_text_splitters import RecursiveCharacterTextSplitter

MAX_CHUNK = 900  # characters: about 200 tokens, inside all-MiniLM-L6-v2's 256
MAX_PAGES = 300
MAX_DOCX_BYTES = 100_000_000  # uncompressed: stops zip bombs
OFFICES = ("London", "Berlin")
SCANNED = "Page {page} was a scan and was read by OCR. Please check its text."
UNREADABLE = "Page {page} has no readable text and was skipped."
SUSPICIOUS = (
    'Section "{title}" contains text that reads like instructions to the assistant. '
    "Check it before publishing."
)

_INSTRUCTION = re.compile(
    r"\b(ignore|disregard|forget|override)\b.{0,30}\b(rules?|instructions?|prompts?)\b"
    r"|\bsystem (prompt|instruction)\b|\byou are now\b",
    re.I | re.S,
)
# "4. Leave" or "4.3 Carry-over": a number, then a short title with no full stop at the end.
_TITLE = re.compile(r"^(\d{1,2}\.|\d{1,2}(?:\.\d{1,2}){1,3}\.?)\s+([A-Z].{1,60})$")
# "4.3.2 London (United Kingdom). Carried-over days must...": a rule, with its own short title.
_RULE = re.compile(r"^(\d{1,2}(?:\.\d{1,2}){1,3})\.?\s+([A-Z\"“].*)$", re.S)
_RULE_TITLE = re.compile(r"^([^.\n]{2,60})\.(?:\s|$)")
# Parts of a document that describe the document itself; searching them only adds noise.
_HOUSEKEEPING = re.compile(r"\b(document|revision|version) history\b|\bcontents\b", re.I)
RULE_LEVEL = 10  # rules sit below every heading


class BadFile(Exception):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code, self.message = code, message


@dataclass
class Block:
    kind: str  # heading, text, table
    text: str
    level: int = 0
    number: str | None = None
    page: int | None = None


@dataclass
class Chunk:
    text: str
    path: str
    title: str
    section: str | None = None
    page: int | None = None
    offices: list[str] = field(default_factory=list)
    suspicious: bool = False


# --- the real file type --------------------------------------------------------------------


def check_file(name: str, data: bytes) -> str:
    """The file's kind, from its bytes; the extension must agree. Raises BadFile."""
    extension = Path(name).suffix.lower()
    if extension not in (".pdf", ".docx", ".md", ".markdown"):
        raise BadFile("unsupported_type", "Please choose a PDF, Word (.docx) or Markdown file.")
    if not data.strip():
        raise BadFile("empty", "This file is empty.")
    mislabelled = BadFile(
        "unsupported_type", f"This file's contents are not what its {extension} name says."
    )
    if extension == ".pdf":
        if not data.startswith(b"%PDF-"):
            raise mislabelled
        _check_pdf(data)
        return "pdf"
    if extension == ".docx":
        if data.startswith(b"\xd0\xcf\x11\xe0"):
            raise BadFile("encrypted", "This Word file is encrypted or in the old .doc format.")
        if not data.startswith(b"PK"):
            raise mislabelled
        _check_docx(data, mislabelled)
        return "docx"
    if b"\x00" in data:
        raise mislabelled
    try:
        data.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise mislabelled from None
    return "md"


def _check_pdf(data: bytes) -> None:
    import pypdfium2
    import pypdfium2.raw as raw

    try:
        pdf = pypdfium2.PdfDocument(data)
    except pypdfium2.PdfiumError as exc:
        if "password" in str(exc).lower():
            raise BadFile("encrypted", "This PDF is password-protected.") from None
        raise BadFile("damaged", "This PDF is damaged and cannot be opened.") from None
    try:
        if raw.FPDF_GetSecurityHandlerRevision(pdf) != -1:
            raise BadFile("encrypted", "This PDF is encrypted. Please save it without protection.")
        if not len(pdf):
            raise BadFile("empty", "This PDF has no pages.")
        if len(pdf) > MAX_PAGES:
            raise BadFile("damaged", f"This PDF has more than {MAX_PAGES} pages.")
    finally:
        pdf.close()


def _check_docx(data: bytes, mislabelled: BadFile) -> None:
    damaged = BadFile("damaged", "This Word file is damaged and cannot be opened.")
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            if "word/document.xml" not in z.namelist():
                raise mislabelled
            if sum(i.file_size for i in z.infolist()) > MAX_DOCX_BYTES:
                raise damaged
    except zipfile.BadZipFile:
        raise damaged from None


# --- readers -------------------------------------------------------------------------------


def _line(text: str, level: int | None = None, page: int | None = None) -> list[Block]:
    """A line or paragraph as blocks: a heading, a numbered rule (its heading and text), or text."""
    text = text.replace("**", "").strip()
    title = _TITLE.match(text)
    if title and (level is not None or not text.endswith((".", ";", ",", ":"))):
        number = title.group(1).rstrip(".")
        if level is None:
            level = number.count(".") + 1
        return [Block("heading", text, level, number, page)]
    if level is not None:
        return [Block("heading", text, level, None, page)]
    rule = _RULE.match(text)
    if not rule:
        return [Block("text", text, page=page)]
    number, body = rule.groups()
    short = _RULE_TITLE.match(body)
    heading = f"{number} {short.group(1)}" if short else number
    return [
        Block("heading", heading, RULE_LEVEL + number.count("."), number, page),
        Block("text", body, page=page),
    ]


def read_markdown(text: str) -> list[Block]:
    blocks: list[Block] = []
    lines: list[str] = []

    def flush():
        body = "\n".join(lines).strip()
        if body:
            blocks.extend([Block("table", body)] if body.startswith("|") else _line(body))
        lines.clear()

    for line in text.replace("\r\n", "\n").lstrip("﻿").split("\n"):
        hashes = re.match(r"^(#{1,6})\s+(.*)", line)
        if hashes or not line.strip():
            flush()
        if hashes:
            blocks.extend(_line(hashes.group(2), len(hashes.group(1)) - 1))
        elif line.strip() and not re.fullmatch(r"---|\|[\s:|-]+\|", line.strip()):
            lines.append(line)
    flush()
    return blocks


def read_docx(path: Path) -> list[Block]:
    import docx
    from docx.table import Table

    try:
        document = docx.Document(str(path))
    except Exception:
        raise BadFile("damaged", "This Word file is damaged and cannot be opened.") from None
    blocks: list[Block] = []
    for item in document.iter_inner_content():
        if isinstance(item, Table):
            rows = [[c.text.strip() for c in row.cells] for row in item.rows]
            blocks.append(Block("table", _table_text(rows)))
            continue
        text = item.text.strip()
        if not text:
            continue
        style = re.match(r"(?:Heading (\d)|Title)", item.style.name if item.style else "")
        level = int(style.group(1) or 0) if style else None
        blocks.extend(_line(text, level))
    return blocks


def _table_text(rows: list[list]) -> str:
    return "\n".join(
        "| " + " | ".join((c or "").replace("\n", " ") for c in row) + " |" for row in rows
    )


def read_pdf(path: Path) -> tuple[list[Block], list[str]]:
    import pdfplumber

    pages: list[list[Block]] = []
    warnings: list[str] = []
    with pdfplumber.open(path) as pdf:
        for number, page in enumerate(pdf.pages, 1):
            text = (page.extract_text() or "").strip()
            if len(text) < 20 and page.images:
                scanned = _ocr(page)
                warnings.append((SCANNED if scanned else UNREADABLE).format(page=number))
                pages.append(_lines_to_blocks(scanned.splitlines(), number))
                continue
            tables = page.find_tables()

            def outside(obj, tables=tables):
                y, x = (obj["top"] + obj["bottom"]) / 2, (obj["x0"] + obj["x1"]) / 2
                return not any(
                    t.bbox[0] <= x <= t.bbox[2] and t.bbox[1] <= y <= t.bbox[3] for t in tables
                )

            items: list = [
                (t.bbox[1], Block("table", _table_text(t.extract()), page=number)) for t in tables
            ]
            items += [(ln["top"], ln["text"]) for ln in page.filter(outside).extract_text_lines()]
            blocks: list[Block] = []
            pending: list[str] = []
            for _top, item in sorted(items, key=lambda pair: pair[0]):
                if isinstance(item, Block):
                    blocks += _lines_to_blocks(pending, number)
                    pending = []
                    blocks.append(item)
                else:
                    pending.append(item)
            blocks += _lines_to_blocks(pending, number)
            pages.append(blocks)
            page.close()
    return _merged(_without_running_lines(pages)), warnings


def _merged(blocks: list[Block]) -> list[Block]:
    """Join the lines of a paragraph, and a table that continues on the next page."""
    out: list[Block] = []
    for block in blocks:
        last = out[-1] if out else None
        if last and last.kind == block.kind == "text":
            last.text += " " + block.text
        elif last and last.kind == block.kind == "table":
            head, *rows = block.text.split("\n")
            repeated = head == last.text.split("\n")[0]
            last.text += "\n" + ("\n".join(rows) if repeated else block.text)
        else:
            out.append(block)
    return out


def _lines_to_blocks(lines: list[str], page: int) -> list[Block]:
    """Line by line, so headers and footers can be dropped before lines become paragraphs."""
    return [block for line in lines if line.strip() for block in _line(line, page=page)]


def _without_running_lines(pages: list[list[Block]]) -> list[Block]:
    """Drop headers and footers: the same first or last line (digits aside) on most pages."""

    def shape(block: Block) -> str:
        return re.sub(r"\d+", "#", block.text)

    ends = Counter(s for p in pages if p for s in {shape(p[0]), shape(p[-1])})
    running = {s for s, n in ends.items() if n >= 3 and n > len(pages) / 2}
    return [
        block
        for p in pages
        for i, block in enumerate(p)
        if not (i in (0, len(p) - 1) and shape(block) in running)
    ]


def _ocr(page) -> str:
    """Local OCR with Tesseract; '' when it is not installed or reads nothing."""
    buffer = io.BytesIO()
    page.to_image(resolution=200).original.save(buffer, format="PNG")
    try:
        done = subprocess.run(
            ["tesseract", "stdin", "stdout", "-l", "eng"],
            input=buffer.getvalue(),
            capture_output=True,
            timeout=60,
        )
    except (OSError, subprocess.TimeoutExpired):
        return ""
    return done.stdout.decode("utf-8", "ignore").strip()


class PolicyLoader(BaseLoader):
    """A stored policy file as LangChain Documents, one per heading, line, paragraph or table."""

    def __init__(self, path: Path, kind: str):
        self.path, self.kind = path, kind
        self.warnings: list[str] = []

    def lazy_load(self) -> Iterator[Document]:
        if self.kind == "pdf":
            blocks, self.warnings = read_pdf(self.path)
        elif self.kind == "docx":
            blocks = read_docx(self.path)
        else:
            blocks = read_markdown(self.path.read_text(encoding="utf-8-sig"))
        for block in blocks:
            metadata = {k: v for k, v in asdict(block).items() if k != "text"}
            yield Document(page_content=block.text, metadata=metadata)


# --- chunkers: compared in tests/rag_eval; structure-aware is the one shipped ----------------


def structure_chunks(blocks: list[Block]) -> list[Chunk]:
    """One chunk per rule (the lowest heading), its heading path on top, tables kept whole.
    The cover page and the document history are left out: they describe the document."""
    numbered = any(b.kind == "heading" and b.number for b in blocks)
    chunks: list[Chunk] = []
    trail: list[Block] = []
    body: list[Block] = []

    def flush():
        housekeeping = any(_HOUSEKEEPING.search(h.text) for h in trail)
        cover = numbered and not any(h.number for h in trail)
        if body and not housekeeping and not cover:
            leaf = trail[-1] if trail else Block("heading", "Document")
            path = " > ".join(h.text for h in trail) or leaf.text
            prose = _join(b for b in body if b.kind != "table")
            tables = [b.text for b in body if b.kind == "table"]
            whole = _join(body)
            parts = [whole] if len(whole) <= MAX_CHUNK else _splitter().split_text(prose) + tables
            # An untitled rule ("4.6.1 An employee...") takes the title of its section.
            title = next((t for h in reversed(trail) if (t := _untitle(h.text))), "Document")
            section = next((h.number for h in reversed(trail) if h.number), None)
            page = next((b.page for b in [leaf, *body] if b.page), None)
            for part in parts:
                suspicious = bool(_INSTRUCTION.search(part))
                chunks.append(
                    Chunk(part, path, title, section, page, _offices_in(path), suspicious)
                )
        body.clear()

    for block in blocks:
        if block.kind == "heading":
            flush()
            while trail and trail[-1].level >= block.level:
                trail.pop()
            trail.append(block)
        else:
            body.append(block)
    flush()
    return chunks


def _untitle(heading: str) -> str:
    return re.sub(r"^[\d.]+\s*", "", heading)


def _join(blocks) -> str:
    return "\n".join(b.text for b in blocks).strip()


def _splitter() -> RecursiveCharacterTextSplitter:
    return RecursiveCharacterTextSplitter(chunk_size=MAX_CHUNK, chunk_overlap=100)


def recursive_chunks(blocks: list[Block]) -> list[Chunk]:
    return [Chunk(t, "", "") for t in _splitter().split_text(_join(blocks))]


def fixed_chunks(blocks: list[Block]) -> list[Chunk]:
    text = _join(blocks)
    step = MAX_CHUNK - 100
    return [Chunk(text[i : i + MAX_CHUNK], "", "") for i in range(0, len(text), step)]


def _offices_in(path: str) -> list[str]:
    """A rule whose heading names one office ("4.3.3 Berlin (Germany)") applies only there, as
    in the course. This can only narrow who sees it; a rule naming every office is for all."""
    named = [o for o in OFFICES if re.search(rf"\b{o}\b", path)]
    return named if len(named) < len(OFFICES) else []


# --- suggestions: shown to the publisher, never trusted ---------------------------------------

_DATE = r"(\d{1,2} [A-Z][a-z]+ \d{4}|\d{4}-\d{2}-\d{2})"


def suggest_details(blocks: list[Block], file_name: str) -> dict:
    text = "\n".join(b.text for b in blocks)[:3000]
    title = next((b.text for b in blocks if b.kind == "heading" and not b.number), None)
    title = title or next((b.text for b in blocks if len(b.text) <= 100), Path(file_name).stem)
    version = re.search(r"\bversion[\s:|]+v?(\d+(?:\.\d+){0,2})", text, re.I)
    key = re.search(r"\bDocument(?:\s+ID)?[\s:|]+([A-Z0-9]+(?:-[A-Z0-9]+)+)\b", text)
    start = re.search(rf"\beffective(?:\s+(?:from|date))?[\s:|]+{_DATE}", text, re.I)
    slug = re.sub(r"[^A-Z0-9]+", "-", title.upper()).strip("-")[:40]
    return {
        "title": title[:200],
        "doc_key": key.group(1) if key else slug,
        "version": version.group(1) if version else None,
        "effective_from": _iso(start.group(1)) if start else None,
        "offices": [o for o in OFFICES if re.search(rf"\b{o}\b", text)],
    }


def _iso(text: str) -> str | None:
    for pattern in ("%d %B %Y", "%Y-%m-%d"):
        try:
            return datetime.strptime(text, pattern).date().isoformat()
        except ValueError:
            continue
    return None


def load_blocks(path: Path, kind: str) -> tuple[list[Block], list[str]]:
    loader = PolicyLoader(path, kind)
    blocks = [Block(text=d.page_content, **d.metadata) for d in loader.lazy_load()]
    return blocks, loader.warnings


def parse_file(path: Path, kind: str, file_name: str) -> dict:
    blocks, warnings = load_blocks(path, kind)
    chunks = structure_chunks(blocks)
    if not any(re.search(r"\w{3}", c.text) for c in chunks):
        raise BadFile("empty", "No readable text was found in this file.")
    warnings += [SUSPICIOUS.format(title=c.title) for c in chunks if c.suspicious]
    return {
        "chunks": [asdict(c) for c in chunks],
        "warnings": list(dict.fromkeys(warnings)),
        "suggested": suggest_details(blocks, file_name),
    }


def main() -> None:
    path, kind, file_name = Path(sys.argv[1]), sys.argv[2], sys.argv[3]
    try:
        result = parse_file(path, kind, file_name)
    except BadFile as exc:
        result = {"error": exc.message}
    except Exception as exc:  # any parser crash is a failed document, never a service crash
        result = {"error": f"This file could not be read ({type(exc).__name__})."}
    sys.stdout.buffer.write(json.dumps(result).encode())


if __name__ == "__main__":
    main()
