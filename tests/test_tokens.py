import unittest
from lsp_workbench.tokens import scan_atoms

class TokensTest(unittest.TestCase):
    def test_skips_punctuation_and_includes_comment_words(self):
        atoms = scan_atoms("class Demo { /*@ requires x > 0; @*/ }")
        self.assertEqual([a.text for a in atoms], ["class", "Demo", "requires", "x", "0"])
        self.assertEqual([a.kind for a in atoms], ["word", "word", "word", "word", "number"])
        self.assertEqual([a.index for a in atoms], [0, 1, 2, 3, 4])
        req = atoms[2]
        self.assertEqual((req.start, req.end), (17, 25))
        self.assertEqual((req.line, req.character), (0, 17))
        self.assertEqual((req.end_line, req.end_character), (0, 25))

    def test_unicode_words(self):
        atoms = scan_atoms("café = naïve_1")
        self.assertEqual([a.text for a in atoms], ["café", "naïve_1"])

    def test_utf16_positions(self):
        atoms = scan_atoms("a = 😀foo")
        foo = atoms[-1]
        self.assertEqual(foo.text, "foo")
        self.assertEqual((foo.line, foo.character), (0, 6))
        self.assertEqual((foo.end_line, foo.end_character), (0, 9))

    def test_empty_and_crlf(self):
        self.assertEqual(scan_atoms(""), [])
        self.assertEqual(scan_atoms("{}();"), [])
        atoms = scan_atoms("a\r\nb c")
        self.assertEqual([(a.text, a.line, a.character) for a in atoms],
                         [("a", 0, 0), ("b", 1, 0), ("c", 1, 2)])
