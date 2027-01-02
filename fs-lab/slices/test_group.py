"""Run with python3 fs-lab/slices/test_group.py."""
import unittest
from replay import hardware_events

TRACE = """HW_MISS 11 12 40 100 111 112
HW_SWAP 11 12 115
HW_RETURN 11 40 120
HW_SWAP 12 11 140"""


class Events(unittest.TestCase):
    def parse(self, log=TRACE, variant="V2"):
        return hardware_events(log, {11, 12}, variant)

    def test_outstanding(self):
        self.assertEqual(self.parse(), dict(hwMisses=1, hwReturns=1,
                         hwSwaps=2, hwBeforeReturn=1, hwIrqs=0, hwParks=0, hwYields=0, hwSaveP50=0.006, hwRemainingP50=0.016, hwMarginP50=0.01))

    def test_early_response(self):
        a,b,c,d=TRACE.splitlines()
        self.assertEqual(self.parse('\n'.join([a,c,b.replace('115','125'),d]))['hwBeforeReturn'],0)

    def test_irq(self):
        irq="HW_IRQ 11 12 126"
        self.assertEqual(self.parse(TRACE+"\n"+irq+"\nHW_ERET 11 12 131")["hwIrqs"],1)
        with self.assertRaises((ValueError,RuntimeError,SystemExit)):
            self.parse(TRACE+"\n"+irq)

    def test_park(self):
        trace=TRACE+"\nHW_IRQ 11 12 141\nGROUP_PARK 11 12 0\nGROUP_YIELD 12 145\nGROUP_RESUME 11 12\nHW_ERET 11 12 180"
        self.assertEqual(self.parse(trace)['hwParks'],1)
        self.assertEqual(self.parse(trace)['hwYields'],1)
        with self.assertRaises((ValueError,RuntimeError,SystemExit)):
            self.parse(trace.replace('RESUME 11 12','RESUME 12 11'))

    def test_corruption(self):
        for log in (TRACE.replace('11 40 120','11 41 120'),
                    TRACE.replace(' 12 115',' 11 115'),
                    TRACE.replace('111 112','112 111'),
                    TRACE.split('HW_RETURN')[0]):
            with self.assertRaises((ValueError, RuntimeError, SystemExit)):
                self.parse(log)
        with self.assertRaises((ValueError, RuntimeError, SystemExit)):
            self.parse(TRACE,'B0')


if __name__ == '__main__':
    unittest.main()
