"""Contract and negative controls for OpenAI timeout normalization."""

from __future__ import annotations

import json
import subprocess
import sys
import unittest
from pathlib import Path


BUILD = Path(__file__).resolve().parent
LAB = BUILD / "timeout_lab.py"
CONTRACT_NAMES = (
    "sync_read",
    "sync_connect",
    "async_read",
    "async_connect",
    "sync_reject",
    "async_reject",
)


def _run(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(LAB), *args],
        cwd=str(BUILD),
        capture_output=True,
        text=True,
        check=False,
        timeout=300,
    )


class TimeoutNormalizeTests(unittest.TestCase):
    def test_contract_passes(self) -> None:
        completed = _run()
        self.assertEqual(completed.returncode, 0, completed.stderr + completed.stdout)
        self.assertEqual(completed.stderr, "")
        print(completed.stdout, end="", flush=True)
        report = json.loads(completed.stdout)
        self.assertTrue(report["ok"])
        self.assertEqual(report["pin"]["version"], "1.109.0")
        self.assertEqual(report["pin"]["sha"], "5d5e3685c1d52841082c199a88f8190f35e7be9b")
        self.assertEqual(report["provider"], "openai")
        names = [case["name"] for case in report["cases"]]
        self.assertEqual(names, list(CONTRACT_NAMES))
        self.assertTrue(all(case["ok"] for case in report["cases"]))
        by_name = {case["name"]: case for case in report["cases"]}
        for name in ("sync_read", "sync_connect", "async_read", "async_connect"):
            self.assertEqual(by_name[name]["observed"]["type"], "litellm.Timeout")
            self.assertEqual(by_name[name]["observed"]["provider"], "openai")
            self.assertTrue(str(by_name[name]["observed"]["path"]).endswith("/chat/completions"))
        for name in ("sync_reject", "async_reject"):
            self.assertEqual(by_name[name]["observed"]["type"], "litellm.BadRequestError")
            self.assertNotEqual(by_name[name]["observed"]["type"], "litellm.Timeout")
        self.assertNotIn("mock_completion", completed.stdout)
        self.assertNotIn("missing_choice", completed.stdout)

    def test_unmapped_timeout_expectation_fails(self) -> None:
        completed = _run("--expect-base")
        self.assertEqual(completed.returncode, 1, completed.stdout)
        self.assertEqual(completed.stderr, "")
        print(completed.stdout, end="", flush=True)
        report = json.loads(completed.stdout)
        self.assertFalse(report["ok"])
        by_name = {case["name"]: case for case in report["cases"]}
        self.assertFalse(by_name["sync_read"]["ok"])
        self.assertEqual(by_name["sync_read"]["expected"]["type"], "openai.APITimeoutError")
        self.assertEqual(by_name["sync_read"]["observed"]["type"], "litellm.Timeout")
        self.assertFalse(by_name["async_read"]["ok"])
        self.assertEqual(by_name["async_read"]["observed"]["type"], "litellm.Timeout")
        self.assertTrue(by_name["sync_reject"]["ok"])
        self.assertTrue(by_name["async_reject"]["ok"])


if __name__ == "__main__":
    unittest.main()
