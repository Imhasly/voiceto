"""The Settings window's pure logic: form values -> Config and replacements parsing.  The
tkinter window itself is covered by LOCAL_TEST_CHECKLIST.md."""

import pytest

from voiceto.config import Config, ConfigError
from voiceto.ui.settings import (
    ACTION_HELP,
    ACTION_LABELS,
    QUANTIZATION_LABELS,
    config_from_form,
    parse_replacements,
)


def test_parse_replacements_rows():
    rows = [(" Mave ", " Maeve "), ("", ""), ("Himave", "Hi Maeve"), ('say "hi"', "x\\y")]
    assert parse_replacements(rows) == {"Mave": "Maeve", "Himave": "Hi Maeve", 'say "hi"': "x\\y"}
    assert parse_replacements([]) == {}
    assert parse_replacements([("drop me", "")]) == {"drop me": ""}  # replacing with nothing is allowed


def test_parse_replacements_rejects_empty_heard_and_duplicates():
    with pytest.raises(ConfigError, match="is empty"):
        parse_replacements([("", "Maeve")])
    with pytest.raises(ConfigError, match="listed twice"):
        parse_replacements([("Mave", "Maeve"), ("mave", "Maeve")])


def form_values(overrides=None):
    values = {
        ("hotkeys", "transcribe"): "caps lock",
        ("hotkeys", "send"): "f13",
        ("hotkeys", "transcribe_and_send"): "",
        ("hotkeys", "toggle_enabled"): "ctrl+alt+v",
        ("hotkeys", "mode"): "hold",
        ("hotkeys", "lock_on_double_tap"): True,
        ("hotkeys", "double_tap_ms"): " 500 ",
        ("hotkeys", "min_hold_ms"): "250",
        ("audio", "input_device"): "Microphone Array (Realtek(R) Audio)",
        ("audio", "preroll_ms"): "300",
        ("audio", "max_record_s"): "90",
        ("audio", "silence_rms"): "0.01",
        ("audio", "silence_peak"): "0.03",
        ("engine", "parakeet_quantization"): "int8",
        ("engine", "cpu_threads"): "4",
        ("music", "music_mode"): "none",
        ("music", "restore_audio"): "after_typing",
        ("text", "remove_fillers"): False,
        ("text", "voice_commands"): True,
        ("text", "auto_capitalise"): True,
        ("text", "append_space"): False,
        ("text", "end_marks"): ["full stop", "period"],
        ("text", "replacements"): {"Mave": "Maeve"},
        ("output", "output_mode"): "type",
        ("output", "paste_shortcut"): "ctrl+shift+v",
        ("output", "restore_focus"): False,
        ("output", "paste_restore_ms"): "400",
        ("output", "send_delay_ms"): "0",
        ("ui", "overlay"): True,
        ("ui", "sounds"): False,
        ("privacy", "offline"): True,
        ("privacy", "save_audio_debug"): False,
        ("privacy", "log_transcripts"): False,
    }
    values.update(overrides or {})
    return values


def test_config_from_form_converts_entry_text_by_field_type():
    cfg = config_from_form(form_values())
    assert cfg.hotkeys.double_tap_ms == 500 and isinstance(cfg.hotkeys.double_tap_ms, int)
    assert cfg.hotkeys.transcribe_and_send == ""
    assert cfg.audio.max_record_s == 90.0 and isinstance(cfg.audio.max_record_s, float)
    assert cfg.audio.input_device == "Microphone Array (Realtek(R) Audio)"
    assert cfg.engine.parakeet_quantization == "int8" and cfg.engine.cpu_threads == 4
    assert cfg.music.music_mode == "none" and cfg.music.restore_audio == "after_typing"
    assert cfg.text.end_marks == ["full stop", "period"] and cfg.text.replacements == {"Mave": "Maeve"}
    assert cfg.text.remove_fillers is False and cfg.text.append_space is False
    assert cfg.output.output_mode == "type" and cfg.output.send_delay_ms == 0
    assert cfg.privacy.offline is True and cfg.ui.sounds is False


def test_config_from_form_device_index_and_default():
    assert config_from_form(form_values({("audio", "input_device"): " 3 "})).audio.input_device == 3
    assert config_from_form(form_values({("audio", "input_device"): ""})).audio.input_device == ""
    assert config_from_form(form_values({("audio", "input_device"): "Realtek"})).audio.input_device == "Realtek"


def test_config_from_form_keeps_unedited_keys_from_the_base_config():
    base = Config()
    base.text.end_marks = ["comma"]
    values = form_values()
    del values[("text", "end_marks")]
    cfg = config_from_form(values, base=base)
    assert cfg.text.end_marks == ["comma"]
    assert base.text.remove_fillers is True  # the base is not modified


@pytest.mark.parametrize(
    "key, value, message",
    [
        (("hotkeys", "double_tap_ms"), "abc", r"\[hotkeys\] double_tap_ms: enter a whole number"),
        (("hotkeys", "double_tap_ms"), "1.5", r"\[hotkeys\] double_tap_ms: enter a whole number"),
        (("hotkeys", "double_tap_ms"), "0", r"double_tap_ms must be > 0"),
        (("audio", "max_record_s"), "lots", r"\[audio\] max_record_s: enter a number"),
        (("audio", "max_record_s"), "0", r"max_record_s must be > 0"),
        (("hotkeys", "transcribe"), "", r"transcribe must be set"),
        (("hotkeys", "transcribe"), "f13", r"both use"),
        (("hotkeys", "send"), "no such key", r"unknown key name"),
        (("engine", "parakeet_quantization"), "int4", r"parakeet_quantization must be one of"),
        (("output", "paste_shortcut"), "scancode:47", r"must name a key"),
        (("text", "end_marks"), ["semicolon"], r"end_marks"),
    ],
)
def test_config_from_form_reports_errors_with_the_field_label(key, value, message):
    with pytest.raises(ConfigError, match=message):
        config_from_form(form_values({key: value}))


def test_window_texts_cover_every_action_and_precision():
    from voiceto.config import QUANTIZATIONS
    from voiceto.hotkeys import ACTIONS

    assert set(ACTION_LABELS) == set(ACTION_HELP) == set(ACTIONS)
    assert set(QUANTIZATION_LABELS) == set(QUANTIZATIONS)
