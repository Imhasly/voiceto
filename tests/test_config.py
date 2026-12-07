import pytest

from voiceto import paths
from voiceto.config import (
    Config,
    ConfigError,
    config_from_dict,
    ensure_user_config,
    load_config,
    validate,
)


def test_shipped_defaults_match_dataclass_defaults():
    assert load_config(paths.default_config_path()) == Config()


def test_missing_file_gives_defaults(tmp_path):
    assert load_config(tmp_path / "missing.toml") == Config()
    assert load_config(None) == Config()


def test_partial_file_overrides_only_given_keys(tmp_path):
    path = tmp_path / "config.toml"
    path.write_text('[hotkeys]\ntranscribe = "f13"\nsend = "f15"\n\n[audio]\npreroll_ms = 500\n', encoding="utf-8")
    cfg = load_config(path)
    assert cfg.hotkeys.transcribe == "f13"
    assert cfg.hotkeys.send == "f15"
    assert cfg.hotkeys.transcribe_and_send == "f14"
    assert cfg.audio.preroll_ms == 500
    assert cfg.audio.silence_rms == Config().audio.silence_rms


def test_malformed_toml(tmp_path):
    path = tmp_path / "config.toml"
    path.write_text("[audio\n", encoding="utf-8")
    with pytest.raises(ConfigError, match="cannot read"):
        load_config(path)


def test_unknown_key_and_section_rejected():
    with pytest.raises(ConfigError, match="unknown key 'prerol_ms'"):
        config_from_dict({"audio": {"prerol_ms": 1}})
    with pytest.raises(ConfigError, match=r"unknown section \[audoi\]"):
        config_from_dict({"audoi": {}})
    with pytest.raises(ConfigError, match="must be a table"):
        config_from_dict({"audio": 3})


@pytest.mark.parametrize(
    "section, key, value",
    [
        ("ui", "overlay", "yes"),
        ("hotkeys", "min_hold_ms", True),
        ("hotkeys", "min_hold_ms", 1.5),
        ("audio", "silence_rms", "quiet"),
        ("text", "end_marks", "full stop"),
        ("text", "end_marks", [1, 2]),
        ("text", "replacements", {"a": 1}),
        ("engine", "cpu_threads", "4"),
    ],
)
def test_wrong_types_rejected(section, key, value):
    with pytest.raises(ConfigError, match="expected"):
        config_from_dict({section: {key: value}})


def test_numeric_coercions():
    cfg = config_from_dict({"audio": {"max_record_s": 60, "input_device": 3}})
    assert cfg.audio.max_record_s == 60.0 and isinstance(cfg.audio.max_record_s, float)
    assert cfg.audio.input_device == 3
    assert config_from_dict({"audio": {"input_device": "Realtek"}}).audio.input_device == "Realtek"


@pytest.mark.parametrize(
    "section, key, value",
    [
        ("hotkeys", "mode", "push"),
        ("hotkeys", "min_hold_ms", -1),
        ("hotkeys", "transcribe", ""),
        ("hotkeys", "transcribe", "no such key"),
        ("hotkeys", "send", "ctrl+"),
        ("audio", "max_record_s", 0),
        ("audio", "preroll_ms", -5),
        ("audio", "silence_peak", -0.1),
        ("engine", "cpu_threads", -2),
        ("engine", "parakeet_quantization", "int4"),
        ("engine", "parakeet_quantization", "fp32"),
        ("music", "music_mode", "loud"),
        ("music", "restore_audio", "never"),
        ("output", "output_mode", "magic"),
        ("output", "paste_shortcut", "scancode:47"),
        ("output", "paste_shortcut", "ctrl+nope"),
        ("output", "paste_restore_ms", -1),
        ("output", "send_delay_ms", -1),
        ("text", "end_marks", ["semicolon"]),
        ("hotkeys", "double_tap_ms", 0),
        ("hotkeys", "double_tap_ms", -5),
    ],
)
def test_validation_errors(section, key, value):
    with pytest.raises(ConfigError):
        validate(config_from_dict({section: {key: value}}))


def test_duplicate_hotkeys_rejected():
    with pytest.raises(ConfigError, match="both use"):
        validate(config_from_dict({"hotkeys": {"send": "caps lock"}}))
    with pytest.raises(ConfigError, match="both use"):
        validate(config_from_dict({"hotkeys": {"send": "vk:0x14"}}))


def test_lock_defaults():
    cfg = Config()
    assert cfg.hotkeys.lock_on_double_tap is True and cfg.hotkeys.double_tap_ms == 400
    validate(config_from_dict({"hotkeys": {"lock_on_double_tap": False, "double_tap_ms": 1}}))


def test_optional_hotkeys_may_be_empty():
    validate(config_from_dict({"hotkeys": {"send": "", "transcribe_and_send": "", "toggle_enabled": ""}}))


def test_end_marks_accept_every_known_phrase():
    phrases = ["full stop", "period", "comma", "question mark", "exclamation mark"]
    validate(config_from_dict({"text": {"end_marks": phrases}}))
    validate(config_from_dict({"text": {"end_marks": []}}))


def test_obsolete_whisper_keys_are_ignored_with_a_warning(tmp_path, caplog):
    """A config.toml written by an earlier build (Whisper engine, vocabulary hint) still loads."""
    path = tmp_path / "config.toml"
    path.write_text(
        '[engine]\nengine = "whisper"\nmodel = "small.en"\nlanguage = "en"\nbeam_size = 5\n'
        'choices = ["parakeet", "whisper"]\ncpu_threads = 4\n\n[text]\nvocabulary = ["Alex"]\nremove_fillers = false\n',
        encoding="utf-8",
    )
    cfg = load_config(path)
    assert cfg.engine.cpu_threads == 4 and cfg.text.remove_fillers is False
    assert "no longer used" in caplog.text and "vocabulary" in caplog.text and "beam_size" in caplog.text
    with pytest.raises(ConfigError, match="unknown key 'vocab'"):  # a typo is still an error
        config_from_dict({"text": {"vocab": []}})


def test_quantization_choices():
    validate(config_from_dict({"engine": {"parakeet_quantization": "int8"}}))
    validate(config_from_dict({"engine": {"parakeet_quantization": ""}}))


def test_ensure_user_config(tmp_path):
    dest = tmp_path / "nested" / "config.toml"
    assert ensure_user_config(dest, paths.default_config_path()) is True
    assert dest.read_bytes() == paths.default_config_path().read_bytes()
    assert ensure_user_config(dest, paths.default_config_path()) is False
    with pytest.raises(ConfigError):
        ensure_user_config(tmp_path / "other.toml", tmp_path / "no-default.toml")


# ---------------------------------------------------------------- dump_config (Settings window)


def test_dump_defaults_round_trip(tmp_path):
    from voiceto.config import dump_config

    text = dump_config(Config())
    path = tmp_path / "config.toml"
    path.write_text(text, encoding="utf-8")
    assert load_config(path) == Config()
    # sections in the order of config.default.toml, each with its comment line
    order = [line for line in text.splitlines() if line.startswith("[")]
    assert order == [
        "[hotkeys]", "[audio]", "[engine]", "[music]", "[text]", "[text.replacements]", "[cleanup]", "[output]", "[ui]",
            "[privacy]",
    ]
    lines = text.splitlines()
    for section in order:
        assert lines[lines.index(section) + 1].startswith("# ")


def test_dump_modified_config_round_trip(tmp_path):
    from voiceto.config import dump_config

    cfg = Config()
    cfg.hotkeys.transcribe = "vk:0x7C"
    cfg.hotkeys.send = ""
    cfg.hotkeys.mode = "toggle"
    cfg.hotkeys.lock_on_double_tap = False
    cfg.audio.input_device = 3
    cfg.audio.max_record_s = 45.5
    cfg.audio.silence_rms = 1e-05
    cfg.engine.cpu_threads = 4
    cfg.engine.parakeet_quantization = "int8"
    cfg.text.end_marks = []
    cfg.text.replacements = {"Björn": "Bjørn", "日本語": "Japanese"}
    cfg.output.paste_shortcut = "ctrl+shift+v"
    cfg.privacy.offline = True
    path = tmp_path / "config.toml"
    path.write_text(dump_config(cfg), encoding="utf-8")
    loaded = load_config(path)
    assert loaded == cfg
    assert loaded.audio.input_device == 3 and isinstance(loaded.audio.max_record_s, float)
    cfg.audio.input_device = "Realtek"
    path.write_text(dump_config(cfg), encoding="utf-8")
    assert load_config(path).audio.input_device == "Realtek"


def test_dump_escapes_replacements_and_regex_specials(tmp_path):
    from voiceto.config import dump_config

    cfg = Config()
    cfg.text.replacements = {
        'say "hi"': "x\\y",
        "a.b*": "c+d?",
        "tab\there": "new\nline",
        "ctrl\x01": "\x7f",
        "alpha beta": "AlphaBeta",
    }
    cfg.text.end_marks = ["period", "comma"]
    text = dump_config(cfg)
    assert "[text.replacements]" in text and '"say \\"hi\\"" = "x\\\\y"' in text
    path = tmp_path / "config.toml"
    path.write_text(text, encoding="utf-8")
    assert load_config(path) == cfg
