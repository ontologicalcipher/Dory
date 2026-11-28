# Dory AI — Termux-connected Android app

This project replaces the Horus-based prototype with a small Android APK shell:
- Dory AI chat UI
- Termux command console in the app
- Dory source/model file editor
- Train and reload buttons for Dory's custom checkpoint

No Llama, no Claude/Anthropic API, no Horus terminal engine, and no NDK build step.

## Architecture

- The APK is a native Kotlin app.
- Terminal commands are sent to the installed Termux app through Termux's `RUN_COMMAND` intent.
- Dory's existing custom byte-level Transformer (`dory_model.py` + `checkpoints/dory.pt`) runs in Python inside Termux.
- The APK calls the local backend at `http://127.0.0.1:8765`.
- The app can edit `dory_app_server.py`, `dory_model.py`, training data and other files in `~/dory-ai/research/Dory`.

The terminal console submits commands and displays the result; for a fully interactive shell/PTY, use the **OPEN REAL TERMUX SHELL** button. Termux remains installed as the execution provider.

## Required Termux setup

Install/update packages:
```bash
pkg update -y
pkg install python git gradle -y
```

The Android app requires a compatible Termux app installed from the same trusted source (F-Droid or official GitHub release). `RUN_COMMAND` is built into Termux; Termux:API companion is not required for this bridge.

Enable external commands in Termux:
```bash
mkdir -p ~/.termux
grep -q '^allow-external-apps=true$' ~/.termux/termux.properties 2>/dev/null || echo 'allow-external-apps=true' >> ~/.termux/termux.properties
termux-reload-settings
```

After installing Dory AI APK, open Android Settings:
**Apps → Dory AI → Permissions → Additional permissions → Run commands in Termux environment** and grant it.

Termux must allow external apps to run commands. This is powerful: the terminal tab can run shell commands in your Termux account. Only run commands you intend to execute.

## Install Dory backend

Copy `termux/dory_app_server.py` to:
`~/dory-ai/research/Dory/dory_app_server.py`

It expects the existing:
- `dory_model.py`
- `checkpoints/dory.pt`

Install Flask in Termux:
```bash
pip install flask
```

Confirm PyTorch is available:
```bash
python -c 'import torch; print(torch.__version__)'
```

If that import fails, the AI backend cannot load the current `.pt` checkpoint yet. The APK terminal and file editor still work; the custom model needs a compatible PyTorch runtime or an exported inference format.

Start the backend manually once:
```bash
cd ~/dory-ai/research/Dory
python dory_app_server.py
```
Keep it running in a Termux session. Or use the APK's **START AI** button, which launches it in the background.

## Build debug APK locally in Termux

This is a pure Kotlin/Android SDK app and does not compile Horus or an NDK PTY helper.

```bash
cd ~/DoryTermuxApp
gradle --no-daemon assembleDebug
```

APK output:
`app/build/outputs/apk/debug/app-debug.apk`

Install:
```bash
termux-open app/build/outputs/apk/debug/app-debug.apk
```

If Gradle cannot find SDK, set the SDK path used on this device (the previous setup used `~/android-sdk`):
```bash
echo 'sdk.dir=/data/data/com.termux/files/home/android-sdk' > local.properties
```

## AI limitations

Dory's current model is a small byte-level Transformer with a 128-token context. The app connects to that exact checkpoint; it does not magically make the model instruction-tuned or more capable. Training updates `checkpoints/dory.pt`; use **RELOAD** after training.
