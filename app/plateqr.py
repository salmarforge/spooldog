"""QR codes: byte mode, error correction M, versions 1-6."""

_QR_MAX_CHARS = 100
QR_TEXT_ERROR = "QR text must be a link or a short note of at most 100 characters."
_QR_TOO_LONG_ERROR = "That QR text is too long for the back of a nameplate."
_QR_BLOCKS_M = {1: (1, 16, 10), 2: (1, 28, 16), 3: (1, 44, 26), 4: (2, 32, 18), 5: (2, 43, 24), 6: (4, 27, 16)}
_QR_ALIGNMENT_M = {1: (), 2: (6, 18), 3: (6, 22), 4: (6, 26), 5: (6, 30), 6: (6, 34)}
_QR_REMAINDER_BITS = {1: 0, 2: 7, 3: 7, 4: 7, 5: 7, 6: 7}
_QR_GF_EXP = [0] * 512
_QR_GF_LOG = [0] * 256


def _qr_init_gf() -> None:
    x = 1
    for i in range(255):
        _QR_GF_EXP[i] = x
        _QR_GF_LOG[x] = i
        x <<= 1
        if x & 0x100:
            x ^= 0x11D
    for i in range(255, 512):
        _QR_GF_EXP[i] = _QR_GF_EXP[i - 255]


_qr_init_gf()


def _qr_poly_mul(a, b):
    out = [0] * (len(a) + len(b) - 1)
    for i, av in enumerate(a):
        for j, bv in enumerate(b):
            out[i + j] ^= _QR_GF_EXP[_QR_GF_LOG[av] + _QR_GF_LOG[bv]] if av and bv else 0
    return out


def _qr_rs_generator(degree: int):
    poly = [1]
    for i in range(degree):
        poly = _qr_poly_mul(poly, [1, _QR_GF_EXP[i]])
    return poly


def _qr_rs_encode(data, ec_len: int):
    gen = _qr_rs_generator(ec_len)
    rem = list(data) + [0] * ec_len
    for i in range(len(data)):
        coef = rem[i]
        if coef == 0:
            continue
        lead = _QR_GF_LOG[coef]
        for j in range(1, len(gen)):
            if gen[j]:
                rem[i + j] ^= _QR_GF_EXP[lead + _QR_GF_LOG[gen[j]]]
    return rem[len(data):]


def _qr_matrix_size(version: int) -> int:
    return 4 * version + 17


def _qr_pick_version(byte_len: int) -> int:
    """Smallest version 1..6 that fits a byte-mode segment of byte_len bytes at error correction level M."""
    for version in range(1, 7):
        blocks, data_per, _ec_per = _QR_BLOCKS_M[version]
        if 4 + 8 + 8 * byte_len <= blocks * data_per * 8:
            return version
    raise ValueError(_QR_TOO_LONG_ERROR)


def _qr_codewords(data_bytes, version: int):
    """Data codewords padded to the block capacity, error correction codewords, interleaved."""
    blocks, data_per, ec_per = _QR_BLOCKS_M[version]
    capacity = blocks * data_per * 8
    bits = []

    def emit(value: int, count: int) -> None:
        for k in range(count - 1, -1, -1):
            bits.append((value >> k) & 1)

    emit(0b0100, 4)            # byte mode
    emit(len(data_bytes), 8)   # versions 1..6 use an 8-bit byte-mode length
    for byte in data_bytes:
        emit(byte, 8)
    emit(0, min(4, capacity - len(bits)))          # terminator
    if len(bits) % 8:
        emit(0, 8 - (len(bits) % 8))
    pad = 0xEC
    while len(bits) < capacity:
        emit(pad, 8)
        pad = 0xEC if pad == 0x11 else 0x11

    codewords = [sum(bit << (7 - k) for k, bit in enumerate(bits[i:i + 8])) for i in range(0, capacity, 8)]
    data_blocks = [codewords[i * data_per:(i + 1) * data_per] for i in range(blocks)]
    ec_blocks = [_qr_rs_encode(block, ec_per) for block in data_blocks]
    out = [block[i] for i in range(data_per) for block in data_blocks]
    out += [block[i] for i in range(ec_per) for block in ec_blocks]
    return out


def _qr_reserved_cells(version: int):
    """Cells the data and mask cannot use: finder patterns, separators, timing, alignment, format areas."""
    size = _qr_matrix_size(version)
    reserved = [[False] * size for _ in range(size)]

    def block(r0: int, c0: int, height: int, width: int) -> None:
        for r in range(r0, r0 + height):
            for c in range(c0, c0 + width):
                if 0 <= r < size and 0 <= c < size:
                    reserved[r][c] = True

    block(0, 0, 9, 9)
    block(0, size - 8, 9, 8)
    block(size - 8, 0, 8, 9)
    for i in range(size):
        reserved[6][i] = True
        reserved[i][6] = True
    centres = _QR_ALIGNMENT_M[version]
    for r in centres:
        for c in centres:
            if (r <= 8 and c <= 8) or (r <= 8 and c >= size - 8) or (r >= size - 8 and c <= 8):
                continue
            block(r - 2, c - 2, 5, 5)
    return reserved


def _qr_place_codewords(matrix, reserved, version: int, data_bytes) -> None:
    """Write the codeword bits up and down the two-column zigzag, skipping the reserved cells."""
    size = len(matrix)
    bits = []
    for cw in _qr_codewords(data_bytes, version):
        for k in range(7, -1, -1):
            bits.append((cw >> k) & 1)
    bits.extend([0] * _QR_REMAINDER_BITS[version])

    index = 0
    col = size - 1
    upward = True
    while col > 0:
        if col == 6:
            col -= 1
        rows = range(size - 1, -1, -1) if upward else range(0, size)
        for r in rows:
            for c in (col, col - 1):
                if reserved[r][c]:
                    continue
                matrix[r][c] = bits[index] if index < len(bits) else 0
                index += 1
        upward = not upward
        col -= 2


def _qr_function_modules(version: int):
    """Finder patterns, separators, timing patterns, alignment patterns and the dark module."""
    size = _qr_matrix_size(version)
    modules = [[0] * size for _ in range(size)]

    def finder(r0: int, c0: int) -> None:
        for r in range(-1, 8):
            for c in range(-1, 8):
                rr, cc = r0 + r, c0 + c
                if not (0 <= rr < size and 0 <= cc < size):
                    continue
                if r in (-1, 7) or c in (-1, 7):
                    modules[rr][cc] = 0
                elif r in (0, 6) or c in (0, 6) or (2 <= r <= 4 and 2 <= c <= 4):
                    modules[rr][cc] = 1
                else:
                    modules[rr][cc] = 0

    finder(0, 0)
    finder(0, size - 7)
    finder(size - 7, 0)
    for i in range(8, size - 8):
        modules[i][6] = 1 if i % 2 == 0 else 0
        modules[6][i] = 1 if i % 2 == 0 else 0
    centres = _QR_ALIGNMENT_M[version]
    for r in centres:
        for c in centres:
            if (r <= 8 and c <= 8) or (r <= 8 and c >= size - 8) or (r >= size - 8 and c <= 8):
                continue
            for dr in range(-2, 3):
                for dc in range(-2, 3):
                    modules[r + dr][c + dc] = 1 if max(abs(dr), abs(dc)) != 1 else 0
    modules[size - 8][8] = 1   # the dark module
    return modules


def _qr_format_bits(mask: int):
    """The 15 format bits (error correction level M plus the mask) with their BCH error correction."""
    data = (0b00 << 3) | mask
    rem = data
    for _ in range(10):
        rem = ((rem << 1) ^ ((rem >> 9) * 0x537)) & 0x7FF
    value = ((data << 10) | rem) ^ 0x5412
    return [(value >> k) & 1 for k in range(15)]


def _qr_format_positions(size: int):
    """(row, column, bit) for every format bit in both copies, bit 0 being the least significant."""
    positions = []
    for bit in range(6):
        positions.append((bit, 8, bit))
    for bit in (6, 7):
        positions.append((bit + 1, 8, bit))
    for bit in range(8, 15):
        positions.append((size - 15 + bit, 8, bit))
    for bit in range(8):
        positions.append((8, size - bit - 1, bit))
    positions.append((8, 7, 8))
    for bit in range(9, 15):
        positions.append((8, 14 - bit, bit))
    return positions


_QR_MASK_FN = [
    lambda r, c: (r + c) % 2 == 0,
    lambda r, c: r % 2 == 0,
    lambda r, c: c % 3 == 0,
    lambda r, c: (r + c) % 3 == 0,
    lambda r, c: ((r // 2) + (c // 3)) % 2 == 0,
    lambda r, c: (r * c % 2) + (r * c % 3) == 0,
    lambda r, c: ((r * c % 2) + (r * c % 3)) % 2 == 0,
    lambda r, c: ((r * c % 3) + ((r + c) % 2)) % 2 == 0,
]


def _qr_mask_penalty(grid) -> int:
    """Penalty score of a finished grid: long runs, 2x2 blocks, finder-like patterns, dark-module balance."""
    size = len(grid)
    score = 0

    for line in (grid, [[grid[r][c] for r in range(size)] for c in range(size)]):
        for row in line:
            run = 1
            for k in range(1, size):
                if row[k] == row[k - 1]:
                    run += 1
                else:
                    if run >= 5:
                        score += 3 + (run - 5)
                    run = 1
            if run >= 5:
                score += 3 + (run - 5)

    for r in range(size - 1):
        for c in range(size - 1):
            v = grid[r][c]
            if grid[r][c + 1] == v and grid[r + 1][c] == v and grid[r + 1][c + 1] == v:
                score += 3

    head = [1, 0, 1, 1, 1, 0, 1, 0, 0, 0, 0]
    tail = [0, 0, 0, 0, 1, 0, 1, 1, 1, 0, 1]
    for r in range(size):
        for c in range(size - 10):
            window = [grid[r][c + k] for k in range(11)]
            if window == head or window == tail:
                score += 40
    for c in range(size):
        for r in range(size - 10):
            window = [grid[r + k][c] for k in range(11)]
            if window == head or window == tail:
                score += 40

    dark = sum(sum(row) for row in grid)
    total = size * size
    score += abs(100 * dark - 50 * total) // (5 * total) * 10
    return score


def qr_encode(text: str):
    """Encode text as a QR matrix: (rows of 0/1, version). Byte mode only, error correction level M.

    Versions 1..6 only, which is every code that can still be read off the back of a nameplate.
    """
    data = text.encode("utf-8")
    version = _qr_pick_version(len(data))
    size = _qr_matrix_size(version)
    reserved = _qr_reserved_cells(version)

    data_grid = [[0] * size for _ in range(size)]
    _qr_place_codewords(data_grid, reserved, version, data)
    function_modules = _qr_function_modules(version)

    def masked(mask: int):
        grid = [row[:] for row in data_grid]
        for r in range(size):
            for c in range(size):
                if reserved[r][c]:
                    grid[r][c] = function_modules[r][c]
                elif _QR_MASK_FN[mask](r, c):
                    grid[r][c] ^= 1
        bits = _qr_format_bits(mask)
        for r, c, bit in _qr_format_positions(size):
            grid[r][c] = bits[bit]
        return grid

    best_grid, best_score = None, None
    for mask in range(8):
        grid = masked(mask)
        score = _qr_mask_penalty(grid)
        if best_score is None or score < best_score:
            best_grid, best_score = grid, score
    return best_grid, version


def qr_text_from_spec(value):
    """QR text from spec["qr"] as (text, error): None when absent or blank, plain error when unusable."""
    if value is None or value == "":
        return None, None
    if isinstance(value, bool) or not isinstance(value, str):
        return None, QR_TEXT_ERROR
    text = value.strip()
    if not text:
        return None, None
    if len(text) > _QR_MAX_CHARS:
        return None, QR_TEXT_ERROR
    return text, None
