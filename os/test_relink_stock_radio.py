#!/usr/bin/env python3
"""Host unit tests for os/relink_stock_radio.py using generated fixtures."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / 'os/relink_stock_radio.py'


class RelinkStockRadioTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix='relink-radio-'))
        self.addCleanup(shutil.rmtree, self.tmp)
        self.sdk = self.tmp / 'sdk'
        (self.sdk / 'bin').mkdir(parents=True)
        self.libnl = self.tmp / 'libnl'
        self.libnl.mkdir()
        (self.libnl / 'libnl-3.a').write_bytes(b'libnl')
        (self.libnl / 'libnl-genl-3.a').write_bytes(b'libnl-genl')
        self.bundle = self.tmp / 'bundle'
        self.bundle.mkdir()
        shutil.copyfile(SCRIPT, self.bundle / 'relink.py')
        log_path = repr(str(self.bundle / 'invoked.txt'))
        for tool in ('mipsel-buildroot-linux-gnu-gcc', 'mipsel-buildroot-linux-gnu-strip'):
            p = self.sdk / 'bin' / tool
            p.write_text('#!/usr/bin/env python3\nimport sys\n'
                         'args = sys.argv[1:]\n'
                         f'with open({log_path}, "a") as f: ' + 'f.write(" ".join(args) + "\\n")\n'
                         'if "-o" in args:\n'
                         '    with open(args[args.index("-o") + 1], "wb") as o: o.write(b"ok")\n')
            p.chmod(0o755)

    def test_relinks_wpa_supplicant_only_manifest(self):
        (self.bundle / 'radio-source.json').write_text(json.dumps({
            'schema': 1,
            'links': {'wpa_supplicant': ['main.o', '{libnl}/libnl-3.a', '-o', 'wpa_supplicant']},
        }))
        out = self.tmp / 'out'
        subprocess.run([sys.executable, str(self.bundle / 'relink.py'),
                        '--sdk', str(self.sdk), '--libnl', str(self.libnl), '--out', str(out)],
                       check=True, capture_output=True, text=True)
        self.assertTrue((out / 'wpa_supplicant').is_file())
        calls = (self.bundle / 'invoked.txt').read_text().splitlines()
        self.assertEqual(len(calls), 2)
        self.assertIn(f'{self.libnl}/libnl-3.a', calls[0])
        self.assertTrue(calls[1].endswith(str(out / 'wpa_supplicant')))

    def test_relinks_wpa3_manifest_with_bundled_openssl_archives(self):
        (self.bundle / 'objects/openssl').mkdir(parents=True)
        (self.bundle / 'objects/openssl/libssl.a').write_bytes(b'ssl')
        (self.bundle / 'objects/openssl/libcrypto.a').write_bytes(b'crypto')
        (self.bundle / 'radio-source.json').write_text(json.dumps({
            'schema': 1,
            'links': {'wpa_supplicant': ['main.o', '-L{libnl}', '-Lobjects/openssl',
                                         '-lnl-3', '-lssl', '-lcrypto', '-o', 'wpa_supplicant']},
        }))
        out = self.tmp / 'out-wpa3'
        subprocess.run([sys.executable, str(self.bundle / 'relink.py'),
                        '--sdk', str(self.sdk), '--libnl', str(self.libnl), '--out', str(out)],
                       check=True, capture_output=True, text=True)
        self.assertTrue((out / 'wpa_supplicant').is_file())
        calls = (self.bundle / 'invoked.txt').read_text().splitlines()
        self.assertEqual(len(calls), 2)
        self.assertIn(f'-L{self.libnl}', calls[0])
        self.assertIn('-Lobjects/openssl', calls[0])
        self.assertIn('-lssl', calls[0])
        self.assertIn('-lcrypto', calls[0])

    def test_rejects_path_traversal_tool_name(self):
        (self.bundle / 'radio-source.json').write_text(json.dumps({
            'schema': 1,
            'links': {'../escape': ['-o', 'bad']},
        }))
        r = subprocess.run([sys.executable, str(self.bundle / 'relink.py'),
                            '--sdk', str(self.sdk), '--libnl', str(self.libnl), '--out', str(self.tmp / 'out2')],
                           capture_output=True, text=True)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn('invalid tool name', r.stderr)


if __name__ == '__main__':
    unittest.main()
