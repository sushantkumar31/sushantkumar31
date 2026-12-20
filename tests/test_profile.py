import io
import json
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

from scripts import update_profile as u


class Profile(unittest.TestCase):
    def test_language_bar(self):
        from collections import Counter
        from xml.etree import ElementTree
        labels, svg = u.language_chart(Counter(Python=804, JavaScript=196))
        bars = ElementTree.fromstring(svg).findall("{*}g/{*}rect")
        self.assertEqual([b.get("width") for b in bars], ["8040", "1960"])
        self.assertEqual(labels[0][1], "80.4%")

    def test_filter_before_download(self):
        def row(name, **kw):
            return dict(dict(name=name, private=False, archived=False, fork=False,
                             disabled=False, size=1, default_branch="main"), **kw)
        rows = [dict(name=x.upper()) for x in u.C["exclude"] + [u.C["owner"]]]
        rows += [row("a", fork=True), row("b", archived=True), row("c", size=0),
                 row("d", private=True), row("Real")]
        with patch.object(u, "download", return_value=json.dumps(rows)):
            self.assertEqual(list(u.discover()), [("Real", "main")])
        for n in u.C["exclude"]:
            with self.assertRaises(ValueError):
                list(u.sources(n, "main"))
            self.assertNotIn(n.lower(), u.render([dict(name=n)]).lower())

    def test_archive_is_data(self):
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as z:
            z.writestr("r-main/app.py", "import torch\nraise Exception()")
            z.writestr("r-main/vendor/x.js", "import 'react'")
            z.writestr("r-main/requirements.txt", "flask")
        with patch.object(u, "download", return_value=buf.getvalue()):
            p = u.analyze("Real", u.sources("Real", "main"))
        self.assertEqual(p["skills"], {"Python", "PyTorch"})
        self.assertFalse(p["eligible"])

    def test_rank_and_cap(self):
        files = [("a.py", "def f():\n    pass\n" * 35)]
        records = [u.analyze(f"Repo{i}", files) for i in range(7)]
        records.append(u.analyze("practice", files))
        records.append(u.analyze("Winner", files + [("tests/test_x.py", "assert True")]))
        md = u.render(records)
        self.assertEqual(md.count("**["), 6)
        self.assertLess(md.index("[Winner]"), md.index("[Repo0]"))
        self.assertNotIn("[practice]", md)
        self.assertIn("100.0%", md)

    def test_preservation_and_removal(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(u, "discover", return_value=[("A","main")]):
            path = Path(tmp) / "README.md"
            path.write_bytes(("before\r\n" + u.START + "old" + u.END + "\nafter").encode())
            with patch.object(u, "sources", return_value=[("app.py", "import torch")]):
                u.update(path)
                initial = path.read_bytes()
                self.assertIn(b"PyTorch", initial)
                with patch.object(Path, "replace", side_effect=AssertionError):
                    u.update(path)
            with patch.object(u, "sources", side_effect=TimeoutError):
                with self.assertRaises(TimeoutError):
                    u.update(path)
            self.assertEqual(path.read_bytes(), initial)
            with patch.object(u, "sources", return_value=[("app.py", "print(1)")]):
                u.update(path)
            self.assertNotIn(b"PyTorch", path.read_bytes())
            self.assertTrue(path.read_bytes().startswith(b"before\r\n"))
            self.assertTrue(path.read_bytes().endswith(b"\nafter"))

    def test_bad_markers(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "README.md"
            p.write_text(u.START)
            with self.assertRaises(ValueError):
                u.update(p)
            self.assertEqual(p.read_text(), u.START)
