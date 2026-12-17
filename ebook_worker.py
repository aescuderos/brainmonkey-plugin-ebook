"""Extract bounded ebook text inside the isolated reader process."""

import contextlib
import io
import json
import os
import posixpath
import re
import resource
import sys
import zipfile
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import unquote, urlsplit

from defusedxml import ElementTree


MAX_BOOK_BYTES = 20_000_000
MAX_EXPANDED_BYTES = 60_000_000
MAX_RESULT_CHARS = 6000


def local_name(tag):
    return tag.rsplit("}", 1)[-1] if isinstance(tag, str) else ""


def archive_path(base, href):
    parsed = urlsplit(href)
    if parsed.scheme or parsed.netloc or parsed.query:
        raise ValueError("External ebook resources are not supported.")
    name = unquote(parsed.path)
    if not name or name.startswith("/") or "\\" in name:
        raise ValueError("Invalid ebook resource path.")
    path = posixpath.normpath(posixpath.join(base, name))
    if path == ".." or path.startswith("../"):
        raise ValueError("Ebook resource escapes the archive.")
    return path


class TextHTML(HTMLParser):
    BLOCKS = {"p", "div", "br", "li", "h1", "h2", "h3", "h4", "h5", "h6",
              "blockquote", "section", "article", "tr", "hr"}
    HIDDEN = {"head", "script", "style", "svg", "noscript"}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts = []
        self.hidden = 0

    def handle_starttag(self, tag, attrs):
        if tag in self.HIDDEN:
            self.hidden += 1
        elif not self.hidden and tag in self.BLOCKS:
            self.parts.append("\n")

    def handle_startendtag(self, tag, attrs):
        if not self.hidden and tag in self.BLOCKS:
            self.parts.append("\n")

    def handle_endtag(self, tag):
        if tag in self.HIDDEN and self.hidden:
            self.hidden -= 1
        elif not self.hidden and tag in self.BLOCKS:
            self.parts.append("\n")

    def handle_data(self, data):
        if not self.hidden:
            self.parts.append(data)


def html_text(data):
    declaration = re.search(
        rb'(?:encoding\s*=\s*["\']|charset\s*=\s*["\']?)([a-zA-Z0-9._-]+)',
        data[:4096], re.IGNORECASE,
    )
    encoding = ("utf-16" if data.startswith((b"\xff\xfe", b"\xfe\xff")) else
                declaration.group(1).decode("ascii") if declaration else "utf-8-sig")
    parser = TextHTML()
    parser.feed(data.decode(encoding))
    parser.close()
    lines = [re.sub(r"[ \t\r\f\v]+", " ", line).strip() for line in "".join(parser.parts).split("\n")]
    return "\n".join(line for line in lines if line)


def epub_text(data):
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        infos = archive.infolist()
        if len(infos) > 4096 or sum(info.file_size for info in infos) > MAX_EXPANDED_BYTES:
            raise ValueError("Ebook exceeds the expanded size or entry limit.")
        files = {info.filename: info for info in infos}
        if len(files) != len(infos):
            raise ValueError("Ebook contains duplicate archive entries.")

        def read(name):
            info = files.get(name)
            if info is None:
                raise ValueError(f"Missing ebook resource: {name}")
            if info.flag_bits & 1:
                raise ValueError("Encrypted or DRM-protected books are not supported.")
            if info.file_size > MAX_BOOK_BYTES:
                raise ValueError("Ebook resource exceeds the size limit.")
            return archive.read(info)

        container = ElementTree.fromstring(read("META-INF/container.xml"))
        rootfile = next((el.get("full-path") for el in container.iter()
                         if local_name(el.tag) == "rootfile" and el.get("full-path")), None)
        if not rootfile:
            raise ValueError("EPUB has no package document.")
        package_path = archive_path("", rootfile)
        package = ElementTree.fromstring(read(package_path))
        base = posixpath.dirname(package_path)
        manifest = {}
        spine = []
        metadata = {}
        for element in package.iter():
            name = local_name(element.tag)
            if name == "item" and element.get("id") and element.get("href"):
                manifest[element.get("id")] = (element.get("href"), element.get("media-type", ""))
            elif name == "itemref" and element.get("idref") and element.get("linear") != "no":
                spine.append(element.get("idref"))
            elif name in ("title", "creator", "language") and element.text and name not in metadata:
                metadata[name] = element.text.strip()[:200]
        encrypted = set()
        if "META-INF/encryption.xml" in files:
            encryption = ElementTree.fromstring(read("META-INF/encryption.xml"))
            encrypted = {archive_path("", el.get("URI")) for el in encryption.iter()
                         if local_name(el.tag) == "CipherReference" and el.get("URI")}
        parts = []
        for item_id in spine:
            if item_id not in manifest:
                raise ValueError("EPUB spine refers to a missing resource.")
            href, media = manifest[item_id]
            if media not in ("application/xhtml+xml", "text/html"):
                raise ValueError(f"Unsupported EPUB spine media type: {media}")
            path = archive_path(base, href)
            if path in encrypted:
                raise ValueError("Encrypted or DRM-protected books are not supported.")
            parts.append(html_text(read(path)))
        if not spine:
            raise ValueError("EPUB has no readable spine.")
        return "\n\n".join(parts), metadata


def fb2_text(data):
    root = ElementTree.fromstring(data)
    if local_name(root.tag) != "FictionBook":
        raise ValueError("Invalid FB2 book.")
    bodies = [el for el in root if local_name(el.tag) == "body"]
    if not bodies:
        raise ValueError("FB2 has no book body.")
    parts = []
    for body in bodies:
        for element in body.iter():
            if local_name(element.tag) in ("p", "subtitle", "v", "text-author"):
                parts.append("".join(element.itertext()).strip())
    return "\n\n".join(part for part in parts if part), {}


def kindle_text(data):
    import mobi

    source = Path("/tmp/work/book.mobi")
    source.parent.mkdir(parents=True, exist_ok=True)
    source.write_bytes(data)
    with open(os.devnull, "w") as quiet, contextlib.redirect_stdout(quiet):
        _, extracted = mobi.extract(str(source))
    extracted = Path(extracted)
    if extracted.stat().st_size > MAX_BOOK_BYTES:
        raise ValueError("Extracted ebook exceeds the size limit.")
    if extracted.suffix.lower() == ".epub":
        return epub_text(extracted.read_bytes())
    if extracted.suffix.lower() in (".html", ".htm"):
        return html_text(extracted.read_bytes()), {}
    if extracted.suffix.lower() == ".pdf":
        from pypdf import PdfReader
        reader = PdfReader(str(extracted))
        if reader.is_encrypted:
            raise ValueError("Encrypted or DRM-protected books are not supported.")
        if len(reader.pages) > 500:
            raise ValueError("Print Replica book exceeds the 500-page limit.")
        return "\n\n".join(page.extract_text() for page in reader.pages), {}
    raise ValueError("Unsupported Kindle book contents.")


def main():
    resource.setrlimit(resource.RLIMIT_AS, (768 * 1024 * 1024, 768 * 1024 * 1024))
    resource.setrlimit(resource.RLIMIT_CPU, (25, 25))
    resource.setrlimit(resource.RLIMIT_FSIZE, (MAX_EXPANDED_BYTES, MAX_EXPANDED_BYTES))
    kind, start = sys.argv[1], int(sys.argv[2])
    data = sys.stdin.buffer.read(MAX_BOOK_BYTES + 1)
    if len(data) > MAX_BOOK_BYTES:
        raise ValueError("Ebook exceeds the size limit.")
    if kind == ".epub":
        text, metadata = epub_text(data)
    elif kind == ".fb2":
        text, metadata = fb2_text(data)
    elif kind in (".mobi", ".azw3"):
        text, metadata = kindle_text(data)
    else:
        raise ValueError("Unsupported ebook format.")
    if not text.strip():
        raise ValueError("The ebook contains no extractable text.")
    if len(text) > MAX_EXPANDED_BYTES:
        raise ValueError("Extracted ebook text exceeds the size limit.")
    end = start + MAX_RESULT_CHARS
    print(json.dumps({"contenido": text[start:end], "siguiente_inicio": end if end < len(text) else None,
                      "metadatos": metadata}, ensure_ascii=False))


if __name__ == "__main__":
    main()
