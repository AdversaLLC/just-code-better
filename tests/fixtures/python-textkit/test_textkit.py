"""The original's own tests: `record --from-tests` harvests the calls these make."""
import unittest

import textkit


class TextkitTests(unittest.TestCase):
    def test_slugify(self):
        self.assertEqual(textkit.slugify("Distinctive Marker Phrase!"), "distinctive-marker-phrase")

    def test_clamp(self):
        self.assertEqual(textkit.clamp(777001, 0, 777002), 777001)

    def test_mean(self):
        self.assertAlmostEqual(textkit.mean([3.25, 4.75]), 4.0)
