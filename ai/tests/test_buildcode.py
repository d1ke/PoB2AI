import base64
import gzip
import unittest

from pob2ai.buildcode import BuildCodeError, decode_build_code, encode_build_code, looks_like_xml

XML = '<?xml version="1.0" encoding="UTF-8"?>\n<PathOfBuilding2><Build level="90" className="Witch"/><Notes>Ünïcødé ✓</Notes></PathOfBuilding2>'


class BuildCodeTest(unittest.TestCase):
    def test_roundtrip(self):
        code = encode_build_code(XML)
        self.assertNotIn("+", code)
        self.assertNotIn("/", code)
        self.assertEqual(decode_build_code(code), XML)

    def test_tolerates_whitespace_and_missing_padding(self):
        code = encode_build_code(XML).rstrip("=")
        wrapped = "\n".join(code[i:i + 40] for i in range(0, len(code), 40))
        self.assertEqual(decode_build_code("  " + wrapped + "\n"), XML)

    def test_accepts_standard_base64_alphabet(self):
        code = encode_build_code(XML).replace("-", "+").replace("_", "/")
        self.assertEqual(decode_build_code(code), XML)

    def test_accepts_gzip_payload(self):
        code = base64.urlsafe_b64encode(gzip.compress(XML.encode("utf-8"))).decode()
        self.assertEqual(decode_build_code(code), XML)

    def test_rejects_garbage(self):
        for bad in ["", "not a code!", "AAAA", base64.urlsafe_b64encode(b"plain text").decode()]:
            with self.subTest(bad=bad), self.assertRaises(BuildCodeError):
                decode_build_code(bad)

    def test_looks_like_xml(self):
        self.assertTrue(looks_like_xml("  \n<PathOfBuilding2/>"))
        self.assertFalse(looks_like_xml(encode_build_code(XML)))


class ResolveRangesTest(unittest.TestCase):
    def test_rolls(self):
        from pob2ai.engine import resolve_ranges

        self.assertEqual(resolve_ranges("Adds (1-3) to (28-40) Lightning Damage"), "Adds 2 to 34 Lightning Damage")
        self.assertEqual(resolve_ranges("+(30-39) to maximum Life", 1), "+39 to maximum Life")
        self.assertEqual(resolve_ranges("+(30-39) to maximum Life", 0), "+30 to maximum Life")
        self.assertEqual(resolve_ranges("(0.5-1.5)% of Damage Leeched", 0.5), "1.0% of Damage Leeched")
        self.assertEqual(resolve_ranges("10% increased Attack Speed"), "10% increased Attack Speed")


if __name__ == "__main__":
    unittest.main()
