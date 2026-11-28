"""The documentation for the CLI: docs.list / docs.get, `gpibctl docs`, and the Markdown to
terminal renderer (gpibctl.mdterm).

    python -m unittest discover -s tests
"""

import io
import os
import re
import shutil
import tempfile
import unittest

from test_phase1 import ROOT, Stack, _read  # noqa: F401  (sets sys.path)

from gpibctl import ServerError                                # noqa: E402
from gpibctl import mdterm                                     # noqa: E402
from gpibctl.api import Bench                                  # noqa: E402
from gpibctl.commands import Context, build_parser, run        # noqa: E402

DOCS = os.path.join(ROOT, "docs")


def all_docs():
    for d, _, files in os.walk(DOCS):
        for n in sorted(files):
            if n.endswith(".md"):
                yield os.path.relpath(os.path.join(d, n), DOCS).replace(os.sep, "/")


class Render(unittest.TestCase):
    def test_blocks(self):
        md = ("# Title\n\nSome **bold** and `code` and a [link](other.md#part) and [web](https://x.org).\n\n"
              "## Section\n\n- one\n- two\n  continued\n  - nested\n1. first\n\n```yaml\nkey: 'v'\n```\n\n"
              "| A | B |\n|---|---|\n| 1 | `x \\| y` |\n\n> quoted\n")
        out = mdterm.render(md, 100)
        self.assertIn("TITLE\n=====", out)
        self.assertIn("Some bold and `code` and a link [docs other part] and web <https://x.org>.", out)
        self.assertIn("Section\n-------", out)
        self.assertIn("- one\n- two continued\n  * nested\n1. first", out)
        self.assertIn("    key: 'v'", out)
        self.assertRegex(out, r"A\s+B\n-+\s+-+\n1\s+`x \| y`")
        self.assertIn("  | quoted", out)
        self.assertNotIn("\x1b", out)
        self.assertIn("\x1b[1m", mdterm.render(md, 60, color=True))

    def test_wide_table_becomes_blocks(self):
        md = "| Key | Meaning |\n|---|---|\n| `kind` | " + "word " * 40 + "|\n"
        out = mdterm.render(md, 40)
        self.assertTrue(all(len(line) <= 40 for line in out.splitlines()), out)
        self.assertIn("kind", out)

    def test_every_doc_renders_within_the_width(self):
        for rel in all_docs():
            md = _read(os.path.join(DOCS, *rel.split("/")))
            for width in (60, 100):
                with self.subTest(doc=rel, width=width):
                    out = mdterm.render(md, width)
                    code = set(l.strip() for l in re.findall(r"^```.*?^```", md, re.S | re.M) for l in l.splitlines())
                    long = [l for l in out.splitlines() if len(l) > width and l.strip() not in code
                            and not l.startswith("    ") and " " in l.strip()]
                    self.assertEqual(long, [])

    def test_sections(self):
        md = _read(os.path.join(DOCS, "device-type-format.md"))
        self.assertTrue(mdterm.section(md, "8").startswith("## 8. Controls"))
        self.assertNotIn("## 9.", mdterm.section(md, "8"))
        self.assertIn("### Enum options", mdterm.section(md, "8"))          # subsections come along
        self.assertTrue(mdterm.section(md, "enum options").startswith("### Enum options"))
        self.assertTrue(mdterm.section(md, "8-controls").startswith("## 8. Controls"))
        self.assertIsNone(mdterm.section(md, "no such thing"))
        heads = mdterm.headings(md)
        self.assertIn((2, "8. Controls", "8-controls"), heads)
        self.assertFalse(any(t.startswith("schema") for _, t, _ in heads))   # comments in code aren't headings


class Served(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="gpibremote-test-")
        self.stack = Stack(os.path.join(self.tmp, "data"))
        self.bench = Bench("127.0.0.1", self.stack.port, user="tester")

    def tearDown(self):
        self.bench.close()
        self.stack.stop()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def cli(self, *argv):
        out = io.StringIO()
        ctx = Context(lambda: self.bench, out=out)
        status = run(ctx, build_parser(with_connection=False).parse_args(list(argv)))
        return status, out.getvalue()

    def test_ops(self):
        docs = {d["path"]: d["title"] for d in self.bench.docs()}
        self.assertEqual(docs["adding-a-device.md"], "Adding a device")
        self.assertIn("devices/hp-3457a/README.md", docs)
        self.assertEqual(self.bench.doc("adding-a-device.md"), _read(os.path.join(DOCS, "adding-a-device.md")))
        for bad in ("../README.md", "devices/../../README.md", "nope.md", "/etc/passwd", "api.md/", "C:/x.md"):
            with self.assertRaises(ServerError, msg=bad) as cm:
                self.bench.doc(bad)
            self.assertEqual(cm.exception.code, "not_found")

    def test_cli(self):
        status, out = self.cli("docs")
        self.assertEqual(status, 0, out)
        self.assertIn("from the server", out)
        self.assertIn("hp-3457a", out)
        status, out = self.cli("docs", "format", "8", "--width", "80")
        self.assertEqual(status, 0, out)
        self.assertTrue(out.startswith("8. Controls\n"), out[:200])
        self.assertNotIn("9. Parsing", out)
        status, out = self.cli("docs", "sim", "--toc")
        self.assertIn("Unit tests", out)
        status, out = self.cli("docs", "adding", "--raw")
        self.assertTrue(out.startswith("# Adding a device"))
        status, out = self.cli("docs", "--find", "check_after_set")
        self.assertEqual(status, 0)
        self.assertIn("device-type-format errors:", out)
        status, out = self.cli("docs", "hp-3457a")
        self.assertIn("HP 3457A", out)
        status, out = self.cli("docs", "nonsense")
        self.assertEqual(status, 1)
        self.assertIn("no document", out)
        # Local copies, without asking the server.
        status, out = self.cli("docs", "--local")
        self.assertIn("local copies", out)


if __name__ == "__main__":
    unittest.main()
