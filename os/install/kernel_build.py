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
    'reboot', 'rm', 'route', 'sed', 'seq', 'setsid', 'sha256sum', 'sleep', 'sort', 'stat',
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


def prepare_rescue(target, rescue, output, ssh, *, regdb=None):
    for name in SUPPORT_DIRS:
        (rescue / name).mkdir(parents=True, exist_ok=True)
    rescue_files = ['bin/busybox', 'lib/libc.so.6', 'lib/libresolv.so.2', 'lib/ld-linux-mipsn8.so.1']
    if getattr(ssh, 'receipt', None) != {'profile': 'disabled'}:
        rescue_files.extend(['usr/sbin/dropbear', 'usr/lib/libcrypt.so.2'])
    for name in rescue_files:
        copy(target / name, rescue / name, 0o755)
    for name in ('passwd', 'shadow', 'group', 'nsswitch.conf', 'hosts'):
        copy(target / 'etc' / name, rescue / 'etc' / name, 0o600 if name == 'shadow' else 0o644)
    (rescue / 'bin/sh').symlink_to('busybox')
    for applet in RESCUE_APPLETS:
        link = rescue / 'bin' / applet
        if not link.exists() and not link.is_symlink():
            link.symlink_to('busybox')
    copy(HERE / 'bootstrap', rescue / 'init', 0o755)
    copy(HW / 'usb', rescue / 'sbin/q2-diagnostic-usb', 0o755)
    ssh.stage(rescue)
    copy(HERE / 'diagnostic-ssh', rescue / 'sbin/q2-diagnostic-ssh', 0o755)
    if regdb is not None:
        stock_regdb.install(rescue, regdb)
    epoch = LOCK['source_date_epoch']
    paths = sorted(rescue.rglob('*'))
    for path in (rescue, *paths):
        os.utime(path, (epoch, epoch), follow_symlinks=False)
    names = b'\0'.join(str(x.relative_to(rescue)).encode() for x in paths) + b'\0'
    with output.open('xb') as archive:
        subprocess.run(['cpio', '--null', '-o', '-H', 'newc', '--owner=0:0', '--reproducible'],
                       input=names, stdout=archive, cwd=rescue, check=True)


def build_kernel(src, out, root, *, hardware=False):
    pin = LOCK['linux_production']
    verify(src, pin['commit'])
    kout = out / 'kernel'
    kout.mkdir()
    make = ['make', '-s', '-C', inside(src), 'O=' + inside(kout), 'ARCH=mips',
            'CROSS_COMPILE=mipsel-linux-gnu-', '-j2']
    engine(make + [pin['defconfig']])
    engine([inside(src / 'scripts/config'), '--file', inside(kout / '.config'),
            '--set-str', 'INITRAMFS_SOURCE', inside(out / 'rescue.cpio'),
            '--enable', 'INITRAMFS_COMPRESSION_NONE',
            '--disable', 'INITRAMFS_COMPRESSION_GZIP',
            '--enable', 'KERNEL_XZ',
            '--disable', 'CC_OPTIMIZE_FOR_SIZE',
            '--enable', 'CC_OPTIMIZE_FOR_PERFORMANCE',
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
            '--enable', 'MTD_UBI_FASTMAP',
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
        engine(['make', '-s', '-C', inside(driver), '-j2', 'ARCH=mips',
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
                   'KERNEL_XZ', 'USB_CONFIGFS_RNDIS', 'SMP'):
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
