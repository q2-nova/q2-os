"""Tests for q2-app-update Q2APP1 and Q2APP2 manifest ABI verification and state transitions."""
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / 'os/install/integration/usr/sbin/q2-app-update'


class AppUpdateManifestTest(unittest.TestCase):
    def setUp(self):
        base = ROOT / 'build/app-update-tests'
        base.mkdir(parents=True, exist_ok=True)
        self.fixture = Path(tempfile.mkdtemp(prefix='case-', dir=base))
        self.platform_sha = '1' * 64
        self.os_json = self.fixture / 'q2-os-release.json'
        self.os_json.write_text(json.dumps({
            'profile': 'split-installed-candidate',
            'release_tag': 'V0.16',
            'platform_library_sha256': self.platform_sha,
            'portal_helper': {'protocol': 1, 'sha256': '2' * 64},
        }, indent=2) + '\n')
        self.os_sha = hashlib.sha256(self.os_json.read_bytes()).hexdigest()
        self.manifest = self.fixture / 'app.manifest'

    def tearDown(self):
        shutil.rmtree(self.fixture)

    def run_read_manifest(self, line):
        self.manifest.write_text(line)
        # Extract helper functions from q2-app-update and invoke read_manifest with root-check stubbed for host tests.
        text = SCRIPT.read_text()
        body = text.split('image_path()', 1)[0]
        body = body.replace('OS=/etc/q2-os-release.json', f'OS="{self.os_json}"')
        body = body.replace('[ "$3" = 0 ]', 'true')
        probe = body + f'\nread_manifest "{self.manifest}"\nprintf "%s|%s|%s\\n" "$version" "$app_sha" "$image_sha"\n'
        return subprocess.run(['sh', '-c', probe], capture_output=True, text=True, timeout=10)

    def test_capability_advertises_q2app2(self):
        result = subprocess.run(['sh', str(SCRIPT), 'capability'], capture_output=True, text=True, timeout=10)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.strip(), 'Q2APP2 max-image=8388608 reserve=2097152')

    def test_q2app1_accepts_exact_os_release_and_rejects_mismatch(self):
        app_sha = 'a' * 64
        img_sha = 'b' * 64
        ok = self.run_read_manifest(f'Q2APP1 0.137.0 {app_sha} {img_sha} {self.os_sha}\n')
        self.assertEqual(ok.returncode, 0, ok.stderr)
        self.assertEqual(ok.stdout.strip(), f'0.137.0|{app_sha}|{img_sha}')

        bad = self.run_read_manifest(f'Q2APP1 0.137.0 {app_sha} {img_sha} {"f" * 64}\n')
        self.assertNotEqual(bad.returncode, 0)
        self.assertIn('OS release mismatch', bad.stderr)

    def test_q2app2_matches_platform_library_and_portal_protocol(self):
        app_sha = 'c' * 64
        img_sha = 'd' * 64
        ok = self.run_read_manifest(f'Q2APP2 0.138.0 {app_sha} {img_sha} {self.platform_sha} 1\n')
        self.assertEqual(ok.returncode, 0, ok.stderr)
        self.assertEqual(ok.stdout.strip(), f'0.138.0|{app_sha}|{img_sha}')

        # Changing unrelated fields (e.g. release_tag) still matches Q2APP2.
        self.os_json.write_text(json.dumps({
            'profile': 'split-installed-candidate',
            'release_tag': 'V0.17',
            'platform_library_sha256': self.platform_sha,
            'portal_helper': {'protocol': 1, 'sha256': '3' * 64},
        }, indent=2) + '\n')
        still_ok = self.run_read_manifest(f'Q2APP2 0.138.0 {app_sha} {img_sha} {self.platform_sha} 1\n')
        self.assertEqual(still_ok.returncode, 0, still_ok.stderr)

        # Different platform_library_sha256 or portal protocol is rejected.
        bad_lib = self.run_read_manifest(f'Q2APP2 0.138.0 {app_sha} {img_sha} {"9" * 64} 1\n')
        self.assertNotEqual(bad_lib.returncode, 0)
        self.assertIn('OS platform ABI mismatch', bad_lib.stderr)

        bad_proto = self.run_read_manifest(f'Q2APP2 0.138.0 {app_sha} {img_sha} {self.platform_sha} 2\n')
        self.assertNotEqual(bad_proto.returncode, 0)
        self.assertIn('OS platform ABI mismatch', bad_proto.stderr)


if __name__ == '__main__':
    unittest.main()
