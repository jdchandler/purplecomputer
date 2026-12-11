"""Tests for optional Trackpad support, Parent Menu toggle, and Display slider clicks."""

import pygame

from purplecomputer import backlight, settings
from purplecomputer.harness import make_app, press, run
from purplecomputer.rooms import parent_menu
from purplecomputer.trackpad import TrackpadReader, draw_cursor


def test_trackpad_default_off_and_parent_menu_toggle(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "SETTINGS_FILE", tmp_path / "settings.json")

    async def go():
        app = make_app()
        assert settings.get_trackpad_enabled() is False
        assert app._trackpad_enabled is False

        app.action_parent_menu()
        menu = app.top
        assert ("menu-trackpad", "Trackpad: Off") in menu.items
        menu.selected = [i for i, _ in menu.items].index("menu-trackpad")
        await press(app, "enter")
        assert ("menu-trackpad", "Trackpad: On") in menu.items
        assert settings.get_trackpad_enabled() is True
        assert app._trackpad_enabled is True

        await press(app, "enter")
        assert ("menu-trackpad", "Trackpad: Off") in menu.items
        assert settings.get_trackpad_enabled() is False
        assert app._trackpad_enabled is False

    run(go())


def test_trackpad_reader_move_and_draw_cursor():
    moves = []
    reader = TrackpadReader((800, 600), on_move=lambda x, y: moves.append((x, y)), on_click=lambda *_: None)
    assert (reader.x, reader.y) == (400, 300)
    reader._move_by(0.4, 0.4)
    assert (reader.x, reader.y) == (400, 300)
    reader._move_by(0.4, 0.4)
    assert (reader.x, reader.y) == (401, 301)
    reader._move_by(1000, -1000)
    assert (reader.x, reader.y) == (799, 0)
    assert moves[-1] == (799, 0)

    surf = pygame.Surface((800, 600))
    for style, _ in [("arrow", ""), ("christmas_tree", ""), ("star", ""), ("heart", ""), ("rocket", "")]:
        draw_cursor(surf, reader.x, reader.y, style=style)


def test_cursor_style_picker_and_art_room_click(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "SETTINGS_FILE", tmp_path / "settings.json")

    async def go():
        app = make_app()
        app.action_parent_menu()
        menu = app.top
        menu.selected = [i for i, _ in menu.items].index("menu-cursor")
        await press(app, "enter")
        picker = app.top
        picker.selected = 1  # christmas_tree
        await press(app, "enter")
        assert settings.get_cursor_style() == "christmas_tree"
        assert app._cursor_style == "christmas_tree"
        await press(app, "escape")

        app.action_switch_room("art")
        app._draw()
        art = app.room
        ox, oy = art._origin
        c = art._cell
        assert art.handle_click((ox + c * 2 + 2, oy + c * 3 + 2), True) is True
        assert (2, 3) in art._painted_positions
        assert art.handle_drag((ox + c * 3 + 2, oy + c * 3 + 2)) is True
        assert (3, 3) in art._painted_positions

    run(go())


def test_all_rooms_and_footer_tabs_handle_clicks(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "SETTINGS_FILE", tmp_path / "settings.json")

    async def go():
        app = make_app()
        app._draw()

        # Clicking footer room tab switches rooms
        music_rect = next(r for rid, r in app._room_tab_rects if rid == "music")
        app._on_pointer_click(music_rect.centerx, music_rect.centery, True)
        assert app.active_room == "music"
        app._draw()

        # MusicRoom click plays a tile
        key, tile = app.room._tile_rects[0]
        assert app.room.handle_click(tile.center, True) is True
        assert app.room._drag_key == key

        # PlayRoom click on input box submits
        app.action_switch_room("play")
        app._draw()
        app.room.field.set("1+1", 3)
        await app.room.handle_click(app.room._box_rect.center, True)
        assert len(app.room.history) >= 1

        # BlocksRoom click places block
        app.action_switch_room("blocks")
        app._draw()
        assert await app.room.handle_click((200, 200), True) is True

        # Clicking Esc pill opens RoomPicker
        app._on_pointer_click(app._esc_pill_rect.centerx, app._esc_pill_rect.centery, True)
        assert len(app._overlays) == 1

    run(go())


def test_display_slider_click_updates_backlight(tmp_path, monkeypatch):
    monkeypatch.setattr(backlight, "BACKLIGHT_DIR", tmp_path)
    d = tmp_path / "intel_backlight"
    d.mkdir()
    (d / "brightness").write_text("500")
    (d / "max_brightness").write_text("1000")
    monkeypatch.setattr(parent_menu, "_display_control_available", None)
    monkeypatch.setattr(parent_menu, "_check_xrandr_works", lambda: False)
    monkeypatch.setattr(parent_menu, "_get_xrandr_outputs", lambda: [])
    monkeypatch.setattr(parent_menu, "DISPLAY_SETTINGS_FILE", tmp_path / "display.json")

    async def go():
        app = make_app()
        screen = parent_menu.DisplaySettingsScreen(app)
        app.push(screen)
        app._draw()
        assert screen._has_contrast is False
        # Click near the left edge of the Brightness slider (~30% -> 0.3)
        rect = screen._body_rect
        assert await screen.handle_click((rect.x + 2, rect.centery)) is True
        assert screen._brightness == parent_menu.BRIGHTNESS_MIN
        assert (d / "brightness").read_text() == "300"

    run(go())
