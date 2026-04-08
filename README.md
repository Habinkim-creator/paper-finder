# Paper Finder

Paper Finder is a command-line tool that scans a local folder of academic PDFs, extracts their titles and abstracts, and uses the Claude API to rank them by relevance to your current research goal. It also automatically renames files into a clean `[year] author - title.pdf` format on first scan, making your library easier to navigate. Everything runs locally — your PDFs never leave your machine.

## Demo

[![asciicast](https://asciinema.org/a/MSI34SrVa1SGXeEU)](https://asciinema.org/a/MSI34SrVa1SGXeEU)

## Requirements

- macOS or Linux (Windows requires WSL)
- Python 3.9 or higher
- An Anthropic API key with available credits — get one at [console.anthropic.com](https://console.anthropic.com)

## Installation

1. Clone or download this folder to your machine.

2. Run the installer:
   ```bash
   bash install.sh
   ```
   This will create a virtual environment, install all dependencies, create a `papers/` folder, and copy `.env.example` to `.env`.

3. Open `.env` and replace the placeholder with your real API key:
   ```
   ANTHROPIC_API_KEY=sk-ant-...
   ```

## Usage

Run the tool with:
```bash
./run.sh
```

You will be prompted for the path to your PDF folder and your research goal.

### All flags

**Basic usage — interactive prompts for folder and goal:**
```bash
./run.sh
```

**Pass your research goal directly (skips the prompt):**
```bash
./run.sh --goal "I'm studying transformer attention mechanisms for long-context NLP"
```

**Return more or fewer results (default is 5):**
```bash
./run.sh --top 10
```

**Rename all PDFs to `[year] author - title.pdf` and exit without ranking:**
```bash
./run.sh --rename-only
```

**Save the ranked results to a markdown file:**
```bash
./run.sh --output results.md
```

**Force a full re-index, ignoring the cache:**
```bash
./run.sh --no-cache
```

**Skip auto-renaming during indexing:**
```bash
./run.sh --no-rename
```

Flags can be combined:
```bash
./run.sh --goal "causal inference in observational studies" --top 3 --output top3.md --no-rename
```

### Local model

You can skip the Anthropic API entirely and run all model calls through a local [Ollama](https://ollama.com) instance. Ollama must already be installed and running (`ollama serve`).

**Run with a local model (defaults to `llama3`):**
```bash
python paper_finder.py --goal "plasma initiation" --local --model llama3
```

**Choose a different local model:**
```bash
python paper_finder.py --goal "plasma initiation" --local --model mistral
```

**List models you have pulled in Ollama:**
```bash
python paper_finder.py --local-model-list
```

When `--local` is set, `ANTHROPIC_API_KEY` is not required and is never read.

## Papers Folder

Drop your PDF files into the `papers/` folder before running. Subfolders are supported — the tool scans recursively, so you can organise papers into subdirectories however you like.

On first run, each PDF is automatically renamed to:
```
[2023] Smith et al - Attention Is All You Need.pdf
```

The original file is replaced in-place. If the tool cannot extract enough metadata to rename a file confidently, it will skip that file and print a warning.

## Caching

After the first scan, Paper Finder saves a cache of each PDF's extracted text and metadata to `papers/.index_cache.json`. On subsequent runs, any file whose name and size haven't changed is loaded from cache instead of being re-read, which makes repeat runs much faster.

Use `--no-cache` to force a full re-index — for example, after moving files from another location or if the cache becomes inconsistent:

```bash
./run.sh --no-cache
```

The cache file is hidden (prefixed with `.`) and safe to delete at any time; it will be rebuilt on the next run.

## Sharing With Others

To give Paper Finder to someone else:

1. Zip the project folder. You can include your `papers/` folder or leave it empty.
2. The recipient unzips it and runs:
   ```bash
   bash install.sh
   ```
3. They open `.env` and add their own API key:
   ```
   ANTHROPIC_API_KEY=sk-ant-...
   ```
4. They drop their PDFs into `papers/` and run `./run.sh`.

**Note:** The tool runs on macOS and Linux only. Windows users need WSL (Windows Subsystem for Linux) — native Windows is not supported.

## API Cost

Paper Finder uses `claude-haiku-4-5` for both PDF renaming and paper ranking. Haiku is Anthropic's fastest and least expensive model.

Rough estimates:
- **Renaming** — one API call per PDF (first run only, cached afterwards). ~$0.001 per paper.
- **Ranking** — one call per batch of 10 papers, plus one aggregation call for libraries over 10 papers. ~$0.002–$0.005 per run.

A typical run over a 50-paper library costs well under **$0.10**, and repeat runs over the same library cost almost nothing thanks to caching.

## Troubleshooting

**`ANTHROPIC_API_KEY is not set` error**
Open `.env` in the project root and make sure it contains your key with no extra spaces:
```
ANTHROPIC_API_KEY=sk-ant-...
```
Alternatively, export it in your shell before running: `export ANTHROPIC_API_KEY=sk-ant-...`

**`No PDF files found`**
Make sure your PDFs are inside the folder you entered at the prompt (default `~/Documents/papers`). The tool scans recursively, so subdirectories are fine, but the top-level folder itself must exist and contain at least one `.pdf` file.

**Rename not working**
Renaming requires a successful Claude API call and write permission on the file. Check that:
- Your API key is valid and has credits.
- You are not running the tool on a read-only filesystem or a folder synced by a cloud service that locks files.
- The PDF is not open in another application.

**Cache is stale after moving files**
The cache key is based on filename and file size. If you move files from another location or rename them outside of Paper Finder, the cache will not recognise them and will re-index them on the next run. If you want to force a clean slate, run:
```bash
./run.sh --no-cache
```
Or delete `papers/.index_cache.json` directly.
