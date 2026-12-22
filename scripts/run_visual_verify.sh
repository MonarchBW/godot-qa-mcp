# M0 verification: visual-mode capture gate (the --headless screenshot trap).
#
# Boots the demo under xvfb + software renderer (llvmpipe via opengl3), waits
# for a rendered frame, grabs it, saves a PNG, and asserts PIXEL VARIANCE > 0
# (a black frame fails — silent regressions must never pass).
#
# Exit criteria (plan §7 M0): this script exits 0 with variance > 0.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
GODOT="${GODOT_BIN:-$HOME/.local/bin/godot}"
DEMO="$REPO_ROOT/demo"
OUT="${VISUAL_OUT:-/tmp/godot-qa-mcp-visual.png}"

if [[ ! -x "$GODOT" ]]; then
	echo "FAIL: godot binary not found at $GODOT (set GODOT_BIN)" >&2
	exit 1
fi
if ! command -v xvfb-run >/dev/null 2>&1; then
	echo "FAIL: xvfb-run not found (sudo apt install xvfb)" >&2
	exit 1
fi

CAPTURE_SCRIPT="$REPO_ROOT/scripts/capture_once.gd"

echo "== visual capture: xvfb + opengl3 (llvmpipe software GL) =="
export GODOT_QA_PORT="${GODOT_QA_PORT:-7420}"
export GODOT_QA_TOKEN="${GODOT_QA_TOKEN:-m0-visual-token}"

xvfb-run -a "$GODOT" --path "$DEMO" --rendering-driver opengl3 \
	--audio-driver Dummy --fixed-fps 60 --script "$CAPTURE_SCRIPT" -- "$OUT"

echo "capture saved: $OUT"

echo "== pixel variance assertion =="
python3 - "$OUT" <<'PYEOF'
import struct
import sys
import zlib

path = sys.argv[1]
raw = open(path, "rb").read()

# Minimal PNG parse: IHDR + IDAT, then proper scanline reconstruction.
# Filter bytes are NOT pixel values — they must be un-filtered first, or the
# variance gate measures residuals instead of the frame.
assert raw[:8] == b"\x89PNG\r\n\x1a\n", "not a PNG"
pos = 8
width = height = bit_depth = color_type = 0
idat = bytearray()
while pos < len(raw):
    length = struct.unpack(">I", raw[pos:pos + 4])[0]
    ctype = raw[pos + 4:pos + 8]
    data = raw[pos + 8:pos + 8 + length]
    if ctype == b"IHDR":
        width, height, bit_depth, color_type = struct.unpack(">IIBB", data[:10])
    elif ctype == b"IDAT":
        idat += data
    elif ctype == b"IEND":
        break
    pos += 12 + length

assert bit_depth == 8, f"unexpected bit depth {bit_depth}"
channels = {0: 1, 2: 3, 4: 2, 6: 4}[color_type]
bpp = channels  # 8-bit samples
stride = width * bpp
decomp = zlib.decompress(bytes(idat))
assert len(decomp) == height * (stride + 1), "IDAT size mismatch"


def paeth(a: int, b: int, c: int) -> int:
    p = a + b - c
    pa, pb, pc = abs(p - a), abs(p - b), abs(p - c)
    if pa <= pb and pa <= pc:
        return a
    if pb <= pc:
        return b
    return c


recon = bytearray(width * height * bpp)
prev = bytearray(stride)
off = 0
for y in range(height):
    f = decomp[off]
    off += 1
    row = bytearray(decomp[off:off + stride])
    off += stride
    if f == 0:
        pass
    elif f == 1:  # Sub
        for i in range(bpp, stride):
            row[i] = (row[i] + row[i - bpp]) & 255
    elif f == 2:  # Up
        for i in range(stride):
            row[i] = (row[i] + prev[i]) & 255
    elif f == 3:  # Average
        for i in range(stride):
            a = row[i - bpp] if i >= bpp else 0
            row[i] = (row[i] + ((a + prev[i]) >> 1)) & 255
    elif f == 4:  # Paeth
        for i in range(stride):
            a = row[i - bpp] if i >= bpp else 0
            c = prev[i - bpp] if i >= bpp else 0
            row[i] = (row[i] + paeth(a, prev[i], c)) & 255
    else:
        raise AssertionError(f"bad PNG filter {f} on row {y}")
    base = y * stride
    recon[base:base + stride] = row
    prev = row

values = recon
n = len(values)
mean = sum(values) / n
variance = sum((v - mean) ** 2 for v in values) / n
print(f"image {width}x{height}: distinct_bytes={len(set(values))} mean={mean:.2f} variance={variance:.2f}")
assert len(set(values)) > 1, "FAIL: black/uniform frame (pixel variance gate)"
assert variance > 0, "FAIL: zero variance frame"
print("visual capture gate: PASS (non-black frame confirmed)")
PYEOF

echo "run_visual_verify: ALL GREEN"