import unittest
from samanvay.chainage import parse, parse_range, find_all, format_ch, ChainageMap, Chainage

CASES = [
    ("194+825", 194825), ("194 + 825", 194825), ("km 194.825", 194825), ("Km 194/825", 194825),
    ("194.825", 194825), ("KM 194+825.50", 194826), ("0+000", 0), ("12+005", 12005), ("Km 9.5", 9500),
    ("km 10.05", 10050), ("Ch. 23+400 (design)", 23400), ("at 1+100 LHS", 1100), ("CH 45+000.00", 45000),
    ("Km. 33.200", 33200), ("Design Ch 7+250", 7250), ("12+340.2", 12340), ("999+999", 999999),
    ("(5+600)", 5600), ("km5.600", 5600), ("Chainage: 101+010", 101010),
]
INVALID = ["", "abc", "12+34", "1234+567", "3.14159", "Rs 1,234.56", "2026", "12.5 m", "IRC:SP:84-2019",
           "Table 3.2", "page 194", "12345", "1.2.3", "+825", "10/2026"]


class ChainageTest(unittest.TestCase):
    def test_valid(self):
        for raw, m in CASES:
            with self.subTest(raw=raw):
                c = parse(raw)
                self.assertIsNotNone(c, raw)
                self.assertEqual(c.m, m)

    def test_invalid(self):
        for raw in INVALID:
            with self.subTest(raw=raw):
                self.assertIsNone(parse(raw))

    def test_bare_needs_header(self):
        self.assertIsNone(parse("194825"))
        self.assertEqual(parse("194825", header_says_chainage=True).m, 194825)
        self.assertEqual(parse("12345", header_says_chainage=True).m, 12345)

    def test_ranges(self):
        for raw, a, b in [("10+000 - 12+500", 10000, 12500), ("10+000 – 12+500", 10000, 12500),
                          ("km 10.000 to km 12.500", 10000, 12500), ("10+000to12+500", 10000, 12500),
                          ("From 1+000 TO 2+000", 1000, 2000), ("5+000—6+000", 5000, 6000)]:
            with self.subTest(raw=raw):
                r = parse_range(raw)
                self.assertEqual((r[0].m, r[1].m), (a, b))
        self.assertIsNone(parse_range("10+000"))
        self.assertIsNone(parse_range("10+000 and then at 12+500"))

    def test_system(self):
        self.assertEqual(parse("Existing Ch 10+200").system, "existing")
        self.assertEqual(parse("Design Ch 10+200").system, "design")
        self.assertEqual(parse("10+200").system, "unknown")

    def test_format_roundtrip(self):
        for m in [0, 5, 999, 1000, 194825, 999999, 12005]:
            self.assertEqual(parse(format_ch(m)).m, m)
        self.assertEqual(format_ch(194825), "194+825")
        self.assertEqual(str(Chainage(5600, "x")), "5+600")

    def test_find_all(self):
        self.assertEqual([c.m for c in find_all("Bridge at 10+200, culverts at 11+005 and km 12.300")], [10200, 11005, 12300])

    def test_map(self):
        mp = ChainageMap([(0, 5000, 100), (5000, 9000, 5300)])
        self.assertEqual(mp.to_design(2000), 2100)
        self.assertEqual(mp.to_design(6000), 6300)
        self.assertIsNone(mp.to_design(10000))


if __name__ == "__main__":
    unittest.main()
