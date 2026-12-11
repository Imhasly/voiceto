# VoiceTo — Specification (v1)

## 1. What it is
Push-to-talk dictation for Windows 11 that runs entirely on the local machine. Hold the
transcribe key, speak, release; the text is inserted at the cursor in whatever application has
keyboard focus. While the key is held, every other application's audio is muted (so Spotify or
Chrome don't bleed into the microphone) and restored on release. A second key presses Enter (to
send the message in WhatsApp, Claude, email, etc.). Modelled on Wispr Flow's basic behaviour.

## 2. User stories (acceptance criteria)
1. In Claude desktop / WhatsApp Desktop / Gmail in Chrome / Word / Notepad, I hold **Caps Lock**,
   say a sentence, release. Within roughly 1–3 s the sentence appears at the cursor, correctly
   capitalised and punctuated, followed by a single space. Caps Lock does **not** toggle capitals
   and the focused app never sees the key.
2. Spotify is playing. I hold Caps Lock: Spotify goes silent immediately (before I start
   speaking). I release: Spotify is audible again. Anything I had muted myself beforehand stays
   muted.
3. I press the Enter button (a macro-keypad key, default **F13**): Enter is sent to the focused app.
4. I hold the transcribe-and-send key (default **F14**): same as story 1, then Enter.
5. Nothing leaves the machine. With Wi-Fi off (after the one-time model download) everything
   still works.
6. If I say nothing (or the mic is silent), nothing is typed and no hallucinated text appears.

## 3. Hotkeys
- Config maps **actions -> keys**. Defaults:
  `transcribe = "caps lock"`, `send = "f13"`, `transcribe_and_send = "f14"`,
  `toggle_enabled = "ctrl+alt+v"` (pause/resume VoiceTo globally).
- While paused, VoiceTo's keys stay suppressed and do nothing, silently. A key-down of any of
  them shows "VoiceTo is paused – Ctrl+Alt+V resumes" on the overlay (the configured
  `toggle_enabled` key; "… – resume from the tray menu" when there is none): the resting badge
  looks the same paused or ready, so the key would otherwise just seem dead. Pause
  and resume are logged with their source (`hotkey` / `tray menu`), as is each ignored key.
- Key names use the `keyboard` library's names; also accept raw scan codes
  (`"scancode:58"`) so unusual macro-keypad keys work.
- Transcribe keys are **suppressed**: the focused app never receives them and the Caps Lock
  LED/state never toggles. Belt and braces: at key-up compare `GetKeyState(VK_CAPITAL)` with
  the value captured at key-down; if it flipped, send a synthetic Caps Lock tap to restore.
  When Caps Lock itself (without modifiers) is a record key, the wanted state is always
  **off**, and VoiceTo turns a lock that is on off at start too: nobody can switch it off by
  hand any more, and after a restart the key works normally until VoiceTo has started, so a
  press then would leave it stuck on.
- `mode = "hold"` (default): key-down starts recording, key-up stops. `mode = "toggle"`: tap
  starts, tap stops. Ignore auto-repeat key-down events while recording. Holds shorter than
  `min_hold_ms` (default 250) cancel silently — an accidental tap of Caps Lock does nothing.
- Hands-free lock (hold mode, `lock_on_double_tap = true`, `double_tap_ms = 400`): a short
  tap keeps recording and waits `double_tap_ms` for a second tap; if none comes the recording
  is cancelled silently as above. A second tap of a record key within the window locks the
  recording on ("locked" tone, overlay "Listening (locked)…", tray red); the key-up of that
  tap is swallowed. While locked, a key-down of any record key stops and transcribes (normal
  stop path; Enter afterwards if the locking tap was `transcribe_and_send`) and its key-up is
  swallowed. `max_record_s` and `toggle_enabled` apply to a locked recording as to any other.
- Implementation: `keyboard` library (`keyboard.hook_key(name, callback, suppress=True)` or
  `on_press_key` / `on_release_key` with `suppress=True`). If `keyboard` proves unreliable a
  ctypes `SetWindowsHookEx(WH_KEYBOARD_LL)` fallback is acceptable. Must work without admin.

## 4. Audio capture
- `sounddevice.InputStream`, default input device (configurable `input_device` by name
  substring or index), **16 kHz mono float32**, blocksize about 20 ms.
- **Follow the Windows default** (`input_device = ""` only; so that when a laptop leaves its
  dock VoiceTo does not keep reading the dock's webcam microphone and record pure silence):
  a watcher checks the default capture endpoint (pycaw, multimedia role) every 2 s;
  when it changes, the stream is closed, PortAudio is re-initialised (its device list and
  default are fixed at initialisation) and the stream reopens on the new default, with a
  "Microphone: <name>" pill; the tray menu's microphone line (section 9) follows. Never
  mid-recording: the switch follows the recording's end and its audio is kept. A configured
  `input_device` is never switched.
- **Microphone name**: MME, the host API of the Windows default, cuts device names to 31
  characters (a USB headset such as "Headset Microphone (Jabra Link 390)" becomes
  "Headset Microphone (Jabra Link "). `audio.full_device_name` completes a name of exactly
  that length from the other host APIs' input devices when exactly one longer name starts
  with it; otherwise the name stays as cut. It is read once, when the stream opens, and is
  what the pill, the tray menu and the "default microphone changed" log line show.
- **Pre-roll:** keep the stream open permanently with a ring buffer of `preroll_ms`
  (default 300) so the first syllable after key-down is not lost. While recording, append
  blocks to a list; concatenate on stop.
- `max_record_s` (default 600, so a long readout is not cut off): auto-stop with a warning
  sound.
- Compute RMS of the clip. If RMS < `silence_rms` (default 0.004) or duration < 0.4 s:
  discard, type nothing, show a brief notice that names the microphone (next point).
- **Silence notices** (one "Nothing heard" for every case would explain neither of two
  failures: a headset dongle set to a low input level in Windows gives dictations at rms
  0.003-0.004, and a dongle that stays the Windows default while its headset is switched off
  gives nothing but zeros):
  - **Digital silence** (`audio.is_digital_silence`: at least 0.4 s after key-down, peak
    below 0.0001): "No signal from <microphone>" for 3.5 s. The threshold is about 3 steps of
    a 16-bit converter (-80 dBFS): zeros stay below it even if a format conversion rounds
    them, and the quietest live clips logged (a headset, nobody speaking) peak at 0.001, about
    ten times higher.
  - **Any other discarded clip**, and a clip the engine found no words in: "Nothing heard ·
    <microphone>" for 2.5 s.
  The microphone is never called "too quiet": in one clip a level set too low and a key held
  without speaking look the same. The name is that of the microphone that recorded the clip
  (a switch of default may have followed it). The pill fits about 40 characters, so a long
  name ends in an ellipsis; the tray menu shows it whole.

## 5. Transcription engine
Common interface: `Engine.name`, `Engine.load()`, `Engine.transcribe(audio: np.ndarray[float32,
16 kHz mono]) -> str`.
- **`parakeet`**, the only engine: NVIDIA Parakeet TDT 0.6B v3 via the `onnx-asr` package on
  the CPU, fp32 by default (`parakeet_quantization = "int8"` is about 2x faster with more
  errors), `cpu_threads` (0 = physical cores). English + 24 European languages, detected
  automatically; leads the Open ASR leaderboard for English. The model lives in the standard
  Hugging Face cache (`%USERPROFILE%\.cache\huggingface\hub`) and is loaded from its snapshot
  folder, never from the Hub, once present; `install.ps1` fetches both precisions so a later
  precision switch also works offline. Offline mode is forced as soon as the models the
  configuration uses are on disk (the configured precision, plus the tidy-up model when it is
  on); switching to a precision that was never downloaded then fails with "int8 model not
  downloaded; restart VoiceTo with internet access to fetch it" (the next start stays online
  because the configured model is missing, unless `[privacy] offline = true`). Without a console (`pythonw`)
  huggingface_hub's progress bars are switched off: they would write to a missing stderr and
  crash the first-run download.
  Names it mis-hears are fixed through the
  `replacements` table (section 7); there is no vocabulary prompt. (Whisper via faster-whisper
  was the v1 fallback until the local benchmark; it was removed by decision.)
- Long recordings: in one pass the model skips whole sentences once a clip runs past about a
  minute and fails outright past 6 min 40 s (its 5000-frame position table). Measured with
  stitched TTS speech against the same speech transcribed clip by clip: single passes keep
  98-100 % of the words up to 63 s, 95 % at 93 s, 85 % at 2 min, 74 % at 6 min (46 s, 7 GB),
  and fail at 7 and 10 min. So `transcribe` cuts anything longer than `CHUNK_S` (45 s) with
  `audio.split_at_pauses` (each cut in the middle of the quietest quarter second of the
  piece's second half) and joins the pieces' texts with spaces: 6 min then keeps 99 % in
  about 22 s. Pieces of 30 and 45 s scored best (similarity 0.952 / 0.950; 10 s 0.936, 60 s
  0.943); 45 s keeps the usual dictations in one piece. The log notes
  `… cut at pauses into N pieces`.
- Load the engine at startup and warm it up with 1 s of silence so the first real dictation is
  fast. Show "Loading model…" in overlay/tray until ready; hotkeys are ignored (with a sound)
  until then. If the first load fails (no engine at all), the state becomes FAILED: the error
  is shown once in full, then the pill keeps "Error: speech model not loaded" (short enough for
  the pill) and returns to it after any other message expires; the tray tooltip gives the
  reason; a key press plays the error sound and shows the pill again instead of "Loading
  model…"; the next load attempt (a config reload) clears it. A config reload that changes threads or precision rebuilds and reloads it in
  the background.
- CLI: `python -m voiceto --benchmark FILE.wav` times the engine on a file and prints a table
  (load time, transcription time, real-time factor) plus the transcript.
- The config keys of the removed Whisper engine (`engine`, `model`, `language`, `beam_size`,
  `choices`, `[text] vocabulary`) in an existing config.toml are ignored with a warning.

## 6. Muting other apps
- On key-down, **before** the start sound: enumerate WASAPI sessions with `pycaw`
  (`AudioUtilities.GetAllSessions()`); skip sessions whose `Process` PID is our own; for every
  session that is currently active (`AudioSessionState == 1`, Active) and not already muted,
  `SimpleAudioVolume.SetMute(1, None)` and remember it. On stop, unmute exactly those sessions
  and nothing else. Sessions the user muted beforehand stay muted. Wrap every COM call in
  try/except: a mute failure must never block recording. Initialise COM on the calling thread
  (`comtypes.CoInitialize()`); do mute work on the app worker thread, never the tkinter thread.
- `music_mode`: `"mute"` (default, above) / `"pause"` (pause via Windows media session API
  `winsdk.windows.media.control.GlobalSystemMediaTransportControlsSessionManager`, resume
  after; optional extra `[pause]`) / `"none"`.
- `restore_audio`: `"on_release"` (default: music returns as soon as the key is released;
  transcription continues in the background) or `"after_typing"`.

## 7. Text post-processing (pure logic, unit-tested)
In this order:
1. `strip()`.
2. If the clip was near-silent (RMS below 2x `silence_rms`) and the text matches a known
   hallucination list ("Thank you.", "Thanks for watching.", "you", "Bye.", …): empty.
3. `remove_fillers` (default true): drop standalone um / uh / erm / hmm tokens; tidy doubled
   spaces and dangling commas.
4. Voice commands (`voice_commands`, default true): "new line" -> newline, "new paragraph" ->
   two newlines; spoken "full stop" / "period" / "comma" / "question mark" at the end become
   the mark only if the engine didn't already add it. Spoken dots (`apply_spoken_dots`, run
   right after step 5 so a corrected name ends up inside an address; Parakeet already writes
   most of them, these rules catch what it leaves as words):
   "example dot com" -> "example.com" and a bare "dot com" / "dot co dot uk" -> ".com" /
   ".co.uk" (known domain endings, lower-cased); "report dot pdf" -> "report.pdf" (known file
   extensions); "2 dot 5" -> "2.5"; "dot dot dot" -> "..."; "name at domain.com" ->
   "name@domain.com" when the name contains a dot or the dictation mentions email / address /
   contact / send / write / reach, and the word before "at" is not a common word ("sign up at
   example.com" stays). "dot" before any other word ("polka dot dress") is kept.
5. `replacements` table from config (case-insensitive whole-word; an all-lowercase target
   keeps the capital of a capitalised match, so "Gonna" -> "Going to"; a target with capitals
   of its own is written as given, so "XAI" -> "xAI").
6. `auto_capitalise` (default true): capitalise the first letter.
7. `append_space` (default true): one trailing space (not after a newline).
- Names and terms the engine mis-hears (people's names, Claude, AI products such as Grok,
  ChatGPT, xAI, Qwen, DeepSeek, …) are corrected through `replacements`;
  `config.default.toml` ships the mis-hearings of product names observed with Parakeet on
  synthesized speech, and no personal names: those are rows the user adds ("Mave" -> "Maeve",
  "Heartwell" -> "Hartwell", one row per spelling the engine writes). A `[text.replacements]`
  table in the user's config.toml replaces the built-in table as a whole; the two are not
  merged.
  Only mis-spellings get a row: real words the engine also writes for other things
  ("whisper", "llama", "cursor", "perplexity") are left alone.

## 7a. AI tidy-up (`[cleanup] enabled`, default true)
After section 7, a dictation of four to 800 words is rewritten by a small local language
model (longer ones would not fit its 4096-token context with their output allowance, about
880 words do; they are typed as heard and the log says `N words is too long for the
tidy-up`): Qwen2.5 1.5B Instruct (Q4_K_M GGUF, Apache-2.0, about 1.1 GB,
`Qwen/Qwen2.5-1.5B-Instruct-GGUF`), run by llama.cpp (`llama-cpp-python`, the `cleanup` extra)
on the CPU with the engine's thread count, temperature 0. The prompt (`voiceto/cleanup.py`,
rules plus worked examples) asks for: punctuation and capitals; fillers, stutters and the words
a speaker took back removed; listed items on their own lines (numbered for first/second/third);
greeting and sign-off on their own lines; numbers and money as digits; British spelling. The
transcript is never treated as a request: questions and instructions are written down, never
answered or carried out.
- Guard: the model's version is used only if it drops at most 4 + 5 % of the transcript's
  distinct content words (fillers and number words excluded), keeps every question word and
  negative (how, what, when, where, why, who, which, not, never, don't, …: a dropped one means
  a question was answered or a negative turned positive), invents at most 2 + 2 % new words,
  contains no number the speaker never said (digits must match the dictation's digits or come
  from spoken numbers or ordinals) and is not much longer; otherwise the text is typed as
  heard. Rejections are logged with counts only, never words.
- A `?` or `!` that ends the dictation (often a spoken "question mark") survives: if the model
  ends its version with a sentence full stop instead, the mark is put back (not after a list
  item, an ellipsis or an abbreviation such as "a.m.").
- The trailing space or newline from section 7 is kept. Short dictations, a model still
  loading, a missing package or any model error: the text is typed as heard (a dictation is
  never lost to the tidy-up).
- The model loads in the background at start-up and when the option is switched on in
  Settings; `install.ps1` downloads it (or the first run does, before offline mode applies).
- Measured in a trial on a laptop CPU: about 0.9 s on average for typical dictations, about
  2 s for a 60-word email. Larger models tried (Qwen3 1.7B, Qwen3 4B) were slower and no
  better.

## 8. Output (inserting the text)
- `output_mode = "paste"` (default): set the clipboard to the transcript, `keyboard.send(
  paste_shortcut)` (default `"ctrl+v"`). Document `ctrl+shift+v` for terminals.
  `keep_on_clipboard = true` (default, because a dictation pasted outside a text box must be
  one Ctrl+V or Win+V away): the transcript stays on the clipboard and enters the Win+V
  history, marked `CanUploadToCloudClipboard = 0` so it is never synced. `false`: snapshot
  clipboard **text** first (if the clipboard holds non-text, don't restore afterwards), mark
  the transcript so it stays out of the history and clipboard monitors, and restore the
  previous text after the pause below. Either way wait `paste_restore_ms` (default 400) after
  the paste shortcut, so an Enter never overtakes the paste.
- `output_mode = "type"`: `keyboard.write(text, delay=0)` (SendInput Unicode) for apps where
  paste is blocked.
- `send` action: `keyboard.send("enter")`. `transcribe_and_send`: insert text, wait
  `send_delay_ms` (default 150), then Enter.
- Focus must stay in the user's app: the overlay must never activate (see section 9).

## 9. UI
- **Tray icon** (`pystray`, icon drawn with Pillow): grey = idle, red = recording,
  amber = transcribing, dim = disabled/loading. Menu: Settings…, Enabled (check), Microphone:
  <name>, Copy recent transcript, Open config file, Open log, Reload config, Quit. The
  "Microphone: …" line (otherwise nothing shows which microphone VoiceTo is listening to) is
  greyed and not clickable; it gives the whole name of the microphone in use (section 4),
  "Microphone: none" while no stream is open, and is rebuilt when the Windows default changes
  or a config reload reopens the microphone. "Copy recent transcript" (a paste that lands
  outside a text box is otherwise lost) is a submenu of the last two transcripts exactly as
  typed, newest first, each shown as one quoted line cut at 50 characters
  ("None since VoiceTo started" when empty); a click puts that transcript on the clipboard
  (kept out of the Win+V history) and the pill says "Copied – press Ctrl+V to paste".
- **Overlay**: a tiny VoiceTo badge (an 18 px disc carrying the VoiceTo mark) just above the
  taskbar at the bottom-centre of the primary monitor, 45 % opaque while idle. While
  listening it expands outwards into a 26 px pill: three rounded bars beside the mark show
  the live mic level (orange-red; a fixed glyph in amber while transcribing and in blue for
  messages) and the status text ("Listening…", "Listening (locked)…", "Transcribing…",
  messages, long ones fitted with an ellipsis) appears beside them; afterwards it shrinks
  back to the badge (about 180 ms each way). The level bars (so a dead microphone never
  looks like a live one): with nothing from the microphone each is a dot, as tall as it is
  wide (3 px), so a dead microphone shows a still row of dots; with sound each grows into a
  vertical rounded line, the middle one tallest, up to 18 px of the pill's 26. The height is
  proportional to the rms of the audio block just heard (falling back gradually after a
  louder one) and is full at 0.04 (`FULL_RMS` in `voiceto/ui/overlay.py`; in logged
  dictations a live headset with nobody speaking gives 0.001, room noise on a laptop
  microphone 0.0035 to 0.005 and ordinary speech 0.008 to 0.03), so room noise stays close
  to the dots, quiet speech reaches about a third of the full height and ordinary speech
  most of it. Every frame is rendered with
  PIL (`voiceto/ui/pill.py`, 4x
  supersampled, soft shadow, real per-pixel alpha) and painted with `UpdateLayeredWindow`
  onto a tkinter toplevel that is override-redirect, topmost and carries `WS_EX_NOACTIVATE
  | WS_EX_TOOLWINDOW | WS_EX_LAYERED`: it never takes focus, only the pill is visible and
  clicks pass through the transparent rest. The process is made per-monitor DPI aware
  before the first window so everything is drawn at native resolution and the overlay's
  sizes scale with the display. `overlay = false` hides the badge entirely. Once a second
  (and whenever the pill expands) the overlay re-asserts its topmost placement without
  activating: Windows can drop the window out of the topmost band while its style still says
  topmost (a maximised window has been seen stacked above the badge);
  the log notes `overlay was below an ordinary window; put back on top` when that happened.
- **Logo**: "sound into the caret", read as ")) |": two equal blue arcs (#7CC4FF), one
  behind the other like a typed "))", travelling right into an off-white text caret
  (#ECE8E1), on a near-black disc (#101216). `scripts/make_icon.py` draws it with Pillow
  (geometry in units of the icon's width, drawn large and reduced to each size) and writes
  the app icon (`assets/voiceto.ico`, 16 to 256 px, and `assets/voiceto.png`, 256 px: the
  mark on its disc, transparent around it, for title bars and the shortcut) and
  `assets/voiceto_mark.png` (the arcs and the caret alone on transparency, for the badge and
  the pill's cap). The tray icon is the app icon with a status dot in its bottom-right
  corner (orange-red recording, amber transcribing, none idle), dimmed while loading or
  paused; while a dot is shown the mark sits a little smaller, up and to the left, so the
  dot never covers the caret at the 16 to 32 px Windows shows.
- **Sounds**: short start/stop ticks (`winsound`, generated tones or bundled WAVs; config
  `sounds = true`). Played from our own process so section 6 does not mute them.
- **Settings window** (tkinter Toplevel on the main thread, opened from the tray "Settings…"
  and on the first run): one tab per config section with a one-line explanation beside each
  control; hotkeys are shown by name with a "Press a key…" capture; replacements
  have their own editor. Save validates with the normal config loader, writes
  the TOML (stdlib writer, `dump_config`) and runs the tray "Reload config" path; an invalid
  value is reported inline and nothing is written.
- **First run**: if `%APPDATA%\VoiceTo\config.toml` is missing, copy `config.default.toml`
  there and open the Settings window once.

## 10. State machine (`voiceto/app.py`, pure logic, unit-tested with fakes)
`IDLE -> (key down) RECORDING -> (key up) TRANSCRIBING -> TYPING -> IDLE`.
Collaborators are injected interfaces: `Recorder`, `Muter`, `Engine`, `Output`, `Ui`.
Key-down while RECORDING is ignored. A new utterance may start while the previous one is
TRANSCRIBING: queue it (FIFO) and type outputs in order. Any exception in a stage is logged,
shown briefly in the overlay, and returns the machine to IDLE without crashing.

## 11. Threads
Main thread: tkinter overlay loop. Tray: `pystray` in its own thread (`run_detached` or
`threading.Thread`). Hotkey callbacks run on the `keyboard` library's thread and must only
enqueue events. Audio callback thread only appends to buffers. One transcription worker thread.
All UI updates go through a `queue.Queue` drained by `root.after(...)`.

## 12. Privacy / confidentiality guarantees (state these in README)
- No network except the first-run model downloads from huggingface.co (Parakeet, and Qwen2.5
  for the AI tidy-up when enabled). Set `HF_HUB_OFFLINE=1` automatically once the models are
  on disk; `offline = true` forces it always.
- Audio lives only in RAM and is discarded after transcription. `save_audio_debug = false`
  (when true, WAVs go to `%LOCALAPPDATA%\VoiceTo\debug`).
- Transcripts are never logged unless `log_transcripts = true`.
- The last two transcripts are kept in RAM only, for the tray's "Copy recent transcript"
  (section 9); never written to disk, gone when VoiceTo quits.
- Transcripts on the clipboard are never synced by the cloud clipboard. With
  `keep_on_clipboard = true` (default) they stay in the local Win+V history (when the user has
  turned it on); `false` keeps them out of it (section 8).
- No telemetry, crash reporting, or auto-update. Dependencies pinned in `pyproject.toml`.

## 13. Install / run
- `pyproject.toml`: deps `onnx-asr`, `onnxruntime`, `sounddevice`, `numpy`, `pycaw`,
  `comtypes`, `psutil`, `pystray`, `Pillow`, `huggingface_hub`; extras `pause = ["winsdk"]`,
  `dev = ["pytest", "ruff"]`, `cleanup = ["llama-cpp-python"]`. Console script `voiceto`.
- `install.ps1`: creates `.venv` with the system Python 3.12, `pip install -e .[dev,cleanup]`
  (llama-cpp-python as the prebuilt CPU wheel from its author's index, never compiled),
  pre-downloads the Parakeet model and the tidy-up model, optional `-Startup` / `-Desktop` switches that drop
  shortcuts (carrying the app icon) running `pythonw -m voiceto`; `-ShortcutFolder <folder>`
  drops the same shortcut in that folder. An option it does not know stops it. It ends with exit code 1
  when pip or the model download fails. `voiceto.cli.missing_models()` names the models it
  would still have to download (the suite's `setup.ps1` asks it).
- The one pasted line, `irm https://raw.githubusercontent.com/Imhasly/voiceto/main/install.ps1 | iex`:
  when its text is not in a copy of VoiceTo, `install.ps1` installs Git and Python 3.12 if
  they are missing (winget), fetches VoiceTo into `Productivity Tools Suite\VoiceTo` in the
  user folder (or into the folder that `PRODUCTIVITY_TOOLS` names) and runs that copy's
  `install.ps1` with `-ShortcutFolder` naming the desktop. `AGENTS.md` is the same install
  written as steps for an AI agent.
- `run.bat`: venv + `pythonw -m voiceto` (no console). `run_debug.bat`: console + `--debug`.
- CLI flags: `--debug`, `--list-devices`, `--transcribe FILE`, `--benchmark FILE`,
  `--config PATH`, `--no-tray`, `--no-overlay`.
- Single-instance guard via a named mutex (`CreateMutexW`).
- Logs: `%LOCALAPPDATA%\VoiceTo\voiceto.log` (rotating, 1 MB x 3).

## 14. Testing
- `pytest` must pass on Linux: textproc (every rule in section 7), config loading / defaults /
  validation, state machine with fakes (including queueing and error recovery), mute
  bookkeeping with a fake session list (pre-muted sessions untouched, own PID skipped, exact
  restore), hotkey-name / scancode parsing, CLI parsing, pre-roll ring buffer + clip assembly
  (numpy only), silence detection.
- `ruff check .` clean. `python -m compileall voiceto` clean.
- `LOCAL_TEST_CHECKLIST.md`: a numbered manual checklist for the Windows machine covering each
  story in section 2, the Caps Lock no-toggle check, Spotify and Chrome (YouTube) mute/restore,
  paste into Claude desktop / WhatsApp Desktop / Notepad / Gmail in Chrome, the F13 path
  (simulate with `keyboard.send('f13')` from a second Python), the benchmark table, and an
  offline (Wi-Fi off) run.

## 15. Out of scope for v1
Streaming/partial text, per-app profiles, macOS/Linux, GPU
acceleration, auto-update, installer `.exe`. Keep the code shaped so these could be added
without rewrites, but do not build them.
