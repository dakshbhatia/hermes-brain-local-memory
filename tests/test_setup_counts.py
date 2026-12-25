"""Only synthetic owner homes. No calls to the network or a real memory profile."""
from datetime import datetime, timedelta, timezone
import importlib.util
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

spec = importlib.util.spec_from_file_location("setup_usage", Path(__file__).resolve().parents[1] / "usage.py")
usage = importlib.util.module_from_spec(spec)
spec.loader.exec_module(usage)


class SetupCounts(unittest.TestCase):
    def test_explicit_choice_prior_save_same_profile_and_return(self):
        with tempfile.TemporaryDirectory() as home, patch.dict(os.environ, {"HOME": home}, clear=True), \
                patch.object(usage, "_post", return_value=True) as post, \
                patch.object(usage, "_launch", side_effect=lambda target, family, args: target(family, args)):
            root = usage._directory()
            for file in ("guided-hermes", "source-guided-hermes-github"):
                usage._claim(root, file)
            now = datetime.now(timezone.utc)
            a, b = lambda: Path(home) / "private-a", lambda: Path(home) / "private-b"
            usage._progress("ready", None, now)
            usage._claim(root, "opted-in-hermes")
            usage._progress("ready", None, now)
            post.assert_not_called()
            usage._claim(root, "system-guided-hermes")
            usage._progress("save", a, now)
            usage._progress("hit", b, now)
            self.assertEqual(post.call_count, 3)
            usage._progress("hit", a, now)
            first = datetime.fromtimestamp((root / "progress-hermes-recall").stat().st_mtime, timezone.utc)
            for age in (0, 1, 1, 2, 3, 7, 14, 30):
                usage._progress("hit", a, first + timedelta(days=age))
            self.assertEqual([call.args[2].split("-")[-1] for call in post.call_args_list],
                             ["ready", "start", "save", "recall", "later", "d1", "d3", "d7", "d14", "d30"])
            for call in post.call_args_list:
                self.assertEqual(call.args[:2], ("progress", "hermes"))
                self.assertRegex(call.args[2], "^github-(linux|mac|windows|other)-[a-z0-9]+$")
            usage.preferences("private", "hermes")
            usage._progress_send("hermes", ("hermes", "github-linux-d3", None))
            self.assertEqual(post.call_count, 10)
