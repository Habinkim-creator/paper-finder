#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

# ---------------------------------------------------------------------------
# 1. Check Python 3.9+
# ---------------------------------------------------------------------------
if ! command -v python3 &>/dev/null; then
    echo "Error: python3 is not installed or not on PATH."
    echo "Install Python 3.9 or later from https://www.python.org/downloads/"
    exit 1
fi

PYTHON_VERSION=$(python3 -c 'import sys; print(f"{sys.version_info.major}.{sys.version_info.minor}")')
PYTHON_MAJOR=$(python3 -c 'import sys; print(sys.version_info.major)')
PYTHON_MINOR=$(python3 -c 'import sys; print(sys.version_info.minor)')

if [ "$PYTHON_MAJOR" -lt 3 ] || { [ "$PYTHON_MAJOR" -eq 3 ] && [ "$PYTHON_MINOR" -lt 9 ]; }; then
    echo "Error: Python 3.9 or later is required (found $PYTHON_VERSION)."
    echo "Install a newer version from https://www.python.org/downloads/"
    exit 1
fi

echo "✓ Python $PYTHON_VERSION found"

# ---------------------------------------------------------------------------
# 2. Create virtual environment
# ---------------------------------------------------------------------------
VENV_DIR="$SCRIPT_DIR/venv"

if [ ! -d "$VENV_DIR" ]; then
    echo "Creating virtual environment at $VENV_DIR..."
    python3 -m venv "$VENV_DIR"
    echo "✓ Virtual environment created"
else
    echo "✓ Virtual environment already exists"
fi

# ---------------------------------------------------------------------------
# 3. Install dependencies
# ---------------------------------------------------------------------------
echo "Installing dependencies from requirements.txt..."
"$VENV_DIR/bin/pip" install --quiet --upgrade pip
"$VENV_DIR/bin/pip" install --quiet -r "$SCRIPT_DIR/requirements.txt"
echo "✓ Dependencies installed"

# ---------------------------------------------------------------------------
# 4. Create .env from .env.example if missing
# ---------------------------------------------------------------------------
ENV_FILE="$SCRIPT_DIR/.env"
ENV_EXAMPLE="$SCRIPT_DIR/.env.example"

if [ ! -f "$ENV_FILE" ]; then
    if [ -f "$ENV_EXAMPLE" ]; then
        cp "$ENV_EXAMPLE" "$ENV_FILE"
        echo "✓ Created .env from .env.example"
    else
        echo "ANTHROPIC_API_KEY=your-api-key-here" > "$ENV_FILE"
        echo "✓ Created empty .env"
    fi
else
    echo "✓ .env already exists"
fi

# ---------------------------------------------------------------------------
# 5. Create papers/ folder if missing
# ---------------------------------------------------------------------------
PAPERS_DIR="$SCRIPT_DIR/papers"

if [ ! -d "$PAPERS_DIR" ]; then
    mkdir -p "$PAPERS_DIR"
    echo "✓ Created papers/ folder"
else
    echo "✓ papers/ folder already exists"
fi

# ---------------------------------------------------------------------------
# Next steps
# ---------------------------------------------------------------------------
echo ""
echo "============================================"
echo " Setup complete! Next steps:"
echo "============================================"
echo ""
echo "  1. Add your Anthropic API key to .env:"
echo "       $ENV_FILE"
echo "     Replace 'your-api-key-here' with your actual key."
echo ""
echo "  2. Drop PDF files into the papers/ folder:"
echo "       $PAPERS_DIR"
echo ""
echo "  3. Run the tool:"
echo "       ./run.sh"
echo ""
echo "  Optional flags:"
echo "    --goal \"your research topic\"   skip the interactive prompt"
echo "    --top N                         return N results (default 5)"
echo "    --output results.md             save results to a markdown file"
echo "    --no-rename                     skip auto-renaming PDFs"
echo "    --rename-only                   rename PDFs and exit"
echo "    --no-cache                      force full re-indexing"
echo ""
