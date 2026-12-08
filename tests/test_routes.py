import unittest
from pathlib import Path
from runpy import run_path


route = run_path(str(Path(__file__).resolve().parents[1] / "routes.py"))["dispatch_route"]


class RouteIdentityTest(unittest.TestCase):
    def test_exact_provider_endpoint_and_transport(self):
        google = "https://generativelanguage.googleapis.com/v1beta"
        mode = "chat_completions"
        ident = route("gemini", google, mode)
        self.assertEqual(ident, f"gemini at {google} ({mode})")
        self.assertEqual(ident, route("gemini", google + "/", mode))
        for args in (("google", google, mode), ("gemini", google + "/openai", mode),
                     ("gemini", google, "anthropic_messages")):
            self.assertNotEqual(route(*args), ident)
        self.assertNotEqual(route("custom", "http://127.0.0.1:4401/v1", mode),
                            route("custom", "http://127.0.0.1:4402/v1", mode))
        self.assertIsNotNone(route("ollama", "http://[::1]:11434/v1", mode))

    def test_ambiguous_or_sensitive_url_is_withheld(self):
        for url in ("", "/v1", "file:///v1", "http://api.example.test/v1",
                    "https://key@example.test/v1", "https://example.test/v1?key=x",
                    "https://example.test/private-token", "https://example.test/v1#x",
                    "https://example.test/v1/../v1", "https://example.test/v1//",
                    "https://example.test:bad/v1", "https://example.test:/", "https://[::1",
                    "https://example.test/v1\n", "https://example.test/%2e/v1"):
            with self.subTest(url=url):
                self.assertIsNone(route("gemini", url, "chat_completions"))
        for provider, mode in ((None, "chat_completions"), ("google cloud", "chat_completions"),
                               ("gemini", "acp"), ("gemini", None)):
            self.assertIsNone(route(provider, "https://example.test/v1", mode))
