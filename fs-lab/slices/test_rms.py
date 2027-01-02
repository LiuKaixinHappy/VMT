import unittest
from rms_events import rms_events

TRACE = """RMS_BEGIN 1 12 13 3 5 110
RMS_SPEC 1 8 110
RMS_PUBLISH 1 115
RMS_END 1 126 138 151
RMS_BEGIN 2 13 12 7 5 330
RMS_SPEC 2 3 330
RMS_ABORT 2 350
RMS_SERVICE 12 13 2201
RMS_READ 12 13 2
RMS_ACK 12 13 2"""


class Transfers(unittest.TestCase):
    def test_complete(self):
        r = rms_events(TRACE, {12,13})
        self.assertEqual(r['rmsAborts'], 1)
        self.assertEqual(r['rmsOverlaps'], 1)
        self.assertEqual(r['rmsPartial'], 1)
        self.assertEqual(r['rmsStores'], 3)
        self.assertEqual(r['rmsCharged'], 2)

    def test_bad(self):
        for bad in ('RMS_ABORT 2 350', 'RMS_PUBLISH 1 115', 'RMS_ACK 12 13 2',
                    'RMS_READ 12 13 2','RMS_END 1 126 138 151'):
            with self.assertRaises(ValueError):
                rms_events(TRACE.replace(bad,''),{12,13})
        for wrong in ('12 13 3','12 14 2','12 13 0'):
            with self.assertRaises(ValueError):
                rms_events(TRACE.replace('ACK 12 13 2','ACK '+wrong),{12,13})


if __name__ == '__main__':
    unittest.main()
