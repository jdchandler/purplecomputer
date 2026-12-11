"""Optional evdev trackpad / mouse pointer support (gated by Parent Menu toggle)."""

import asyncio
import logging
import math
import os
import time
from typing import Callable, Optional

import pygame

from . import diag_log

logger = logging.getLogger(__name__)
DIAG_LOG_PATHS = ("/tmp/purple-trackpad.log", "/var/log/purple/trackpad.log")

# Touchpad tap-to-click thresholds
TAP_MAX_SECONDS = 0.22
TAP_MAX_PIXELS = 12

CURSOR_STYLES = [
    ("arrow", "Classic Arrow"),
    ("christmas_tree", "Christmas Tree"),
    ("star", "Gold Star"),
    ("heart", "Heart"),
    ("rocket", "Rocket"),
]


def _is_pointer_device(dev) -> bool:
    """Return True if dev is a relative mouse or absolute touchpad."""
    from evdev import ecodes

    caps = dev.capabilities(verbose=False)
    keys = set(caps.get(ecodes.EV_KEY, []))
    rels = set(caps.get(ecodes.EV_REL, []))
    abss = {code for code, _ in caps.get(ecodes.EV_ABS, [])} if ecodes.EV_ABS in caps else set()

    if ecodes.REL_X in rels and ecodes.REL_Y in rels and (ecodes.BTN_LEFT in keys or ecodes.BTN_RIGHT in keys):
        return True
    has_abs_xy = (ecodes.ABS_MT_POSITION_X in abss and ecodes.ABS_MT_POSITION_Y in abss) or (
        ecodes.ABS_X in abss and ecodes.ABS_Y in abss
    )
    has_touch_or_btn = (
        ecodes.BTN_LEFT in keys or ecodes.BTN_RIGHT in keys or ecodes.BTN_TOUCH in keys or ecodes.BTN_TOOL_FINGER in keys
    )
    return bool(has_abs_xy and has_touch_or_btn)


def draw_cursor(surface: pygame.Surface, x: int, y: int, style: str = "arrow") -> None:
    """Draw a high-contrast cursor at (x, y) with hotspot at (x, y)."""
    s = max(1.0, surface.get_height() / 900.0)
    outline = max(2, round(2 * s))
    if style == "christmas_tree":
        trunk = pygame.Rect(x - round(2 * s), y + round(20 * s), round(5 * s), round(5 * s))
        pygame.draw.rect(surface, (110, 68, 35), trunk)
        tiers = [
            [(x, y + round(2 * s)), (x - round(7 * s), y + round(10 * s)), (x + round(7 * s), y + round(10 * s))],
            [(x, y + round(7 * s)), (x - round(10 * s), y + round(16 * s)), (x + round(10 * s), y + round(16 * s))],
            [(x, y + round(12 * s)), (x - round(12 * s), y + round(21 * s)), (x + round(12 * s), y + round(21 * s))],
        ]
        for pts in tiers:
            pygame.draw.polygon(surface, (20, 40, 20), pts, width=outline)
            pygame.draw.polygon(surface, (38, 156, 68), pts)
        for ox, oy, col in ((0, 0, (255, 220, 60)), (-4, 14, (235, 65, 65)), (4, 17, (80, 170, 255)), (-2, 19, (255, 220, 60))):
            pygame.draw.circle(surface, col, (x + round(ox * s), y + round(oy * s)), max(2, round(2.2 * s)))
        return
    if style == "star":
        cx, cy = x + round(10 * s), y + round(10 * s)
        r_out, r_in = 11 * s, 5 * s
        pts = []
        for i in range(10):
            ang = math.radians(-90 + i * 36)
            r = r_out if i % 2 == 0 else r_in
            pts.append((cx + r * math.cos(ang), cy + r * math.sin(ang)))
        pygame.draw.polygon(surface, (60, 40, 10), pts, width=outline)
        pygame.draw.polygon(surface, (255, 212, 59), pts)
        return
    if style == "heart":
        r = max(3, round(5 * s))
        cx, cy = x + round(8 * s), y + round(6 * s)
        pts = [(cx - 2 * r, cy), (cx, cy + round(2.4 * r)), (cx + 2 * r, cy)]
        pygame.draw.circle(surface, (230, 57, 110), (cx - r + 1, cy), r)
        pygame.draw.circle(surface, (230, 57, 110), (cx + r - 1, cy), r)
        pygame.draw.polygon(surface, (230, 57, 110), pts)
        return
    if style == "rocket":
        body = [(x, y), (x + round(6 * s), y + round(7 * s)), (x + round(6 * s), y + round(18 * s)),
                (x - round(6 * s), y + round(18 * s)), (x - round(6 * s), y + round(7 * s))]
        pygame.draw.polygon(surface, (20, 14, 30), body, width=outline)
        pygame.draw.polygon(surface, (240, 240, 250), body)
        nose = [(x, y), (x + round(5 * s), y + round(6 * s)), (x - round(5 * s), y + round(6 * s))]
        pygame.draw.polygon(surface, (230, 70, 70), nose)
        flame = [(x - round(3 * s), y + round(18 * s)), (x + round(3 * s), y + round(18 * s)), (x, y + round(24 * s))]
        pygame.draw.polygon(surface, (255, 165, 40), flame)
        return
    pts = [
        (x, y),
        (x, y + round(18 * s)),
        (x + round(5 * s), y + round(14 * s)),
        (x + round(9 * s), y + round(22 * s)),
        (x + round(12 * s), y + round(20 * s)),
        (x + round(8 * s), y + round(13 * s)),
        (x + round(14 * s), y + round(13 * s)),
    ]
    pygame.draw.polygon(surface, (20, 14, 30), pts, width=outline)
    pygame.draw.polygon(surface, (255, 255, 255), pts)


class TrackpadReader:
    """Reads relative mice and absolute touchpads via evdev when enabled."""

    def __init__(
        self,
        size: tuple[int, int],
        on_move: Callable[[int, int], None],
        on_click: Callable[[int, int, bool], None],
    ):
        self._w, self._h = size
        self._on_move = on_move
        self._on_click = on_click
        self.x = self._w // 2
        self.y = self._h // 2
        self._fx = float(self.x)
        self._fy = float(self.y)
        self._running = False
        self._devices: list = []
        self._tasks: list[asyncio.Task] = []

    def set_screen_size(self, size: tuple[int, int]) -> None:
        self._w, self._h = size
        self.x = max(0, min(self._w - 1, self.x))
        self.y = max(0, min(self._h - 1, self.y))
        self._fx = float(self.x)
        self._fy = float(self.y)

    async def start(self) -> None:
        if self._running or os.environ.get("PURPLE_NO_EVDEV") == "1":
            return
        try:
            from evdev import InputDevice, list_devices
        except ImportError:
            return

        self._running = True
        for path in list_devices():
            try:
                dev = InputDevice(path)
                if _is_pointer_device(dev):
                    self._devices.append(dev)
                    self._tasks.append(asyncio.create_task(self._read_loop(dev)))
                    diag_log.append(DIAG_LOG_PATHS, f"opened {path} ({dev.name})\n", "purple-trackpad")
                else:
                    dev.close()
            except OSError:
                continue

    async def stop(self) -> None:
        self._running = False
        for t in self._tasks:
            t.cancel()
        for t in self._tasks:
            try:
                await t
            except asyncio.CancelledError:
                pass
        self._tasks.clear()
        for dev in self._devices:
            try:
                dev.close()
            except OSError:
                pass
        self._devices.clear()

    def _move_by(self, dx: float, dy: float) -> None:
        if not dx and not dy:
            return
        self._fx = max(0.0, min(float(self._w - 1), self._fx + dx))
        self._fy = max(0.0, min(float(self._h - 1), self._fy + dy))
        nx, ny = round(self._fx), round(self._fy)
        if (nx, ny) != (self.x, self.y):
            self.x, self.y = nx, ny
            self._on_move(self.x, self.y)

    async def _read_loop(self, dev) -> None:
        from evdev import ecodes

        caps = dev.capabilities(verbose=False)
        abs_info = dict(caps.get(ecodes.EV_ABS, []))
        has_mt = ecodes.ABS_MT_POSITION_X in abs_info and ecodes.ABS_MT_POSITION_Y in abs_info
        x_code = ecodes.ABS_MT_POSITION_X if has_mt else ecodes.ABS_X
        y_code = ecodes.ABS_MT_POSITION_Y if has_mt else ecodes.ABS_Y
        x_span = max(1, abs_info[x_code].max - abs_info[x_code].min) if x_code in abs_info else 1000
        y_span = max(1, abs_info[y_code].max - abs_info[y_code].min) if y_code in abs_info else 1000
        x_scale = (self._w / x_span) * 1.25
        y_scale = (self._h / y_span) * 1.25
        max_jump_x = self._w * 0.2
        max_jump_y = self._h * 0.2

        slot = 0
        prev_x: Optional[int] = None
        prev_y: Optional[int] = None
        pending_dx = 0.0
        pending_dy = 0.0
        touch_down_time: Optional[float] = None
        touch_moved = 0.0
        btn_logged = False

        try:
            async for ev in dev.async_read_loop():
                if not self._running:
                    break
                if ev.type == ecodes.EV_REL:
                    if ev.code == ecodes.REL_X:
                        pending_dx += ev.value
                    elif ev.code == ecodes.REL_Y:
                        pending_dy += ev.value
                elif ev.type == ecodes.EV_ABS:
                    if has_mt and ev.code == ecodes.ABS_MT_SLOT:
                        slot = ev.value
                    elif slot == 0:
                        if ev.code == ecodes.ABS_MT_TRACKING_ID and ev.value == -1:
                            prev_x = prev_y = None
                        elif ev.code == x_code:
                            if prev_x is not None:
                                dx = (ev.value - prev_x) * x_scale
                                if abs(dx) <= max_jump_x:
                                    pending_dx += dx
                                    touch_moved += abs(dx)
                            prev_x = ev.value
                        elif ev.code == y_code:
                            if prev_y is not None:
                                dy = (ev.value - prev_y) * y_scale
                                if abs(dy) <= max_jump_y:
                                    pending_dy += dy
                                    touch_moved += abs(dy)
                            prev_y = ev.value
                elif ev.type == ecodes.EV_KEY:
                    if ev.code in (ecodes.BTN_LEFT, ecodes.BTN_RIGHT) and ev.value in (0, 1):
                        if not btn_logged:
                            btn_logged = True
                            diag_log.append(DIAG_LOG_PATHS, f"CLICK code={ev.code} val={ev.value} on {dev.path}\n", "purple-trackpad")
                        self._on_click(self.x, self.y, ev.value == 1)
                    elif ev.code == ecodes.BTN_TOUCH:
                        if ev.value == 1:
                            prev_x = prev_y = None
                            touch_down_time = time.monotonic()
                            touch_moved = 0.0
                        elif ev.value == 0:
                            prev_x = prev_y = None
                            if (
                                touch_down_time is not None
                                and (time.monotonic() - touch_down_time) <= TAP_MAX_SECONDS
                                and touch_moved <= TAP_MAX_PIXELS
                            ):
                                self._on_click(self.x, self.y, True)
                                self._on_click(self.x, self.y, False)
                            touch_down_time = None
                elif ev.type == ecodes.EV_SYN and ev.code == ecodes.SYN_REPORT:
                    if pending_dx or pending_dy:
                        self._move_by(pending_dx, pending_dy)
                        pending_dx = pending_dy = 0.0
        except (OSError, asyncio.CancelledError):
            pass
