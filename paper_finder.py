#!/usr/bin/env python3
import argparse
import os
import re
import sys
import json
import time
import threading
from collections import defaultdict
from pathlib import Path

import pdfplumber
import anthropic
from dotenv import load_dotenv
import urllib.request
import urllib.error
from watchdog.observers import Observer
from watchdog.events import FileSystemEventHandler

VERSION = "0.1.0"
CACHE_FILENAME = ".index_cache.json"


class ScannedPDFError(ValueError):
    """Raised when a PDF yields no extractable text (e.g. scanned image)."""


def check_api_key():
    load_dotenv(Path(__file__).parent / ".env")
    key = os.environ.get("ANTHROPIC_API_KEY")
    if not key:
        print(
            "Error: ANTHROPIC_API_KEY is not set.\n"
            "Set it in one of two ways:\n"
            "  1. Create a .env file in the project root:  ANTHROPIC_API_KEY=sk-...\n"
            "  2. Export it in your shell:                 export ANTHROPIC_API_KEY=sk-..."
        )
        sys.exit(1)
    return key


# ---------------------------------------------------------------------------
# Cache (JSON file stored alongside the PDFs)
# ---------------------------------------------------------------------------

def load_cache(folder):
    """Load .index_cache.json from the papers folder, returning {} on failure."""
    cache_path = Path(folder) / CACHE_FILENAME
    if cache_path.exists():
        try:
            return json.loads(cache_path.read_text())
        except Exception:
            return {}
    return {}


def save_cache(folder, cache):
    """Write cache back to .index_cache.json in the papers folder."""
    cache_path = Path(folder) / CACHE_FILENAME
    cache_path.write_text(json.dumps(cache, indent=2))


# ---------------------------------------------------------------------------
# Model backend
# ---------------------------------------------------------------------------

DEFAULT_API_MODEL   = "claude-sonnet-4-20250514"
DEFAULT_LOCAL_MODEL = "llama3"
OLLAMA_URL          = "http://localhost:11434"


def call_model(prompt: str, use_local: bool, model: str, max_tokens: int = 1024) -> str:
    """Send *prompt* to the selected backend and return the raw text response."""
    if use_local:
        payload = json.dumps({
            "model": model,
            "prompt": prompt,
            "stream": False,
            "options": {"num_predict": max_tokens},
        }).encode()
        req = urllib.request.Request(
            f"{OLLAMA_URL}/api/generate",
            data=payload,
            headers={"Content-Type": "application/json"},
        )
        try:
            with urllib.request.urlopen(req) as resp:
                data = json.loads(resp.read())
            return data["response"].strip()
        except urllib.error.URLError:
            raise RuntimeError("Ollama not running — start it with: ollama serve")
    else:
        client = anthropic.Anthropic()
        message = client.messages.create(
            model=model,
            max_tokens=max_tokens,
            messages=[{"role": "user", "content": prompt}],
        )
        return message.content[0].text.strip()


def list_local_models():
    """Print all model names available in the local Ollama instance, then exit."""
    req = urllib.request.Request(f"{OLLAMA_URL}/api/tags")
    try:
        with urllib.request.urlopen(req) as resp:
            data = json.loads(resp.read())
        for m in data.get("models", []):
            print(m["name"])
    except urllib.error.URLError:
        print("Error: Ollama not running — start it with: ollama serve", file=sys.stderr)
        sys.exit(1)
    sys.exit(0)


# ---------------------------------------------------------------------------
# PDF processing
# ---------------------------------------------------------------------------

def extract_paper_info(pdf_path):
    """Extract title and abstract (first 500 words) from a PDF."""
    with pdfplumber.open(pdf_path) as pdf:
        title = None
        if pdf.metadata:
            title = pdf.metadata.get("Title") or pdf.metadata.get("title")
            if title:
                title = title.strip() or None

        full_text = ""
        for page in pdf.pages:
            text = page.extract_text()
            if text:
                full_text += text + "\n"

        if not title:
            for line in full_text.split("\n"):
                line = line.strip()
                if line:
                    title = line
                    break

        if not title:
            title = pdf_path.stem

        if len(full_text.strip()) < 50:
            raise ScannedPDFError(pdf_path.name)

        words = full_text.split()
        abstract = " ".join(words[:500])

        return title, abstract


def extract_metadata_and_rename(pdf_path, use_local: bool, model: str):
    """Extract year/authors/title via the model backend, rename the file, return (new_path, year)."""
    pdf_path = Path(pdf_path)
    print(f"Input pdf_path: {pdf_path}")

    text = ""
    with pdfplumber.open(pdf_path) as pdf:
        for page in pdf.pages[:2]:
            page_text = page.extract_text()
            if page_text:
                text += page_text + "\n"

    if len(text.strip()) < 50:
        raise ScannedPDFError(pdf_path.name)

    prompt = (
        "Extract bibliographic metadata from the following academic paper text.\n"
        "Return ONLY valid JSON with exactly these keys:\n"
        '  "year": publication year as a string (e.g. "2023"), or null if unknown\n'
        '  "authors": last names only; if 3 or more authors use "FirstLast et al."; '
        'if 2 authors use "Last1 and Last2"; if 1 author use their last name\n'
        '  "title": a clean title, maximum 60 characters, truncated with "..." if needed\n'
        "No markdown fences, no extra keys.\n\n"
        f"Paper text:\n{text[:3000]}"
    )

    raw = call_model(prompt, use_local, model, max_tokens=200)
    print(f"Raw API response: {raw}")
    if raw.startswith("```"):
        lines = raw.splitlines()
        raw = "\n".join(lines[1:-1] if lines[-1].strip() == "```" else lines[1:])

    meta = json.loads(raw)
    print(f"Parsed meta: {meta}")
    year = str(meta.get("year") or "Unknown")
    authors = str(meta.get("authors") or "Unknown")
    title = str(meta.get("title") or "Unknown")

    def sanitize(s):
        return re.sub(r'[/\\:*?"<>|]', "", s).strip()

    new_name = f"[{sanitize(year)}] {sanitize(authors)} - {sanitize(title)}.pdf"
    new_path = pdf_path.parent / new_name

    if new_path.exists():
        return new_path, year

    print(f"Attempting rename: {pdf_path} -> {new_path}")
    pdf_path.rename(new_path)
    print("Rename successful")
    return new_path, year


# ---------------------------------------------------------------------------
# Scanning and indexing
# ---------------------------------------------------------------------------

def _cache_key(filename, file_size):
    return f"{filename}:{file_size}"


def scan_and_index(folder, cache, auto_rename=True, use_local=False, model=DEFAULT_API_MODEL):
    """Recursively scan folder for PDFs, index new/changed ones into cache."""
    folder = Path(folder)
    # Exclude the cache file itself (not a PDF, but be explicit)
    pdf_files = sorted(p for p in folder.rglob("*.pdf"))
    if not pdf_files:
        print(f"No PDF files found in '{folder}'.")
        sys.exit(0)

    total = len(pdf_files)
    newly_indexed = 0

    for i, pdf_path in enumerate(pdf_files, 1):
        file_size = pdf_path.stat().st_size
        filename = pdf_path.name
        key = _cache_key(filename, file_size)

        if key in cache:
            print(f"[{i}/{total}] Already cached: {filename}")
            continue

        try:
            title, abstract = extract_paper_info(pdf_path)
            year = None

            if auto_rename:
                new_path, year = extract_metadata_and_rename(pdf_path, use_local, model)
                if new_path != pdf_path:
                    filename = new_path.name
                    file_size = new_path.stat().st_size
                    key = _cache_key(filename, file_size)

            cache[key] = {
                "filename": filename,
                "file_size": file_size,
                "title": title,
                "abstract": abstract,
                "year": year,
            }
            newly_indexed += 1
            print(f"[{i}/{total}] Indexed: {filename}")
        except ScannedPDFError as e:
            print(f"[warn] Skipping {e} — no extractable text (possibly scanned)")
        except Exception as e:
            print(f"Warning: could not parse {filename}, skipping. ({e})")

    already = total - newly_indexed
    print(f"\nDone. {newly_indexed} new paper(s) indexed, {already} already cached.")
    return newly_indexed


# ---------------------------------------------------------------------------
# Duplicate detection
# ---------------------------------------------------------------------------

def detect_duplicates(cache):
    """Print a warning for any two papers that share the same year and title."""
    groups = defaultdict(list)
    for entry in cache.values():
        year = entry.get("year") or "Unknown"
        title = (entry.get("title") or "").strip().lower()
        if title:
            groups[(year, title)].append(entry["filename"])

    found = False
    for (year, title), filenames in groups.items():
        if len(filenames) > 1:
            if not found:
                print("\nWarning: Possible duplicate papers detected:")
                found = True
            print(f"  Year={year!r}, Title={title!r}:")
            for fn in filenames:
                print(f"    - {fn}")
    if found:
        print()


# ---------------------------------------------------------------------------
# Ranking
# ---------------------------------------------------------------------------

def rank_batch(papers, goal, n, use_local: bool, model: str):
    """Ask the model to pick the top n most relevant papers from a list."""
    papers_block = ""
    for i, p in enumerate(papers, 1):
        papers_block += (
            f"\nPaper {i}:\n"
            f"Title: {p['title']}\n"
            f"Filename: {p['filename']}\n"
            f"Abstract: {p['abstract'][:1000]}\n"
        )

    prompt = (
        f"I am a researcher currently working on:\n{goal}\n\n"
        f"Below are academic papers I have available:\n{papers_block}\n"
        f"Identify the top {n} most relevant papers for my stated goal. "
        f"If there are fewer than {n} papers, rank all of them.\n\n"
        "Return ONLY valid JSON (no markdown fences) in this exact structure:\n"
        '{"top_papers": ['
        '{"rank": 1, "filename": "file.pdf", "title": "Paper Title", '
        '"reason": "One sentence explaining why this is relevant."},'
        " ...]}"
    )

    raw = call_model(prompt, use_local, model, max_tokens=1024)
    # Strip markdown code fences if the model added them anyway
    if raw.startswith("```"):
        lines = raw.splitlines()
        raw = "\n".join(lines[1:-1] if lines[-1].strip() == "```" else lines[1:])

    return json.loads(raw)["top_papers"]


def rank_papers(papers, goal, n, use_local: bool, model: str):
    """Rank all papers, batching in groups of 10 when necessary."""
    if len(papers) <= 10:
        return rank_batch(papers, goal, n, use_local, model)[:n]

    # Process in batches of 10
    batch_size = 10
    candidates = []
    num_batches = (len(papers) + batch_size - 1) // batch_size

    for batch_num in range(num_batches):
        start = batch_num * batch_size
        batch = papers[start : start + batch_size]
        print(f"  Ranking batch {batch_num + 1}/{num_batches}...")
        top = rank_batch(batch, goal, n, use_local, model)
        candidates.extend(top[:n])

    # Deduplicate by filename, keeping first occurrence (highest rank)
    seen = set()
    unique = []
    for c in candidates:
        if c["filename"] not in seen:
            seen.add(c["filename"])
            unique.append(c)

    if len(unique) <= n:
        for i, c in enumerate(unique, 1):
            c["rank"] = i
        return unique

    # Re-rank the surviving candidates
    print(f"  Aggregating {len(unique)} candidates into final top {n}...")
    filename_to_paper = {p["filename"]: p for p in papers}
    candidate_papers = [
        filename_to_paper[c["filename"]]
        for c in unique
        if c["filename"] in filename_to_paper
    ]
    return rank_batch(candidate_papers, goal, n, use_local, model)[:n]


# ---------------------------------------------------------------------------
# Output
# ---------------------------------------------------------------------------

def print_results(top_papers, n):
    print(f"\n=====================================")
    print(f"TOP {n} PAPERS FOR YOUR CURRENT GOAL")
    print(f"=====================================")

    for paper in top_papers:
        rank = paper.get("rank", "?")
        title = paper.get("title", "Unknown Title")
        filename = paper.get("filename", "unknown.pdf")
        reason = paper.get("reason", "No reason provided.")

        print(f"\n#{rank} — {title}")
        print(f"File: {filename}")
        print(f"Why read this first: {reason}")

    print()


def save_markdown(top_papers, output_path, goal, n):
    """Write ranked results to a markdown file."""
    lines = [f"# Top {n} Papers for: {goal}\n"]
    for paper in top_papers:
        rank = paper.get("rank", "?")
        title = paper.get("title", "Unknown Title")
        filename = paper.get("filename", "unknown.pdf")
        reason = paper.get("reason", "No reason provided.")
        lines.append(f"## #{rank} — {title}\n")
        lines.append(f"**File:** `{filename}`\n")
        lines.append(f"**Why read this first:** {reason}\n")
    Path(output_path).write_text("\n".join(lines))
    print(f"Results saved to: {output_path}")


# ---------------------------------------------------------------------------
# BibTeX export
# ---------------------------------------------------------------------------

def _filename_to_cache_entry(cache, filename):
    """Return the cache entry whose 'filename' field matches, or None."""
    for entry in cache.values():
        if entry.get("filename") == filename:
            return entry
    return None


def _parse_authors_year_from_filename(filename):
    """Parse (authors_str, year_str) from '[year] authors - title.pdf' filenames.

    Returns (None, None) when the filename doesn't match the expected pattern.
    """
    m = re.match(r'^\[(\d{4})\]\s+(.+?)\s+-\s+.+\.pdf$', filename, re.IGNORECASE)
    if m:
        return m.group(2), m.group(1)
    return None, None


def _first_author_lastname(authors_str):
    """Return the last name of the first author, lowercased."""
    if not authors_str:
        return "unknown"
    # Drop trailing "et al." to isolate the first author token
    first = re.split(r'\s+et\s+al\.?', authors_str, flags=re.IGNORECASE)[0].strip()
    # "Last1 and Last2" -> take Last1
    first = re.split(r'\s+and\s+', first, flags=re.IGNORECASE)[0].strip()
    parts = first.split()
    return parts[-1].lower() if parts else "unknown"


def _sanitize_citekey(s):
    """Strip characters that are illegal in BibTeX citekeys."""
    return re.sub(r'[^a-zA-Z0-9]', '', s)


def generate_bib_entry(paper, cache, folder_path):
    """Return a BibTeX @misc entry string for a single ranked paper."""
    filename = paper.get("filename", "unknown.pdf")
    title = paper.get("title", "Unknown Title")
    reason = paper.get("reason", "")

    cache_entry = _filename_to_cache_entry(cache, filename)
    year = (cache_entry or {}).get("year")

    authors_from_fn, year_from_fn = _parse_authors_year_from_filename(filename)
    authors = authors_from_fn or "Unknown"
    if not year:
        year = year_from_fn or "Unknown"

    lastname = _first_author_lastname(authors)
    citekey = _sanitize_citekey(lastname) + str(year)
    note = str(Path(folder_path) / filename)

    lines = [
        f"@misc{{{citekey},",
        f"  title  = {{{title}}},",
        f"  author = {{{authors}}},",
        f"  year   = {{{year}}},",
        f"  note   = {{{note}}},",
        f"  annote = {{{reason}}}",
        f"}}",
    ]
    return "\n".join(lines)


def save_bibtex(top_papers, output_path, cache, folder_path):
    """Write ranked results to a BibTeX .bib file."""
    entries = [generate_bib_entry(p, cache, folder_path) for p in top_papers]
    Path(output_path).write_text("\n\n".join(entries) + "\n")
    print(f"BibTeX saved to: {output_path}")


# ---------------------------------------------------------------------------
# Watch mode
# ---------------------------------------------------------------------------

class PaperEventHandler(FileSystemEventHandler):
    """Re-ranks whenever a new PDF lands in the watched folder."""

    DEBOUNCE_SECONDS = 0.5

    def __init__(self, cache, folder_path, goal, n, auto_rename, bibtex_path,
                 use_local, model):
        super().__init__()
        self.cache = cache
        self.folder_path = folder_path
        self.goal = goal
        self.n = n
        self.auto_rename = auto_rename
        self.bibtex_path = bibtex_path
        self.use_local = use_local
        self.model = model
        # Guards against duplicate events fired for the same file
        self._pending = {}
        self._lock = threading.Lock()

    def on_created(self, event):
        if event.is_directory:
            return
        path = Path(event.src_path)
        if path.suffix.lower() != ".pdf":
            return
        # Debounce: cancel any previous timer for this path, start a fresh one
        with self._lock:
            existing = self._pending.pop(str(path), None)
            if existing:
                existing.cancel()
            timer = threading.Timer(
                self.DEBOUNCE_SECONDS, self._process_new_pdf, args=(path,)
            )
            self._pending[str(path)] = timer
            timer.start()

    def _process_new_pdf(self, pdf_path):
        with self._lock:
            self._pending.pop(str(pdf_path), None)

        print(f"\n[watch] New file detected: {pdf_path.name}")

        filename = pdf_path.name
        try:
            file_size = pdf_path.stat().st_size
        except FileNotFoundError:
            print(f"[watch] File disappeared before processing: {pdf_path.name}")
            return

        key = _cache_key(filename, file_size)
        if key in self.cache:
            print(f"[watch] Already cached, skipping: {filename}")
            return

        try:
            title, abstract = extract_paper_info(pdf_path)
            year = None

            if self.auto_rename:
                new_path, year = extract_metadata_and_rename(
                    pdf_path, self.use_local, self.model
                )
                if new_path != pdf_path:
                    filename = new_path.name
                    file_size = new_path.stat().st_size
                    key = _cache_key(filename, file_size)

            self.cache[key] = {
                "filename": filename,
                "file_size": file_size,
                "title": title,
                "abstract": abstract,
                "year": year,
            }
            save_cache(self.folder_path, self.cache)
            print(f"[watch] Indexed: {filename}")
        except ScannedPDFError as e:
            print(f"[watch] Skipping {e} — no extractable text (possibly scanned)")
            return
        except Exception as e:
            print(f"[watch] Could not index {filename}: {e}")
            return

        papers = list(self.cache.values())
        print(f"[watch] Re-ranking {len(papers)} paper(s)...")
        try:
            top_papers = rank_papers(papers, self.goal, self.n, self.use_local, self.model)
        except Exception as e:
            print(f"[watch] Ranking failed: {e}")
            return

        print_results(top_papers, self.n)
        if self.bibtex_path:
            save_bibtex(top_papers, self.bibtex_path, self.cache, self.folder_path)


def run_watch_mode(cache, folder_path, goal, n, auto_rename, bibtex_path, recursive,
                   use_local, model):
    """Start a watchdog Observer and block until KeyboardInterrupt."""
    handler = PaperEventHandler(
        cache, folder_path, goal, n, auto_rename, bibtex_path, use_local, model
    )
    observer = Observer()
    observer.schedule(handler, str(folder_path), recursive=recursive)
    observer.start()
    print("Watch mode active — press Ctrl+C to stop.", file=sys.stderr)
    try:
        while observer.is_alive():
            observer.join(timeout=1)
    except KeyboardInterrupt:
        pass
    finally:
        observer.stop()
        observer.join()
    print("Watcher stopped.")
    sys.exit(0)


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------

def main():
    parser = argparse.ArgumentParser(
        description="Find the most relevant papers for your research goal."
    )
    parser.add_argument("--goal", metavar="TEXT",
                        help="Research goal (skips interactive prompt).")
    parser.add_argument("--top", type=int, default=5, metavar="N",
                        help="Number of top results to return (default: 5).")
    parser.add_argument("--rename-only", action="store_true",
                        help="Rename all PDFs in the folder and exit, skipping ranking.")
    parser.add_argument("--output", metavar="PATH",
                        help="Save ranked results to a markdown file at this path.")
    parser.add_argument("--bibtex", metavar="PATH",
                        help="Save ranked results as a BibTeX .bib file at this path.")
    parser.add_argument("--no-cache", action="store_true",
                        help="Force full re-indexing, ignoring the existing cache.")
    parser.add_argument("--no-rename", action="store_true",
                        help="Disable auto-rename during indexing.")
    parser.add_argument("--watch", action="store_true",
                        help="Stay running and re-rank when new PDFs are added.")
    parser.add_argument("--recursive", action="store_true",
                        help="Watch subdirectories too (only meaningful with --watch).")
    parser.add_argument("--local", action="store_true",
                        help="Route all model calls through a local Ollama instance.")
    parser.add_argument("--model", metavar="NAME",
                        help=(
                            "Model name to use. "
                            f"Defaults to '{DEFAULT_LOCAL_MODEL}' with --local, "
                            f"'{DEFAULT_API_MODEL}' otherwise."
                        ))
    parser.add_argument("--local-model-list", action="store_true",
                        help="List models available in Ollama and exit.")
    parser.add_argument("--version", action="version",
                        version=f"paper_finder v{VERSION}")
    args = parser.parse_args()

    # --local-model-list: no API key, no folder needed — just list and exit
    if args.local_model_list:
        list_local_models()

    # Resolve effective model name
    if args.model:
        model = args.model
    else:
        model = DEFAULT_LOCAL_MODEL if args.local else DEFAULT_API_MODEL

    if not args.local:
        check_api_key()

    # Resolve folder path
    raw_path = input("Enter path to your PDF folder [~/Documents/papers]: ").strip()
    folder_path = Path(raw_path if raw_path else "~/Documents/papers").expanduser()
    if not folder_path.exists():
        print(f"Error: Folder '{folder_path}' does not exist.")
        sys.exit(1)

    # --rename-only: rename everything and exit
    if args.rename_only:
        pdf_files = sorted(folder_path.rglob("*.pdf"))
        if not pdf_files:
            print(f"No PDF files found in '{folder_path}'.")
            sys.exit(0)
        for pdf_path in pdf_files:
            original = pdf_path.name
            try:
                new_path, _ = extract_metadata_and_rename(pdf_path, args.local, model)
                print(f"{original} -> {new_path.name}")
            except ScannedPDFError as e:
                print(f"[warn] Skipping {e} — no extractable text (possibly scanned)")
            except Exception as e:
                print(f"Warning: could not rename {original}: {e}")
        sys.exit(0)

    # Load cache (empty dict if --no-cache)
    cache = {} if args.no_cache else load_cache(folder_path)

    # Scan and index (recursive, with optional auto-rename)
    print(f"\nScanning '{folder_path}' for PDFs...\n")
    auto_rename = not args.no_rename
    scan_and_index(folder_path, cache, auto_rename=auto_rename,
                   use_local=args.local, model=model)
    save_cache(folder_path, cache)

    # Warn about duplicates
    detect_duplicates(cache)

    # Resolve goal
    goal = args.goal
    if not goal:
        print()
        goal = input("What are you currently working on? (1-2 sentences): ").strip()
    if not goal:
        print("Error: Please provide a research goal.")
        sys.exit(1)

    # Rank
    papers = list(cache.values())
    if not papers:
        print("No papers are indexed. Please check your PDF folder.")
        sys.exit(0)

    n = args.top
    backend_label = f"Ollama ({model})" if args.local else f"Claude ({model})"
    print(f"\nRanking {len(papers)} paper(s) using {backend_label}...\n")
    top_papers = rank_papers(papers, goal, n, args.local, model)

    # Display and optionally save
    print_results(top_papers, n)
    if args.output:
        save_markdown(top_papers, args.output, goal, n)
    if args.bibtex:
        save_bibtex(top_papers, args.bibtex, cache, folder_path)

    # Enter watch mode (blocks until Ctrl+C)
    if args.watch:
        run_watch_mode(
            cache=cache,
            folder_path=folder_path,
            goal=goal,
            n=n,
            auto_rename=auto_rename,
            bibtex_path=args.bibtex,
            recursive=args.recursive,
            use_local=args.local,
            model=model,
        )


if __name__ == "__main__":
    main()
