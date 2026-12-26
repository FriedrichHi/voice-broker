"""Draws the app's icon, so that no picture has to be shipped. The same logo as on the settings page."""
import struct
import zlib

SIDE, CORNER = 100, 21           # the unit of the numbers below, and how round the ground is
GROUND, SOUND, TOWER, DECK = (5, 47, 44), (82, 174, 152), (243, 248, 245), (255, 202, 80)
# colour, left, top, width, height, how round. The first that holds a point wins.
SHAPES = ((DECK, 8, 62, 84, 8, 1.5), (TOWER, 26, 22, 8, 58, 0), (TOWER, 66, 22, 8, 58, 0),
          *((SOUND, x, y, 4.8, h, 2.4) for x, y, h in (
              (36.1, 46.6, 19.4), (43.8, 55.9, 10.1), (51.4, 55.9, 10.1), (59.1, 46.6, 19.4),
              (17.6, 42, 24), (77.6, 42, 24), (10.2, 54, 12), (85, 54, 12))))
LOOKS = 3                       # per point and direction, for smooth edges


def holds(x, y, left, top, width, height, rounded):
    if not (left <= x <= left + width and top <= y <= top + height):
        return False
    dx = max(left + rounded - x, x - (left + width - rounded), 0)
    dy = max(top + rounded - y, y - (top + height - rounded), 0)
    return dx * dx + dy * dy <= rounded * rounded or not (dx and dy)


def colour(x, y):
    """None outside the rounded square."""
    if not holds(x, y, 0, 0, SIDE, SIDE, CORNER):
        return None
    return next((c for c, *shape in SHAPES if holds(x, y, *shape)), GROUND)


def picture(wide, high, colour_at):
    """A PNG. `colour_at` gets a point in pixels and returns a colour, or None for nothing there."""
    steps = [(n + .5) / LOOKS for n in range(LOOKS)]
    rows = bytearray()
    for y in range(high):
        rows.append(0)
        for x in range(wide):
            found = [c for a in steps for b in steps if (c := colour_at(x + a, y + b))]
            rows += bytes(round(sum(part) / len(found)) for part in zip(*found)) if found else b"\0\0\0"
            rows.append(round(255 * len(found) / LOOKS ** 2))

    def chunk(kind, data):
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", wide, high, 8, 6, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(bytes(rows), 9)) + chunk(b"IEND", b""))


def png(size):
    return picture(size, size, lambda x, y: colour(x * SIDE / size, y * SIDE / size))


def ico(size=128):
    """For a Windows shortcut: one PNG, which Windows scales."""
    data = png(size)
    return struct.pack("<HHHBBBBHHII", 0, 1, 1, size, size, 0, 0, 1, 32, len(data), 22) + data
