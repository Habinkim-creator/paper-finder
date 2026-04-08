import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from paper_finder import generate_bib_entry

# Two minimal cache entries mirroring the renamed-filename format
_CACHE = {
    "[2019] Amard et al. - Sedimentary Cycles in Deep Time.pdf:11111": {
        "filename": "[2019] Amard et al. - Sedimentary Cycles in Deep Time.pdf",
        "file_size": 11111,
        "title": "Sedimentary Cycles in Deep Time",
        "abstract": "...",
        "year": "2019",
    },
    "[2021] Smith and Jones - Stratigraphic Inversion Methods.pdf:22222": {
        "filename": "[2021] Smith and Jones - Stratigraphic Inversion Methods.pdf",
        "file_size": 22222,
        "title": "Stratigraphic Inversion Methods",
        "abstract": "...",
        "year": "2021",
    },
}

_PAPER1 = {
    "rank": 1,
    "filename": "[2019] Amard et al. - Sedimentary Cycles in Deep Time.pdf",
    "title": "Sedimentary Cycles in Deep Time",
    "reason": "Directly covers the cyclostratigraphy methods central to the study.",
}

_PAPER2 = {
    "rank": 2,
    "filename": "[2021] Smith and Jones - Stratigraphic Inversion Methods.pdf",
    "title": "Stratigraphic Inversion Methods",
    "reason": "Provides inversion techniques applicable to the dataset.",
}


def test_citekey_et_al():
    bib = generate_bib_entry(_PAPER1, _CACHE, "/papers")
    assert "amard2019" in bib


def test_citekey_two_authors():
    bib = generate_bib_entry(_PAPER2, _CACHE, "/papers")
    assert "smith2021" in bib


def test_title_field():
    bib = generate_bib_entry(_PAPER1, _CACHE, "/papers")
    assert "Sedimentary Cycles in Deep Time" in bib


def test_annote_field():
    bib = generate_bib_entry(_PAPER1, _CACHE, "/papers")
    assert "cyclostratigraphy methods central to the study" in bib


def test_note_contains_filename():
    bib = generate_bib_entry(_PAPER2, _CACHE, "/papers")
    assert "[2021] Smith and Jones - Stratigraphic Inversion Methods.pdf" in bib


def test_misc_entry_type():
    bib = generate_bib_entry(_PAPER1, _CACHE, "/papers")
    assert bib.startswith("@misc{")
