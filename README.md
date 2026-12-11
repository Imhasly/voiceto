# VoiceTo

Local, confidential push-to-talk dictation for Windows 11. Hold **Caps Lock**, speak, release:
the text appears at your cursor in any app (Claude desktop, WhatsApp Desktop, Gmail in Chrome,
Word, Notepad, …). Music is muted while you speak and restored when you let go. A second key
sends Enter.

![The status pill while VoiceTo is listening](assets/pill-listening.png)

- Runs 100% on your machine (NVIDIA Parakeet TDT 0.6B v3 on the CPU). Nothing is uploaded, ever.
- Free, open models only. No accounts, no API keys.
- Every hotkey is configurable (ready for a macro keypad: transcribe + enter buttons).

`SPEC.md` is the behavioural specification; `LOCAL_TEST_CHECKLIST.md` is the manual test plan
for the Windows machine.

## Install

**The quick way.** Paste this one line into PowerShell:

```powershell
irm https://raw.githubusercontent.com/Imhasly/voiceto/main/install.ps1 | iex
```

It installs Git and Python 3.12 if they are missing, puts VoiceTo in `Productivity Tools
Suite\VoiceTo` in your user folder, makes VoiceTo's own Python environment there, downloads
its two AI models (about 4.3 GB, the long part) and puts a **VoiceTo** icon on the desktop.
[`install.ps1`](install.ps1) is the script; read it first if you like to know what a pasted
command does. The line is for a PC that has no copy of VoiceTo yet: to update a copy you
already have, see further down.

**With an AI agent** (Claude Code or similar). Point it at this repository and ask it to set
VoiceTo up. [`AGENTS.md`](AGENTS.md) gives it the steps, the checks and what to ask you
first. It needs to be an agent that can run commands on your PC; a chat window alone cannot
install anything.

**By hand.** Requirements: Windows 11, Python 3.12 (`install.ps1` uses the one `py -3.12`
finds, then `%LOCALAPPDATA%\Programs\Python\Python312`, then `python` on the PATH), a working
microphone. About 4 GB of disk for the models (Parakeet fp32 and int8, and the 1.1 GB AI
tidy-up model).

```powershell
git clone https://github.com/Imhasly/voiceto.git
cd voiceto
# .venv, pip install -e .[dev,cleanup], downloads the models (Parakeet fp32 and int8, Qwen2.5 1.5B)
powershell -ExecutionPolicy Bypass -File .\install.ps1
# same, plus shortcuts (with the VoiceTo icon) in the Startup folder and on the Desktop;
# add -NoModels to just refresh them
powershell -ExecutionPolicy Bypass -File .\install.ps1 -Startup -Desktop
```

The download is large and can take a long time. If it stops part-way, `install.ps1` says so
and ends with exit code 1; run it again and it carries on from what is already downloaded.

VoiceTo runs on its own. It is also one of the Productivity Tools suite: to install the whole
suite, see https://github.com/Imhasly/productivity-tools.

To update an installed copy: `git pull`, then quit VoiceTo from the tray and start
it again (the shortcut or `run.bat`). When the icon or the shortcuts changed, re-run
`powershell -ExecutionPolicy Bypass -File .\install.ps1 -Startup -Desktop -NoModels`; it also
removes the Whisper packages that earlier builds installed.

The model download is the only time VoiceTo uses the network: `install.ps1` fetches Parakeet
TDT 0.6B v3 once, in both precisions (about 2.4 GB fp32 + 0.65 GB int8), and the AI tidy-up
model (Qwen2.5 1.5B, 1.1 GB), so everything, including a later precision switch, runs offline
afterwards. The tidy-up runtime, llama-cpp-python, is installed as its prebuilt CPU wheel from
its author's package index (PyPI only carries the source, which would need a C++ compiler). Add the `pause` extra
(`pip install -e .[pause]`) only if you want `music_mode = "pause"`.

## Run

```powershell
.\run.bat          # tray icon, no console
.\run_debug.bat    # console + verbose logging (Ctrl+C to stop)
```

Other commands (all via `.\.venv\Scripts\python.exe -m voiceto …` or the `voiceto` script):

| Flag | What it does |
|---|---|
| `--list-devices` | Print the audio input devices (for `input_device`). |
| `--transcribe FILE.wav` | Transcribe a WAV with the configured engine and print the text (testing without a mic). |
| `--benchmark FILE.wav` | Load the engine, time it on the file and print a table. |
| `--keytest` | Print the vk/scan code of every key you press for 15 s (to bind unusual macro-keypad keys). |
| `--config PATH` | Use another config file. |
| `--debug` | Verbose logging (also to the console). |
| `--no-tray`, `--no-overlay` | Run without the tray icon / the overlay badge. |

On first run `config.default.toml` is copied to `%APPDATA%\VoiceTo\config.toml` and the
**Settings** window opens. Change anything there later via the tray menu (**Settings…**, or
double-click the icon): Save validates, writes the file and applies it without a restart. The
file can still be edited by hand (**Open config file**, then **Reload config**).

## Using it

| Key (default) | Action |
|---|---|
| hold **Caps Lock** | Record while held; on release the text is inserted, capitalised, with a trailing space. Caps Lock never toggles. A single tap (< 250 ms) does nothing. |
| **double-tap Caps Lock** | Hands-free: locks the recording on (pill "Listening (locked)…"); recording starts at the first tap so nothing is lost. Tap Caps Lock (or F14) once more to stop and insert the text. |
| **F13** | Press Enter in the focused app (send the message). |
| hold **F14** | Record, insert the text, then press Enter. |
| **Ctrl+Alt+V** | Pause / resume VoiceTo. While paused, pressing a VoiceTo key shows "VoiceTo is paused – Ctrl+Alt+V resumes". |

While the key is held every other application's audio is muted (Spotify, Chrome/YouTube, …)
and restored on release; apps you muted yourself stay muted. The text is always sent to the
window that had the focus when you pressed the key: if a notification or another app pops up
in the meantime, that window is brought back to the front before pasting, and if that is not
possible the pill says "Focus changed – text left on the clipboard" so you can paste it
yourself (nothing is pasted into the wrong app). The tray icon is the VoiceTo logo: an
orange-red dot appears on it while recording, an amber one while transcribing, and it is
dimmed while loading or paused. A tiny VoiceTo badge sits just above the taskbar; while you
speak it expands into a pill whose bars move with the mic level, then shrinks back. It never
takes keyboard focus and clicks pass through everything but the pill itself.

Voice commands (can be turned off): "new line", "new paragraph", and a spoken "full stop" /
"question mark" at the end of a line (`end_marks`; "period" and "comma" are common nouns, so
by default they only count after a pause the engine wrote as a comma: "…is ready, period").
A spoken "dot" in an address becomes a dot: "example dot com" → `example.com`, "dot co dot
uk" → `.co.uk`, "report dot pdf" → `report.pdf`, "2 dot 5" → `2.5`, "dot dot dot" → `...`,
and "alex dot hartwell at example dot com" → `alex.hartwell@example.com` (an "at" becomes "@"
when the name has a dot in it or you mention email, address, contact, send, write or reach;
"sign up at example.com" keeps its "at"). A "dot" before an ordinary word ("polka dot") stays.
Standalone um / uh / erm / hmm are removed. The `replacements` table fixes recurring
mis-hearings (e.g. "Mave" → "Maeve"); it ships with the spellings Parakeet uses for
Claude and common AI names ("Groc" → "Grok", "Chat GPT" → "ChatGPT", "XAI" → "xAI", "Quen" →
"Qwen", "Deep Seek" → "DeepSeek", …). Add your own in Settings > Text.

Tray menu: **Settings…**, **Enabled**, **Microphone: …**, **Copy recent transcript**, **Open
config file**, **Open log**, **Reload config**, **Quit**. The greyed **Microphone: …** line
names the microphone VoiceTo is listening to. **Copy recent transcript** lists your last two
dictations (newest first); clicking one puts it back on the clipboard, for when it was pasted
where there was no text box.

## Settings window

Tray > **Settings…** (also opened on the first run). One tab per section of the config file,
with a one-line explanation beside every control:

- **Hotkeys**: the current key of each action in plain words; **Press a key…** captures the
  next key you press (a macro-keypad key with no name is stored as `vk:0x..`), **Clear**
  disables an optional action. Mode, hands-free lock, double-tap window, minimum hold.
- **Audio**: microphone (Windows default or any MME / WASAPI input device by name; you can
  also type part of a name or an index), pre-roll, maximum recording length, and the silence
  thresholds under *Advanced*.
- **Engine**: Parakeet's precision (fp32, or int8 for about twice the speed and more
  mistakes) and CPU threads.
- **Music**: mute / pause / leave alone, and when the audio comes back.
- **Text**: fillers, voice commands, capitalisation, trailing space, the spoken end marks and
  the **Replacements** table (what it hears → what you meant; Add / Update / Remove), which is
  how you teach VoiceTo names.
- **Output**: paste or type, paste shortcut, keep the transcript on the clipboard, focus
  restore, delays.
- **Privacy & UI**: overlay, sounds, offline, debug recordings, transcript logging.

**Save** validates everything (an invalid value is shown in red at the bottom and nothing is
written), writes `config.toml` and runs the same reload as **Reload config**: hotkeys, text
rules, music and output settings apply immediately; a precision, thread or microphone change
loads in the background.

## Configuration reference

`%APPDATA%\VoiceTo\config.toml` (defaults shown; every key is optional, unknown keys are errors;
the keys of the removed Whisper engine, `engine`, `model`, `language`, `beam_size`, `choices` and
`vocabulary`, are ignored with a warning). The Settings window writes this file.

### `[hotkeys]`

| Key | Default | Meaning |
|---|---|---|
| `transcribe` | `"caps lock"` | Hold-to-dictate key. Suppressed from other apps. |
| `send` | `"f13"` | Presses Enter. `""` disables. |
| `transcribe_and_send` | `"f14"` | Dictate, then Enter. `""` disables. |
| `toggle_enabled` | `"ctrl+alt+v"` | Pause / resume. `""` disables. |
| `mode` | `"hold"` | `"hold"`: down starts, up stops. `"toggle"`: tap starts, tap stops. |
| `min_hold_ms` | `250` | Shorter holds count as taps (hold mode): a single tap does nothing. |
| `lock_on_double_tap` | `true` | Two taps within `double_tap_ms` lock the recording on; the next tap of a record key stops it. |
| `double_tap_ms` | `400` | Double-tap window, measured from the first tap's release. |

Key names: `caps lock`, `scroll lock`, `pause`, `insert`, `home`, `end`, `page up`, `f1`…`f24`,
letters, digits, `numpad 0`…`numpad 9`, `space`, `tab`, `esc`, …; raw forms `vk:0x7C` and
`scancode:58`; combos with `ctrl`, `alt`, `shift`, `win` (`"ctrl+alt+v"`). `--keytest` shows
the codes of any key.

### `[audio]`

| Key | Default | Meaning |
|---|---|---|
| `input_device` | `""` | `""` = Windows default, followed when it changes (docking or undocking a laptop, plugging in a headset: the pill shows "Microphone: …" within about 2 s); else a name substring (MME/WASAPI entries preferred) or an index from `--list-devices`, which is kept. |
| `preroll_ms` | `300` | Audio kept from before key-down so the first syllable is not lost. |
| `max_record_s` | `600` | Auto-stop (with a warning sound) after 10 minutes. Recordings longer than 45 s are transcribed in pieces cut at your pauses (about 4 s of work per minute spoken). |
| `silence_rms` | `0.01` | A clip is "silent" when its RMS is below this **and** … |
| `silence_peak` | `0.03` | … its peak is below this. Silent clips (and clips < 0.4 s) are discarded. |

### `[engine]`

| Key | Default | Meaning |
|---|---|---|
| `cpu_threads` | `0` | `0` = physical cores. |
| `parakeet_quantization` | `""` | `""` = fp32 (accurate), `"int8"` = ~2x faster, more errors. |

### `[music]`

| Key | Default | Meaning |
|---|---|---|
| `music_mode` | `"mute"` | `"mute"` other apps' WASAPI sessions, `"pause"` media via the Windows media API (needs `[pause]`), or `"none"`. |
| `restore_audio` | `"on_release"` | `"on_release"` (music returns on key-up) or `"after_typing"`. |

### `[text]`

| Key | Default | Meaning |
|---|---|---|
| `remove_fillers` | `true` | Drop um / uh / erm / hmm. |
| `voice_commands` | `true` | "new line", "new paragraph", spoken dots in web and email addresses and file names, and the spoken end marks below. |
| `end_marks` | `["full stop", "question mark"]` | Spoken phrases always honoured at the end of a line (known: `full stop`, `period`, `comma`, `question mark`, `exclamation mark`). Unlisted `period`/`comma` only count after a comma/full stop. |
| `auto_capitalise` | `true` | Capitalise the first letter. |
| `append_space` | `true` | One trailing space (not after a newline). |
| `[text.replacements]` | `"Clawed Code" = "Claude Code"`, … | Case-insensitive whole-word replacements: the way to teach VoiceTo names. |

### `[cleanup]`

| Key | Default | Meaning |
|---|---|---|
| `enabled` | `true` | AI tidy-up of each dictation of four or more words by a local model (see "AI tidy-up" below). Settings > Engine > "Tidy the text with a local AI model". |

### `[output]`

| Key | Default | Meaning |
|---|---|---|
| `output_mode` | `"paste"` | `"paste"`: clipboard + shortcut (see `keep_on_clipboard`). `"type"`: SendInput Unicode typing (newline = Enter). |
| `keep_on_clipboard` | `true` | Paste mode: the transcript stays on the clipboard and in the Win+V history (once clipboard history is on in Windows), never synced to other devices, so a dictation that missed the text box is one Ctrl+V away. `false`: the previous clipboard text is restored and transcripts stay out of the history. |
| `paste_shortcut` | `"ctrl+v"` | Use `"ctrl+shift+v"` for terminals. |
| `paste_restore_ms` | `400` | Pause after the paste so the app takes it before an Enter follows; with `keep_on_clipboard = false` the previous clipboard text is restored after it. |
| `send_delay_ms` | `150` | Delay between inserting the text and pressing Enter. |
| `restore_focus` | `true` | Text goes to the window focused at key-down; if another window took the foreground meanwhile it is brought back first, otherwise the transcript stays on the clipboard. |

### `[ui]` and `[privacy]`

| Key | Default | Meaning |
|---|---|---|
| `overlay` | `true` | The badge at the bottom of the screen that expands into the status pill. |
| `sounds` | `true` | Start / stop ticks. |
| `offline` | `false` | `true` forbids all network access even if a model is missing. |
| `save_audio_debug` | `false` | Write each clip to `%LOCALAPPDATA%\VoiceTo\debug\*.wav`. |
| `log_transcripts` | `false` | Write transcripts to the log. |

## Engine

VoiceTo runs NVIDIA Parakeet TDT 0.6B v3 (via onnx-asr) on the CPU. Whisper was tried as the
fallback during v1 and dropped: Parakeet was faster and accurate enough on the test machine
(AMD Ryzen 9 270, 8 cores, CPU only; a 16.9 s clean clip):

| precision | per utterance | word error rate |
|---|---|---|
| fp32 (default) | ~1.1 s for 17 s of audio, **scales with length** (a 5 s sentence ≈ 0.3–0.4 s) | 4.5 % (only name spellings) |
| int8 (`parakeet_quantization = "int8"`) | ~0.6 s | 9.1 % |

Names it mis-hears are fixed with `replacements` (Settings > Text). Run `--benchmark` on your
own recording to compare the two precisions. The model lives in the standard Hugging Face
cache `%USERPROFILE%\.cache\huggingface\hub`.

## AI tidy-up

Parakeet already writes punctuation and capitals. With `[cleanup] enabled = true` (the default)
a second, small language model, Qwen2.5 1.5B Instruct (Apache-2.0, run by llama.cpp on the CPU,
nothing leaves the PC), then rewrites each dictation of four or more words as clean written
text:

- listed items on their own lines, numbered when you say "first, second, third";
- a greeting ("Hi Maeve,") and a sign-off ("Cheers, Alex") on their own lines;
- stutters and self-corrections removed ("Tuesday, no wait, Wednesday" becomes "Wednesday");
- numbers and money as digits ("twenty five thousand four hundred pounds" becomes "£25,400").

It never answers or acts on what you say: a dictated question or reminder is written down as
said. As a safeguard, its version is discarded and your words are typed as heard whenever it
adds words or drops what you said (the log notes "kept as heard" with counts only). It adds
about 0.5–2 s per dictation on the test machine. Formatted text can contain line breaks:
they paste as line breaks, but with `output_mode = "type"` each one is an Enter key press,
which sends the message in chat apps. Turn it off in Settings > Engine.

## Privacy guarantees

- **No network** except the first-run model downloads (Parakeet and the tidy-up model) from huggingface.co (the files
  themselves come from `*.hf.co` / `*.xethub.hf.co` CDN hosts). Once the model is on disk
  VoiceTo starts with `HF_HUB_OFFLINE=1`, loads it from its local snapshot folder and never
  contacts the Hub again; `offline = true` forces that even when a
  model is missing. The Hugging Face client's telemetry and implicit token use are disabled
  (`HF_HUB_DISABLE_TELEMETRY=1`, `HF_HUB_DISABLE_IMPLICIT_TOKEN=1`), and onnxruntime's
  Windows ETW telemetry is turned off (`disable_telemetry_events()`).
- **Audio lives only in RAM** and is discarded after transcription. Only `save_audio_debug =
  true` writes WAVs, to `%LOCALAPPDATA%\VoiceTo\debug` (they are never deleted automatically;
  remove them yourself when done).
- **Transcripts are never logged** unless `log_transcripts = true`. The log
  (`%LOCALAPPDATA%\VoiceTo\voiceto.log`, rotating 1 MB x 3) contains timings and errors only.
- **The last two transcripts are kept in RAM** for the tray's **Copy recent transcript**. They
  are never written to disk and are gone when VoiceTo quits; copying one from the menu does
  not add it to the Win+V history again.
- **No telemetry, crash reporting or auto-update.** Dependencies are pinned in `pyproject.toml`.
- **Clipboard:** in `paste` mode the transcript is placed on the clipboard for the paste
  shortcut. By default (`keep_on_clipboard = true`) it stays there and enters the Win+V
  clipboard history if you have turned that on in Windows, so Ctrl+V or Win+V bring it back.
  That history stays on this PC (Windows clears it at every restart, except items you pin), and
  the entry is marked `CanUploadToCloudClipboard = 0` so it is never synced to your other
  devices; a clipboard manager you install yourself can see it, as it sees anything you copy.
  With `keep_on_clipboard = false` the previous text is restored ~400 ms later and the entry
  is written with the `CanIncludeInClipboardHistory = 0`, `CanUploadToCloudClipboard = 0` and
  `ExcludeClipboardContentFromMonitorProcessing` formats, so it does not appear in the Win+V
  history, is not synced and is ignored by well-behaved clipboard managers; a non-text
  clipboard (e.g. an image) is then left holding the transcript rather than being overwritten
  with garbage. `output_mode = "type"` never touches the clipboard at all.
- `--keytest` prints the code of every key pressed while it runs (15 s); do not type passwords
  during that time.

## Known limitations

- Windows silently removes a low-level keyboard hook whose callback stalls for longer than
  `LowLevelHooksTimeout`. VoiceTo keeps the hook callback tiny, but if it ever happens the
  symptom is that Caps Lock starts toggling again; restart VoiceTo. There is no automatic
  hook re-install in v1.
- Only sessions on the default output device are muted; an app routed to another output
  device (e.g. headphones set per-app) keeps playing.
- With `keep_on_clipboard = false`, a non-text clipboard (image, files) is not restored after a
  paste (see above).

## Troubleshooting

**"microphone: no input device" / nothing recorded.** Check Windows Settings > Sound > Input,
then `--list-devices`. Set `input_device` to a substring of the right name (MME entries work
best) or its index, then Reload config. The pill's dots grow into bars while you speak; if they stay
dots the wrong device is selected. `save_audio_debug = true` writes the clips so you can listen
to what VoiceTo heard.

**Nothing is pasted in a terminal.** Windows Terminal, VS Code's terminal and most consoles
need `paste_shortcut = "ctrl+shift+v"`. Some apps block pasting entirely: use
`output_mode = "type"`.

**Text appears but the first word is missing.** Increase `preroll_ms` (e.g. 500).

**"period" / "comma" at the end of a sentence is typed as a word.** By default only "full
stop" and "question mark" are always converted (the other two are common nouns). Say "…ready,
period" with a pause, or add `"period"` / `"comma"` to `end_marks`.

**No start/stop ticks.** Check `sounds = true`; the WAVs live in `%LOCALAPPDATA%\VoiceTo\sounds`
and the log reports `could not play sound` if winsound fails.

**"Nothing heard · …" although I spoke.** The notice names the microphone VoiceTo listened to
(so does the tray menu): if it is the wrong one, change the Windows default or pick one in
Settings > Audio. If it is the right one, it is quiet: raise its input level in Windows, or
lower `silence_rms` / `silence_peak` (the ambient level of a typical laptop mic is about 0.0035 RMS).

**"No signal from …".** That microphone delivered pure silence, for example a headset that is
switched off (its USB dongle stays the Windows default) or a muted microphone. Switch it on,
or make another microphone the Windows default.

**Hallucinated "Thank you." / "you" on silence.** Those are dropped automatically on near-silent
clips; if they still appear raise `silence_rms` a little.

**"Focus changed – text left on the clipboard".** Another window (a toast, a dialog) took the
foreground during the dictation and could not be pushed back. The transcript is on the
clipboard: click into your app and press Ctrl+V. Set `restore_focus = false` to always paste
into whatever is focused at paste time instead.

**The text never appeared (the cursor was not in a text box).** Most apps silently ignore a
paste when there is nothing to type into. Click into the text box and press Ctrl+V: the last
dictation is still on the clipboard. Win+V lists earlier ones (turn clipboard history on once:
press Win+V and choose **Turn on**). Tray > **Copy recent transcript** also has the last two.

**Too slow.** Set the precision to int8 (`parakeet_quantization = "int8"`, about twice as fast
with more mistakes) and check `cpu_threads` (0 = physical cores). Watch the log: it prints the
transcription time of every clip.

**Caps Lock toggles / the key reaches the app.** The low-level hook was not installed; the log
says `keyboard hook failed`. Another hook-based tool (remappers, some games) may interfere.
If the Caps Lock state flips during a dictation the log says `Caps Lock state flipped` and a
restore tap is sent automatically.

**The record key suddenly does nothing.** VoiceTo is probably paused (Ctrl+Alt+V, or "Enabled"
in the tray menu): the badge says so when you press the key, and the log has a
`VoiceTo paused (hotkey)` or `(tray menu)` line. Press Ctrl+Alt+V to resume.

**A macro-keypad key does nothing.** Run `--keytest`, press the key and bind the printed
`"vk:0x.."` or `"scancode:.."` value.

**Music is not muted.** Only apps with an active audio session on the default output device are
muted. Apps you muted yourself stay muted on purpose. `music_mode = "pause"` needs the `[pause]`
extra.

**Model download fails / Hub unreachable.** Run `install.ps1` once with internet access. If
`offline = true` is set VoiceTo refuses to download; set it to `false` for the first run.

**Two tray icons / "already running".** VoiceTo is single-instance; quit the old one from the
tray.

## Development

```powershell
.\.venv\Scripts\python.exe -m pytest        # pure logic, runs anywhere (also Linux)
.\.venv\Scripts\ruff.exe check .
.\.venv\Scripts\python.exe -m compileall voiceto
```

Layout: `voiceto/` (package: `app.py` state machine, `hotkeys.py` + `win32.py` keyboard hook,
SendInput and clipboard, `audio.py`, `engines/`, `mute.py`, `output.py`, `textproc.py`, `ui/`,
`cli.py`), `tests/`, `config.default.toml`, `install.ps1`, `run.bat`, `run_debug.bat`. The
Windows-only pieces (ctypes user32/kernel32, pycaw/comtypes, pystray, tkinter, winsound,
sounddevice) are imported lazily so the pure-logic modules and the test-suite run on Linux
(the Settings window's form logic and TOML writer are tested, and the overlay's frames are
rendered and checked as images; the windows themselves are on the local checklist). The
logo (two blue arcs travelling into a text caret, on a dark disc) is original to this project:
`scripts/make_icon.py` in this repository draws it and writes the icon assets.
The `keyboard` library is deliberately not used: it did not see any events on the test machine
under Python 3.12.
