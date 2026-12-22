"""Orderly OTA apply ordering, refusal, and rollback-before-arm tests."""
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
HELPER = ROOT / 'os/install/integration/sbin/q2-ota-apply'
SHA = 'a' * 64


class OtaApplyTest(unittest.TestCase):
    def setUp(self):
        base = ROOT / 'build/ota-apply-tests'
        base.mkdir(parents=True, exist_ok=True)
        self.fixture = Path(tempfile.mkdtemp(prefix='case-', dir=base))
        for name in ('run', 'proc/self'):
            (self.fixture / name).mkdir(parents=True)
        self.mounts = self.fixture / 'proc/mounts'
        self.mounts.write_text('/dev/mmcblk0p1 /mnt/mmc exfat rw 0 0\n'
                               '/dev/ubi0_0 /state ubifs rw 0 0\n'
                               '/dev/ubi0_0 /mnt/userdata ubifs rw 0 0\n')
        (self.fixture / 'proc/self/mountinfo').write_text(
            '40 20 0:20 /q2-mainline /state rw - ubifs /dev/ubi0_0 rw\n')
        (self.fixture / 'proc/uptime').write_text('42.50 80.00\n')
        self.events = self.fixture / 'events'
        for name in ('services', 'wifi', 'time', 'hw-update', 'reboot'):
            path = self.fixture / name
            path.write_text('#!/bin/sh\nname=${0##*/}\n'
                            'echo "$name $*" >> "$FIXTURE/events"\n'
                            '[ "${FAIL:-}" != "$name" ]\n')
            path.chmod(0o755)

    def tearDown(self):
        shutil.rmtree(self.fixture)

    def run_helper(self, sha=SHA, card='/mnt/mmc', fail='', wifi_active=False):
        if wifi_active:
            (self.fixture / 'wifi-run').mkdir(exist_ok=True)
            (self.fixture / 'wifi-run/wpa.pid').write_text('123\n')
        script = f'Q2_OTA_APPLY_SOURCE_ONLY=1\n. "{HELPER}"\n' + f'''
RUN=$FIXTURE/run
PROC=$FIXTURE/proc
SERVICES=$FIXTURE/services
WIFI=$FIXTURE/wifi
TIME=$FIXTURE/time
HW_UPDATE=$FIXTURE/hw-update
REBOOT=$FIXTURE/reboot
USB_AUTO=$FIXTURE/usb-auto
WIFI_RUN=$FIXTURE/wifi-run
TIME_RUN=$FIXTURE/time-run
HISTORY=$FIXTURE/history
sync() {{ echo sync >> "$FIXTURE/events"; [ "$FAIL" != sync ]; }}
umount() {{ echo "umount $1" >> "$FIXTURE/events"; [ "$FAIL" != "$1" ]; }}
mount() {{ echo "mount $*" >> "$FIXTURE/events"; }}
id() {{ echo 0; }}
main "{sha}" "{card}"
'''
        result = subprocess.run(['sh', '-c', script], capture_output=True, text=True,
                                env=dict(os.environ, FIXTURE=str(self.fixture), FAIL=fail), timeout=10)
        events = self.events.read_text().splitlines() if self.events.exists() else []
        return result, events

    def test_orderly_ota_apply_stops_arms_unmounts_and_reboots(self):
        result, events = self.run_helper()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(events, [
            'services stop',
            'time stop',
            'wifi down',
            f'hw-update apply --no-reboot {SHA} /mnt/mmc',
            'sync',
            'umount /mnt/mmc',
            'umount /state',
            'umount /mnt/userdata',
            'sync',
            'reboot -f',
        ])
        self.assertEqual((self.fixture / 'run/ota-status').read_text(), 'rebooting\n')
        self.assertFalse((self.fixture / 'run/usb-storage.lock').exists())

    def test_hw_update_failure_restores_services_and_never_reboots(self):
        result, events = self.run_helper(fail='hw-update', wifi_active=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertNotIn('reboot -f', events)
        self.assertIn('wifi up', events)
        self.assertIn('services start', events)
        self.assertEqual((self.fixture / 'run/ota-status').read_text(), 'failed\n')
        self.assertFalse((self.fixture / 'run/usb-storage.lock').exists())

    def test_rejects_bad_sha_noncanonical_card_and_active_usb_session(self):
        result, events = self.run_helper(sha='not-a-sha')
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(events, [])

        result, events = self.run_helper(card='/tmp')
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(events, [])

        (self.fixture / 'run/usb-storage').mkdir()
        (self.fixture / 'run/usb-storage/phase').write_text('exported\n')
        result, events = self.run_helper()
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(events, [])

    def test_rejects_missing_card_mount(self):
        self.mounts.write_text('/dev/ubi0_0 /state ubifs rw 0 0\n'
                               '/dev/ubi0_0 /mnt/userdata ubifs rw 0 0\n')
        result, events = self.run_helper()
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(events, [])


if __name__ == '__main__':
    unittest.main()
