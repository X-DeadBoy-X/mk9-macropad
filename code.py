# =============================================================================
#  MK9 Everyday Macropad  --  CircuitPython firmware (Windows-oriented)
# =============================================================================
#  A 3x3 macro keypad + reactive lighting for the DCZia MK9 badge (RP2040).
#
#  This file is fully SELF-CONTAINED: it uses only CircuitPython built-in
#  modules, so the board needs nothing in /lib. Just drop this file on the
#  CIRCUITPY drive as `code.py`. It never types on its own -- keys only send
#  input when you physically press them.
#
#  HARDWARE PINOUT (verified against the badge's own hardware-test firmware;
#  note these differ from some published docs):
#    * NeoPixels (15):      data on GP21, GRB order
#    * Key matrix (3x3):    rows GP27/GP26/GP16, cols GP17/GP13/GP0,
#                           columns_to_anodes=True   <-- required, or keys fail
#    * Accelerometer MSA301: I2C on SCL=GP19, SDA=GP18 (optional; wrapped safely)
#
#  KEY LAYOUT (key numbers = row*3 + col):
#      0 = top-left      1 = top-mid       2 = top-right
#      3 = mid-left      4 = center        5 = mid-right
#      6 = bottom-left   7 = bottom-mid    8 = bottom-right
#
#  WHAT EACH KEY DOES (see BASE / FN tables below to change):
#      [FN / Play/Pause]  [Prev track]   [Next track]
#      [Volume Down]      [Mute]         [Volume Up]
#      [Play/Pause]       [Bright Down]  [Bright Up]
#    - Top-left (0) is the FN / launch modifier:
#        * quick tap        -> Play/Pause
#        * hold + tap a key -> launch a pinned taskbar app (Win+1..8), or,
#                              on the CENTER key, cycle the LED pattern.
#      While FN is held the board shows a purple wash (launch-mode indicator).
#    - Volume & brightness keys auto-repeat while held.
#
#  LIGHTING (see the "LED PATTERNS" section and PALETTES to change):
#    - Default: full rainbow wave flowing across all LEDs.
#    - HOLD a key ~1s -> the whole board switches to that key's colour FAMILY
#      (a multi-colour palette) and keeps it. Keys 1-7 each have a palette;
#      key 8 (bottom-right) resets to the rainbow. Key 0 (FN) never changes it.
#    - TAP a key -> a bright, rotating-colour ripple sweeps outward.
#    - SHAKE the badge -> cycle the animation style (wave / breathing / sparkle)
#      within the current colour family. TILT nudges the colours.
#      (Also: hold FN + tap CENTER cycles the animation, if the accel is flaky.)
# =============================================================================

import gc
import math
import random
import time
import struct
import board
import busio
import keypad
import digitalio
import usb_hid
from neopixel_write import neopixel_write

# ---- Global constants -------------------------------------------------------
NUM = 15                 # total LEDs (9 key + 6 backlight)
BACKLIGHT_START = 9      # index of the first backlight LED
BRIGHT = 0.45            # overall LED brightness 0.0-1.0 (raise/lower to taste)


def wheel(pos):
    """Map a position 0-255 around the colour wheel to an (r, g, b) tuple.
    Always fully saturated (one channel is 0), so it never looks white."""
    pos = int(pos) % 256
    if pos < 85:
        return (255 - pos * 3, pos * 3, 0)
    if pos < 170:
        pos -= 85
        return (0, 255 - pos * 3, pos * 3)
    pos -= 170
    return (pos * 3, 0, 255 - pos * 3)


# =============================================================================
#  COLOUR FAMILIES (PALETTES)
#  ---------------------------------------------------------------------------
#  Each key 1-7 holds a palette: a small list of (r, g, b) colours. When you
#  HOLD that key, the whole board flows through its palette. Edit these freely
#  -- add/remove colours, change RGB values. Tips:
#    * Keep at least one channel low (near 0) so colours stay vivid, not white.
#    * 3-5 colours per palette looks good; mixing warm + cool gives contrast.
#  Index 0 and 8 are placeholders (key 0 = FN, key 8 = rainbow) and unused.
# =============================================================================
PALETTES = [
    [(255, 0, 0)],                                                 # 0 unused (FN)
    [(255, 90, 0), (255, 0, 0), (255, 0, 120), (255, 170, 0)],     # 1 fire: orange/red/pink/amber
    [(255, 70, 0), (255, 0, 130), (170, 0, 255), (0, 110, 255)],   # 2 orange/pink/purple/blue
    [(255, 0, 160), (150, 0, 255), (0, 120, 255), (255, 120, 0)],  # 3 pink/purple/blue/orange
    [(0, 80, 255), (0, 220, 255), (160, 0, 255), (255, 0, 200)],   # 4 blue/cyan/purple/magenta
    [(255, 0, 0), (255, 120, 0), (255, 0, 150), (120, 0, 255)],    # 5 red/orange/pink/purple
    [(255, 0, 180), (130, 0, 255), (0, 90, 255), (0, 210, 220)],   # 6 magenta/purple/blue/teal
    [(255, 20, 0), (255, 0, 110), (150, 0, 255), (40, 0, 255)],    # 7 red/pink/violet/blue
    [(0, 120, 255)],                                               # 8 unused (rainbow)
]


def pal_at(pal, p):
    """Return the colour at float position `p` in palette `pal`, blending
    smoothly between the two nearest palette entries (wraps around)."""
    n = len(pal)
    p = p % n
    idx = int(p)
    f = p - idx
    a = pal[idx]
    b = pal[(idx + 1) % n]
    return (a[0] + (b[0] - a[0]) * f, a[1] + (b[1] - a[1]) * f, a[2] + (b[2] - a[2]) * f)


# =============================================================================
#  LED DRIVER (built-in neopixel_write on GP21, GRB order)
# =============================================================================
_leds = False
try:
    _pin = digitalio.DigitalInOut(board.GP21)      # <-- NeoPixel data pin
    _pin.direction = digitalio.Direction.OUTPUT
    _buf = bytearray(NUM * 3)
    _leds = True
except Exception:
    _leds = False

# Ripple colour used per key when tapped is a rotating hue (see add_ripple).
KEY_COLORS = [wheel((k * 28) % 256) for k in range(9)]

# Physical (x, y) grid position of every LED, used to compute ripple distance.
LED_X = [0.0, 0.0, 0.0, 1.0, 1.0, 1.0, 2.0, 2.0, 2.0, -0.7, 1.0, 2.7, 2.7, 1.0, -0.7]
LED_Y = [0.0, 1.0, 2.0, 0.0, 1.0, 2.0, 0.0, 1.0, 2.0, 2.7, 3.2, 2.7, -0.7, -1.2, -0.7]

# Per-LED hue offset for the rainbow-wave pattern (keys spread by row/col).
PHASE = []
for i in range(NUM):
    if i < 9:
        PHASE.append((i // 3) * 45 + (i % 3) * 30)
    else:
        PHASE.append((i - BACKLIGHT_START) * 40 + 128)

# Working RGB buffers, reused every frame (pre-allocated to avoid GC churn).
R = [0] * NUM
G = [0] * NUM
B = [0] * NUM
sparkle = [0.0] * NUM    # per-LED brightness for the sparkle pattern


def show():
    """Push the R/G/B buffers to the LEDs, applying BRIGHT and GRB order."""
    if not _leds:
        return
    for i in range(NUM):
        r = R[i]
        g = G[i]
        b = B[i]
        r = 0 if r < 0 else (255 if r > 255 else r)
        g = 0 if g < 0 else (255 if g > 255 else g)
        b = 0 if b < 0 else (255 if b > 255 else b)
        _buf[i * 3] = int(g * BRIGHT)          # WS2812 expects Green first
        _buf[i * 3 + 1] = int(r * BRIGHT)
        _buf[i * 3 + 2] = int(b * BRIGHT)
    try:
        neopixel_write(_pin, _buf)
    except Exception:
        pass


# =============================================================================
#  ACCELEROMETER (MSA301 over raw I2C -- optional; failure is non-fatal)
#  Used for shake-to-cycle-pattern and tilt-to-shift-hue. If the sensor can't
#  be reached, _i2c stays None and everything else keeps working.
# =============================================================================
_i2c = None
_ar = bytearray(6)
try:
    _i2c = busio.I2C(board.GP19, board.GP18)     # SCL=GP19, SDA=GP18
    while not _i2c.try_lock():
        pass
    _i2c.writeto(0x26, bytes([0x11, 0x00]))      # power mode = NORMAL
    _i2c.writeto(0x26, bytes([0x0F, 0x01]))      # +/-4g, 14-bit
    _i2c.writeto(0x26, bytes([0x10, 0x09]))      # 500 Hz, all axes enabled
    # keep the I2C lock held -- nothing else on the badge uses I2C
except Exception:
    _i2c = None


def read_accel():
    """Return (x, y, z) raw acceleration, or None if unavailable."""
    if not _i2c:
        return None
    try:
        _i2c.writeto(0x26, b"\x02")              # point at the X-axis register
        _i2c.readfrom_into(0x26, _ar)            # read 6 bytes (X, Y, Z)
        x = struct.unpack_from("<h", _ar, 0)[0] >> 2   # 14-bit, left-justified
        y = struct.unpack_from("<h", _ar, 2)[0] >> 2
        z = struct.unpack_from("<h", _ar, 4)[0] >> 2
        return (x, y, z)
    except Exception:
        return None


# =============================================================================
#  KEY MATRIX
#  columns_to_anodes=True is REQUIRED on this board -- with False the top row
#  never registers. Row/col pins come from the badge schematic.
# =============================================================================
row_pins = (board.GP27, board.GP26, board.GP16)
col_pins = (board.GP17, board.GP13, board.GP0)
keys = keypad.KeyMatrix(row_pins, col_pins, columns_to_anodes=True)

# =============================================================================
#  USB HID -- keyboard + consumer-control (media) devices
#  A default CircuitPython install enables both automatically, so no boot.py
#  is needed. We just grab references to each device here.
# =============================================================================
kbd = None
cc = None
for d in usb_hid.devices:
    try:
        if d.usage_page == 0x01 and d.usage == 0x06:      # keyboard
            kbd = d
        elif d.usage_page == 0x0C and d.usage == 0x01:    # consumer control
            cc = d
    except Exception:
        pass

_kb = bytearray(8)       # reusable HID keyboard report
_cc = bytearray(2)       # reusable HID consumer report


def kb_send(mod, code):
    """Press then release one keyboard key with an optional modifier.
    `mod` is a modifier bitmask (GUI = Windows key = 0x08); `code` is a
    USB HID keycode. The 0.06 s hold gives Windows time to register Win+n."""
    if not kbd:
        return
    _kb[0] = mod
    _kb[2] = code
    kbd.send_report(_kb)
    time.sleep(0.06)
    for i in range(8):
        _kb[i] = 0
    kbd.send_report(_kb)


def cc_tap(code):
    """Fire one consumer-control (media) code, e.g. volume/play/mute."""
    if not cc:
        return
    _cc[0] = code & 0xFF
    _cc[1] = (code >> 8) & 0xFF
    cc.send_report(_cc)
    time.sleep(0.02)
    _cc[0] = 0
    _cc[1] = 0
    cc.send_report(_cc)


# ---- HID codes --------------------------------------------------------------
# Consumer-control (media) codes:
PLAY, NEXT, PREV = 0xCD, 0xB5, 0xB6
VUP, VDN, MUTE = 0xE9, 0xEA, 0xE2
BUP, BDN = 0x6F, 0x70           # monitor brightness up / down
# Keyboard modifier + digit keycodes (for Win+1..Win+8 app launching):
GUI = 0x08                      # left-GUI / Windows key modifier bit
DIGIT = (0x1E, 0x1F, 0x20, 0x21, 0x22, 0x23, 0x24, 0x25)   # keycodes '1'..'8'

# =============================================================================
#  KEY MAPS  --  THIS IS WHERE YOU CHANGE WHAT KEYS DO
#  ---------------------------------------------------------------------------
#  FN_KEY   : which key acts as the hold-to-launch modifier (default 0 = top-left)
#  CYCLE_KEY: which key, in the FN layer, cycles the LED animation (default 4)
#
#  BASE : action for each key on a normal press. Each action is a tuple:
#           ("cc", <media code>)  -> send a media/volume/brightness key
#           ("app", <n>)          -> launch pinned taskbar app n  (Win+n)
#         Example: to make bottom-left send Next track: 6: ("cc", NEXT)
#
#  FN   : action for each key while FN (top-left) is held (the launch layer).
#         Center key (CYCLE_KEY) is handled specially and cycles patterns.
#
#  REPEAT : keys that auto-repeat their BASE action while held (volume/bright).
# =============================================================================
FN_KEY = 0
CYCLE_KEY = 4
BASE = {
    0: ("cc", PLAY), 1: ("cc", PREV), 2: ("cc", NEXT),
    3: ("cc", VDN),  4: ("cc", MUTE), 5: ("cc", VUP),
    6: ("cc", PLAY), 7: ("cc", BDN),  8: ("cc", BUP),
}
FN = {
    1: ("app", 1), 2: ("app", 2), 3: ("app", 3),
    5: ("app", 5), 6: ("app", 6), 7: ("app", 7), 8: ("app", 8),
}
REPEAT = (3, 5, 7, 8)


def do(a):
    """Execute a key action tuple from BASE / FN."""
    if not a:
        return
    if a[0] == "cc":
        cc_tap(a[1])
    else:
        kb_send(GUI, DIGIT[a[1] - 1])


# =============================================================================
#  RIPPLES (the wave that sweeps out from a tapped key)
#  A small fixed pool avoids per-press memory allocation. Tunables below.
# =============================================================================
RMAX = 6                 # max simultaneous ripples
r_on = [False] * RMAX
r_t = [0.0] * RMAX       # start time
r_o = [0] * RMAX         # origin key
r_col = [(0, 0, 0)] * RMAX
tap_hue = 0              # rotates each tap so consecutive taps differ in colour
RIPPLE_SPEED = 1.8       # grid units per second the wavefront expands
RIPPLE_MAX_R = 4.5       # radius at which a ripple disappears
RIPPLE_WIDTH = 0.9       # thickness of the wavefront


def add_ripple(k, now):
    """Start a ripple from key k, in the next rotating colour."""
    global tap_hue
    tap_hue = (tap_hue + 45) % 256           # step the hue each tap
    color = wheel(tap_hue)
    for s in range(RMAX):
        if not r_on[s]:
            r_on[s] = True
            r_t[s] = now
            r_o[s] = k
            r_col[s] = color
            return
    # pool full -> reuse the oldest slot
    oldest = 0
    for s in range(1, RMAX):
        if r_t[s] < r_t[oldest]:
            oldest = s
    r_t[oldest] = now
    r_o[oldest] = k
    r_col[oldest] = color


# =============================================================================
#  RUNTIME STATE
# =============================================================================
pattern = 0              # 0 = rainbow wave, 1 = breathing, 2 = sparkle
NUM_PATTERNS = 3
held = [False] * 9       # which keys are physically down right now
accel_hue = 0            # hue offset from tilt
last_accel = 0.0
last_shake = 0.0
SHAKE_MAG = 3600         # raw accel magnitude that counts as a shake
SHAKE_COOLDOWN = 1.5     # min seconds between shake-triggered pattern changes

fn_held = False          # is the FN (top-left) key currently held?
fn_press = 0.0
fn_used = False          # did another key get pressed during this FN hold?
held_key = None          # key currently auto-repeating (volume/brightness)
held_action = None
next_rep = 0.0
last_launch_k = -1       # debounce so one FN+tap launches one app
last_launch_t = 0.0
REP_DELAY = 0.4          # delay before auto-repeat starts
REP_INT = 0.15           # interval between auto-repeats
last = 0.0               # last render timestamp
last_gc = 0.0
bhue = 0.0               # slow hue drift for breathing/sparkle
theme_index = 1          # which palette (1-7) is active
theme_set = False        # False = default rainbow; True = a colour family
press_time = [0.0] * 9   # when each key went down (for hold detection)
theme_done = [False] * 9 # has this hold already switched the family?
THEME_HOLD = 0.8         # seconds to hold a key before its family kicks in


def cycle_pattern():
    global pattern
    pattern = (pattern + 1) % NUM_PATTERNS


# =============================================================================
#  MAIN LOOP
# =============================================================================
while True:
    now = time.monotonic()

    # ---- read one key event -------------------------------------------------
    ev = keys.events.get()
    if ev:
        k = ev.key_number
        held[k] = ev.pressed
        if ev.pressed:
            press_time[k] = now
            theme_done[k] = False
        if k == FN_KEY:
            # FN key: hold = launch layer; quick tap = its BASE action
            if ev.pressed:
                fn_held = True
                fn_press = now
                fn_used = False
            else:
                fn_held = False
                if (not fn_used) and (now - fn_press) < 0.3:
                    add_ripple(k, now)
                    do(BASE[k])
        else:
            if ev.pressed:
                if fn_held:
                    # ---- launch layer ----
                    fn_used = True
                    if k == CYCLE_KEY:
                        cycle_pattern()
                        add_ripple(k, now)
                    elif not (k == last_launch_k and now - last_launch_t < 0.4):
                        last_launch_k = k
                        last_launch_t = now
                        add_ripple(k, now)
                        do(FN.get(k))
                else:
                    # ---- normal press ----
                    add_ripple(k, now)
                    do(BASE.get(k))
                    if k in REPEAT:
                        held_key = k
                        held_action = BASE.get(k)
                        next_rep = now + REP_DELAY
            else:
                if k == held_key:
                    held_key = None
                    held_action = None

    # ---- hold-a-key -> switch colour family --------------------------------
    # key 0 (FN) never changes the family; key 8 (bottom-right) = rainbow reset.
    for i in range(1, 9):
        if held[i] and (not theme_done[i]) and now - press_time[i] >= THEME_HOLD:
            theme_done[i] = True
            if i == 8:
                theme_set = False
            else:
                theme_index = i
                theme_set = True

    # ---- auto-repeat volume / brightness -----------------------------------
    if held_key is not None and not fn_held and now >= next_rep:
        next_rep = now + REP_INT
        do(held_action)

    # ---- accelerometer: shake -> cycle pattern, tilt -> hue shift -----------
    if _i2c and now - last_accel >= 0.08:
        last_accel = now
        a = read_accel()
        if a:
            mag = (a[0] * a[0] + a[1] * a[1] + a[2] * a[2]) ** 0.5
            accel_hue = int((a[0] / 90.0)) % 256
            if mag > SHAKE_MAG and now - last_shake > SHAKE_COOLDOWN:
                last_shake = now
                cycle_pattern()

    # ---- render one frame (~30 fps) ----------------------------------------
    if now - last >= 0.033:
        delta = now - last
        last = now
        offset = int(now * 70) % 256           # rainbow flow position

        if fn_held:
            # launch-mode indicator: purple wash
            for i in range(NUM):
                R[i] = 90
                G[i] = 0
                B[i] = 170
        elif pattern == 0:                     # -------- rainbow wave / family
            if theme_set:
                # flow through the active key's palette across the board
                pal = PALETTES[theme_index]
                fb = now * 0.7
                for i in range(NUM):
                    c = pal_at(pal, i * 0.55 + fb)
                    R[i] = int(c[0])
                    G[i] = int(c[1])
                    B[i] = int(c[2])
            else:
                # full rainbow flowing across the board
                for i in range(NUM):
                    c = wheel((PHASE[i] + offset + accel_hue) % 256)
                    R[i] = c[0]
                    G[i] = c[1]
                    B[i] = c[2]
        elif pattern == 1:                     # -------- breathing
            bhue = (bhue + delta * 12) % 256
            inten = (math.sin(now * 1.8) + 1.0) * 0.5
            if theme_set:
                base = pal_at(PALETTES[theme_index], now * 0.5)
            else:
                base = wheel((int(bhue) + accel_hue) % 256)
            kr = int(base[0] * inten)
            kg = int(base[1] * inten)
            kb = int(base[2] * inten)
            for i in range(NUM):
                R[i] = kr
                G[i] = kg
                B[i] = kb
        else:                                  # -------- sparkle
            bhue = (bhue + delta * 22) % 256
            for i in range(NUM):
                sparkle[i] = sparkle[i] - delta * 2.6
                if sparkle[i] < 0:
                    sparkle[i] = 0.0
            if random.random() < delta * 16:
                sparkle[random.randint(0, NUM - 1)] = 1.0
            for i in range(NUM):
                v = sparkle[i]
                if v > 0.01:
                    if theme_set:
                        c = pal_at(PALETTES[theme_index], i * 0.7 + now * 0.3)
                    else:
                        c = wheel((int(bhue) + i * 19 + accel_hue) % 256)
                    R[i] = int(c[0] * v)
                    G[i] = int(c[1] * v)
                    B[i] = int(c[2] * v)
                else:
                    R[i] = 0
                    G[i] = 0
                    B[i] = 0

        # dim the background slightly so the tap ripple clearly stands out
        for i in range(NUM):
            R[i] = (R[i] * 8) // 10
            G[i] = (G[i] * 8) // 10
            B[i] = (B[i] * 8) // 10

        # draw expanding ripples on top (additive, bright leading edge)
        for s in range(RMAX):
            if not r_on[s]:
                continue
            radius = (now - r_t[s]) * RIPPLE_SPEED
            if radius > RIPPLE_MAX_R:
                r_on[s] = False
                continue
            rfade = 1.0 - radius / RIPPLE_MAX_R
            ox = LED_X[r_o[s]]
            oy = LED_Y[r_o[s]]
            cr, cg, cb = r_col[s]
            for i in range(NUM):
                dx = LED_X[i] - ox
                dy = LED_Y[i] - oy
                d = (dx * dx + dy * dy) ** 0.5
                edge = d - radius
                if edge < 0:
                    edge = -edge
                if edge < RIPPLE_WIDTH:
                    inten = (1.0 - edge / RIPPLE_WIDTH) * rfade
                    R[i] += int(cr * inten * 2.0)     # 2.0 = ripple brightness boost
                    G[i] += int(cg * inten * 2.0)
                    B[i] += int(cb * inten * 2.0)

        show()

    # periodic garbage collection keeps memory from fragmenting
    if now - last_gc >= 3.0:
        last_gc = now
        gc.collect()

    time.sleep(0.003)      # small yield so USB stays responsive
