import unittest
from policy_study import counters

SAMPLE="""RMS_BEGIN 1 15 16 8 24 1000
RMS_END 1 0 9000 10000
VMT_HELD 1 20000
RMS_BEGIN 2 16 15 9 25 300000
RMS_END 2 0 310000 311000
VMT_REUSE 2 311000"""


class Policy(unittest.TestCase):
    def test_counts(self):
        self.assertEqual(counters(SAMPLE,'hybrid'),
                         dict(held=1,reused=1,rmsCycles=40,rmsMedian=20))

    def test_guard(self):
        for s in ('round','pace','reuse'):
            with self.assertRaises(ValueError):
                counters(SAMPLE,s)

    def test_deadline(self):
        with self.assertRaises(ValueError):
            counters(SAMPLE.replace('20000','266000'),'hybrid')

    def test_bypass(self):
        with self.assertRaises(ValueError):
            counters(SAMPLE.replace('16 15','16 17'),'hybrid')

    def test_cancel(self):
        self.assertEqual(counters('RMS_BEGIN 1 15 16 8 25 500\nRMS_ABORT 1 550','hybrid')['rmsCycles'],0)


if __name__=='__main__':
    unittest.main()
