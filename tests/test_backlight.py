from purplecomputer import backlight


def _device(root, name, value, top):
    d = root / name
    d.mkdir()
    (d / "brightness").write_text(str(value))
    (d / "max_brightness").write_text(str(top))
    return d / "brightness"


def test_sets_every_device_as_fraction_of_its_max(tmp_path, monkeypatch):
    monkeypatch.setattr(backlight, "BACKLIGHT_DIR", tmp_path)
    intel, acpi = _device(tmp_path, "intel_backlight", 19200, 96000), _device(tmp_path, "acpi_video0", 3, 15)
    assert backlight.set_level(0.5)
    assert (intel.read_text(), acpi.read_text()) == ("48000", "8")


def test_clamps_to_floor_and_full(tmp_path, monkeypatch):
    monkeypatch.setattr(backlight, "BACKLIGHT_DIR", tmp_path)
    b = _device(tmp_path, "intel_backlight", 100, 1000)
    backlight.set_level(0.0)
    assert int(b.read_text()) == round(1000 * backlight.FLOOR)
    backlight.set_level(2.0)
    assert b.read_text() == "1000"


def test_no_device_or_unreadable_max_reports_failure(tmp_path, monkeypatch):
    monkeypatch.setattr(backlight, "BACKLIGHT_DIR", tmp_path)
    assert not backlight.has_backlight()
    assert not backlight.set_level(0.5)
    (tmp_path / "broken").mkdir()
    assert not backlight.has_backlight()
    assert not backlight.set_level(0.5)


def test_display_control_and_adjust_brightness_via_backlight(tmp_path, monkeypatch):
    from purplecomputer.rooms import parent_menu

    monkeypatch.setattr(backlight, "BACKLIGHT_DIR", tmp_path)
    b = _device(tmp_path, "intel_backlight", 500, 1000)
    monkeypatch.setattr(parent_menu, "_display_control_available", None)
    monkeypatch.setattr(parent_menu, "_check_xrandr_works", lambda: False)
    monkeypatch.setattr(parent_menu, "_get_xrandr_outputs", lambda: [])
    saved = {}
    monkeypatch.setattr(parent_menu, "load_display_settings", lambda: saved.copy() or {"brightness": 1.0, "contrast": 1.0})
    monkeypatch.setattr(parent_menu, "save_display_settings", lambda s: saved.update(s) or True)

    assert backlight.has_backlight()
    assert parent_menu.display_control_available() is True
    assert parent_menu.adjust_brightness(-0.2) == 0.8
    assert b.read_text() == "800"
    assert saved["brightness"] == 0.8


def test_set_kbd_level(tmp_path, monkeypatch):
    monkeypatch.setattr(backlight, "KBD_LED_DIR", tmp_path)
    kbd = _device(tmp_path, "cros_ec::kbd_backlight", 0, 100)
    assert backlight.set_kbd_level(0.8)
    assert kbd.read_text() == "80"
    assert backlight.set_kbd_level(0.0)
    assert kbd.read_text() == "0"


def test_chromebook_f5_f6_map_to_brightness_actions():
    from purplecomputer.input import KeyCode, RawKeyEvent
    from purplecomputer.keyboard import KeyboardStateMachine

    sm = KeyboardStateMachine()
    down = sm.process(RawKeyEvent(keycode=KeyCode.KEY_F5, is_down=True, timestamp=1.0))
    up = sm.process(RawKeyEvent(keycode=KeyCode.KEY_F6, is_down=True, timestamp=2.0))
    assert any(getattr(a, "action", None) == "brightness_down" for a in down)
    assert any(getattr(a, "action", None) == "brightness_up" for a in up)
