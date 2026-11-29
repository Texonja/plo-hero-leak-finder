import unittest
from pathlib import Path

from leakfinder.critique import evidence_label
from leakfinder.home import SUITS


ROOT = Path(__file__).resolve().parents[1]


def text_sources_and_docs():
    paths = set()
    for folder in ("leakfinder", "pilots", "tests"):
        paths.update((ROOT / folder).rglob("*.py"))
    paths.update(ROOT.glob("*.py"))
    paths.update(ROOT.glob("*.pyw"))
    paths.update(ROOT.glob("*.bat"))
    paths.update(ROOT.glob("*.cmd"))
    paths.update(ROOT / name for name in ("README.md", "SOURCES.txt", "START-HERE.txt"))
    for folder in (ROOT / "docs", ROOT / "demo"):
        if folder.exists():
            paths.update(path for path in folder.rglob("*") if path.suffix.lower() in {
                ".md", ".txt", ".rst", ".html"
            })
    return sorted(path for path in paths if path.is_file())


class TextEncodingTests(unittest.TestCase):
    def test_source_and_documentation_lines_have_no_cp1252_mojibake(self):
        problems = []
        for path in text_sources_and_docs():
            text = path.read_text(encoding="utf8")
            for number, line in enumerate(text.splitlines(), 1):
                if line.isascii():
                    continue
                try:
                    recovered = line.encode("cp1252").decode("utf8")
                except (UnicodeEncodeError, UnicodeDecodeError):
                    continue
                if recovered != line:
                    problems.append(f"{path.relative_to(ROOT)}:{number}")
        self.assertEqual(problems, [], "Reversible cp1252-to-UTF-8 mojibake: " + ", ".join(problems))

    def test_hand_list_uses_the_four_utf8_suit_symbols(self):
        self.assertEqual({key: value[0] for key, value in SUITS.items()}, {
            "s": "♠", "h": "♥", "d": "♦", "c": "♣"
        })
        source = (ROOT / "leakfinder" / "home.py").read_text(encoding="utf8")
        self.assertIn('text="◀ Previous"', source)
        self.assertIn('text="Next ▶"', source)

    def test_critique_badges_name_the_street_or_are_omitted(self):
        self.assertEqual(evidence_label("preflop_fold_supported_open"), "Preflop critique")
        self.assertEqual(evidence_label("flop_cbet_stackoff_bound"), "Flop critique")
        self.assertEqual(evidence_label("turn_fold_guaranteed_share"), "Turn critique")
        self.assertEqual(evidence_label("river_fold_near_nuts"), "River value review")
        self.assertIsNone(evidence_label("unclassified_rule"))


if __name__ == "__main__":
    unittest.main()
