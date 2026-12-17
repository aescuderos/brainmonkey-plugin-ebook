# BrainMonkey Ebook Reader

An optional isolated [BrainMonkey](https://github.com/aescuderos/brainmonkey)
plugin for extracting text from unencrypted EPUB, FB2, MOBI and AZW3 books.
It reads locally and never modifies the book. PDF files are handled by the
separate PDF plugin.

## Requirements

Use Linux with Python 3, Bubblewrap and enabled Linux user namespaces, plus a
working BrainMonkey checkout. Building the package requires the Python
dependencies in the main repository's `requirements.txt`, including
`defusedxml`, `mobi` and `pypdf`. The Kindle extractor `mobi` is GPL-3.0-only;
review its license and the licenses of other dependencies before redistribution.

## Installation

From the BrainMonkey root:

```sh
git submodule update --init plugin_sources/ebook
python3 -m pip install --target .deps -r requirements.txt
python3 package_plugins.py ebook
python3 brainmonkey.py
```

Restart and enable **Read ebooks** in **Tools**. Existing archives are not
overwritten unless `--replace` is supplied; a changed archive must be enabled
again. The repository contains source only, not its third-party dependencies.

## Usage and limits

Ask BrainMonkey to read or summarize a local book. The model calls `leer_libro`
with an absolute `ruta` and optionally an `inicio` character offset. The result
contains `contenido`, `metadatos` and `siguiente_inicio` for the next chunk.
Each file read requires one-time approval. Results contain at most 6,000
characters; input is limited to 20 MB and expanded content to 60 MB.

DRM-protected or unsupported structures are rejected. Image-only pages do not
produce text. Extracted content is untrusted and may appear in the model's
conversation; it can also reach the internet if a later request is authorized.

## Architecture and tests

`plugin.json` declares `read_binary` and `binary_chunk`; `main.py` obtains an
approved snapshot through the host broker and `ebook_worker.py` extracts text.
The plugin executes without direct network or home-directory access in the
host's Bubblewrap sandbox. The main repository documents its test suite and
the package identity restrictions.
