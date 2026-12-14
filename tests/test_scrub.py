import unittest
from pathlib import Path
from lsp_workbench.scrub import WorkspaceScrubber

class ScrubTest(unittest.TestCase):
    def setUp(self):
        self.root = Path("/tmp/ws")
        self.scrub = WorkspaceScrubber(self.root)

    def test_paths_and_root(self):
        self.assertEqual(self.scrub.scrub_text("see /tmp/ws/src/A.java:3"), "see src/A.java:3")
        self.assertEqual(self.scrub.scrub_text("root /tmp/ws"), "root .")
        self.assertEqual(self.scrub.scrub_text("root /tmp/ws/"), "root .")

    def test_file_uris(self):
        self.assertEqual(self.scrub.scrub_text("file:///tmp/ws/src/A.java"), "src/A.java")
        self.assertEqual(self.scrub.scrub_text("file:///tmp/ws"), ".")

    def test_outside_and_lookalike_unchanged(self):
        self.assertEqual(self.scrub.scrub_text("/tmp/ws-other/A.java"), "/tmp/ws-other/A.java")
        self.assertEqual(self.scrub.scrub_text("/tmp/other/A.java"), "/tmp/other/A.java")

    def test_recursive_scrub(self):
        value = {"uri": "file:///tmp/ws/a", "/tmp/ws/key": ["/tmp/ws/b", 7, ("/tmp/ws/c",)]}
        self.assertEqual(self.scrub.scrub(value),
                         {"uri": "a", "key": ["b", 7, ("c",)]})

    def test_filesystem_root_is_not_scrubbed(self):
        self.assertEqual(WorkspaceScrubber(Path("/")).scrub_text("/a/b"), "/a/b")
