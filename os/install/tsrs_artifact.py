"""Admit a standalone tsrs Q2 build without executing its checkout."""
import hashlib
import json
import re
from pathlib import Path

PIN = Path(__file__).with_name('tsrs.json')
DESTINATION = Path('usr/libexec/q2-network/tsrsd')
NOTICES = 'licenses/THIRD-PARTY-NOTICES'


def sha256(data):
    return hashlib.sha256(data).hexdigest()


def admit(directory, source_commit=None):
    """Return the verified daemon bytes, its third-party notices and their installed-image provenance."""
    directory = directory.resolve()
    pin = json.loads(PIN.read_text())
    def read(name):
        source = directory / name
        if (source.is_symlink() or not source.is_file()
                or not source.resolve().is_relative_to(directory)):
            raise ValueError(f'tsrsd output must contain a regular {name}')
        return source.read_bytes()

    raw_record = read('result.json')
    record = json.loads(raw_record)
    if not isinstance(record, dict) or record.get('passed') is not True or record.get('target') != 'q2':
        raise ValueError('tsrsd requires a passing standalone tsrs Q2 build')
    if source_commit is not None:
        if not re.fullmatch('[0-9a-f]{40}', source_commit):
            raise ValueError('TSRS release checkout requires a full source commit')
        if record.get('source_commit') != source_commit:
            raise ValueError('tsrsd source_commit differs from the selected release checkout')
        if not re.fullmatch('[0-9a-f]{40}', str(record.get('tailscale_rs_commit', ''))):
            raise ValueError('tsrsd tailscale_rs_commit must be a 40-hex commit')
        if not re.fullmatch('[0-9a-f]{64}', str(record.get('patch_sha256', ''))):
            raise ValueError('tsrsd patch_sha256 must be a 64-hex digest')
    else:
        for key in ('source_commit', 'tailscale_rs_commit', 'patch_sha256'):
            if record.get(key) != pin[key]:
                raise ValueError(f'tsrsd {key} differs from the OS pin')
    binary = read('tsrsd')
    if len(binary) < 52 or binary[:7] != b'\x7fELF\x01\x01\x01' or binary[18:20] != b'\x08\x00':
        raise ValueError('tsrsd must be a little-endian ELF32 MIPS binary')
    if binary[16:18] not in (b'\x02\x00', b'\x03\x00'):
        raise ValueError('tsrsd must be an executable ELF')
    if record.get('bytes') != len(binary):
        raise ValueError('tsrsd binary length differs from its build record')
    for key, raw in (('q2_sha256', binary), ('symbols_receipt_sha256', read('symbols/receipt.json')),
                     ('size_sha256', read('size.json'))):
        if record.get(key) != sha256(raw):
            raise ValueError(f'tsrsd build record mismatch for {key}')
    if 'notices_sha256' not in record:
        raise ValueError(f'tsrsd build records no third-party notices ({NOTICES}); use a tsrs release that ships them')
    notices = read(NOTICES)
    if not notices.strip() or record['notices_sha256'] != sha256(notices):
        raise ValueError('tsrsd build record mismatch for notices_sha256')
    return binary, notices, {
        'sha256': record['q2_sha256'],
        'bytes': len(binary),
        'source_commit': record['source_commit'],
        'tailscale_rs_commit': record['tailscale_rs_commit'],
        'patch_sha256': record['patch_sha256'],
        'notices_sha256': record['notices_sha256'],
        'record_sha256': sha256(raw_record),
    }


def install(binary, root):
    target = root / DESTINATION
    if not target.parent.resolve().is_relative_to(root.resolve()):
        raise ValueError('tsrsd installation directory escapes the image root')
    target.parent.mkdir(parents=True, exist_ok=True)
    if target.is_symlink():
        target.unlink()
    target.write_bytes(binary)
    target.chmod(0o755)
