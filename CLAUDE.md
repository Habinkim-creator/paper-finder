# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Setup

```bash
python3 -m venv venv
source venv/bin/activate
pip install -r requirements.txt
export ANTHROPIC_API_KEY=your_key_here
```

## Running

```bash
python paper_finder.py
```

No build, lint, or test tooling is configured.

## Architecture

Single-file application (`paper_finder.py`, ~260 lines) with four layers:

**Database layer** — SQLite at `~/.paper_finder/index.db`. Deduplicates papers by `filename + file_size`. Schema: `papers(id, filename, file_size, title, abstract)`.

**PDF processing** — `pdfplumber` extracts text. Title comes from PDF metadata or first non-empty line. Abstract is first 500 words of full text.

**Ranking engine** — Uses `claude-haiku-4-5-20251001`. Papers are batched in groups of 10. For >10 papers: rank each batch independently, deduplicate candidates, then re-rank the survivors to produce a final top 5.

**CLI** — Interactive prompts for folder path and research goal. Scans → indexes → ranks → displays top 5 with explanations.

## Key Constants

- Model: `claude-haiku-4-5-20251001` (in `rank_batch`, line ~148)
- Batch size: 10 papers (in `rank_papers`, line ~170)
- Top-N results: 5 (hardcoded in prompts)
- Claude response format: JSON with markdown fence stripping for robustness
