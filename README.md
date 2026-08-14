# MK9 Everyday Macropad

Custom CircuitPython firmware for the **DCZia MK9 badge** (RP2040) that turns it
into a 3×3 macro keypad with reactive, customizable lighting — while keeping the
badge's signature look.

It is a **single self-contained file** (`code.py`) that uses only CircuitPython
built-in modules. No `/lib` folder is required.

---

## What it does

**As a keypad (Windows):**

```
[ FN / Play·Pause ]  [ Prev track ]   [ Next track ]
[ Volume Down ]      [ Mute ]         [ Volume Up ]
[ Play·Pause ]       [ Brightness − ] [ Brightness + ]
```

- The **top-left key is the FN / launch modifier**:
  - **Tap** it → Play/Pause.
  - **Hold** it, then tap another key → **launch a pinned taskbar app** (Windows
    `Win`+1…8). While FN is held the board turns purple to show launch mode.
- **Volume** and **brightness** keys **auto-repeat** while held.
- It only sends input when you physically press a key — it never types on its own.

**As a light:**

- **Default:** a full **rainbow wave** flows across all 15 LEDs.
- **Hold a key ~1 second** → the whole board switches to that key's **colour
  family** (a curated multi-colour palette) and keeps it. Each of keys 1–7 has a
  different palette. **Hold the bottom-right key** to return to the rainbow.
- **Tap a key** → a bright **ripple** sweeps outward in a rotating colour.
- **Shake the badge** → cycle the animation style (**wave → breathing →
  sparkle**) within the current colour family. **Tilt** nudges the colours.
  - If your accelerometer is flaky, **hold FN + tap the center key** also cycles
    the animation.

---

## Key numbers

The code refers to keys by number (`row × 3 + col`):

```
0 = top-left      1 = top-mid       2 = top-right
3 = mid-left      4 = center        5 = mid-right
6 = bottom-left   7 = bottom-mid    8 = bottom-right
```

---

## Installing / updating

1. If the badge isn't already running CircuitPython, put it in bootloader mode
   (hold **BOOTSEL** while plugging in → an `RPI-RP2` drive appears) and drag a
   CircuitPython `.uf2` for the Raspberry Pi Pico onto it. It reboots as a
   `CIRCUITPY` drive.
2. Copy **`code.py`** onto the root of the `CIRCUITPY` drive (replace the
   existing one). That's it — nothing else is needed.
3. CircuitPython restarts automatically and the lights come on.

If the board ever freezes or goes dark, the `CIRCUITPY` drive still appears —
just copy a working `code.py` over again. It can't be bricked this way.

---

## Customizing — keys

All of this is near the top-middle of `code.py`, in the **KEY MAPS** section.

**Change what a key does.** Edit the `BASE` dictionary. Each entry is
`key_number: (kind, value)`:

- `("cc", <MEDIA>)` sends a media/volume/brightness key. Available names defined
  just above: `PLAY, NEXT, PREV, VUP, VDN, MUTE, BUP, BDN`.
- `("app", <n>)` launches the *n*-th pinned taskbar app (`Win`+n).

Example — make the bottom-left key skip to the next track instead of Play/Pause:

```python
6: ("cc", NEXT),
```

**Change the launch layer.** Edit the `FN` dictionary the same way (these apply
while the FN key is held). By default keys 1–8 map to `Win`+1…8.

**Which key is the modifier / pattern-cycler.** `FN_KEY = 0` (top-left) is the
hold-to-launch key; `CYCLE_KEY = 4` (center) cycles the animation while FN is
held. Change these numbers to move those roles.

**Auto-repeat.** `REPEAT = (3, 5, 7, 8)` lists the keys that repeat while held
(volume/brightness). Add or remove key numbers. `REP_DELAY` / `REP_INT` tune the
repeat timing.

**Add a new media key.** The `("cc", …)` values are USB HID consumer-control
codes. To add, e.g., "stop", define `STOP = 0xB7` near the other codes and use
`("cc", STOP)`.

---

## Customizing — colours & effects

**Overall brightness.** `BRIGHT = 0.45` near the top (0.0–1.0). Lower it if it's
too bright.

**The per-key colour families.** Edit the `PALETTES` list. Index `1`–`7`
correspond to keys 1–7; each is a list of `(r, g, b)` colours the board flows
through when you hold that key. Add/remove colours or change RGB values freely.

```python
PALETTES = [
    [(255, 0, 0)],                                              # 0 unused (FN)
    [(255, 90, 0), (255, 0, 0), (255, 0, 120), (255, 170, 0)],  # 1 fire
    ...
]
```

Tips:
- Keep at least one channel near **0** in each colour so it stays vivid and
  doesn't wash out toward white.
- 3–5 colours per palette looks good; mixing a warm and a cool colour gives nice
  contrast across the board.
- Index `0` (FN) and `8` (rainbow reset) are placeholders and aren't shown.

**The tap ripple.** In the **RIPPLES** section:
- `tap_hue = (tap_hue + 45) …` in `add_ripple()` — the `45` sets how much the
  colour changes between taps. Lower = more similar, higher = more varied.
- `RIPPLE_SPEED`, `RIPPLE_MAX_R`, `RIPPLE_WIDTH` — how fast/far/thick the wave is.
- In the render loop, the ripple lines multiply by `2.0` — the ripple brightness
  boost. Raise it for a stronger pop, lower it to blend in more.

**Background dimming.** In the render loop, the block that does
`R[i] = (R[i] * 8) // 10` dims the background to ~80% so ripples stand out. Change
the `8` (e.g. `10` = no dimming, `6` = dimmer background / stronger ripples).

**The animation patterns** live in the render loop under
`if fn_held / elif pattern == 0 / elif pattern == 1 / else`:
- `pattern 0` = rainbow wave (or a colour-family flow when a family is active).
- `pattern 1` = breathing (whole board pulses).
- `pattern 2` = sparkle (random twinkles).

To add a **new pattern**: raise `NUM_PATTERNS`, then add another
`elif pattern == 3:` branch that writes into the `R`, `G`, `B` lists. Shake (or
FN+center) will include it in the cycle.

**Shake sensitivity.** `SHAKE_MAG = 3600` is the shake threshold — lower it if
shaking doesn't register, raise it if it triggers too easily. `SHAKE_COOLDOWN`
sets the minimum time between shake-triggered changes.

**How long a hold takes to switch families.** `THEME_HOLD = 0.8` seconds.

---

## Hardware pinout (for reference)

Verified against the badge's own hardware-test firmware — note these differ from
some of the published docs:

| Function            | Pin(s)                                  |
|---------------------|-----------------------------------------|
| NeoPixels (15, GRB) | `GP21`                                  |
| Key matrix rows     | `GP27`, `GP26`, `GP16`                  |
| Key matrix cols     | `GP17`, `GP13`, `GP0`                   |
| Matrix mode         | `columns_to_anodes=True` (**required**) |
| Accelerometer (I2C) | SCL `GP19`, SDA `GP18` (MSA301 @ 0x26)  |

If the top row of keys ever stops working, the most likely cause is the matrix
being set to `columns_to_anodes=False` — it must be `True` on this board.

---

## Notes

- The firmware is Windows-oriented (media keys, `Win`+n app launching). The media
  keys also work on macOS/Linux; the `Win`+n launcher shortcuts are
  Windows-specific.
- The accelerometer is optional. If it can't be reached, shake/tilt simply do
  nothing and everything else keeps working (use FN + center to change patterns).
- Everything runs from a single `code.py` with no external libraries.
