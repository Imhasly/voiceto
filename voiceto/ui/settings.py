"""The Settings window (SPEC section 9): a tkinter Toplevel on the main thread that edits
every config key with a one-line explanation beside each control, validates through the
normal config loader, writes the TOML and runs the tray "Reload config" path.

The form-to-config conversion and the replacements parsing are pure functions
at the top (tested on Linux); tkinter is imported lazily inside `SettingsWindow.show()`.
"""

from __future__ import annotations

import logging
import queue
import typing
from collections.abc import Callable
from dataclasses import asdict
from typing import Any

from .. import hotkeys
from ..config import Config, ConfigError, config_from_dict, validate
from ..textproc import END_MARKS

log = logging.getLogger(__name__)

TITLE = "VoiceTo settings"
HELP_FG = "#606060"
HELP_WRAP = 300
DEFAULT_DEVICE_LABEL = "Windows default"
QUANTIZATION_LABELS = {"": "fp32 (default, most accurate)", "int8": "int8 (about 2x faster, more errors)"}
ACTION_LABELS = {
    "transcribe": "Transcribe",
    "transcribe_and_send": "Transcribe & send",
    "send": "Send (Enter)",
    "toggle_enabled": "Pause / resume",
}
ACTION_HELP = {
    "transcribe": "Hold to dictate; the text is inserted on release. Double-tap to lock hands-free.",
    "transcribe_and_send": "Like Transcribe, then presses Enter (sends the message).",
    "send": "Presses Enter in the focused app. Clear = disabled.",
    "toggle_enabled": "Pauses or resumes VoiceTo globally. Clear = disabled.",
}

FormValues = dict[tuple[str, str], Any]


# --------------------------------------------------------------------------- pure logic


def parse_replacements(rows: list[tuple[str, str]]) -> dict[str, str]:
    """(what it hears, what you meant) rows -> the replacements table.  Fully blank rows are
    skipped; a blank "hears" with a non-blank "meant" and case-insensitive duplicates are
    errors (replacements match case-insensitively, so two spellings would fight)."""
    table: dict[str, str] = {}
    seen: dict[str, str] = {}
    for heard, meant in rows:
        heard, meant = heard.strip(), meant.strip()
        if not heard and not meant:
            continue
        if not heard:
            raise ConfigError(f"[text.replacements] \"what it hears\" is empty for {meant!r}")
        if heard.lower() in seen:
            raise ConfigError(f"[text.replacements] {heard!r} is listed twice (with {seen[heard.lower()]!r})")
        seen[heard.lower()] = heard
        table[heard] = meant
    return table


def config_from_form(values: FormValues, base: Config | None = None) -> Config:
    """Build and validate a Config from raw widget values keyed by (section, key): entry
    text is converted by the field's type (int / float / str / str-or-int), checkboxes,
    lists and the replacements table pass through.  Keys absent from `values` keep their
    value from `base`."""
    data: dict[str, dict[str, Any]] = asdict(base) if base is not None else {}
    section_types = typing.get_type_hints(Config)
    for (section, key), raw in values.items():
        hints = typing.get_type_hints(section_types[section])
        data.setdefault(section, {})[key] = _from_widget(f"[{section}] {key}", raw, hints[key])
    cfg = config_from_dict(data)
    validate(cfg)
    return cfg


def _from_widget(label: str, raw: Any, typ: Any) -> Any:
    if not isinstance(raw, str):
        return raw
    text = raw.strip()
    if typ is int:
        try:
            return int(text)
        except ValueError:
            raise ConfigError(f"{label}: enter a whole number (got {text!r})") from None
    if typ is float:
        try:
            return float(text)
        except ValueError:
            raise ConfigError(f"{label}: enter a number (got {text!r})") from None
    if typ is str:
        return text
    if typing.get_origin(typ) is not None and int in typing.get_args(typ):  # str | int (input_device)
        return int(text) if text.isdigit() else text
    raise ConfigError(f"{label}: unsupported field type {typ}")


# --------------------------------------------------------------------------- the window


class SettingsWindow:
    """Owns at most one Toplevel.  `current()` supplies the live config, `save(cfg)` writes
    it and reloads (returns an error text or None), `capture_key(callback)` arms the hook's
    next-key capture (None when there is no hook), `list_devices()` lists microphones."""

    def __init__(
        self,
        root: Any,
        *,
        current: Callable[[], Config],
        save: Callable[[Config], str | None],
        capture_key: Callable[[Callable[[str], None] | None], None] | None = None,
        list_devices: Callable[[], list[tuple[str, str]]] | None = None,
    ) -> None:
        self._root = root
        self._current = current
        self._save_cb = save
        self._capture_key = capture_key
        self._list_devices = list_devices
        self._top: Any = None
        self._getters: dict[tuple[str, str], Callable[[], Any]] = {}
        self._captured: queue.Queue[str] = queue.Queue()
        self._capturing: str | None = None
        self._key_specs: dict[str, Any] = {}
        self._key_labels: dict[str, Any] = {}
        self._key_buttons: dict[str, Any] = {}
        self._replacement_rows: list[list[str]] = []

    @property
    def is_open(self) -> bool:
        return self._top is not None

    def show(self) -> None:
        """Main thread only (UiBridge.run_on_main)."""
        if self._top is not None:
            self._top.deiconify()
            self._top.lift()
            self._top.focus_force()
            return
        import tkinter as tk
        from tkinter import ttk

        cfg = self._current()
        self._base = cfg
        self._getters = {}
        top = tk.Toplevel(self._root)
        self._top = top
        top.title(TITLE)
        top.protocol("WM_DELETE_WINDOW", self._close)

        # The button bar is packed first (bottom) so it keeps its space whatever the tab sizes.
        bar = ttk.Frame(top, padding=(10, 4, 10, 10))
        bar.pack(side="bottom", fill="x")
        self._error = ttk.Label(bar, text="", foreground="#c62828", wraplength=520, justify="left")
        self._error.pack(side="left", fill="x", expand=True)
        ttk.Button(bar, text="Cancel", command=self._close).pack(side="right")
        ttk.Button(bar, text="Save", command=self._save).pack(side="right", padx=(0, 8))

        notebook = ttk.Notebook(top)
        notebook.pack(side="top", fill="both", expand=True, padx=10, pady=(10, 4))
        for title, builder in (
            ("Hotkeys", self._build_hotkeys),
            ("Audio", self._build_audio),
            ("Engine", self._build_engine),
            ("Music", self._build_music),
            ("Text", self._build_text),
            ("Output", self._build_output),
            ("Privacy & UI", self._build_privacy),
        ):
            frame = ttk.Frame(notebook, padding=12)
            frame.columnconfigure(2, weight=1)
            builder(frame, cfg)
            notebook.add(frame, text=title)
        top.update_idletasks()
        top.minsize(top.winfo_reqwidth(), top.winfo_reqheight())  # sized to the largest tab
        top.bind("<Escape>", lambda _event: self._close())
        top.lift()
        top.focus_force()

    # ------------------------------------------------------------------ widgets

    def _row(self, parent: Any, row: int, label: str, widget: Any, help_text: str) -> None:
        from tkinter import ttk

        ttk.Label(parent, text=label).grid(row=row, column=0, sticky="nw", padx=(0, 10), pady=4)
        widget.grid(row=row, column=1, sticky="w", pady=4)
        ttk.Label(parent, text=help_text, foreground=HELP_FG, wraplength=HELP_WRAP, justify="left").grid(
            row=row, column=2, sticky="w", padx=(14, 0), pady=4
        )

    def _entry(self, parent: Any, section: str, key: str, value: Any, width: int = 10) -> Any:
        import tkinter as tk
        from tkinter import ttk

        var = tk.StringVar(value=str(value))
        self._getters[(section, key)] = var.get
        return ttk.Entry(parent, textvariable=var, width=width)

    def _check(self, parent: Any, section: str, key: str, value: bool, text: str) -> Any:
        import tkinter as tk
        from tkinter import ttk

        var = tk.BooleanVar(value=bool(value))
        self._getters[(section, key)] = var.get
        return ttk.Checkbutton(parent, text=text, variable=var)

    def _radio(self, parent: Any, section: str, key: str, value: str, options: list[tuple[str, str]]) -> Any:
        import tkinter as tk
        from tkinter import ttk

        var = tk.StringVar(value=value)
        self._getters[(section, key)] = var.get
        frame = ttk.Frame(parent)
        for i, (option, text) in enumerate(options):
            ttk.Radiobutton(frame, text=text, value=option, variable=var).grid(row=i, column=0, sticky="w")
        return frame

    # ------------------------------------------------------------------ tabs

    def _build_hotkeys(self, frame: Any, cfg: Config) -> None:
        import tkinter as tk
        from tkinter import ttk

        row = 0
        for action in hotkeys.ACTIONS:
            spec = getattr(cfg.hotkeys, action)
            var = tk.StringVar(value=spec)
            self._key_specs[action] = var
            self._getters[("hotkeys", action)] = var.get
            box = ttk.Frame(frame)
            label = ttk.Label(box, text=hotkeys.friendly_key_name(spec), width=18, relief="sunken", padding=(6, 2))
            label.grid(row=0, column=0, padx=(0, 6))
            button = ttk.Button(box, text="Press a key…", command=lambda a=action: self._capture(a))
            button.grid(row=0, column=1)
            if self._capture_key is None:
                button.state(["disabled"])
            if action != "transcribe":
                ttk.Button(box, text="Clear", command=lambda a=action: self._set_key(a, "")).grid(
                    row=0, column=2, padx=(6, 0)
                )
            self._key_labels[action] = label
            self._key_buttons[action] = button
            help_text = ACTION_HELP[action]
            if self._capture_key is None:
                help_text += " (Key capture needs the keyboard hook; edit the config file instead.)"
            self._row(frame, row, ACTION_LABELS[action], box, help_text)
            row += 1
        ttk.Separator(frame).grid(row=row, column=0, columnspan=3, sticky="ew", pady=8)
        row += 1
        self._row(
            frame,
            row,
            "Mode",
            self._radio(frame, "hotkeys", "mode", cfg.hotkeys.mode, [("hold", "Hold"), ("toggle", "Toggle")]),
            "Hold: key down starts, key up stops. Toggle: tap starts, tap stops.",
        )
        row += 1
        self._row(
            frame,
            row,
            "Hands-free lock",
            self._check(frame, "hotkeys", "lock_on_double_tap", cfg.hotkeys.lock_on_double_tap, "Lock on double tap"),
            "Hold mode: two quick taps lock the recording on; the next tap of a record key stops it.",
        )
        row += 1
        self._row(
            frame,
            row,
            "Double-tap window (ms)",
            self._entry(frame, "hotkeys", "double_tap_ms", cfg.hotkeys.double_tap_ms),
            "How long after the first tap a second tap still counts (default 400).",
        )
        row += 1
        self._row(
            frame,
            row,
            "Minimum hold (ms)",
            self._entry(frame, "hotkeys", "min_hold_ms", cfg.hotkeys.min_hold_ms),
            "Shorter presses are taps: a single tap does nothing (default 250).",
        )

    def _build_audio(self, frame: Any, cfg: Config) -> None:
        from tkinter import ttk

        devices: list[tuple[str, str]] = []
        if self._list_devices is not None:
            try:
                devices = self._list_devices()
            except Exception:  # noqa: BLE001
                log.warning("could not list input devices", exc_info=True)
        labels = {label: value for label, value in devices}
        current = cfg.audio.input_device
        if current == "":
            shown = DEFAULT_DEVICE_LABEL
        else:
            shown = next((label for label, value in devices if value == current), str(current))
        box = ttk.Combobox(frame, values=[DEFAULT_DEVICE_LABEL, *labels], width=44)
        box.set(shown)

        def device_value() -> str:
            text = box.get().strip()
            if text == DEFAULT_DEVICE_LABEL:
                return ""
            return labels.get(text, text)

        self._getters[("audio", "input_device")] = device_value
        self._row(
            frame,
            0,
            "Microphone",
            box,
            "Pick a device, or type part of its name or its index. MME entries work best.",
        )
        self._row(
            frame,
            1,
            "Pre-roll (ms)",
            self._entry(frame, "audio", "preroll_ms", cfg.audio.preroll_ms),
            "Audio kept from before the key press so the first syllable is not lost (default 300).",
        )
        self._row(
            frame,
            2,
            "Max recording (s)",
            self._entry(frame, "audio", "max_record_s", _number_text(cfg.audio.max_record_s)),
            "A recording stops by itself (with a warning tone) after this many seconds (default 600, "
            "10 minutes).",
        )
        advanced = ttk.Labelframe(frame, text="Advanced: silence detection", padding=10)
        advanced.grid(row=3, column=0, columnspan=3, sticky="ew", pady=(14, 0))
        advanced.columnconfigure(2, weight=1)
        self._row(
            advanced,
            0,
            "Silence RMS",
            self._entry(advanced, "audio", "silence_rms", _number_text(cfg.audio.silence_rms)),
            "A clip is \"silent\" (nothing typed) when its level is below this and …",
        )
        self._row(
            advanced,
            1,
            "Silence peak",
            self._entry(advanced, "audio", "silence_peak", _number_text(cfg.audio.silence_peak)),
            "… its peak is below this. Lower both if a quiet mic gives \"Nothing heard\".",
        )

    def _build_engine(self, frame: Any, cfg: Config) -> None:
        from tkinter import ttk

        ttk.Label(
            frame,
            text="NVIDIA Parakeet TDT 0.6B v3, running on the CPU. About 0.3-1 s per utterance, growing with "
            "its length; English and 24 European languages, detected automatically. Names it mis-hears are "
            "fixed with the Replacements table on the Text tab.",
            foreground=HELP_FG,
            wraplength=560,
            justify="left",
        ).grid(row=0, column=0, columnspan=3, sticky="w", pady=(0, 12))
        quant = ttk.Combobox(frame, values=list(QUANTIZATION_LABELS.values()), state="readonly", width=32)
        quant.set(QUANTIZATION_LABELS.get(cfg.engine.parakeet_quantization, cfg.engine.parakeet_quantization))
        by_label = {label: value for value, label in QUANTIZATION_LABELS.items()}
        self._getters[("engine", "parakeet_quantization")] = lambda: by_label.get(quant.get(), quant.get())
        self._row(
            frame,
            1,
            "Precision",
            quant,
            "int8 roughly halves the time but makes more mistakes. A change loads the model again "
            "(a few seconds).",
        )
        self._row(
            frame,
            2,
            "CPU threads",
            self._entry(frame, "engine", "cpu_threads", cfg.engine.cpu_threads),
            "0 = one per physical core.",
        )
        self._row(
            frame,
            3,
            "AI tidy-up",
            self._check(frame, "cleanup", "enabled", cfg.cleanup.enabled, "Tidy the text with a local AI model"),
            "Qwen2.5 1.5B on this PC: lists, greeting and sign-off lines, self-corrections, numbers as digits. "
            "Adds about a second. If it changes what you said, your words are typed as heard.",
        )

    def _build_music(self, frame: Any, cfg: Config) -> None:
        self._row(
            frame,
            0,
            "While recording",
            self._radio(
                frame,
                "music",
                "music_mode",
                cfg.music.music_mode,
                [("mute", "Mute other apps"), ("pause", "Pause media players"), ("none", "Leave them alone")],
            ),
            "Mute silences every other app's audio session; pause uses the Windows media keys "
            "(needs the pause extra).",
        )
        self._row(
            frame,
            1,
            "Restore audio",
            self._radio(
                frame,
                "music",
                "restore_audio",
                cfg.music.restore_audio,
                [("on_release", "When the key is released"), ("after_typing", "After the text is typed")],
            ),
            "On release is quickest; after typing keeps the music away until the text has landed.",
        )

    def _build_text(self, frame: Any, cfg: Config) -> None:
        import tkinter as tk
        from tkinter import ttk

        checks = ttk.Frame(frame)
        for i, (key, text, help_text) in enumerate(
            (
                ("remove_fillers", "Remove fillers", "Drops standalone um / uh / erm / hmm."),
                ("voice_commands", "Voice commands", "\"new line\", \"new paragraph\" and the end marks below."),
                ("auto_capitalise", "Capitalise the first letter", ""),
                ("append_space", "Add a trailing space", "So dictations chain naturally (not after a newline)."),
            )
        ):
            self._check(checks, "text", key, getattr(cfg.text, key), text).grid(row=i, column=0, sticky="w")
            ttk.Label(checks, text=help_text, foreground=HELP_FG).grid(row=i, column=1, sticky="w", padx=(12, 0))
        checks.grid(row=0, column=0, columnspan=3, sticky="w")

        marks = ttk.Frame(frame)
        mark_vars: dict[str, tk.BooleanVar] = {}
        for i, phrase in enumerate(END_MARKS):
            var = tk.BooleanVar(value=phrase in cfg.text.end_marks)
            mark_vars[phrase] = var
            ttk.Checkbutton(marks, text=phrase, variable=var).grid(row=0, column=i, padx=(0, 8))
        self._getters[("text", "end_marks")] = lambda: [p for p, v in mark_vars.items() if v.get()]
        ttk.Label(frame, text="Spoken end marks").grid(row=1, column=0, sticky="w", padx=(0, 10), pady=(8, 0))
        marks.grid(row=1, column=1, columnspan=2, sticky="w", pady=(8, 0))
        ttk.Label(
            frame,
            text="Always honoured at the end of a line. Unticked \"period\" / \"comma\" only count after a "
            "comma or full stop the engine wrote (they are common nouns).",
            foreground=HELP_FG,
            wraplength=2 * HELP_WRAP,
            justify="left",
        ).grid(row=2, column=1, columnspan=2, sticky="w")

        rep_frame = ttk.Labelframe(frame, text="Replacements (whole words, any case)", padding=8)
        rep_frame.grid(row=3, column=0, columnspan=3, sticky="nsew", pady=(10, 0))
        frame.rowconfigure(3, weight=1)
        tree = ttk.Treeview(rep_frame, columns=("heard", "meant"), show="headings", height=6, selectmode="browse")
        tree.heading("heard", text="What it hears")
        tree.heading("meant", text="What you meant")
        tree.column("heard", width=180)
        tree.column("meant", width=180)
        tree.grid(row=0, column=0, columnspan=4, sticky="nsew")
        tree_scroll = ttk.Scrollbar(rep_frame, orient="vertical", command=tree.yview)
        tree.configure(yscrollcommand=tree_scroll.set)
        tree_scroll.grid(row=0, column=4, sticky="ns")
        self._replacement_rows = [[k, v] for k, v in cfg.text.replacements.items()]
        self._tree = tree
        self._refill_tree()
        heard_var, meant_var = tk.StringVar(), tk.StringVar()
        ttk.Label(rep_frame, text="What it hears").grid(row=1, column=0, sticky="w", pady=(6, 0))
        ttk.Label(rep_frame, text="What you meant").grid(row=1, column=1, sticky="w", pady=(6, 0))
        ttk.Entry(rep_frame, textvariable=heard_var, width=24).grid(row=2, column=0, sticky="w", padx=(0, 6))
        ttk.Entry(rep_frame, textvariable=meant_var, width=24).grid(row=2, column=1, sticky="w", padx=(0, 6))
        buttons = ttk.Frame(rep_frame)
        buttons.grid(row=2, column=2, sticky="w")

        def selected() -> int | None:
            items = tree.selection()
            return tree.index(items[0]) if items else None

        def add() -> None:
            if not heard_var.get().strip() and not meant_var.get().strip():
                return
            self._replacement_rows.append([heard_var.get(), meant_var.get()])
            self._refill_tree(select=len(self._replacement_rows) - 1)
            heard_var.set("")
            meant_var.set("")

        def edit() -> None:
            index = selected()
            if index is None:
                return
            self._replacement_rows[index] = [heard_var.get(), meant_var.get()]
            self._refill_tree(select=index)

        def remove() -> None:
            index = selected()
            if index is None:
                return
            del self._replacement_rows[index]
            self._refill_tree()
            heard_var.set("")
            meant_var.set("")

        def on_select(_event: Any) -> None:
            index = selected()
            if index is not None:
                heard_var.set(self._replacement_rows[index][0])
                meant_var.set(self._replacement_rows[index][1])

        tree.bind("<<TreeviewSelect>>", on_select)
        ttk.Button(buttons, text="Add", command=add).grid(row=0, column=0)
        ttk.Button(buttons, text="Update", command=edit).grid(row=0, column=1, padx=6)
        ttk.Button(buttons, text="Remove", command=remove).grid(row=0, column=2)
        ttk.Label(
            rep_frame,
            text="Select a row to edit it; Update applies the two fields to it.",
            foreground=HELP_FG,
        ).grid(row=3, column=0, columnspan=4, sticky="w", pady=(4, 0))
        rep_frame.columnconfigure(3, weight=1)
        rep_frame.rowconfigure(0, weight=1)
        self._getters[("text", "replacements")] = lambda: parse_replacements(
            [(k, v) for k, v in self._replacement_rows]
        )

    def _refill_tree(self, select: int | None = None) -> None:
        tree = self._tree
        tree.delete(*tree.get_children())
        for heard, meant in self._replacement_rows:
            tree.insert("", "end", values=(heard, meant))
        if select is not None:
            items = tree.get_children()
            if 0 <= select < len(items):
                tree.selection_set(items[select])
                tree.see(items[select])

    def _build_output(self, frame: Any, cfg: Config) -> None:
        self._row(
            frame,
            0,
            "Insert text by",
            self._radio(
                frame,
                "output",
                "output_mode",
                cfg.output.output_mode,
                [("paste", "Pasting (clipboard)"), ("type", "Typing (SendInput)")],
            ),
            "Paste works in Claude, WhatsApp, Chrome, Word. Typing is for apps that block pasting.",
        )
        self._row(
            frame,
            1,
            "Paste shortcut",
            self._entry(frame, "output", "paste_shortcut", cfg.output.paste_shortcut, width=16),
            "ctrl+v normally; ctrl+shift+v for terminals.",
        )
        self._row(
            frame,
            2,
            "Clipboard",
            self._check(
                frame, "output", "keep_on_clipboard", cfg.output.keep_on_clipboard, "Keep the transcript there"
            ),
            "Ctrl+V or Win+V bring back a dictation that landed outside a text box (never synced to other "
            "devices). Off: your previous clipboard text is put back and transcripts stay out of Win+V.",
        )
        self._row(
            frame,
            3,
            "Focus",
            self._check(frame, "output", "restore_focus", cfg.output.restore_focus, "Return to the original window"),
            "If another window popped up during the dictation, bring the original one back before "
            "pasting (otherwise the text stays on the clipboard).",
        )
        self._row(
            frame,
            4,
            "Pause after paste (ms)",
            self._entry(frame, "output", "paste_restore_ms", cfg.output.paste_restore_ms),
            "Lets the app take the paste before an Enter follows; when the transcript is not kept, "
            "the previous clipboard text is put back after it (default 400).",
        )
        self._row(
            frame,
            5,
            "Send delay (ms)",
            self._entry(frame, "output", "send_delay_ms", cfg.output.send_delay_ms),
            "Pause between inserting the text and pressing Enter (default 150).",
        )

    def _build_privacy(self, frame: Any, cfg: Config) -> None:
        rows = (
            (
                "ui",
                "overlay",
                "Show the status badge",
                "Tiny VoiceTo badge at the bottom of the screen; it expands into a pill with the mic level "
                "while listening.",
            ),
            ("ui", "sounds", "Play start / stop ticks", "Short tones from VoiceTo itself (never muted)."),
            (
                "privacy",
                "offline",
                "Never use the network",
                "Even when a model is missing (start-up then fails with a clear message). Otherwise the "
                "only network use is the first-run model download.",
            ),
            (
                "privacy",
                "save_audio_debug",
                "Save recordings for debugging",
                "Writes every clip as a WAV to %LOCALAPPDATA%\\VoiceTo\\debug. Off: audio never touches the disk.",
            ),
            (
                "privacy",
                "log_transcripts",
                "Log transcripts",
                "Writes the recognised text to the log file. Off: the log holds timings and errors only.",
            ),
        )
        for i, (section, key, text, help_text) in enumerate(rows):
            value = getattr(getattr(cfg, section), key)
            self._row(frame, i, "", self._check(frame, section, key, value, text), help_text)

    # ------------------------------------------------------------------ key capture

    def _capture(self, action: str) -> None:
        if self._capture_key is None:
            return
        if self._capturing is not None:  # a second click cancels
            self._capture_key(None)
            self._stop_capture()
            return
        self._capturing = action
        self._key_buttons[action].configure(text="Waiting… (click to cancel)")
        self._capture_key(self._captured.put)  # called on the hook thread
        self._top.after(50, self._poll_capture)

    def _poll_capture(self) -> None:
        if self._capturing is None or self._top is None:
            return
        try:
            spec = self._captured.get_nowait()
        except queue.Empty:
            self._top.after(50, self._poll_capture)
            return
        self._set_key(self._capturing, spec)
        self._stop_capture()

    def _stop_capture(self) -> None:
        if self._capturing is not None and self._capturing in self._key_buttons:
            self._key_buttons[self._capturing].configure(text="Press a key…")
        self._capturing = None

    def _set_key(self, action: str, spec: str) -> None:
        self._key_specs[action].set(spec)
        self._key_labels[action].configure(text=hotkeys.friendly_key_name(spec))

    # ------------------------------------------------------------------ save / close

    def _save(self) -> None:
        try:
            cfg = config_from_form({key: get() for key, get in self._getters.items()}, base=self._base)
        except ConfigError as exc:
            self._error.configure(text=str(exc))
            return
        try:
            error = self._save_cb(cfg)
        except Exception as exc:  # noqa: BLE001
            log.exception("saving settings failed")
            error = f"could not save: {exc}"
        if error:
            self._error.configure(text=error)
            return
        self._close()

    def _close(self) -> None:
        if self._capturing is not None and self._capture_key is not None:
            self._capture_key(None)
        self._capturing = None
        if self._top is not None:
            self._top.destroy()
            self._top = None


def _number_text(value: float) -> str:
    """120.0 -> "120", 0.01 -> "0.01": what the user sees in a numeric field."""
    return str(int(value)) if float(value).is_integer() else repr(float(value))
