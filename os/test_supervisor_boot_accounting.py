"""Actual production C policy, generated state sequences, no device/config input."""
from pathlib import Path
import subprocess
import tempfile
import unittest
import json

ROOT = Path(__file__).resolve().parents[1]


class SupervisorBootAccounting(unittest.TestCase):
    def test_real_preparation_ownership_and_separate_deadlines(self):
        base=ROOT/'build/perf';base.mkdir(parents=True,exist_ok=True)
        with tempfile.TemporaryDirectory(dir=base) as directory:
            root=Path(directory);source=root/'policy.c';exe=root/'policy'
            source.write_text('''#define main supervisor_main
#include "player-supervisor.c"
#undef main
int main(void) {
    if (!preparation_owned(0,42,42,1)) return 1;
    if (preparation_owned(9,42,42,1) || preparation_owned(0,42,43,1) ||
        preparation_owned(0,42,42,0) || preparation_owned(0,1,1,1)) return 2;
    if (phase_expired(30001,1) || phase_expired(120000,1) || !phase_expired(120001,1)) return 3;
    if (phase_expired(30000,0) || !phase_expired(30001,0)) return 4;
    /* The first keepalive is never late; later ones are after more than 1 s. */
    if (keepalive_late(0,9000) || keepalive_late(1000,2000) || !keepalive_late(1000,2001)) return 5;
    if (next_poll_ms(1,1,0) != 750 || next_poll_ms(1,1,490) != 260 || next_poll_ms(1,1,750) != 0 ||
        next_poll_ms(0,0,0) != 200 || next_poll_ms(0,0,650) != 100) return 6;
    return 0;
}
''')
            subprocess.run(['cc','-Wall','-Wextra','-Werror','-O2','-I',str(ROOT/'os/probes'),str(source),'-o',str(exe)],check=True,capture_output=True)
            self.assertEqual(subprocess.run([str(exe)],timeout=3).returncode,0)

    def test_real_persistence_faults_cannot_credit_an_attempt_twice(self):
        base = ROOT / 'build/perf'
        base.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=base) as directory:
            root = Path(directory)
            (root / 'state').mkdir()
            (root / 'run').mkdir()
            source = (ROOT / 'os/probes/player-supervisor.c').read_text()
            # Substitute only the owned filesystem namespace. Production I/O,
            # rename ordering and reconciliation all execute unchanged.
            source = source.replace('/state/app', 'state').replace('/run/q2nd', 'run')
            counter = json.dumps('state/boot-failures')
            pending = json.dumps('run/boot-counted')
            claim = json.dumps('run/boot-credit-claimed')
            wrapper = root / 'fault.c'
            wrapper.write_text('''#define fsync injected_fsync
#define main production_supervisor_main
#include "supervisor.c"
#undef main
#undef fsync
extern int fsync(int);
static int fault_mode;
int injected_fsync(int fd) {
    struct stat st; if(fstat(fd,&st)) return -1;
    if((fault_mode==1 && S_ISREG(st.st_mode)) || (fault_mode==2 && S_ISDIR(st.st_mode))) {
        fault_mode=0; errno=EIO; return -1;
    }
    return fsync(fd);
}
int main(int argc,char **argv) {
    if(argc!=2) return 2;
    int mode=atoi(argv[1]);
    const char *counter=COUNTER, *pending=PENDING, *claim=CLAIM;
    unlink(claim); record(counter,3); record(pending,1);
    fault_mode=mode;
    credit_clean_disarm(3,1,1);
    if(fault_mode) return 3; /* The selected real fsync stage was reached. */
    int first=number(counter);
    if(first!=(mode==1?3:2)) return 4;
    if(mode && (access(pending,F_OK) || access(claim,F_OK))) return 5;
    if(!mode && (!access(pending,F_OK) || !access(claim,F_OK))) return 6;
    /* Recreate a supervisor's local count from the visible persistent file. */
    credit_clean_disarm(number(counter),1,1);
    if(number(counter)!=first || number(counter)<2) return 7;
    return 0;
}
'''.replace('COUNTER', counter).replace('PENDING', pending).replace('CLAIM', claim))
            for variant, content in (
                ('candidate', source),
                ('nonexclusive-claim-control', source.replace('O_WRONLY|O_CREAT|O_EXCL|O_CLOEXEC', 'O_WRONLY|O_CREAT|O_CLOEXEC')),
            ):
                (root / 'supervisor.c').write_text(content)
                compiled = subprocess.run(['cc', '-Wall', '-Wextra', '-Werror', '-O2', '-I', str(ROOT / 'os/probes'), str(wrapper), '-o', str(root / 'fault')], capture_output=True, text=True)
                self.assertEqual(compiled.returncode, 0, compiled.stderr)
                for mode in (0, 1, 2):
                    result = subprocess.run([str(root / 'fault'), str(mode)], timeout=3, cwd=root)
                    if variant == 'candidate':
                        self.assertEqual(result.returncode, 0, (variant, mode))
                    elif mode == 2:
                        self.assertNotEqual(result.returncode, 0, 'post-rename fault must expose repeated-credit control')

    def test_clean_restarts_and_unclean_boots_preserve_failure_history(self):
        base = ROOT / 'build/perf'
        base.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=base) as directory:
            root = Path(directory)
            wrapper = root / 'policy.c'
            wrapper.write_text('''#define main production_supervisor_main
#include "supervisor.c"
#undef main
#include <assert.h>
#undef assert
#define assert(condition) do { if(!(condition)) return 1; } while(0)
int main(void) {
    /* Three rapid deliberate healthy reboots never become three failed boots. */
    int failures=0;
    for(int boot=0;boot<20;boot++) {
        assert(!failed_boot_limit(failures,0)); failures++;
        failures=clean_disarm_failures(failures,1,1);
        assert(failures==0);
    }
    /* USB's unconfirmed stop neither earns credit nor rejects same-boot return. */
    failures=2; assert(!failed_boot_limit(failures,0)); failures++;
    assert(clean_disarm_failures(failures,0,1)==3);
    assert(!failed_boot_limit(failures,1));
    assert(failed_boot_limit(failures,0));
    /* Healthy intentional stop removes this attempt, preserving two old faults. */
    assert(clean_disarm_failures(failures,1,1)==2);
    assert(!failed_boot_limit(2,0));
    /* Genuine watchdog/unclean resets never take the orderly-disarm path. */
    failures=0;
    for(int boot=0;boot<3;boot++) { assert(!failed_boot_limit(failures,0)); failures++; }
    assert(failed_boot_limit(failures,0));
    for(int count=0;count<=8;count++) {
        assert(clean_disarm_failures(count,0,0)==count);
        assert(clean_disarm_failures(count,0,1)==count);
        assert(clean_disarm_failures(count,1,0)==count);
        assert(clean_disarm_failures(count,1,1)==(count>0?count-1:0));
        assert(!failed_boot_limit(count,1));
        assert(failed_boot_limit(count,0)==(count>=3));
    }
    /* A previously qualified minute uses the internal -1 sentinel. */
    assert(clean_disarm_failures(-1,1,1)==0);
    return 0;
}
''')
            source = (ROOT / 'os/probes/player-supervisor.c').read_text()
            for variant, content in (
                ('candidate', source),
                ('old-sameboot-limit', source.replace('return failures>=3 && !counted;', '(void)counted; return failures>=3;')),
                ('missing-orderly-credit', source.replace('return failures>0 ? failures-1 : 0;', 'return failures;')),
            ):
                (root / 'supervisor.c').write_text(content)
                subprocess.run(['cc', '-Wall', '-Wextra', '-Werror', '-O2', '-I', str(ROOT / 'os/probes'), str(wrapper), '-o', str(root / 'policy')], check=True, capture_output=True)
                result = subprocess.run([str(root / 'policy')], timeout=3)
                self.assertEqual(result.returncode == 0, variant == 'candidate', variant)

    def test_release_change_resets_persistent_boot_failures_fail_closed(self):
        base = ROOT / 'build/perf'
        base.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=base) as directory:
            root = Path(directory)
            (root / 'state').mkdir()
            (root / 'etc').mkdir()
            source = (ROOT / 'os/probes/player-supervisor.c').read_text()
            source = source.replace('/state/app', 'state').replace('/run/q2nd', 'run')
            (root / 'supervisor.c').write_text(source)
            wrapper = root / 'release_reset.c'
            rel_a = 'a' * 64
            rel_b = 'b' * 64
            wrapper.write_text('''#define main production_supervisor_main
#include "supervisor.c"
#undef main
#include <assert.h>
#undef assert
#define assert(condition) do { if(!(condition)) return 1; } while(0)
static void write_file(const char *path, const char *text) {
    FILE *f = fopen(path, "w");
    if(!f) exit(2);
    fputs(text, f);
    if(fclose(f)) exit(2);
}
int main(void) {
    const char *rel = "etc/q2-os-release.json";
    const char *marker = "state/boot-failures-release";
    /* 1. Missing release file must fail closed and preserve failures=3. */
    unlink(rel);
    unlink(marker);
    record("state/boot-failures", 3);
    assert(reconcile_release_failures(3, 0, rel, marker) == 3);
    assert(number("state/boot-failures") == 3);
    assert(failed_boot_limit(3, 0));

    /* 2. Corrupt/empty release file must fail closed. */
    write_file(rel, "{bad json");
    assert(reconcile_release_failures(3, 0, rel, marker) == 3);
    assert(number("state/boot-failures") == 3);

    /* 3. Same-boot restart (counted=1) never resets even with valid new release. */
    write_file(rel, "{\\n  \\"release_tag\\": \\"V0.10\\",\\n  \\"app_sha256\\": \\"''' + rel_a + '''\\"\\n}\\n");
    assert(reconcile_release_failures(3, 1, rel, marker) == 3);
    assert(number("state/boot-failures") == 3);

    /* 4. Uncounted boot with valid new release clears failures=3 -> 0 and records marker. */
    assert(reconcile_release_failures(3, 0, rel, marker) == 0);
    assert(number("state/boot-failures") == 0);
    assert(!failed_boot_limit(0, 0));

    /* 5. Subsequent failures on the SAME release are preserved and trigger rescue at 3. */
    record("state/boot-failures", 3);
    assert(reconcile_release_failures(3, 0, rel, marker) == 3);
    assert(number("state/boot-failures") == 3);
    assert(failed_boot_limit(3, 0));

    /* 6. Flashing another firmware (app_sha256 changes) clears failures=3 -> 0. */
    write_file(rel, "{\\n  \\"release_tag\\": \\"V0.11\\",\\n  \\"app_sha256\\": \\"''' + rel_b + '''\\"\\n}\\n");
    assert(reconcile_release_failures(3, 0, rel, marker) == 0);
    assert(number("state/boot-failures") == 0);

    /* 7. If clearing boot-failures fails, marker_path is NOT updated so next boot retries. */
    const char *rel_c = "etc/q2-os-release-c.json";
    const char *marker_c = "state/boot-failures-release-c";
    write_file(rel_c, "{\\n  \\"release_tag\\": \\"V0.12\\",\\n  \\"app_sha256\\": \\"''' + 'c' * 64 + '''\\"\\n}\\n");
    record("state/boot-failures", 3);
    assert(mkdir("state/boot-failures.new", 0700) == 0);
    assert(reconcile_release_failures(3, 0, rel_c, marker_c) == 3);
    assert(number("state/boot-failures") == 3);
    assert(access(marker_c, F_OK) != 0);
    assert(rmdir("state/boot-failures.new") == 0);
    assert(reconcile_release_failures(3, 0, rel_c, marker_c) == 0);
    assert(number("state/boot-failures") == 0);
    assert(access(marker_c, F_OK) == 0);
    return 0;
}
''')
            built = subprocess.run(
                ['cc', '-Wall', '-Wextra', '-Werror', '-O2', '-I', str(ROOT / 'os/probes'),
                 str(wrapper), '-o', str(root / 'release_reset')],
                capture_output=True, text=True, check=False,
            )
            self.assertEqual(built.returncode, 0, built.stderr)
            result = subprocess.run([str(root / 'release_reset')], timeout=3, cwd=root)
            self.assertEqual(result.returncode, 0)

    def test_usb_preempt_rolls_back_only_unconfirmed_pending_increment(self):
        base = ROOT / 'build/perf'
        base.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=base) as directory:
            root = Path(directory)
            (root / 'state').mkdir()
            (root / 'run').mkdir()
            source = (ROOT / 'os/probes/player-supervisor.c').read_text()
            source = source.replace('/state/app', 'state').replace('/run/q2nd', 'run')
            (root / 'supervisor.c').write_text(source)
            wrapper = root / 'usb_preempt.c'
            wrapper.write_text('''#define main production_supervisor_main
#include "supervisor.c"
#undef main
#include <assert.h>
#undef assert
#define assert(condition) do { if(!(condition)) return 1; } while(0)
static void write_file(const char *path, const char *text) {
    FILE *f = fopen(path, "w");
    if(!f) exit(2);
    fputs(text, f);
    if(fclose(f)) exit(2);
}
int main(void) {
    /* 1. 20 USB-preempted boots from 0 keep failures == 0. */
    record("state/boot-failures", 0);
    write_file("run/state-status", "usb-storage\\n");
    for(int boot = 0; boot < 20; boot++) {
        int f = number("state/boot-failures");
        assert(!failed_boot_limit(f, 0));
        record("state/boot-failures", f + 1);
        record("run/boot-counted", 1);
        credit_usb_preempt_disarm(f + 1, 0, 1, 1, "run/state-status");
        assert(number("state/boot-failures") == 0);
        assert(access("run/boot-counted", F_OK) != 0);
        assert(access("run/boot-credit-claimed", F_OK) != 0);
    }
    /* 2. Historical failures=2 survive USB preemption (3 -> 2), never erased to 1. */
    record("state/boot-failures", 3);
    record("run/boot-counted", 1);
    credit_usb_preempt_disarm(3, 0, 1, 1, "run/state-status");
    assert(number("state/boot-failures") == 2);
    /* A second call without boot-counted cannot decrement again. */
    credit_usb_preempt_disarm(2, 0, 1, 1, "run/state-status");
    assert(number("state/boot-failures") == 2);
    /* 3. Non-USB hold (state-status == ready) or crashed player (restarts > 1 or dead) earns no rollback. */
    write_file("run/state-status", "ready\\n");
    record("state/boot-failures", 3);
    record("run/boot-counted", 1);
    credit_usb_preempt_disarm(3, 0, 1, 1, "run/state-status");
    assert(number("state/boot-failures") == 3);
    write_file("run/state-status", "usb-storage\\n");
    credit_usb_preempt_disarm(3, 0, 2, 1, "run/state-status");
    assert(number("state/boot-failures") == 3);
    credit_usb_preempt_disarm(3, 0, 1, 0, "run/state-status");
    assert(number("state/boot-failures") == 3);
    return 0;
}
''')
            built = subprocess.run(
                ['cc', '-Wall', '-Wextra', '-Werror', '-O2', '-I', str(ROOT / 'os/probes'),
                 str(wrapper), '-o', str(root / 'usb_preempt')],
                capture_output=True, text=True, check=False,
            )
            self.assertEqual(built.returncode, 0, built.stderr)
            result = subprocess.run([str(root / 'usb_preempt')], timeout=3, cwd=root)
            self.assertEqual(result.returncode, 0)


if __name__ == '__main__':
    unittest.main()
