import sys
import tempfile
import unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "support"))
from super_magnet import collect, identity, save

class MagnetTests(unittest.TestCase):
    def test_collection(self):
        a = "magnet:?xt=urn:btih:" + "a"*40
        b = "magnet:?xt=urn:btih:" + "b"*40
        links, duplicates = collect([], a + "\n" + b + "\n" + a + "&dn=other")
        self.assertEqual(links, [a,b])
        self.assertEqual(duplicates, 1)
        self.assertEqual("\n".join(links), a+"\n"+b)
    def test_invalid(self):
        self.assertEqual(collect([], "hello magnet:?xt=bad"), ([],0))
    def test_base32(self):
        self.assertEqual(identity("magnet:?xt=urn:btih:"+"A"*32), identity("magnet:?xt=urn:btih:"+"0"*40))
    def test_save(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d)/"state"/"links.json"
            save(p, [])
            self.assertEqual(p.read_text(), "[]")

if __name__ == "__main__":
    unittest.main()
