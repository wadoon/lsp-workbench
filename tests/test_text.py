import unittest
from lsprotocol.types import Position, Range
from lsp_workbench.text import LineIndex, split_lines_content


def _unchecked_position(line: int, character: int) -> Position:
    # lsprotocol 2025.0.0 validates unsigned ints at construction; build an
    # unvalidated instance so negative inputs can still exercise clamping.
    position = object.__new__(Position)
    object.__setattr__(position, "line", line)
    object.__setattr__(position, "character", character)
    return position


class TextTest(unittest.TestCase):
    def test_ascii_roundtrip(self):
        idx = LineIndex.from_text("abc\ndef\n")
        self.assertEqual(idx.offset_to_position(0), Position(0, 0))
        self.assertEqual(idx.offset_to_position(4), Position(1, 0))
        self.assertEqual(idx.position_to_offset(Position(1, 2)), 6)
        self.assertEqual(idx.offset_to_position(8), Position(2, 0))
        self.assertEqual(idx.line_count, 3)

    def test_crlf_excludes_cr_from_content(self):
        idx = LineIndex.from_text("a\r\nb")
        self.assertEqual(idx.line_text(0), "a")
        self.assertEqual(idx.line_offset(1), 3)
        self.assertEqual(idx.offset_to_position(3), Position(1, 0))
        self.assertEqual(idx.position_to_offset(Position(0, 1)), 1)
        self.assertEqual(idx.position_to_offset(Position(0, 2)), 1)  # clamps to line end

    def test_utf16_surrogate_pairs(self):
        idx = LineIndex.from_text("x😀y")
        self.assertEqual(idx.offset_to_position(1), Position(0, 1))
        self.assertEqual(idx.offset_to_position(2), Position(0, 3))
        self.assertEqual(idx.position_to_offset(Position(0, 3)), 2)
        self.assertEqual(idx.position_to_offset(Position(0, 2)), 1)  # inside pair -> codepoint start

    def test_clamping_and_ranges(self):
        idx = LineIndex.from_text("a😀\nb")
        self.assertEqual(idx.position_to_offset(Position(0, 99)), 2)
        # Out-of-range lines clamp to the document end in Python offsets
        # (slice-safe for non-BMP text, where len(text) != UTF-16 length).
        self.assertEqual(idx.position_to_offset(Position(99, 0)), 4)
        self.assertEqual(idx.position_to_offset(Position(99, 0)), len("a😀\nb"))
        self.assertEqual(idx.offset_to_position(4), Position(1, 1))
        self.assertEqual(idx.position_to_offset(_unchecked_position(-1, -1)), 0)
        self.assertEqual(idx.offsets_to_range(0, 2), Range(Position(0, 0), Position(0, 3)))
        self.assertEqual(idx.range_offsets(Range(Position(0, 0), Position(0, 3))), (0, 2))

    def test_edges(self):
        self.assertEqual(split_lines_content("a\r\nb"), ["a", "b"])
        self.assertEqual(split_lines_content("abc\ndef\n"), ["abc", "def", ""])
        self.assertEqual(LineIndex.from_text("").line_count, 1)
        idx = LineIndex.from_text("a😀\nb")
        self.assertEqual(idx.position_to_offset(Position(1, 0)), 3)
        self.assertEqual(idx.offset_to_position(-5), Position(0, 0))
        self.assertEqual(idx.offset_to_position(99), Position(1, 1))
        self.assertEqual(
            idx.range_offsets(Range(Position(0, 1), Position(1, 1))), (1, 4)
        )
