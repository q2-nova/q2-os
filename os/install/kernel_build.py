"""Shared rescue and production kernel builder for local images and Q2 OS releases."""
import os
from pathlib import Path
import shutil
import subprocess
import tempfile

from build import LOCK, ROOT, WORK, run, sha
from fork_checkout import verify
from install import stock_regdb

HERE = Path(__file__).resolve().parent
HW = ROOT / 'os/hardware'
SUPPORT_DIRS = ('bin', 'sbin', 'lib', 'usr/lib', 'usr/sbin', 'dev', 'proc', 'sys',
                'run', 'tmp', 'root', 'etc', 'mnt/mmc', 'mnt/userdata',
                'state', 'newroot')
RESCUE_APPLETS = (
    '[', 'ash', 'awk', 'basename', 'cat', 'chmod', 'chown', 'chroot', 'cp', 'cut', 'date',
    'dd', 'dirname', 'dmesg', 'echo', 'env', 'expr', 'false', 'find', 'grep',
    'gzip', 'head', 'hostname', 'id', 'ifconfig', 'ip', 'kill', 'ln', 'ls',
    'md5sum', 'mkdir', 'mknod', 'mount', 'mv', 'poweroff', 'printf', 'ps', 'readlink',
    'reboot', 'rm', 'route', 'sed', 'seq', 'setsid', 'sha256sum', 'sleep', 'sort',
    'switch_root', 'sync', 'tail', 'tar', 'tee', 'test', 'touch', 'tr', 'true',
    'udhcpc', 'umount', 'uname', 'uniq', 'wc', 'xargs', 'zcat',
)


def inside(path):
    return '/work/' + str(Path(path).absolute().relative_to(ROOT))


def engine(args, image='q2-qemu-build'):
    run(['podman', 'run', '--rm', '--network', 'none', '--security-opt', 'label=disable',
         '-v', f'{ROOT}:/work', '-w', '/work', image, *args])


def copy(source, target, mode=None):
    target.parent.mkdir(parents=True, exist_ok=True)
    if target.is_symlink():
        target.unlink()
    shutil.copyfile(source, target)
    if mode is not None:
        target.chmod(mode)


def build_bootstrap_init(output):
    """Compile the tiny freestanding MIPS PID 1 bootstrap with XZ recovery fallback."""
    output.parent.mkdir(parents=True, exist_ok=True)
    engine([
        'mipsel-linux-gnu-gcc', '-Os', '-march=mips32r2', '-mabi=32', '-mfp64', '-mnan=2008',
        '-nostdlib', '-ffreestanding', '-static',
        '-mno-abicalls', '-fno-pic', '-fno-stack-protector',
        '-fno-asynchronous-unwind-tables', '-fno-unwind-tables',
        '-ffunction-sections', '-fdata-sections',
        '-Wl,--gc-sections', '-Wl,-e,__start', '-Wl,--build-id=none', '-Wl,-z,noexecstack',
        '-ffile-prefix-map=/work=/q2-os',
        '-Wall', '-Wextra', '-Werror',
        '-I' + inside(HERE / 'xz'),
        inside(HERE / 'bootstrap-init.c'),
        inside(HERE / 'xz/xz_crc32.c'),
        inside(HERE / 'xz/xz_dec_lzma2.c'),
        inside(HERE / 'xz/xz_dec_stream.c'),
        '-o', inside(output),
    ])
    engine(['mipsel-linux-gnu-strip', '-s', inside(output)])
    output.chmod(0o755)


RESCUE_INIT_SCRIPT = '''#!/bin/sh
export PATH=/bin:/sbin:/usr/bin:/usr/sbin
umask 077
echo Q2_INSTALL_ROOT_FAILED
/sbin/q2-diagnostic-usb &&
    /sbin/q2-diagnostic-ssh > /run/log/ssh 2>&1 &
echo 'Root mount failed; independent stock key recovery remains available.'
if grep -qw q2.emulated=1 /proc/cmdline; then
    while :; do setsid sh -c 'exec sh </dev/ttyS0 >/dev/ttyS0 2>&1'; sleep 1; done
fi
while :; do sleep 60; done
'''


def _pack_cpio(tree, output, epoch):
    paths = sorted(tree.rglob('*'))
    for path in (tree, *paths):
        os.utime(path, (epoch, epoch), follow_symlinks=False)
    names = b'\0'.join(str(x.relative_to(tree)).encode() for x in paths) + b'\0'
    with output.open('xb') as archive:
        subprocess.run(['cpio', '--null', '-o', '-H', 'newc', '--owner=0:0', '--reproducible'],
                       input=names, stdout=archive, cwd=tree, check=True)


def prepare_rescue(target, rescue, output, ssh, *, regdb=None):
    epoch = LOCK['source_date_epoch']
    # Build the full busybox/libc rescue payload compressed as /rescue.cpio.xz
    # so normal boots never decompress, unpack or unlink 3.5 MiB of rescue
    # userspace, while corrupt-root recovery unpacks it on demand.
    with tempfile.TemporaryDirectory(dir=rescue.parent, prefix='.rescue-payload-') as tmp:
        payload = Path(tmp) / 'tree'
        for name in SUPPORT_DIRS:
            (payload / name).mkdir(parents=True, exist_ok=True)
        rescue_files = ['bin/busybox', 'lib/libc.so.6', 'lib/libresolv.so.2', 'lib/ld-linux-mipsn8.so.1']
        if getattr(ssh, 'receipt', None) != {'profile': 'disabled'}:
            rescue_files.extend(['usr/sbin/dropbear', 'usr/lib/libcrypt.so.2'])
        for name in rescue_files:
            copy(target / name, payload / name, 0o755)
        for name in ('passwd', 'shadow', 'group', 'nsswitch.conf', 'hosts'):
            copy(target / 'etc' / name, payload / 'etc' / name, 0o600 if name == 'shadow' else 0o644)
        (payload / 'bin/sh').symlink_to('busybox')
        for applet in RESCUE_APPLETS:
            link = payload / 'bin' / applet
            if not link.exists() and not link.is_symlink():
                link.symlink_to('busybox')
        rescue_init = payload / 'sbin/rescue-init'
        rescue_init.parent.mkdir(parents=True, exist_ok=True)
        rescue_init.write_text(RESCUE_INIT_SCRIPT)
        rescue_init.chmod(0o755)
        copy(HW / 'usb', payload / 'sbin/q2-diagnostic-usb', 0o755)
        ssh.stage(payload)
        copy(HERE / 'diagnostic-ssh', payload / 'sbin/q2-diagnostic-ssh', 0o755)
        payload_cpio = Path(tmp) / 'payload.cpio'
        _pack_cpio(payload, payload_cpio, epoch)
        for name in ('dev', 'proc', 'sys', 'run', 'tmp', 'newroot'):
            (rescue / name).mkdir(parents=True, exist_ok=True)
        build_bootstrap_init(rescue / 'init')
        with (rescue / 'rescue.cpio.xz').open('xb') as compressed:
            subprocess.run(['xz', '-9', '--check=crc32', '-c', str(payload_cpio)],
                           stdout=compressed, check=True)
        (rescue / 'rescue.cpio.xz').chmod(0o644)
    if regdb is not None:
        stock_regdb.install(rescue, regdb)
    _pack_cpio(rescue, output, epoch)


def build_kernel(src, out, root, *, hardware=False):
    pin = LOCK['linux_production']
    verify(src, pin['commit'])
    kout = out / 'kernel'
    kout.mkdir()
    jobs = os.environ.get('Q2_KERNEL_JOBS', '2')
    make = ['make', '-s', '-C', inside(src), 'O=' + inside(kout), 'ARCH=mips',
            'CROSS_COMPILE=mipsel-linux-gnu-', f'-j{jobs}']
    engine(make + [pin['defconfig']])
    engine([inside(src / 'scripts/config'), '--file', inside(kout / '.config'),
            '--set-str', 'INITRAMFS_SOURCE', inside(out / 'rescue.cpio'),
            '--enable', 'INITRAMFS_COMPRESSION_NONE',
            '--disable', 'INITRAMFS_COMPRESSION_GZIP',
            '--disable', 'KERNEL_XZ',
            '--enable', 'KERNEL_LZO',
            '--enable', 'CC_OPTIMIZE_FOR_SIZE',
            '--disable', 'CC_OPTIMIZE_FOR_PERFORMANCE',
            '--enable', 'LD_DEAD_CODE_DATA_ELIMINATION',
            '--set-val', 'SERIAL_8250_NR_UARTS', '4',
            '--disable', 'MQ_IOSCHED_KYBER',
            '--disable', 'IOSCHED_BFQ',
            '--disable', 'RCU_TRACE',
            '--disable', 'XZ_DEC_X86',
            '--disable', 'XZ_DEC_POWERPC',
            '--disable', 'XZ_DEC_ARM',
            '--disable', 'XZ_DEC_ARMTHUMB',
            '--disable', 'XZ_DEC_ARM64',
            '--disable', 'XZ_DEC_SPARC',
            '--disable', 'XZ_DEC_RISCV',
            '--enable', 'UBIFS_FS_ADVANCED_COMPR',
            '--disable', 'UBIFS_FS_ZSTD',
            '--disable', 'RD_BZIP2',
            '--disable', 'RD_LZMA',
            '--disable', 'RD_XZ',
            '--disable', 'RD_LZO',
            '--disable', 'RD_LZ4',
            '--disable', 'RD_ZSTD',
            '--disable', 'IO_URING',
            '--disable', 'AIO',
            '--disable', 'COREDUMP',
            '--disable', 'ELF_CORE',
            '--disable', 'INET_DIAG',
            '--disable', 'INET_TCP_DIAG',
            '--enable', 'MTD_UBI_FASTMAP',
            '--enable', 'SQUASHFS_LZ4',
            '--enable', 'SQUASHFS_LZO',
            '--enable', 'SQUASHFS_ZSTD',
            '--disable', 'SQUASHFS_FILE_CACHE',
            '--enable', 'SQUASHFS_FILE_DIRECT',
            '--enable', 'SQUASHFS_4K_DEVBLK_SIZE',
            '--disable', 'SQUASHFS_COMPILE_DECOMP_SINGLE',
            '--enable', 'SQUASHFS_COMPILE_DECOMP_MULTI_PERCPU',
            '--enable', 'WATCHDOG_HANDLE_BOOT_ENABLED'])
    engine(make + ['olddefconfig', 'uzImage.bin', 'modules', 'dtbs'])
    engine(make + ['modules_install', 'INSTALL_MOD_PATH=' + inside(root),
                   'INSTALL_MOD_STRIP=1', 'DEPMOD=true'])
    release = (kout / 'include/config/kernel.release').read_text().strip()
    modroot = root / 'lib/modules' / release
    for name in ('build', 'source'):
        (modroot / name).unlink(missing_ok=True)
    if hardware:
        driver = out / 'rtl8733bs'
        run(['python3', ROOT / 'kernel/rtl8733bs/prepare.py', '--dest', driver])
        engine(['make', '-s', '-C', inside(driver), f'-j{jobs}', 'ARCH=mips',
                'CROSS_COMPILE=mipsel-linux-gnu-', 'KSRC=' + inside(kout), 'modules'])
        copy(driver / '8733bs.ko', modroot / 'extra/8733bs.ko')
        engine(['mipsel-linux-gnu-strip', '--strip-debug', inside(modroot / 'extra/8733bs.ko')])
    engine(['depmod', '-b', inside(root), release])
    copy(kout / 'arch/mips/boot/uzImage.bin', out / 'xImage')
    copy(kout / 'arch/mips/boot/dts/ingenic/shanling-q2.dtb', out / 'shanling-q2.dtb')
    config = (kout / '.config').read_text()
    for option in ('MTD_BLOCK_SKIPBAD', 'MTD_UBI', 'MTD_UBI_FASTMAP', 'UBIFS_FS',
                   'SQUASHFS', 'SQUASHFS_ZSTD', 'SQUASHFS_DECOMP_MULTI_PERCPU',
                   'SQUASHFS_FILE_DIRECT', 'SQUASHFS_4K_DEVBLK_SIZE',
                   'KERNEL_LZO', 'USB_CONFIGFS_RNDIS', 'SMP'):
        if f'CONFIG_{option}=y' not in config:
            raise ValueError('missing required built-in: ' + option)
    for option in ('MTD_PARTITIONED_MASTER', 'MTD_CMDLINE_PARTS', 'MTD_BLOCK'):
        if f'CONFIG_{option}=y' in config or f'CONFIG_{option}=m' in config:
            raise ValueError('unwanted MTD interface: ' + option)
    verify(src, pin['commit'])
    return release, modroot, kout / '.config'


def build_kernel_container():
    qemu = LOCK['qemu_installed']
    repo = qemu['url'].removeprefix('https://github.com/').removesuffix('.git')
    url = 'https://raw.githubusercontent.com/' + repo + '/' + qemu['commit'] + '/tests/q2/Containerfile'
    WORK.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=WORK, prefix='kernel-container-') as directory:
        recipe = Path(directory) / 'Containerfile'
        run(['curl', '--fail', '--location', '--retry', '3', url, '-o', recipe])
        if sha(recipe) != qemu['containerfile_sha256']:
            raise ValueError('public QEMU kernel container recipe digest differs')
        run(['podman', 'build', '-t', 'q2-qemu-build', '-f', recipe, directory])
    image = subprocess.check_output(
        ['podman', 'image', 'inspect', 'q2-qemu-build', '--format', '{{.Id}}'], text=True).strip()
    return 'sha256:' + image.removeprefix('sha256:')
