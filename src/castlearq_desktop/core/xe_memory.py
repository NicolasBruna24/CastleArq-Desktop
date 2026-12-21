# SPDX-License-Identifier: Apache-2.0
"""Display-only Intel Xe memory snapshot. Never feeds model admission."""
import os
from pathlib import Path
import re
import stat
import struct

# Linux amd64 uapi/drm/xe_drm.h: DRM_IOCTL_XE_DEVICE_QUERY, MEM_REGIONS.
_QUERY = struct.Struct("=QIIQQQ")
_REGION = struct.Struct("=HHIQQQQ6Q")
_IOCTL = 0xC0286440


def regions(raw):
    if len(raw) < 8:
        return None
    count, pad = struct.unpack_from("=II", raw)
    if pad or not 0 < count <= 64 or len(raw) != 8 + count * _REGION.size:
        return None
    seen = set()
    total = used = 0
    for kind, instance, _, size, usage, *_ in _REGION.iter_unpack(raw[8:]):
        if kind != 1:  # system RAM is not a dedicated VRAM heap
            continue
        if instance in seen or size <= 0 or usage > size:
            return None
        seen.add(instance)
        total += size
        used += usage
    return (total, used) if total else None


def _query(fd):
    import ctypes
    import fcntl

    request = bytearray(_QUERY.pack(0, 1, 0, 0, 0, 0))
    fcntl.ioctl(fd, _IOCTL, request)
    size = _QUERY.unpack(request)[2]
    if not 8 <= size <= 8 + 64 * _REGION.size:
        return None
    data = ctypes.create_string_buffer(size)
    request[:] = _QUERY.pack(0, 1, size, ctypes.addressof(data), 0, 0)
    fcntl.ioctl(fd, _IOCTL, request)
    if _QUERY.unpack(request)[2] == size:
        return regions(data.raw)
    return None


def snapshot(bdf):
    if not isinstance(bdf, str) or not re.fullmatch(r"[0-9a-f]{4}:[0-9a-f]{2}:[01][0-9a-f]\.[0-7]", bdf):
        return None
    try:
        pci = (Path("/sys/bus/pci/devices") / bdf).resolve(strict=True)
        if (pci/"driver").resolve(strict=True).name != "xe" or (pci/"vendor").read_text().strip() != "0x8086":
            return None
        node, = (pci/"drm").glob("renderD[0-9]*")
        fd = os.open(Path("/dev/dri") / node.name, os.O_RDONLY | os.O_CLOEXEC | os.O_NOFOLLOW)
        try:
            info = os.fstat(fd)
            if not stat.S_ISCHR(info.st_mode) or os.major(info.st_rdev) != 226:
                return None
            link = Path("/sys/dev/char") / f"226:{os.minor(info.st_rdev)}"
            if link.resolve(strict=True) != node or (node/"device").resolve(strict=True) != pci:
                return None
            return _query(fd)
        finally:
            os.close(fd)
    except (OSError, ValueError):
        return None
