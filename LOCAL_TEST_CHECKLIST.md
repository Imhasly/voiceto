# VoiceTo – local test checklist (Windows 11)

Everything below needs a real Windows PC: the keyboard hook, WASAPI sessions, clipboard, tray
and overlay are beyond the automated tests. Work through the list in order; tick each item and note
anything odd in the log (`%LOCALAPPDATA%\VoiceTo\voiceto.log`, or the tray menu "Open log").

Prerequisites: `powershell -ExecutionPolicy Bypass -File .\install.ps1` has run, Spotify and Chrome are installed, a microphone works in
Windows Settings > Sound.

## A. Install and start

1. `powershell -ExecutionPolicy Bypass -File .\install.ps1` completes with exit code 0. Its
   model step prints `parakeet (fp32): ok`, `parakeet (int8): ok` and
   `clean-up (Qwen2.5 1.5B): ok`, and the run ends with the `Done. Start VoiceTo with run.bat`
   line and the `Config:` line.
2. `.\run_debug.bat` starts with a console. The log shows `keyboard hook installed:
   transcribe=vk:0x14, transcribe_and_send=vk:0x7D, send=vk:0x7C, toggle_enabled=vk:0x56`,
   `input device: <your microphone's name> (MME)` and `huggingface offline mode: on`.
3. First run only: `%APPDATA%\VoiceTo\config.toml` is created and the "VoiceTo settings" window
   opens (not Notepad), with the VoiceTo icon in its title bar. Cancel closes it.
4. Tray icon appears dim ("VoiceTo – loading model…"), the small VoiceTo badge at the bottom
   centre expands into a pill saying "Loading parakeet…" ("Downloading parakeet…" if the
   model is not on disk yet), then the icon turns grey, the pill says "Ready: parakeet" for
   about 1.5 s and shrinks back to the dimmed badge. The start/stop ticks
   play on every dictation and the log never contains `could not play sound`.
5. `.\run.bat` (second instance) exits immediately; the log says `another VoiceTo instance is
   running`. Close the debug console with Ctrl+C: the log ends with `VoiceTo stopped`, the tray
   icon disappears and Caps Lock works normally again.

## B. Story 1 – dictation into each app

6. Notepad: hold **Caps Lock**, say "This is a test of dictation", release. Within about 1–3 s
   the text `This is a test of dictation ` appears (capital T, trailing space). The tray icon showed an orange-red dot while held and an amber one
   while transcribing; the badge expanded to "Listening…" with its bars moving as you spoke,
   then "Transcribing…", then shrank back to the badge.
7. Repeat in Claude desktop, WhatsApp Desktop (message box), Gmail compose in Chrome, Word.
   Text lands at the caret in every one. Dictate a second sentence straight after the first:
   the space separates them and the second one is capitalised.
8. Dictate "hello there new line how are you question mark": Notepad shows two lines and the
   second ends with `?`. Dictate "over a long period" and "the report is ready, period":
   the first keeps the word "period", the second ends with a full stop (see `end_marks`).
9. Dictate "um, so, uh, the report is, erm, ready": the fillers are gone and commas are tidy.
10. Dictate the names "Maeve, Anna, Ben, Hartwell, Harbour, Acme". Note which spellings are
    wrong and add `replacements` for them (Settings > Text); dictate again: fixed.

## C. Caps Lock never toggles

11. Before starting VoiceTo note the Caps Lock state (type a letter). Start VoiceTo. Hold Caps
    Lock for 2 s and release: type a letter – still the same case. Tap Caps Lock quickly
    (< 250 ms): nothing is typed, no sound apart from the start tick, case unchanged.
12. While holding Caps Lock, type a few letters in Notepad: they appear in the original case
    and Notepad never receives the Caps Lock key (no toggle after release either).
13. Run `.\.venv\Scripts\python.exe -c "import ctypes;print(ctypes.windll.user32.GetKeyState(0x14)&1)"`
    before and after a dictation: same value. The log never shows `Caps Lock state flipped`.
    (If it does, the belt-and-braces restore tap fired – report it.)

## C2. Hands-free lock (double tap)

14. In Notepad tap Caps Lock twice quickly (within 400 ms), then speak for 10 s with both
   hands off the keyboard: the "locked" double tone plays on the second tap, the pill says
   "Listening (locked)…" with the bars moving, the tray icon has its orange-red dot, Spotify
   stays muted.
15. Tap Caps Lock once: the stop tick plays, "Transcribing…", the whole dictation (including
   the words spoken right after the first tap) is pasted into Notepad; music returns.
16. Tap Caps Lock once and wait: nothing happens (no text, no stop tick, music back after
   ~0.4 s, log says `recording cancelled: single tap`), exactly like an accidental tap.
   Then double-tap F14 in WhatsApp, speak, tap F14: the message is sent.
16a. Double-tap Caps Lock, then change Precision in Settings and Save while locked: the pill keeps
   saying "Listening (locked)…" and the tray keeps its recording dot (not "Loading…"); tap Caps Lock: the
   text is typed once the new engine is ready. Double-tap Caps Lock, hold F14 down, tap Caps
   Lock while F14 is held, then release F14: the text is typed and Enter is pressed once;
   nothing else starts recording.

## D. Story 2 – music is muted and restored

17. Play Spotify. Hold Caps Lock: Spotify goes silent before you start speaking. Release:
    Spotify is audible again, within the same second (restore_audio = "on_release").
18. In Volume Mixer mute Chrome yourself, play a YouTube video in Chrome and Spotify. Hold
    Caps Lock: Spotify silent. Release: Spotify back, Chrome still muted by you (VoiceTo
    never touched it). Unmute Chrome.
19. YouTube in Chrome playing (not muted): hold → silent, release → audible.
20. Set `restore_audio = "after_typing"`, tray > Reload config: Spotify stays silent until the
    text has been pasted, then returns. Dictate twice quickly: it only returns after the second
    text is typed. Set it back and reload.
21. Set `music_mode = "none"` + reload: music keeps playing while you dictate. Restore "mute".
22. (Optional, needs `pip install -e .[pause]`) `music_mode = "pause"`: Spotify pauses on
    key-down and resumes on release.
23. The start/stop ticks are audible even while Spotify is muted (they come from our process).

## E. Story 3 – the Enter key (F13)

24. Focus a WhatsApp chat with a draft message. From a second terminal send a synthetic F13:
    `.\.venv\Scripts\python.exe -c "import ctypes,time;u=ctypes.windll.user32;u.keybd_event(0x7C,0,0,0);time.sleep(0.05);u.keybd_event(0x7C,0,2,0)"`
    (or `python -c "import keyboard; keyboard.send('f13')"` if the `keyboard` package is
    installed in another environment). The draft is sent. The log shows nothing unusual.
25. With a macro keypad connected: run `.\.venv\Scripts\python.exe -m voiceto --keytest`
    (VoiceTo itself stopped; it prints every key code, so do not type passwords meanwhile) and
    press both keypad buttons: note the `vk`/`scan` values. If they are not F13/F14, put
    `"vk:0x.."` or `"scancode:.."` into `config.toml`.

## F. Story 4 – transcribe and send (F14)

26. Hold F14 (or the keypad button bound to `transcribe_and_send`) in a WhatsApp chat, say a
    sentence, release: the text appears and ~150 ms later the message is sent.
27. Release Caps Lock after a sentence and press F13 immediately, before the text has
    appeared: the text is pasted first and Enter follows it (Enter is queued behind the
    transcription, never ahead of it).

## F2. Focus follows the key-down window

28. Start a long dictation in Notepad and, while holding Caps Lock, make another window take
    the foreground (e.g. a Teams/WhatsApp notification, or Alt+Tab to Chrome). Release: the
    text lands in Notepad (the log says `restored the original one`), not in the other window.
29. Same, but close Notepad while holding the key: the pill shows "Focus changed – text left
    on the clipboard", nothing is typed anywhere, and Ctrl+V in another app pastes the
    transcript.
30. With music playing in Spotify, hold Caps Lock for 3 s without speaking, release: "Nothing
    heard · …" (the 300 ms of music captured in the pre-roll before the mute is not counted)
    and no stray word such as "Just" is typed.

## G. Story 5 – offline

31. Turn Wi-Fi off. Start VoiceTo (`run_debug.bat`): the log shows `huggingface offline mode:
    on`, the engine loads, dictation works in Notepad. Change Precision to int8 in Settings
    and Save, then back to fp32: both loads succeed without errors. Turn Wi-Fi on again.
32. (Optional) With Resource Monitor > Network open during a dictation session: python.exe /
    pythonw.exe makes no connections.

## H. Story 6 – silence and hallucinations

33. Hold Caps Lock for 2 s without speaking, release: the pill shows "Nothing heard ·" and the
    microphone's name (a long name ends in "…") for about 2.5 s, nothing is typed, the log
    shows `clip discarded as silent`. It never says "No signal" while the microphone is live.
33a. No signal: with a headset whose USB dongle is the Windows default microphone, switch the
    headset off (the dongle stays the default). Hold Caps Lock for 2 s while speaking,
    release: the pill shows "No signal from" and the microphone's name for about 3.5 s,
    nothing is typed, the log shows `clip discarded as silent (… rms 0.0000, peak 0.000)`.
    Switch the headset on again and dictate: the text is typed.
34. Same with Spotify playing (it is muted while held): still nothing typed.
35. Hold for 1 s and breathe/rustle slightly (room noise above the threshold): either nothing is
    typed or an empty result is reported – no "Thank you." / "you" text appears.
36. Hold Caps Lock for only 0.1 s: nothing happens (min_hold_ms).
37. Hold Caps Lock for 4 s, stay silent for 3 s, then say just "Thank you": the words ARE
    typed (a short reply inside a long hold is not mistaken for a hallucination).

## I. Overlay never steals focus

38. Type continuously in Notepad while holding Caps Lock with the other hand and releasing:
    the caret never leaves Notepad, typed characters keep landing there, the small dimmed
    VoiceTo badge sits at the bottom centre just above the taskbar, grows outwards into the pill
    as you hold the key (three orange dots beside the mark grow into bars as you speak, then turn
    amber for "Transcribing…"), and shrinks back when idle. Clicking next to the badge lands in
    whatever is behind it (the transparent part of the overlay is click-through).
38a. Level bars: hold Caps Lock and say nothing: the three orange marks beside the logo are
    small round dots (room noise may stretch them by a pixel or two). Speak quietly: they grow
    into short lines, about a third of the way; speak normally: the middle one reaches most of
    the pill's height, the lines rise and fall with your voice and drop back to dots in every
    pause. Then, as in 33a, switch the headset off while its dongle stays the default
    microphone: the dots stay perfectly still however loudly you speak.
39. The badge/pill is not listed in Alt+Tab and has no taskbar button; only the pill is
    painted (no rectangle around it), its edges and the text are smooth, not pixelated, at
    the display's scaling (check at 100 % and at 125/150 % in Settings > Display: the badge
    keeps the same apparent size and stays sharp). If the badge never appears, the log says
    `overlay disabled: UpdateLayeredWindow failed`: report it.
40. Set `overlay = false` + reload: the badge disappears, everything else works; set it back
    + reload: the badge is back without a restart. The tray icon is the VoiceTo logo (blue
    arcs and a caret on a dark disc) with an orange-red dot while recording and an amber dot
    while transcribing, the caret still whole beside the dot; the Settings window title bar
    and the desktop shortcut show the same logo.

40a. Badge stays on top: after hours of use (docking, maximised windows) the badge is still
    visible above a maximised window. When Windows had dropped it, the log shows
    `overlay was below an ordinary window; put back on top` (INFO) within a second.

## J. Tray menu

41. "Enabled" unticked: icon dim, Caps Lock does nothing (no sound), music untouched. Ticked
    again: works. The same via Ctrl+Alt+V (pill shows "VoiceTo paused" / "resumed").
41a. While paused, press Caps Lock: pill "VoiceTo is paused – Ctrl+Alt+V resumes" for about
    2.5 s, nothing recorded or typed, Caps Lock stays off. The log has `VoiceTo paused (hotkey)`
    (or `(tray menu)`), `transcribe key ignored: VoiceTo is paused` and `VoiceTo resumed (…)`.
42. Settings > Engine > Precision = int8, Save: pill "Loading parakeet…", icon dim, Caps Lock
    gives the single low "busy" tone (not the "locked" double tone) until "Ready: parakeet".
    Back to fp32, Save: loads again. Start a dictation and, while holding Caps Lock, Save a
    precision change: releasing the key still stops the recording and the text is typed once
    the engine is ready.
43. "Open config file" opens Notepad on config.toml; "Open log" opens the log.
44. Edit config.toml (e.g. add `"test word" = "TESTWORD"` under `[text.replacements]`),
    "Reload config", dictate "test word": TESTWORD is typed. A deliberate typo in config.toml +
    reload shows `Error: config: unknown key ...` in the pill and the old config stays active.
45. "Quit": tray icon disappears, hook removed (Caps Lock toggles again), nothing left muted.
45a. Copy recent transcript: right after a start the submenu shows "None since VoiceTo
    started" (greyed). Dictate two sentences into Notepad, then click the empty desktop (no
    text box) and dictate a third: nothing appears anywhere. The submenu lists the third on
    top and the second below it (the first is gone), each as a quoted line. Click the top one:
    the pill says "Copied – press Ctrl+V to paste"; click into Notepad, Ctrl+V pastes it.
    Win+V does not list it.
45b. Microphone line: under "Enabled" the menu has a greyed "Microphone: …" line with the
    whole name of the microphone in use, as Windows Settings > Sound shows it (for example
    "Microphone: Headset Microphone (Jabra Link 390)", not cut after "Link "). Clicking it does
    nothing. Make another microphone the Windows default (Settings > Sound, or plug in a
    headset): within about 2 s the pill says "Microphone: …" and the menu line names the new
    one. Pick a microphone in Settings > Audio and Save: the line names that one; back to
    "Windows default" and Save: the default again.

## K. Queueing, limits, modes

46. Dictate sentence A, and while the pill still says "Transcribing…", hold again and dictate
    sentence B. Both appear, A before B, each followed by a space.
47. Set `max_record_s = 5` + reload. Hold Caps Lock for 8 s while talking: at 5 s the warning
    double-beep sounds, recording stops and the text is typed. Restore 600.
47a. Long readout: lock a recording (double tap) and read a page aloud for 3+ minutes, tap to
    stop. All of it is typed, nothing missing from the middle; the log shows
    `… cut at pauses into N pieces` and the transcription takes about 4 s per minute spoken.
48. Set `mode = "toggle"` + reload: tap starts (pill "Listening…"), tap again stops and types.
    Restore "hold".
49. Set `paste_shortcut = "ctrl+shift+v"` + reload, dictate into Windows Terminal (PowerShell):
    the text is pasted. Restore "ctrl+v".
50. Set `output_mode = "type"` + reload: dictate into Notepad – characters are typed one by one
    (Unicode input); "new line" produces an Enter. Restore "paste".

## L. Clipboard

51. Default (`keep_on_clipboard = true`): copy the text "KEEP ME" in Notepad, click the empty
    desktop (no text box) and dictate a sentence: nothing appears. Click into Notepad, Ctrl+V:
    the sentence is pasted. Set `keep_on_clipboard = false` + reload (Settings > Output >
    Clipboard), copy "KEEP ME", dictate into Notepad, then Ctrl+V: "KEEP ME" is pasted
    (clipboard restored after ~400 ms). Restore true.
52. With `keep_on_clipboard = false`: copy an image (Snipping Tool), dictate: the transcript is
    pasted and the clipboard now holds the transcript text (non-text clipboards are
    deliberately not restored – documented).
53. With clipboard history enabled (Settings > System > Clipboard), dictate two sentences and
    press Win+V: both are listed, newest on top, below them what you copied before. With
    `keep_on_clipboard = false` a dictation is NOT listed (`CanIncludeInClipboardHistory = 0`).
    Either way the clipboard entry carries `CanUploadToCloudClipboard = 0` (never synced).

## M. Errors and logging

54. Disable the microphone in Windows Settings and start VoiceTo: the pill shows
    `Error: microphone: ...`, the tray still appears, Quit works. Re-enable the mic, edit
    config (no change needed) and "Reload config": the log shows the input device opened and
    dictation works again.
55. `voiceto.log` contains no dictated text. Set `log_transcripts = true` + reload: transcripts
    appear as `transcript: '...'`. Set it back.
56. `save_audio_debug = true` + reload: a `clip-*.wav` appears in `%LOCALAPPDATA%\VoiceTo\debug`
    after a dictation and it plays back correctly. Set it back and delete the WAVs.

## N. Benchmark

57. Record a 15–20 s WAV (e.g. `save_audio_debug` or Voice Recorder exported as WAV) and run
    `.\.venv\Scripts\python.exe -m voiceto --benchmark clip.wav`. Paste the table here:

    | engine | load s | transcribe s | RTF | notes |
    |---|---|---|---|---|
    | parakeet (fp32) | | | | |
    | parakeet (int8) | | | | |

58. Run it once per precision (`parakeet_quantization = ""` and `"int8"`) and keep the default
    that reads best; record the numbers in README's "Engine" section if they differ.

## O. Startup

59. `powershell -ExecutionPolicy Bypass -File .\install.ps1 -Startup`, sign out and in: VoiceTo's tray icon is present within a minute
    and dictation works. Remove the shortcut from `shell:startup` if not wanted.

## P. Settings window

60. Tray > "Settings…" (also a double-click on the tray icon): the "VoiceTo settings" window
    opens with the VoiceTo icon in its title bar, seven tabs (Hotkeys, Audio, Engine, Music,
    Text, Output, Privacy & UI), every control with its explanation beside it, and the current
    values (Transcribe shows "Caps Lock", Send "F13", the microphone and the replacements
    table filled in). The focused app behind it is not disturbed; the overlay
    pill still works while the window is open. Opening it a second time just raises it.
61. Hotkeys tab: click "Press a key…" next to Send (button says "Waiting…"), press F15: the
    label reads "F15" and nothing else happens (no Enter in any app). Click "Press a key…"
    next to Transcribe and press Caps Lock: label "Caps Lock", Caps Lock did not toggle and no
    recording started. Click "Press a key…" and press Ctrl+Alt+K: "Ctrl + Alt + K". Click it
    once more and click again to cancel: button text returns to "Press a key…" and the next
    key press is handled normally. From a second Python run `keyboard.send('f13')` while
    "Waiting…": the label reads "F13" (an injected key is captured too). With a macro
    keypad: press one of its buttons: an unnamed key shows as `vk:0x..`. Clear next to
    Transcribe & send: "(none)". Cancel: nothing changed (check config.toml).
62. Text tab: add a replacement `test word` → `TESTWORD` (Add) and change `Groc` →
    `Grok!` (select, edit, Update). Save: the window closes, the pill says "Config
    reloaded", config.toml now contains both in its `[text.replacements]` table (and no
    longer any `vocabulary` or Whisper keys). Dictate "test word": TESTWORD is
    typed, without a restart. Open Settings again: the entries are there; Remove the
    `test word` row, Save.
63. Validation: set Double-tap window to `abc` and Save: the window stays open, the red text
    at the bottom says `[hotkeys] double_tap_ms: enter a whole number (got 'abc')`, config.toml
    is unchanged. Set it to `0`: `[hotkeys] double_tap_ms must be > 0`. Set Send to the same
    key as Transcribe via "Press a key…": `[hotkeys] send and transcribe both use ...`.
    Fix the values, Save: closes.
64. Audio tab: the microphone list contains each input device as "name (MME)" and
    "name (Windows WASAPI)". Pick a WASAPI entry, Save: the log shows
    `input device: ... (Windows WASAPI)` and dictation works; pick "Windows default" again,
    Save. Engine tab: Precision int8, Save: the pill shows "Loading parakeet…" then
    "Ready: parakeet"; back to fp32, Save.
65. Privacy & UI tab: untick "Show the status badge", Save: no badge, no pill on the next dictation; tick
    again, Save. Start with `run_debug.bat --no-overlay`: Settings still opens from the tray
    (the hidden tk root exists) and the pill never appears even with overlay ticked.
66. Press Esc in the window: it closes (same as Cancel). Quit VoiceTo while the window is
    open: everything shuts down cleanly (no leftover process).

## Q. The one pasted line

67. On a PC with no copy of VoiceTo, paste
    `irm https://raw.githubusercontent.com/Imhasly/voiceto/main/install.ps1 | iex` into
    PowerShell. It prints `fetching VoiceTo`, then the lines of item 1, `Shortcut created:`
    naming the desktop, and ends with `VoiceTo is installed.` and the folder it is in,
    `Productivity Tools Suite\VoiceTo` in the user folder. The **VoiceTo** icon on the
    desktop starts it. Pasted a second time, it prints `have     VoiceTo` and ends the same
    way. Not yet done on a PC without Git or Python, where winget installs them first.
