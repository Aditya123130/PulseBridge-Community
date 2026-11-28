"""Repository links must resolve inside the maintained source root."""
import contextlib
import io
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from tools import repository_integrity as checker


class RepositoryContainmentTests(unittest.TestCase):
    def check_link(self, target, symlink=False):
        with tempfile.TemporaryDirectory() as directory:
            parent = Path(directory)
            root = parent / "repository"
            root.mkdir()
            outside = parent / "outside.md"
            outside.write_text("outside")
            (root / "inside.md").write_text("inside")
            if symlink:
                (root / "escape.md").symlink_to(outside)
            (root / "README.md").write_text("[link](" + target + ")")
            output = io.StringIO()
            with patch.object(checker, "ROOT", root), patch.object(checker, "REQUIRED_PATHS", ()), contextlib.redirect_stdout(output):
                result = checker.main()
            return result, output.getvalue()

    def test_existing_parent_path_is_rejected(self):
        result, output = self.check_link("../outside.md")
        self.assertEqual(result, 1)
        self.assertIn("escapes repository", output)

    def test_percent_encoded_traversal_is_rejected(self):
        result, output = self.check_link("%2e%2e/outside.md")
        self.assertEqual(result, 1)
        self.assertIn("escapes repository", output)

    def test_symlink_to_existing_outside_file_is_rejected(self):
        result, output = self.check_link("escape.md", symlink=True)
        self.assertEqual(result, 1)
        self.assertIn("escapes repository", output)

    def test_internal_parent_component_is_allowed(self):
        result, output = self.check_link("sub/../inside.md")
        self.assertEqual(result, 0, output)

    def test_repository_root_relative_link_is_allowed(self):
        result, output = self.check_link("/inside.md")
        self.assertEqual(result, 0, output)

    def test_missing_internal_target_is_reported(self):
        result, output = self.check_link("missing.md")
        self.assertEqual(result, 1)
        self.assertIn("broken local Markdown link", output)
