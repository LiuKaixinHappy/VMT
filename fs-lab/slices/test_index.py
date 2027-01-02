import unittest
from index_study import timing, experiments


class Timing(unittest.TestCase):
    def test_grid(self):
        self.assertEqual(len(set(experiments())),12)

    def test_interrupted(self):
        s="""CTX_SWITCH 500
CTX_SAVE 1000
CTX_LOADED 1500
CTX_SWITCH 2000
CTX_SAVE 2500
CTX_LOADED 2500
CTX_USER 4500"""
        r=timing(s,2)
        self.assertEqual(r['noReturn'],1)
        self.assertEqual(r['userP50'],5)
        self.assertEqual(r['saveP50'],0.5)
        self.assertEqual(r['saveP95'],1)

    def test_wrong_order(self):
        with self.assertRaises(ValueError):
            timing('CTX_SWITCH 1000\nCTX_SAVE 2000\nCTX_LOADED 1500',1)


if __name__=='__main__':
    unittest.main()
