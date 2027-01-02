"""Input validation for the combined compute and tool-transport workload."""
import hashlib
import json
from pathlib import Path
import struct
import tempfile
import unittest

from replay import attach_dialogue


class Dialogue(unittest.TestCase):
    def setUp(self):
        t=tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.root=Path(t.name)
        self.job={'elf':'task.elf','expected_path':23}
        self.raw=struct.pack('<II',2,3)+b'goabc'
        self.file=self.root/'task.elf.ipc'

    def write(self,raw,calls=1):
        self.file.write_bytes(raw)
        spec=dict(sha256=hashlib.sha256(raw).hexdigest(),calls=calls,payload=5,indices=[31])
        (self.root/'dialogue.json').write_text(json.dumps({'task.elf':spec}))

    def test_round_trip(self):
        self.write(self.raw)
        attach_dialogue(self.root,[self.job])
        self.assertEqual(self.job['ipc'],self.raw)

    def test_changed_payload(self):
        self.write(self.raw)
        self.file.write_bytes(self.raw[:-1]+b'd')
        with self.assertRaises(ValueError):
            attach_dialogue(self.root,[self.job])

    def test_bad_length(self):
        self.write(self.raw[:-1])
        with self.assertRaises(ValueError):
            attach_dialogue(self.root,[self.job])

    def test_count(self):
        self.write(self.raw,2)
        with self.assertRaises(ValueError):
            attach_dialogue(self.root,[self.job])

    def test_duplicate(self):
        self.write(self.raw)
        with self.assertRaises(ValueError):
            attach_dialogue(self.root,[self.job,self.job])

    def test_missing_reference(self):
        self.write(self.raw)
        del self.job['expected_path']
        with self.assertRaises(ValueError):
            attach_dialogue(self.root,[self.job])


if __name__=='__main__':
    unittest.main()
