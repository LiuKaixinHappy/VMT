import unittest
from policy_study import counters, diagnostics, experiments, transfer_stats

SAMPLE="""RMS_BEGIN 1 15 16 8 24 1000
RMS_END 1 0 9000 10000
VMT_HELD 1 20000
RMS_BEGIN 2 16 15 9 25 300000
RMS_END 2 0 310000 311000
VMT_REUSE 2 311000"""


class Policy(unittest.TestCase):
    def test_transfer(self):
        log=SAMPLE+'\nVMT_TRANSFER 1 32 24\nVMT_TRANSFER 2 34 22'
        r=transfer_stats(log,'pair')
        self.assertEqual((r['logical'],r['physicalOps'],r['rmsP95']),(66,46,22))
        with self.assertRaises(ValueError):
            transfer_stats(log,'weave')
        with self.assertRaises(ValueError):
            transfer_stats(SAMPLE,'pair')
        self.assertEqual(len(set(experiments(transfer=True))),9)

    def test_matrix(self):
        self.assertEqual(len(experiments(control=True)),7)
        self.assertEqual(len(experiments()),9)
        self.assertEqual(len(set(experiments(True))),11)

    def test_feedback(self):
        sample="""VMT_DECIDE 7 0 60 65 50
VMT_FEEDBACK 7 0 60 65 80
VMT_TOUCH 3 2000
VMT_COPIES 2 19"""
        r=diagnostics(SAMPLE+'\n'+sample,'combined')
        self.assertEqual((r['denied'],r['matched'],r['absErrorMedian']),(1,0,20))
        self.assertEqual((r['tlbTouches'],r['copyHits']),(3,19))
        for bad in ('VMT_DECIDE 7 0 70 65 50','VMT_FEEDBACK 9 0 60 65 20',
                    'VMT_COPIES 2 26','VMT_TOUCH 5 2000'):
            with self.assertRaises(ValueError):
                diagnostics(SAMPLE+'\n'+bad,'combined')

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
