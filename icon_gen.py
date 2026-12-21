"""Pure-Python generator for a high-DPI multi-resolution Windows .ico and PNG icon.

Draws a modern dark rounded-square app tile with a glowing 3-sided Ambilight RGB monitor
silhouette (no Pillow or external image libraries required).
"""

from __future__ import annotations

import colorsys
import math
import struct
import zlib
from pathlib import Path
from typing import Tuple


def _png_chunk(chunk_type: bytes, data: bytes) -> bytes:
    crc = zlib.crc32(chunk_type + data) & 0xFFFFFFFF
    return struct.pack(">I", len(data)) + chunk_type + data + struct.pack(">I", crc)


def _encode_rgba_png(width: int, height: int, rgba: bytes) -> bytes:
    raw = bytearray()
    stride = width * 4
    for y in range(height):
        raw.append(0)  # Filter type 0 (None)
        raw.extend(rgba[y * stride : (y + 1) * stride])
    ihdr = struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0)
    idat = zlib.compress(bytes(raw), level=9)
    return (
        b"\x89PNG\r\n\x1a\n"
        + _png_chunk(b"IHDR", ihdr)
        + _png_chunk(b"IDAT", idat)
        + _png_chunk(b"IEND", b"")
    )


def _sdf_rounded_box(px: float, py: float, bx: float, by: float, r: float) -> float:
    qx = abs(px) - bx + r
    qy = abs(py) - by + r
    return math.hypot(max(qx, 0.0), max(qy, 0.0)) + min(max(qx, qy), 0.0) - r


def _render_icon_rgba(size: int) -> bytes:
    buf = bytearray(size * size * 4)
    inv = 1.0 / size

    for y in range(size):
        ny = ((y + 0.5) * inv) * 2.0 - 1.0  # -1..1
        for x in range(size):
            nx = ((x + 0.5) * inv) * 2.0 - 1.0  # -1..1

            # Outer rounded app tile
            d_tile = _sdf_rounded_box(nx, ny, 0.90, 0.90, 0.24)
            tile_alpha = max(0.0, min(1.0, 0.5 - d_tile * size * 0.5))
            if tile_alpha <= 0.0:
                continue

            # Subtle dark obsidian gradient background
            bg_v = 0.07 + 0.05 * (1.0 - (ny + 1.0) * 0.5)
            r = bg_v * 0.85
            g = bg_v * 0.95
            b = bg_v * 1.25

            # Subtle inner tile border highlight
            if -0.045 < d_tile < 0.0:
                edge_k = 1.0 - abs(d_tile + 0.022) / 0.023
                r += 0.14 * edge_k
                g += 0.17 * edge_k
                b += 0.24 * edge_k

            # Monitor body centered slightly above middle
            mx, my = nx, ny + 0.07
            d_mon = _sdf_rounded_box(mx, my, 0.44, 0.29, 0.07)

            # 3-sided Ambilight RGB halo around left, top, right of monitor
            angle = math.atan2(my, mx)  # -pi..pi
            # Map clockwise around left -> top -> right -> magenta/amber/cyan/violet
            hue = ((angle + math.pi) / math.tau + 0.58) % 1.0
            hr, hg, hb = colorsys.hsv_to_rgb(hue, 0.92, 1.0)

            # Stronger glow on left, top, right (weaker below bottom bezel)
            side_mask = 1.0 if my < 0.22 else max(0.18, 1.0 - (my - 0.22) * 3.2)
            if d_mon > -0.02:
                glow = math.exp(-max(0.0, d_mon) * 4.6) * side_mask
                core = math.exp(-abs(d_mon - 0.03) * 14.0) * side_mask
                r += hr * (glow * 0.85 + core * 0.65)
                g += hg * (glow * 0.85 + core * 0.65)
                b += hb * (glow * 0.85 + core * 0.65)

            # Dark glossy monitor screen + bezel
            mon_alpha = max(0.0, min(1.0, 0.5 - d_mon * size * 0.5))
            if mon_alpha > 0.0:
                # Inner screen gradient
                sr = 0.07 + 0.05 * max(0.0, -my + 0.25)
                sg = 0.09 + 0.06 * max(0.0, -my + 0.25)
                sb = 0.14 + 0.10 * max(0.0, -my + 0.25)
                # Subtle warm LED glow accent inside screen center
                d_center = math.hypot(mx * 0.85, (my + 0.02) * 1.15)
                inner_g = math.exp(-d_center * 4.2) * 0.35
                sr += hr * inner_g
                sg += hg * inner_g
                sb += hb * inner_g

                # Thin bright bezel outline
                bezel = max(0.0, min(1.0, 1.0 - abs(d_mon + 0.025) * 38.0))
                sr += 0.28 * bezel
                sg += 0.33 * bezel
                sb += 0.42 * bezel

                r = r * (1.0 - mon_alpha) + sr * mon_alpha
                g = g * (1.0 - mon_alpha) + sg * mon_alpha
                b = b * (1.0 - mon_alpha) + sb * mon_alpha

            # Monitor stand neck & base
            d_neck = _sdf_rounded_box(nx, ny - 0.36, 0.07, 0.12, 0.02)
            d_base = _sdf_rounded_box(nx, ny - 0.50, 0.24, 0.045, 0.03)
            stand_a = max(
                max(0.0, min(1.0, 0.5 - d_neck * size * 0.5)),
                max(0.0, min(1.0, 0.5 - d_base * size * 0.5)),
            )
            if stand_a > 0.0:
                r = r * (1.0 - stand_a) + 0.55 * stand_a
                g = g * (1.0 - stand_a) + 0.62 * stand_a
                b = b * (1.0 - stand_a) + 0.72 * stand_a

            idx = (y * size + x) * 4
            buf[idx] = int(max(0.0, min(1.0, r)) * 255)
            buf[idx + 1] = int(max(0.0, min(1.0, g)) * 255)
            buf[idx + 2] = int(max(0.0, min(1.0, b)) * 255)
            buf[idx + 3] = int(tile_alpha * 255)

    return bytes(buf)


def generate_icon_files(ico_path: Path, png_path: Path | None = None) -> Tuple[Path, Path | None]:
    """Generate a multi-resolution Windows .ico (16..256px) and optional PNG favicon."""
    sizes = [16, 24, 32, 48, 64, 128, 256]
    png_blobs = []
    for sz in sizes:
        rgba = _render_icon_rgba(sz)
        png_blobs.append((sz, _encode_rgba_png(sz, sz, rgba)))

    if png_path is not None:
        # Save 128px PNG for web UI favicon
        for sz, blob in png_blobs:
            if sz == 128:
                png_path.write_bytes(blob)
                break

    # Assemble ICO header + directory entries + PNG payloads
    count = len(png_blobs)
    header = struct.pack("<HHH", 0, 1, count)
    dir_entries = bytearray()
    offset = 6 + count * 16
    for sz, blob in png_blobs:
        w_byte = 0 if sz >= 256 else sz
        h_byte = 0 if sz >= 256 else sz
        dir_entries.extend(
            struct.pack("<BBBBHHII", w_byte, h_byte, 0, 0, 1, 32, len(blob), offset)
        )
        offset += len(blob)

    ico_data = header + bytes(dir_entries) + b"".join(blob for _, blob in png_blobs)
    ico_path.write_bytes(ico_data)
    return ico_path, png_path


if __name__ == "__main__":
    base = Path(__file__).resolve().parent
    generate_icon_files(base / "lightcontrol.ico", base / "ui" / "icon.png")
    print("Generated lightcontrol.ico")
