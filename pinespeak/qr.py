"""QR codes for short links: byte mode, error correction M, versions 1 to 5 (up to 84 characters)."""
# For each version: data bytes in all, correction bytes per block, blocks.
_SIZES = {1: (16, 10, 1), 2: (28, 16, 1), 3: (44, 26, 1), 4: (64, 18, 2), 5: (86, 24, 2)}
_EXP, _LOG = [1] * 512, [0] * 256
for _n in range(1, 512):
    _v = _EXP[_n - 1] << 1
    _EXP[_n] = _v ^ 0x11D if _v & 256 else _v
for _n in range(255):
    _LOG[_EXP[_n]] = _n


def _correction(data, count):
    """The remainder of the data divided by the generator polynomial, over GF(256)."""
    generator = [1]
    for n in range(count):
        generator = [(generator[k] if k < len(generator) else 0) ^ (_EXP[_LOG[generator[k - 1]] + n] if k else 0) for k in range(len(generator) + 1)]
    rest = list(data) + [0] * count
    for n in range(len(data)):
        if rest[n]:
            lead = _LOG[rest[n]]
            for k, g in enumerate(generator):
                rest[n + k] ^= _EXP[_LOG[g] + lead]
    return rest[-count:]


def _words(text):
    raw = text.encode()
    version = next((v for v, (size, _, _) in _SIZES.items() if len(raw) + 2 <= size), None)
    if not version:
        raise ValueError("Too long for this QR code")
    size, extra, blocks = _SIZES[version]
    bits = "0100" + f"{len(raw):08b}" + "".join(f"{b:08b}" for b in raw) + "0000"
    bits = bits[:size * 8]
    bits += "0" * (-len(bits) % 8)
    data = [int(bits[n:n + 8], 2) for n in range(0, len(bits), 8)]
    data += [(0xEC, 0x11)[n % 2] for n in range(size - len(data))]
    part = size // blocks
    parts = [data[n * part:(n + 1) * part] for n in range(blocks)]
    checks = [_correction(p, extra) for p in parts]
    return version, [p[n] for n in range(part) for p in parts] + [c[n] for n in range(extra) for c in checks]


_MASKS = (lambda r, c: (r + c) % 2 == 0, lambda r, c: r % 2 == 0, lambda r, c: c % 3 == 0, lambda r, c: (r + c) % 3 == 0,
          lambda r, c: (r // 2 + c // 3) % 2 == 0, lambda r, c: r * c % 2 + r * c % 3 == 0,
          lambda r, c: (r * c % 2 + r * c % 3) % 2 == 0, lambda r, c: ((r + c) % 2 + r * c % 3) % 2 == 0)


def _penalty(grid):
    """How hard the pattern is to read, by the standard's four rules."""
    size, total = len(grid), 0
    for lines in (grid, list(zip(*grid))):
        for line in lines:
            text, run = "".join("1" if x else "0" for x in line), 1
            for n in range(1, size + 1):
                if n < size and text[n] == text[n - 1]:
                    run += 1
                else:
                    total += run - 2 if run >= 5 else 0
                    run = 1
            total += 40 * sum(text.startswith(p, n) for n in range(size - 10) for p in ("10111010000", "00001011101"))
    total += 3 * sum(grid[r][c] == grid[r + 1][c] == grid[r][c + 1] == grid[r + 1][c + 1] for r in range(size - 1) for c in range(size - 1))
    dark = sum(map(sum, grid)) * 100 / size ** 2
    return total + 10 * int(abs(dark - 50) // 5)


def matrix(text):
    """The dots of the code, row by row, without the quiet zone: True is dark."""
    version, words = _words(text)
    size = 17 + 4 * version
    grid, fixed = [[False] * size for _ in range(size)], [[False] * size for _ in range(size)]

    def put(r, c, dark):
        if 0 <= r < size and 0 <= c < size:
            grid[r][c], fixed[r][c] = bool(dark), True

    for top, left in ((0, 0), (0, size - 7), (size - 7, 0)):
        for r in range(-1, 8):
            for c in range(-1, 8):
                put(top + r, left + c, 0 <= r <= 6 and 0 <= c <= 6 and (r in (0, 6) or c in (0, 6) or 2 <= r <= 4 and 2 <= c <= 4))
    if version > 1:
        for r in range(-2, 3):
            for c in range(-2, 3):
                put(size - 7 + r, size - 7 + c, max(abs(r), abs(c)) != 1)
    for n in range(8, size - 8):
        put(6, n, n % 2 == 0)
        put(n, 6, n % 2 == 0)
    around = [(8, n) for n in (0, 1, 2, 3, 4, 5, 7, 8)] + [(n, 8) for n in (7, 5, 4, 3, 2, 1, 0)]
    beside = [(size - 1 - n, 8) for n in range(7)] + [(8, size - 8 + n) for n in range(8)]
    for r, c in around + beside + [(size - 8, 8)]:
        put(r, c, (r, c) == (size - 8, 8))
    bits = iter("".join(f"{w:08b}" for w in words))
    up, column = True, size - 1
    while column > 0:
        if column == 6:
            column -= 1
        for r in (range(size - 1, -1, -1) if up else range(size)):
            for c in (column, column - 1):
                if not fixed[r][c]:
                    grid[r][c] = next(bits, "0") == "1"
        up, column = not up, column - 2
    best = None
    for number, mask in enumerate(_MASKS):
        tried = [[v != (not fixed[r][c] and mask(r, c)) for c, v in enumerate(row)] for r, row in enumerate(grid)]
        rest = number << 10  # level M is 00
        for n in range(4, -1, -1):
            if rest >> (n + 10) & 1:
                rest ^= 0x537 << n
        code = (number << 10 | rest) ^ 0x5412
        for places in (around, beside):
            for n, (r, c) in enumerate(places):
                tried[r][c] = bool(code >> (14 - n) & 1)
        score = _penalty(tried)
        if best is None or score < best[0]:
            best = score, tried
    return best[1]
