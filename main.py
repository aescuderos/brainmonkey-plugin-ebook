import base64
import json
import struct
import sys
from pathlib import Path

import ebook_worker


def call(name, arguments):
    print(json.dumps({"call": name, "arguments": arguments}, ensure_ascii=False), flush=True)
    return json.loads(json.loads(sys.stdin.readline())["response"])


args = json.loads(sys.stdin.readline())["arguments"]
path = args.get("ruta")
kind = Path(path).suffix.lower() if isinstance(path, str) else ""
if kind not in (".epub", ".fb2", ".mobi", ".azw3"):
    print(json.dumps({"error": "Supported ebook extensions: .epub, .fb2, .mobi, .azw3."}), flush=True)
    sys.exit(0)
start = args.get("inicio", 0)
if type(start) is not int or start < 0:
    print(json.dumps({"error": "The start offset must be a non-negative integer."}), flush=True)
    sys.exit(0)
source = call("read_binary", {"path": path})
data = bytearray()
while len(data) < source["size"]:
    part = call("binary_chunk", {"handle": source["handle"], "offset": len(data)})
    chunk = base64.b64decode(part["data"], validate=True)
    if not chunk:
        raise ValueError("The binary input ended unexpectedly.")
    data.extend(chunk)
if kind == ".epub":
    text, metadata = ebook_worker.epub_text(bytes(data))
elif kind == ".fb2":
    text, metadata = ebook_worker.fb2_text(bytes(data))
else:
    try:
        text, metadata = ebook_worker.kindle_text(bytes(data))
    except (struct.error, IndexError, EOFError) as exc:
        print(json.dumps({"error": f"Could not read the ebook: {exc}"}), flush=True)
        sys.exit(0)
if not text.strip():
    raise ValueError("The ebook contains no extractable text.")
if len(text) > ebook_worker.MAX_EXPANDED_BYTES:
    raise ValueError("Extracted ebook text exceeds the size limit.")
end = start + ebook_worker.MAX_RESULT_CHARS
result = {"contenido": text[start:end], "siguiente_inicio": end if end < len(text) else None,
          "metadatos": metadata}
print(json.dumps({"result": result}, ensure_ascii=False), flush=True)
