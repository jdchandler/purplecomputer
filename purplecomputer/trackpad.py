"""Optional evdev trackpad / mouse pointer support (gated by Parent Menu toggle)."""

import asyncio
import logging
import os
import time
from typing import Callable, Optional

import pygame

logger = logging.getLogger(__name__)

# Touchpad tap-to-click thresholds
TAP_MAX_SECONDS = 0.22
TAP_MAX_PIXELS = 12


def _is_pointer_device(dev) -> bool:
    """Return True if dev is a relative mouse or absolute touchpad."""
    from evdev import ecodes

    caps = dev.capabilities(verbose=False)
    keys = set(caps.get(ecodes.EV_KEY, []))
    rels = set(caps.get(ecodes.EV_REL, []))
    abss = {code for code, _ in caps.get(ecodes.EV_ABS, [])} if ecodes.EV_ABS in caps else set()

    if ecodes.REL_X in rels and ecodes.REL_Y in rels and ecodes.BTN_LEFT in keys:
        return True
    has_abs_xy = (ecodes.ABS_MT_POSITION_X in abss and ecodes.ABS_MT_POSITION_Y in abss) or (
        ecodes.ABS_X in abss and ecodes.ABS_Y in abss
    )
    has_touch_or_btn = ecodes.BTN_LEFT in keys or ecodes.BTN_TOUCH in keys or ecodes.BTN_TOOL_FINGER in keys
    return bool(has_abs_xy and has_touch_or_btn)


def draw_cursor(surface: pygame.Surface, x: int, y: int) -> None:
    """Draw a high-contrast arrow cursor at (x, y)."""
    scale = max(1.0, surface.get_height() / 900.0)
    pts = [
        (x, y),
        (x, y + round(18 * scale)),
        (x + round(5 * scale), y + round(14 * scale)),
        (x + round(9 * scale), y + round(22 * scale)),
        (x + round(12 * scale), y + round(20 * scale)),
        (x + round(8 * scale), y + round(13 * scale)),
        (x + round(14 * scale), y + round(13 * scale)),
    ]
    pygame.draw.polygon(surface, (20, 14, 30), pts, width=max(2, round(2 * scale)))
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
        self._running = False
        self._devices: list = []
        self._tasks: list[asyncio.Task] = []

    def set_screen_size(self, size: tuple[int, int]) -> None:
        self._w, self._h = size
        self.x = max(0, min(self._w - 1, self.x))
        self.y = max(0, min(self._h - 1, self.y))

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
                    logger.info("trackpad: opened %s (%s)", path, dev.name)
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
        nx = max(0, min(self._w - 1, round(self.x + dx)))
        ny = max(0, min(self._h - 1, round(self.y + dy)))
        if (nx, ny) != (self.x, self.y):
            self.x, self.y = nx, ny
            self._on_move(self.x, self.y)

    async def _read_loop(self, dev) -> None:
        from evdev import ecodes

        caps = dev.capabilities(verbose=False)
        abs_info = dict(caps.get(ecodes.EV_ABS, []))
        x_code = ecodes.ABS_MT_POSITION_X if ecodes.ABS_MT_POSITION_X in abs_info else ecodes.ABS_X
        y_code = ecodes.ABS_MT_POSITION_Y if ecodes.ABS_MT_POSITION_Y in abs_info else ecodes.ABS_Y
        x_span = max(1, abs_info[x_code].max - abs_info[x_code].min) if x_code in abs_info else 1000
        y_span = max(1, abs_info[y_code].max - abs_info[y_code].min) if y_code in abs_info else 1000
        x_scale = (self._w / x_span) * 1.4
        y_scale = (self._h / y_span) * 1.4

        prev_x: Optional[int] = None
        prev_y: Optional[int] = None
        touch_down_time: Optional[float] = None
        touch_moved = 0.0

        try:
            async for ev in dev.async_read_loop():
                if not self._running:
                    break
                if ev.type == ecodes.EV_REL:
                    if ev.code == ecodes.REL_X:
                        self._move_by(ev.value, 0)
                    elif ev.code == ecodes.REL_Y:
                        self._move_by(0, ev.value)
                elif ev.type == ecodes.EV_ABS:
                    if ev.code == ecodes.ABS_MT_TRACKING_ID and ev.value == -1:
                        prev_x = prev_y = None
                    elif ev.code == x_code:
                        if prev_x is not None:
                            dx = (ev.value - prev_x) * x_scale
                            touch_moved += abs(dx)
                            self._move_by(dx, 0)
                        prev_x = ev.value
                    elif ev.code == y_code:
                        if prev_y is not None:
                            dy = (ev.value - prev_y) * y_scale
                            touch_moved += abs(dy)
                            self._move_by(0, dy)
                        prev_y = ev.value
                elif ev.type == ecodes.EV_KEY:
                    if ev.code == ecodes.BTN_LEFT and ev.value in (0, 1):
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
        except (OSError, asyncio.CancelledError):
            pass
