"""
EMT Translator - Saf Python (Pure Python) EPUB Derleyici Modülü
Harici C bağımlılığı (lxml, ebooklib) olmadan standart kütüphane (zipfile)
kullanarak Android ile tam uyumlu standart EPUB e-kitapları üretir.
"""

import errno
import html
import os
import re
import tempfile
import uuid
import zipfile
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import List, Optional
from urllib.parse import urlparse

from .checkpoint import TranslationState
from .chapter_identity import normalize_chapter_key
from .exceptions import EPUBError
from .logger import get_logger
from .translator import is_separator_paragraph

logger = get_logger()

_XML_INVALID_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f]")


def _xml_escape(value: str, *, quote: bool = False) -> str:
    cleaned = _XML_INVALID_RE.sub("", str(value or ""))
    return html.escape(cleaned, quote=quote)


DEFAULT_CSS = """
@charset "utf-8";

body {
    font-family: "Georgia", "Times New Roman", serif;
    font-size: 1.05em;
    line-height: 1.8;
    margin: 5%;
    text-align: justify;
}

h1 {
    font-size: 1.6em;
    text-align: center;
    margin-top: 1em;
    margin-bottom: 1.2em;
    border-bottom: 1px solid currentColor;
    padding-bottom: 0.5em;
}

.chapter-info {
    font-style: italic;
    opacity: 0.78;
    text-align: center;
    margin-bottom: 1.5em;
    font-size: 0.9em;
}

.credits-block {
    background-color: rgba(128, 128, 128, 0.12);
    border-left: 3px solid #6b5b95;
    padding: 0.8em 1.2em;
    margin-bottom: 2em;
    font-size: 0.85em;
    opacity: 0.88;
}

.credits-block p {
    text-indent: 0 !important;
    margin: 0.2em 0;
}

p {
    text-indent: 1.5em;
    margin-top: 0;
    margin-bottom: 0.6em;
}

p.scene-break {
    text-indent: 0 !important;
    text-align: center;
    margin: 1.2em 0;
    letter-spacing: 0.2em;
}

.notes-block {
    margin-top: 3em;
    padding-top: 1em;
    border-top: 1px solid rgba(128, 128, 128, 0.4);
    font-size: 0.85em;
    opacity: 0.88;
}

.notes-block h3 {
    font-size: 1em;
    margin-bottom: 0.5em;
    text-indent: 0;
}

.notes-block p {
    text-indent: 0;
    margin-bottom: 0.4em;
}

.footer-note {
    margin-top: 2em;
    padding-top: 1em;
    border-top: 1px dashed rgba(128, 128, 128, 0.45);
    font-size: 0.85em;
    opacity: 0.75;
    text-align: center;
}

.cover-wrap {
    text-align: center;
    margin: 0;
    padding: 0;
}

.cover-wrap img {
    max-width: 100%;
    max-height: 95vh;
}
"""


@dataclass
class ChapterDoc:
    id: str
    file_name: str
    title: str
    content: str


class EPUBBuilder:
    """Saf Python standart kütüphaneleriyle EPUB 3 (+ geriye uyumlu NCX) oluşturan sınıf."""

    def __init__(self, *, log=None):
        self.logger = logger if log is None else log
        self.title = "Re:Zero Çeviri"
        self.author = "EMT Translator"
        self.language = "tr"
        self.identifier = f"urn:uuid:{uuid.uuid4()}"
        self.chapters: List[ChapterDoc] = []
        self._cover_bytes: Optional[bytes] = None
        self._cover_ext: str = ""
        self._cover_mime: str = ""

    def set_metadata(self, title: str, author: str = "EMT Translator", language: str = "tr"):
        self.title = title
        self.author = author
        self.language = language

    def set_cover(self, image_path: str) -> bool:
        """EPUB kitabı için isteğe bağlı kapak görseli (JPEG/PNG) ekler."""
        path = Path(image_path)
        if not path.is_file():
            return False
        raw = path.read_bytes()
        if raw[:3] == b"\xff\xd8\xff":
            self._cover_bytes = raw
            self._cover_ext = ".jpg"
            self._cover_mime = "image/jpeg"
            return True
        if raw[:8] == b"\x89PNG\r\n\x1a\n":
            self._cover_bytes = raw
            self._cover_ext = ".png"
            self._cover_mime = "image/png"
            return True
        return False

    def add_chapter(
        self,
        title: str,
        paragraphs: List[str],
        arc_title: str = "",
        source_url: str = "",
        credits: Optional[List[str]] = None,
        translator_notes: Optional[List[str]] = None,
    ):
        idx = len(self.chapters) + 1
        safe_heading = title.split("\n")[0].strip()
        if len(safe_heading) > 80:
            safe_heading = safe_heading[:80] + "..."

        body_parts = [f"<h1>{_xml_escape(safe_heading)}</h1>"]
        if arc_title:
            body_parts.append(f'<div class="chapter-info">{_xml_escape(arc_title)}</div>')

        if credits:
            credit_lines = "".join(f"<p>{_xml_escape(c)}</p>" for c in credits)
            body_parts.append(f'<div class="credits-block">{credit_lines}</div>')

        p_elements = []
        for p in paragraphs:
            if not p or p.strip() == "[MERGED]":
                continue
            for line in p.split("\n"):
                clean_line = line.strip()
                if not clean_line:
                    continue
                if is_separator_paragraph(clean_line):
                    p_elements.append(f'<p class="scene-break">{_xml_escape(clean_line)}</p>')
                else:
                    p_elements.append(f"<p>{_xml_escape(clean_line)}</p>")

        if not p_elements:
            p_elements.append("<p>&#160;</p>")

        body_parts.extend(p_elements)

        if translator_notes:
            notes_html = ['<div class="notes-block"><h3>Çevirmen Notları:</h3>']
            for tn in translator_notes:
                notes_html.append(f"<p>{_xml_escape(tn)}</p>")
            notes_html.append("</div>")
            body_parts.append("".join(notes_html))

        if source_url:
            scheme = urlparse(source_url).scheme.lower()
            if scheme in ("http", "https"):
                body_parts.append(
                    f'<div class="footer-note">Kaynak: <a href="{_xml_escape(source_url, quote=True)}">'
                    f'{_xml_escape(source_url)}</a></div>'
                )
            else:
                body_parts.append(
                    f'<div class="footer-note">Kaynak: {_xml_escape(source_url)}</div>'
                )

        doc_html = f"""<?xml version="1.0" encoding="utf-8"?>
<!DOCTYPE html>
<html xmlns="http://www.w3.org/1999/xhtml" xmlns:epub="http://www.idpf.org/2007/ops" xml:lang="{_xml_escape(self.language, quote=True)}">
<head>
    <title>{_xml_escape(safe_heading)}</title>
    <link rel="stylesheet" type="text/css" href="style.css"/>
</head>
<body>
{"".join(body_parts)}
</body>
</html>"""

        self.chapters.append(
            ChapterDoc(
                id=f"chapter_{idx}",
                file_name=f"chapter_{idx}.xhtml",
                title=safe_heading,
                content=doc_html,
            )
        )

    def build(self, output_path: str) -> str:
        if not self.chapters:
            raise EPUBError("EPUB oluşturmak için en az bir bölüm eklenmelidir.")

        out_path = Path(output_path)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        temp_path: Optional[Path] = None

        try:
            fd, temp_name = tempfile.mkstemp(
                prefix=f".{out_path.name}.",
                suffix=".tmp",
                dir=out_path.parent,
            )
            os.close(fd)
            temp_path = Path(temp_name)
            with zipfile.ZipFile(str(temp_path), "w") as zf:
                # 1. mimetype (Sıkıştırmasız ve ilk dosya olarak zorunlu)
                zf.writestr("mimetype", "application/epub+zip", compress_type=zipfile.ZIP_STORED)

                # 2. META-INF/container.xml
                container_xml = """<?xml version="1.0" encoding="UTF-8"?>
<container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container">
    <rootfiles>
        <rootfile full-path="OEBPS/content.opf" media-type="application/oebps-package+xml"/>
    </rootfiles>
</container>"""
                zf.writestr("META-INF/container.xml", container_xml, compress_type=zipfile.ZIP_DEFLATED)

                # 3. OEBPS/style.css
                zf.writestr("OEBPS/style.css", DEFAULT_CSS, compress_type=zipfile.ZIP_DEFLATED)

                # 4. Bölüm dosyaları
                for ch in self.chapters:
                    zf.writestr(f"OEBPS/{ch.file_name}", ch.content, compress_type=zipfile.ZIP_DEFLATED)

                # 5. OEBPS/toc.ncx + OEBPS/nav.xhtml (EPUB 3)
                nav_points = []
                nav_list_items = []
                for idx, ch in enumerate(self.chapters, start=1):
                    nav_points.append(f"""
        <navPoint id="navPoint-{idx}" playOrder="{idx}">
            <navLabel><text>{_xml_escape(ch.title)}</text></navLabel>
            <content src="{ch.file_name}"/>
        </navPoint>""")
                    nav_list_items.append(f'<li><a href="{ch.file_name}">{_xml_escape(ch.title)}</a></li>')

                toc_ncx = f"""<?xml version="1.0" encoding="utf-8"?>
<ncx xmlns="http://www.daisy.org/z3986/2005/ncx/" version="2005-1">
    <head>
        <meta name="dtb:uid" content="{self.identifier}"/>
        <meta name="dtb:depth" content="1"/>
        <meta name="dtb:totalPageCount" content="0"/>
        <meta name="dtb:maxPageNumber" content="0"/>
    </head>
    <docTitle><text>{_xml_escape(self.title)}</text></docTitle>
    <navMap>
        {"".join(nav_points)}
    </navMap>
</ncx>"""
                zf.writestr("OEBPS/toc.ncx", toc_ncx, compress_type=zipfile.ZIP_DEFLATED)

                nav_xhtml = f"""<?xml version="1.0" encoding="utf-8"?>
<!DOCTYPE html>
<html xmlns="http://www.w3.org/1999/xhtml" xmlns:epub="http://www.idpf.org/2007/ops" xml:lang="{_xml_escape(self.language, quote=True)}">
<head>
    <title>{_xml_escape(self.title)}</title>
    <link rel="stylesheet" type="text/css" href="style.css"/>
</head>
<body>
    <nav epub:type="toc" id="toc">
        <h1>İçindekiler</h1>
        <ol>{"".join(nav_list_items)}</ol>
    </nav>
</body>
</html>"""
                zf.writestr("OEBPS/nav.xhtml", nav_xhtml, compress_type=zipfile.ZIP_DEFLATED)

                # 6. OEBPS/content.opf (EPUB 3.0 + geriye uyumlu NCX)
                manifest_items = [
                    '<item id="nav" href="nav.xhtml" media-type="application/xhtml+xml" properties="nav"/>',
                    '<item id="ncx" href="toc.ncx" media-type="application/x-dtbncx+xml"/>',
                    '<item id="style" href="style.css" media-type="text/css"/>',
                ]
                spine_items = []
                extra_meta = []

                if self._cover_bytes:
                    cover_name = f"cover{self._cover_ext}"
                    zf.writestr(f"OEBPS/{cover_name}", self._cover_bytes, compress_type=zipfile.ZIP_STORED)
                    cover_xhtml = f"""<?xml version="1.0" encoding="utf-8"?>
<!DOCTYPE html>
<html xmlns="http://www.w3.org/1999/xhtml" xml:lang="{_xml_escape(self.language, quote=True)}">
<head><title>Kapak</title><link rel="stylesheet" type="text/css" href="style.css"/></head>
<body><div class="cover-wrap"><img src="{cover_name}" alt="Kapak"/></div></body>
</html>"""
                    zf.writestr("OEBPS/cover.xhtml", cover_xhtml, compress_type=zipfile.ZIP_DEFLATED)
                    manifest_items.append(
                        f'<item id="cover-image" href="{cover_name}" media-type="{self._cover_mime}" properties="cover-image"/>'
                    )
                    manifest_items.append(
                        '<item id="cover-page" href="cover.xhtml" media-type="application/xhtml+xml"/>'
                    )
                    spine_items.append('<itemref idref="cover-page"/>')
                    extra_meta.append('<meta name="cover" content="cover-image"/>')

                for ch in self.chapters:
                    manifest_items.append(
                        f'<item id="{ch.id}" href="{ch.file_name}" media-type="application/xhtml+xml"/>'
                    )
                    spine_items.append(f'<itemref idref="{ch.id}"/>')

                modified_iso = datetime.utcnow().strftime("%Y-%m-%dT%H:%M:%SZ")
                content_opf = f"""<?xml version="1.0" encoding="utf-8"?>
<package xmlns="http://www.idpf.org/2007/opf" unique-identifier="BookID" version="3.0">
    <metadata xmlns:dc="http://purl.org/dc/elements/1.1/" xmlns:opf="http://www.idpf.org/2007/opf">
        <dc:title>{_xml_escape(self.title)}</dc:title>
        <dc:creator>{_xml_escape(self.author)}</dc:creator>
        <dc:language>{_xml_escape(self.language, quote=True)}</dc:language>
        <dc:identifier id="BookID">{self.identifier}</dc:identifier>
        <meta property="dcterms:modified">{modified_iso}</meta>
        {"".join(extra_meta)}
    </metadata>
    <manifest>
        {"".join(manifest_items)}
    </manifest>
    <spine toc="ncx">
        {"".join(spine_items)}
    </spine>
</package>"""
                zf.writestr("OEBPS/content.opf", content_opf, compress_type=zipfile.ZIP_DEFLATED)

            with zipfile.ZipFile(str(temp_path), "r") as zf:
                if zf.testzip() is not None:
                    raise EPUBError(f"EPUB ZIP doğrulaması başarısız: {out_path.name}")
                names = zf.namelist()
                if not names or names[0] != "mimetype":
                    raise EPUBError("EPUB mimetype ilk dosya olarak bulunamadı")
                if zf.read("mimetype") != b"application/epub+zip":
                    raise EPUBError("EPUB mimetype içeriği geçersiz")

            with temp_path.open("rb") as f_sync:
                try:
                    os.fsync(f_sync.fileno())
                except OSError as exc:
                    if exc.errno not in (errno.EINVAL, errno.EROFS, errno.EBADF):
                        raise

            os.replace(temp_path, out_path)
            temp_path = None
            try:
                dir_fd = os.open(str(out_path.parent), os.O_RDONLY)
                try:
                    os.fsync(dir_fd)
                finally:
                    os.close(dir_fd)
            except OSError:
                pass
            self.logger.info(f"EPUB oluşturuldu: {out_path.name}")
            return str(out_path.absolute())
        except Exception as e:
            raise EPUBError(f"EPUB dosyası yazılamadı ({output_path}): {e}")
        finally:
            if temp_path is not None:
                temp_path.unlink(missing_ok=True)


def build_epub_from_state(
    state: TranslationState,
    output_dir: str = "output",
    relative_chapter_number = None,
    *, log=None,
) -> str:
    """TranslationState durumundan tek bölümlük EPUB üretir."""
    builder = EPUBBuilder(log=log) if log is not None else EPUBBuilder()
    raw_title = state.translated_chapter_title or state.chapter_title or state.chapter_id

    ch_title = raw_title.split("\n")[0].strip()
    if len(ch_title) > 80:
        ch_title = f"Bölüm {relative_chapter_number}" if relative_chapter_number else ch_title[:80]

    full_title = f"{state.arc_title} - {ch_title}" if state.arc_title else ch_title

    builder.set_metadata(title=full_title)
    builder.add_chapter(
        title=ch_title,
        paragraphs=state.translated_paragraphs,
        arc_title=state.arc_title,
        source_url=state.source_url,
        credits=state.credits,
        translator_notes=state.translator_notes,
    )

    output_path = get_epub_path(state, output_dir, relative_chapter_number)
    return builder.build(str(output_path))


def build_arc_omnibus_epub(
    states: List[TranslationState],
    output_dir: str = "output",
    *,
    arc_number: int,
    source_type: str = "wct",
    cover_path: Optional[str] = None,
    log=None,
) -> str:
    """Bir Arc'ın tamamlanmış bölümlerini sıralı ve (varsa) kapaklı tek bir EPUB 3 kitabında birleştirir."""
    from .chapter_identity import chapter_sort_key

    completed = [s for s in states if s and s.is_complete]
    if not completed:
        raise EPUBError("Birleştirilecek tamamlanmış bölüm bulunamadı.")
    completed.sort(key=lambda s: chapter_sort_key(s.chapter_key or s.chapter_id))

    builder = EPUBBuilder(log=log) if log is not None else EPUBBuilder()
    src_label = "WCT" if source_type == "wct" else "Syosetu"
    arc_title = next((s.arc_title for s in completed if s.arc_title), f"Arc {arc_number}")
    first_k = completed[0].chapter_key or completed[0].chapter_id
    last_k = completed[-1].chapter_key or completed[-1].chapter_id
    book_title = f"Re:Zero {arc_title} (Bölüm {first_k}–{last_k})"
    builder.set_metadata(title=book_title, author=f"EMT Translator ({src_label})")
    if cover_path:
        builder.set_cover(str(cover_path))

    for st in completed:
        raw_title = st.translated_chapter_title or st.chapter_title or st.chapter_id
        ch_title = raw_title.split("\n")[0].strip()
        if len(ch_title) > 80:
            ch_title = f"Bölüm {st.chapter_key or st.chapter_id}"
        builder.add_chapter(
            title=ch_title,
            paragraphs=st.translated_paragraphs,
            arc_title=st.arc_title or arc_title,
            source_url=st.source_url,
            credits=st.credits,
            translator_notes=st.translator_notes,
        )

    out_dir = Path(output_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    out_file = out_dir / f"ReZero_{src_label}_Arc{arc_number}_Omnibus.epub"
    return builder.build(str(out_file))


def get_epub_path(state: TranslationState, output_dir: str = "output", relative_chapter_number=None) -> Path:
    """Single source of truth for generated EPUB filenames."""
    source_prefix = "WCT_" if state.source_type == "wct" else ""
    if relative_chapter_number is not None and str(relative_chapter_number) != "" and state.arc_number > 0:
        key = normalize_chapter_key(relative_chapter_number)
        if state.chapter_key and state.chapter_key != key:
            raise EPUBError('EPUB bölüm kimliği checkpoint ile eşleşmiyor')
        suffix = '~exact' if 'exact' in state.chapter_id.split('~')[1:] else ''
        filename = f"ReZero_{source_prefix}Arc{state.arc_number}_Chap{key}{suffix}.epub"
    else:
        safe_id = state.chapter_id.replace("/", "_").replace("\\", "_")
        filename = f"{source_prefix}{safe_id}.epub"

    return Path(output_dir) / filename
