# Setting up VoiceTo: instructions for an AI agent

You are helping someone install VoiceTo on their own Windows 11 PC. VoiceTo is push-to-talk
dictation that runs entirely on the PC: hold a key, speak, release, and the words appear at
the cursor in whatever app has the keyboard. Work through the sections in order, in
PowerShell. Each step says what you should see. If a step fails twice, stop and tell the
person what happened; do not improvise around it.

VoiceTo runs on its own. It is also one of the Productivity Tools suite. If the person wants
the whole suite, go by https://github.com/Imhasly/productivity-tools (its `AGENTS.md`)
instead of this file.

## 1. Ask the person first

Get a clear yes to each of these before you run anything:

1. **Where it goes.** The default is `Productivity Tools Suite\VoiceTo` in their user folder;
   the rest of the suite goes beside it there if they ever add it. Below, `<suite>` is the
   folder that holds the `VoiceTo` folder. It must be a folder they can write to without
   administrator rights (not `Program Files`), and its path should be short: see section 4.
   Keep the folder name `VoiceTo`.
2. **What will be installed.** Say it plainly:
   - Git and Python 3.12, if missing (installed with winget; Windows may show a prompt that
     only they can approve).
   - VoiceTo's own Python environment, inside its folder (about 250 MB of packages).
   - Its two AI models (about 4.3 GB together, downloaded once from Hugging Face). This is
     the long part: 20 to 60 minutes, depending on the connection. Tell the person what the
     size is for: the two run on their own PC from then on, which is how dictation works
     offline. Name them:
     - **NVIDIA Parakeet TDT 0.6B v3**, about 3.2 GB, from
       `istupakov/parakeet-tdt-0.6b-v3-onnx` (an ONNX conversion of NVIDIA's model): the
       speech recognition. It is fetched in two precisions, an accurate one and a faster one.
     - **Qwen2.5 1.5B Instruct**, about 1.1 GB, from `Qwen/Qwen2.5-1.5B-Instruct-GGUF`: a
       small language model that tidies up what is dictated.
   - A **VoiceTo** icon on their desktop.
3. **A microphone that works in Windows.** VoiceTo uses the default one.

## How long it takes, and how to wait for it

The install downloads about 4.3 GB and loads each model once. It can run for 20 to 60
minutes, far longer than the few minutes after which most agents stop a command. So:

- Start it as a background or long-running command (in Claude Code, a background command),
  and wait for it to end. Do not run it in the foreground with a short time-out.
- If you cannot run a command in the background, start it on its own with its output in a
  log file, then read the log every few minutes until it ends with one of the lines below:

      Start-Process powershell -WindowStyle Hidden -ArgumentList '-ExecutionPolicy Bypass -File "<suite>\VoiceTo\install.ps1" -Desktop' -RedirectStandardOutput "<suite>\voiceto-install.log" -RedirectStandardError "<suite>\voiceto-install.err"

  Started this way, its exit code is not shown to you: go by the last lines of the log.

- It has finished when the command has exited. `install.ps1` ends with
  `Done. Start VoiceTo with run.bat ...` (and a `Config:` line) and exit code 0 when it
  worked, and with exit code 1 and lines saying what failed when it did not (usually
  `VoiceTo is NOT installed: ...`, or `Python 3.12 was not found: ...`).
- Running it again is safe: pip keeps what is installed, and the model download carries on
  from what is already on disk.

The step-by-step route (2b) suits an agent better: its short steps run in the foreground and
you see each result, and only the installer has to run in the background. The one command
(2a) is meant for a person pasting it into PowerShell; if you use it, run it in the
background.

## 2a. Install with one command

    irm https://raw.githubusercontent.com/Imhasly/voiceto/main/install.ps1 | iex

To use a different folder, set it first: `$env:PRODUCTIVITY_TOOLS = "D:\Tools"`. VoiceTo then
goes in `D:\Tools\VoiceTo`.

You should see `fetching VoiceTo`, pip's output, the model step (`parakeet (fp32): ok`,
`parakeet (int8): ok`, `clean-up (Qwen2.5 1.5B): ok`), `Shortcut created:` with the desktop's
folder, the `Done.` line, and finally (followed by VoiceTo's folder):

    VoiceTo is installed.  Open it with the VoiceTo icon on the desktop, then hold Caps Lock and speak.

If it stops with an error before that, or ends with `VoiceTo is not installed yet:`, go to
section 4.

## 2b. Or install step by step

1. Check what is there:

       git --version
       py -3.12 --version

   Install whichever is missing:

       winget install --id Git.Git -e --source winget --accept-source-agreements --accept-package-agreements
       winget install --id Python.Python.3.12 -e --source winget --accept-source-agreements --accept-package-agreements

   A program installed now is not found by a shell that was already open. A person would
   open a new PowerShell window; you load the new PATH into your shell instead (in front of
   each of the next commands, joined with `;`, if your shell does not keep it from one
   command to the next).

       $env:Path = [Environment]::GetEnvironmentVariable("Path", "Machine") + ";" + [Environment]::GetEnvironmentVariable("Path", "User")

2. Fetch VoiceTo (replace `<suite>`):

       New-Item -ItemType Directory -Force "<suite>"
       git clone https://github.com/Imhasly/voiceto.git "<suite>\VoiceTo"

3. Run its installer from that copy, as a background command, and wait for it (see above).
   `-Desktop` puts the **VoiceTo** icon on the desktop.

       powershell -ExecutionPolicy Bypass -File "<suite>\VoiceTo\install.ps1" -Desktop

   It should end with `Done. Start VoiceTo with run.bat ...` and exit code 0.

## 3. Check that it worked

1. The installer ended as above, and its model step printed `parakeet (fp32): ok`,
   `parakeet (int8): ok` and `clean-up (Qwen2.5 1.5B): ok`.
2. Run the tests, from `<suite>\VoiceTo`. Everything should pass.

       & ".venv\Scripts\python.exe" -m pytest -q

3. Ask the person to double-click the **VoiceTo** icon. The first time, its Settings window
   opens. After that it sits in the system tray; holding **Caps Lock** and speaking dictates
   into whatever app has the keyboard. Caps Lock no longer switches capitals while VoiceTo
   runs.

## 4. If it is not installed yet

Read the lines the installer printed. The usual causes:

- **The model download stopped part-way** (for example a dropped connection). Run the
  installer again, as a background command. It carries on from what is already downloaded.
- **`Python 3.12 was not found`.** Install it with the winget line in step 1 of section 2b,
  load the new PATH, and run the installer again.
- **pip stops with `No such file or directory` and a hint about Windows Long Path support.**
  The folder's path is too long for the longest file names in VoiceTo's packages. Use a
  shorter folder; the default is short enough. Do not change the Windows setting unless the
  person asks for that.
- **The pasted line stops with `Git is still not found`.** Windows asked the person to
  approve the install and it was turned down, or the install has not finished. Paste the line
  again.
- **It stops with `is missing and winget is not available to install it`.** winget is
  Windows' own installer (App Installer, from the Microsoft Store). Without it, ask the
  person to install the program it names themselves, Git from git-scm.com or Python 3.12
  from python.org, then run the installer again.
- **`VoiceTo could not be fetched`.** Check the network and that `git` works, then run it
  again.
- **`is there already, but it is not a copy of VoiceTo`.** A folder of that name is in the
  way. Ask the person before you move anything.

## 5. Things to tell the person, and things not to do

- **Microphone:** VoiceTo needs Windows to allow desktop apps to use the microphone
  (Settings, Privacy & security, Microphone). If it shows "Nothing heard", the microphone or
  its level in Windows is the first thing to check.
- **VoiceTo at sign-in:**
  `powershell -ExecutionPolicy Bypass -File "<suite>\VoiceTo\install.ps1" -Startup -NoModels`
  adds it to Startup.
- **Changing the key or anything else:** the tray icon's menu, **Settings...**. The settings
  are kept in `%APPDATA%\VoiceTo`, and the log in `%LOCALAPPDATA%\VoiceTo`.
- **Nothing they say leaves the PC.** The model download is the only time VoiceTo uses the
  network.
- **Nothing here needs administrator rights**, apart from what winget itself asks for. Do not
  run the scripts as administrator.
- **To update later:** `git pull` in `<suite>\VoiceTo`, then ask the person to quit VoiceTo
  from the tray and start it again.
- **To add the rest of the suite later:** go by the suite's `AGENTS.md`. Its installer uses
  the same suite folder and skips the tools that are already there.
- **To remove it:** ask the person to quit VoiceTo from the tray, then delete
  `<suite>\VoiceTo` and its icons (the desktop, and Startup if it was added). Its settings
  are in `%APPDATA%\VoiceTo`, its log in `%LOCALAPPDATA%\VoiceTo`, and the two models in the
  Hugging Face cache: `%USERPROFILE%\.cache\huggingface\hub`, or the folder `HF_HUB_CACHE`
  names, or `hub` inside the folder `HF_HOME` names, if the person has set either. They are
  the folders `models--istupakov--parakeet-tdt-0.6b-v3-onnx` and
  `models--Qwen--Qwen2.5-1.5B-Instruct-GGUF`. That cache can hold other programs' models too,
  and another program may use these same two: ask the person whether they want the space
  back, and if they do, delete only those two folders.

VoiceTo's `README.md` says how to use it; `SPEC.md` is the full description of what it does.
