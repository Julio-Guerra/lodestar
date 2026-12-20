"""The PR template: a short part for human reviewers, then a collapsed handover block for coding agents, and the
contributor docs that point to it. Run: python3 -m unittest -v tests.test_pr_template"""
import re, unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TEMPLATE = ROOT / ".github" / "pull_request_template.md"


def flat(text):
    return " ".join(text.split())


def visible(text):
    """The template without its HTML comments, which GitHub doesn't render."""
    return re.sub(r"<!--.*?-->", "", text, flags=re.S)


class TestPrTemplate(unittest.TestCase):
    def setUp(self):
        self.text = visible(TEMPLATE.read_text(encoding="utf-8"))

    def test_human_sections_in_order(self):
        """Why comes before What, and How holds the design choices, testing, docs and follow-ups."""
        headings = re.findall(r"^(#{2,3} .+?)\s*$", self.text.split("<details>")[0], flags=re.M)
        self.assertEqual(headings, [
            "## TL;DR", "## Why", "## What", "## How", "### Design choices", "### Testing", "### Docs",
            "### Out of scope / follow-ups",
        ])

    def test_tldr_bullets(self):
        """The TL;DR says the outcome, the risk, where to look and what the human checked, in that order."""
        tldr = self.text.split("## TL;DR")[1].split("\n## ")[0]
        labels = re.findall(r"^- \*\*(.+?):\*\*", tldr, flags=re.M)
        self.assertEqual(labels, ["Outcome", "Risk", "Review focus", "Human check"])
        self.assertIn("rollback", tldr.lower())

    def test_agent_handover_block(self):
        """One collapsed block after the human part, with everything an agent needs to pick the PR up."""
        self.assertEqual(self.text.count("<details>"), 1)
        self.assertEqual(self.text.count("</details>"), 1)
        block = self.text.split("<details>")[1].split("</details>")[0]
        summary = re.search(r"<summary>(.*?)</summary>", block, flags=re.S)
        self.assertIsNotNone(summary)
        self.assertIn("Agent handover", summary.group(1))
        self.assertGreater(self.text.index("<details>"), self.text.index("### Out of scope / follow-ups"))
        lower = block.lower()
        for field in ("revision", "source of truth", "verify", "map", "decisions", "constraints", "deviations",
                      "open questions", "next action"):
            self.assertIn(field, lower, field)

    def test_docs_point_to_template(self):
        """Contributors and agents are sent to the template; agents learn `--body` bypasses it and leave the
        Human check to the human."""
        contributing = flat((ROOT / "CONTRIBUTING.md").read_text(encoding="utf-8"))
        agents = flat((ROOT / "AGENTS.md").read_text(encoding="utf-8"))
        self.assertIn("pull_request_template.md", contributing)
        self.assertIn("pull_request_template.md", agents)
        self.assertIn("--body", agents)
        self.assertIn("Human check", agents)


if __name__ == "__main__":
    unittest.main()
