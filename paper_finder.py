#!/usr/bin/env python3
import argparse
import os
import re
import sys
import json
from collections import defaultdict
from pathlib import Path

import pdfplumber
import anthropic
from dotenv import load_dotenv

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


def extract_metadata_and_rename(pdf_path):
    """Extract year/authors/title via Claude, rename the file, and return (new_path, year)."""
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

    client = anthropic.Anthropic()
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

    message = client.messages.create(
        model="claude-haiku-4-5-20251001",
        max_tokens=200,
        messages=[{"role": "user", "content": prompt}],
    )

    raw = message.content[0].text.strip()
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


def scan_and_index(folder, cache, auto_rename=True):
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
                new_path, year = extract_metadata_and_rename(pdf_path)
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

def rank_batch(client, papers, goal, n=5):
    """Ask Claude to pick the top n most relevant papers from a list."""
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

    message = client.messages.create(
        model="claude-haiku-4-5-20251001",
        max_tokens=1024,
        messages=[{"role": "user", "content": prompt}],
    )

    raw = message.content[0].text.strip()
    # Strip markdown code fences if Claude added them anyway
    if raw.startswith("```"):
        lines = raw.splitlines()
        raw = "\n".join(lines[1:-1] if lines[-1].strip() == "```" else lines[1:])

    return json.loads(raw)["top_papers"]


def rank_papers(papers, goal, n=5):
    """Rank all papers, batching in groups of 10 when necessary."""
    client = anthropic.Anthropic()

    if len(papers) <= 10:
        return rank_batch(client, papers, goal, n)[:n]

    # Process in batches of 10
    batch_size = 10
    candidates = []
    num_batches = (len(papers) + batch_size - 1) // batch_size

    for batch_num in range(num_batches):
        start = batch_num * batch_size
        batch = papers[start : start + batch_size]
        print(f"  Ranking batch {batch_num + 1}/{num_batches}...")
        top = rank_batch(client, batch, goal, n)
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
    return rank_batch(client, candidate_papers, goal, n)[:n]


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
    parser.add_argument("--no-cache", action="store_true",
                        help="Force full re-indexing, ignoring the existing cache.")
    parser.add_argument("--no-rename", action="store_true",
                        help="Disable auto-rename during indexing.")
    parser.add_argument("--version", action="version",
                        version=f"paper_finder v{VERSION}")
    args = parser.parse_args()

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
                new_path, _ = extract_metadata_and_rename(pdf_path)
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
    scan_and_index(folder_path, cache, auto_rename=auto_rename)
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
    print(f"\nRanking {len(papers)} paper(s) using Claude...\n")
    top_papers = rank_papers(papers, goal, n)

    # Display and optionally save
    print_results(top_papers, n)
    if args.output:
        save_markdown(top_papers, args.output, goal, n)


if __name__ == "__main__":
    main()
