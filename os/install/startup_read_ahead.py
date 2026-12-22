"""Bind Home/first Play file ranges to the immutable installed player."""

import hashlib
import json
from pathlib import Path
import re

APP = 'usr/bin/q2nd'
INIT = 'sbin/q2-installed-init'
PROFILE = 'startup-read-ahead/profile.json'
BLOCK = 128 * 1024
BEGIN = '    # BEGIN Q2 PLAYER READ-AHEAD\n'
END = '    # END Q2 PLAYER READ-AHEAD\n'
FALLBACK = '    nice -n 10 cat /usr/bin/q2nd "$@"\n'
LEGACY = 'nice -n 10 cat /usr/bin/q2nd /usr/lib/libasound.so.2.0.0 /usr/lib/libq2platform.so \\\n'
DIGEST = re.compile('[a-f0-9]{64}')


def sha(path):
    with Path(path).open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def ranges(blocks):
    """Return ordered runs as (skip, count), in logical SquashFS blocks."""
    result = []
    for block in sorted(set(blocks)):
        if result and block == sum(result[-1]):
            start, count = result[-1]
            result[-1] = (start, count + 1)
        else:
            result.append((block, 1))
    return result


def admit(profile, player, block_size=BLOCK):
    """Validate against the staged executable, never just the app build path."""
    if profile.is_symlink() or not profile.is_file() or profile.stat().st_size > 128 * 1024:
        raise ValueError('startup read-ahead profile must be a bounded regular file')
    raw = profile.read_bytes()
    value = json.loads(raw)
    if not isinstance(value, dict) or value.get('schema') != 1 or value.get('passed') is not True:
        raise ValueError('startup read-ahead profile did not pass')
    app_sha = value.get('app_sha256', '')
    if (not isinstance(app_sha, str) or not DIGEST.fullmatch(app_sha)
            or player.resolve() != player or not player.is_file() or sha(player) != app_sha
            or player.stat().st_size != value.get('app_bytes')):
        raise ValueError('startup read-ahead profile does not match installed player')
    if block_size != BLOCK or value.get('block_bytes') != BLOCK:
        raise ValueError('startup read-ahead requires matching 128 KiB blocks')
    result = dict(app_sha256=app_sha, app_bytes=value['app_bytes'], block_bytes=BLOCK,
                  profile_sha256=hashlib.sha256(raw).hexdigest())
    if value.get('sampling') == 'pagemap-unavailable' and value.get('blocks') is None:
        return dict(result, mode='full', reason='pagemap-unavailable', ranges=[])
    limit = (value['app_bytes'] + BLOCK - 1) // BLOCK
    stages = value.get('blocks')
    if not isinstance(stages, dict) or set(stages) != {'home', 'first_play'}:
        raise ValueError('startup read-ahead requires Home and first Play observations')
    for blocks in stages.values():
        if (not isinstance(blocks, list) or not blocks
                or any(type(n) is not int or not 0 <= n < limit for n in blocks)
                or blocks != sorted(set(blocks))):
            raise ValueError('startup read-ahead block list is invalid')
    combined = set(stages['home']) | set(stages['first_play'])
    if not all(0 in stage for stage in stages.values()):
        raise ValueError('startup read-ahead observations require the executable header')
    if len(combined) == limit:
        return dict(result, mode='full', reason='all-blocks-observed', ranges=[])
    return dict(result, mode='selected', ranges=ranges(combined))


def checked_record(record, player):
    """Read back the packed recipe using only the digest and integer file ranges."""
    if not isinstance(record, dict) or record.get('app_sha256') != sha(player):
        raise ValueError('read-ahead identity differs from packaged player')
    size = player.stat().st_size
    if record.get('app_bytes') != size or record.get('block_bytes') != BLOCK:
        raise ValueError('read-ahead geometry differs from packaged player')
    if record.get('mode') == 'full' and record.get('ranges') == []:
        return record
    runs = record.get('ranges')
    if record.get('mode') != 'selected' or not isinstance(runs, list) or not runs:
        raise ValueError('missing selected read-ahead ranges')
    limit = (size + BLOCK - 1) // BLOCK
    previous_end = -1
    for run in runs:
        if not isinstance(run, list) or len(run) != 2 or any(type(n) is not int for n in run):
            raise ValueError('integer read-ahead ranges required')
        start, count = run
        if start <= previous_end or count <= 0 or start + count > limit:
            raise ValueError('ordered, coalesced read-ahead ranges required')
        previous_end = start + count
    if runs[0][0] != 0:
        raise ValueError('first executable block missing from read-ahead')
    return record


def commands(record):
    if record is None or record['mode'] == 'full':
        return (
            '    if [ -x /sbin/q2-readahead ]; then\n'
            '        /sbin/q2-readahead -n 0 -- /usr/bin/q2nd "$@"\n'
            '        return 0\n'
            '    fi\n'
            + FALLBACK
        )
    # Runtime guard handles a future composer inheriting the init script while
    # changing the immutable root's app/release metadata. Use ash builtins only.
    digest = record['app_sha256']
    specs = ' '.join(f'{skip}:{count}' for skip, count in record['ranges'])
    return (
        '    while IFS= read -r metadata_line; do\n'
        '        case "$metadata_line" in\n'
        f'            \'  "app_sha256": "{digest}"\'|\'  "app_sha256": "{digest}",\')\n'
        '                if [ -x /sbin/q2-readahead ]; then\n'
        f'                    /sbin/q2-readahead -n 0 -b {BLOCK} -r /usr/bin/q2nd {specs} -- "$@" && return 0\n'
        '                fi\n'
        + ''.join(f'                nice -n 10 dd if=/usr/bin/q2nd bs={BLOCK} skip={skip} count={count} || break\n'
                  for skip, count in record['ranges'])
        + '                [ "$#" = 0 ] || nice -n 10 cat "$@"\n'
        '                return 0 ;;\n'
        '            \'  "app_sha256": \'*) break ;;\n'
        '        esac\n'
        '    done < /etc/q2-os-release.json\n'
        + FALLBACK
    )


def render(source, record):
    """Render the complete init script from its template and release record."""
    if source.count(BEGIN) == source.count(END) == 1:
        before, body = source.split(BEGIN)
        _, after = body.split(END)
        updated = before + BEGIN + commands(record) + END + after
    elif source.count(LEGACY) == 1 and BEGIN not in source and END not in source:
        if not record or record['mode'] == 'full':
            return source
        # Older ordinary roots keep their original init except for this reader.
        function = 'player_read_ahead() {\n' + BEGIN + commands(record) + END + '}\n'
        updated = source.replace(LEGACY, function + LEGACY.replace(
            'nice -n 10 cat /usr/bin/q2nd ', 'player_read_ahead '))
    elif not record and BEGIN not in source and END not in source:
        return source
    else:
        raise ValueError('startup read-ahead could not identify the installed init reader')
    return updated


BOOTSTRAP_MANIFEST = 'etc/q2/bootstrap-readahead'
BOOTSTRAP_PRE_FILES = (
    '/sbin/q2-installed-services',
    '/sbin/q2-clock-init',
    '/usr/sbin/q2-player-supervisor',
    '/sbin/q2-state',
    '/sbin/q2-player-bringup',
)
BOOTSTRAP_LIB_FILES = (
    '/usr/lib/libq2platform.so',
    '/lib/libgcc_s.so.1',
    '/lib/libm.so.6',
    '/usr/lib/libasound.so.2.0.0',
    '/usr/share/alsa/alsa.conf',
)
BOOTSTRAP_FONT_FILES = (
    '/usr/share/q2nd/fonts/OpenSans-Regular.ttf',
    '/usr/share/q2nd/fonts/OpenSans-SemiBold.ttf',
    '/usr/share/q2nd/fonts/OpenSans-Bold.ttf',
    '/usr/share/fonts/dejavu/DejaVuSans.ttf',
    '/usr/share/fonts/noto-emoji/NotoEmoji-Regular.ttf',
)


def _split_profile_ranges(profile):
    """Return (home_ranges, first_play_extra_ranges) when profile has both stages."""
    if profile is None or not profile.is_file():
        return None, None
    try:
        value = json.loads(profile.read_bytes())
        stages = value.get('blocks')
        if not isinstance(stages, dict) or set(stages) != {'home', 'first_play'}:
            return None, None
        home = set(stages['home'])
        extra = set(stages['first_play']) - home
        return ranges(home), ranges(extra)
    except Exception:
        return None, None


def write_bootstrap_manifest(root, record, profile=None):
    """Write compact manifest read by freestanding bootstrap-init right after mounting root."""
    if not (root / APP).is_file():
        return
    lines = []
    for path in BOOTSTRAP_PRE_FILES:
        if (root / path.lstrip('/')).is_file():
            lines.append(f'F {path}\n')
    lines.append('W\n')
    # Warm dynamic libraries and ALSA config first so ld.so never stalls on
    # SPI-NAND when q2nd launches, then home blocks, then fonts, then any
    # remaining first_play-only blocks.
    for path in BOOTSTRAP_LIB_FILES:
        if (root / path.lstrip('/')).is_file():
            lines.append(f'F {path}\n')
    home_ranges, extra_ranges = _split_profile_ranges(profile) if (
        record is not None and record.get('mode') == 'selected'
    ) else (None, None)
    if home_ranges:
        for skip, count in home_ranges:
            lines.append(f'R {skip} {count} /{APP}\n')
    elif record is not None and record.get('mode') == 'selected' and record.get('ranges'):
        for skip, count in record['ranges']:
            lines.append(f'R {skip} {count} /{APP}\n')
    else:
        lines.append(f'F /{APP}\n')
    for path in BOOTSTRAP_FONT_FILES:
        if (root / path.lstrip('/')).is_file():
            lines.append(f'F {path}\n')
    lines.append('T player-warm\n')
    # Stream Wi-Fi module and supplicant right after player+fonts are warm in RAM
    # so wifi-early can insmod 8733bs.ko from RAM while q2nd finishes first-frame.
    for mod in sorted(root.glob('lib/modules/*/extra/8733bs.ko')):
        if mod.is_file():
            lines.append(f'F /{mod.relative_to(root).as_posix()}\n')
            break
    lines.append('T wifi-mod-warm\n')
    if (root / 'usr/sbin/wpa_supplicant').is_file():
        lines.append('F /usr/sbin/wpa_supplicant\n')
    lines.append('T wifi-wpa-warm\n')
    if extra_ranges:
        for skip, count in extra_ranges:
            lines.append(f'R {skip} {count} /{APP}\n')
    target = root / BOOTSTRAP_MANIFEST
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(''.join(lines))


def install(root, profile, block_size=BLOCK):
    """Refresh the managed init region and return its exact packaging record."""
    init = root / INIT
    if profile is None and not init.exists():
        return None
    if init.resolve() != init or not init.is_file():
        raise ValueError('startup read-ahead requires a canonical installed init')
    source = init.read_text()
    record = admit(profile, root / APP, block_size) if profile is not None else None
    updated = render(source, record)
    if updated != source:
        init.write_text(updated)
    write_bootstrap_manifest(root, record, profile=profile)
    return record


def sidecar(build):
    profile = build / PROFILE
    return profile if profile.exists() or profile.is_symlink() else None
