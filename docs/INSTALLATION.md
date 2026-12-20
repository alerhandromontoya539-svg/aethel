# Installation

## Supported baseline

The validated target is Windows x64 with CPython 3.11.9. The core has no runtime dependencies. The optional extras were installed from binary wheels in a temporary isolated virtualenv and imported successfully after one dependency correction. Exact direct and resolved versions are in `requirements-win-py311.lock`.

## Reproducible Windows setup

Run from a PowerShell prompt in the repository root. This creates a venv outside the OneDrive project directory:

~~~powershell
$Venv = Join-Path $env:LOCALAPPDATA 'Aethel\venv'
py -3.11 -m venv $Venv
$Python = Join-Path $Venv 'Scripts\python.exe'
& $Python -m pip install --only-binary=:all: 'pip==26.2.2' 'setuptools==84.1.0'
& $Python -m pip install --only-binary=:all: -r requirements-win-py311.lock
~~~

This installs OpenCV, Pydantic AI with its Groq adapter, faster-whisper, Piper, OpenTelemetry, and native ONNX/CTranslate2 runtimes. The validation install downloaded roughly 160 MB of wheels and occupied 0.49 GB including the security scanner; installed footprint varies with pip cache. No voice or language model is part of the lock.

To stage a source snapshot without changing the active environment, select a new empty versioned directory whose parent already exists:

~~~powershell
$ReleaseRoot = Join-Path $env:LOCALAPPDATA 'Aethel\releases'
New-Item -ItemType Directory -Force -Path $ReleaseRoot | Out-Null
& .\scripts\stage-update.ps1 -StagingPath (Join-Path $ReleaseRoot 'source-2026-11')
~~~

The script copies and fingerprints source only. It does not create a venv, install packages, run candidate code, or change the active release. Its manifest deliberately records tests and sandbox verification as false. Do not install a candidate on the host: Python virtual environments separate imports and packages, but they do not restrict filesystem, process, network, or device access. Pip build backends and package install hooks can execute code. A separately verified OS sandbox runner must build the release, run tests and `pip check`, and supply provenance and license evidence before a release can be promoted. Qualified releases keep the previous interpreter available for rollback.

When `serve` starts autonomy, metadata-only PyPI and GitHub checks run at most once daily by default. Start with `--disable-public-update-checks` for offline mode. Automatic promotion is unavailable unless the operator explicitly supplies one or more `--auto-promote-license SPDX_ID` values and every source, integrity, license-review, sandbox, test, and non-sensitive-change gate passes. This flag does not authorize sensitive changes.

For the small core only, use `& $Python -m pip install --no-deps -e .` after the pinned build tools are installed. Use `py -3.11 -m unittest discover -s tests -v` with `PYTHONPATH=src` when running tests without an editable install.

## Model provider

- **Offline model provider:** default; no model request is sent. Evolution metadata checks are separate and can be disabled with `--disable-public-update-checks`.
- **Local:** if an OpenAI-compatible server is already running on loopback, use `aethel serve --local-model MODEL --local-url http://127.0.0.1:PORT`. The adapter rejects remote hosts and does not send an authorization header. Aethel does not install or start a local model server.
- **Groq:** `PydanticAIGroqProvider(model_name, api_key)` accepts an explicit credential. There is no CLI credential reader or default environment-key lookup. No key was used in validation.

## Voice models

The `voice-file` command accepts local paths only and does not download weights:

~~~powershell
& $Python -m aethel voice-file .\sample.wav .\reply.wav `
  --asr-model 'C:\path\to\local\faster-whisper-model' `
  --voice-model 'C:\path\to\local\voice.onnx'
~~~

The Piper `.onnx.json` config must be next to the voice file. Pick a Brazilian Portuguese model only after checking the exact voice, speaker presentation, model-card license, and source-data terms. Piper code is GPL-3.0; a voice artifact's license is separate. No female-sounding PT-BR voice has been selected or evaluated in this build.

## Android browser

The static responsive client has a web manifest and can be added to an Android browser's home screen. Loopback is reachable only from the Windows machine. For a phone on the same private Wi-Fi, configure an explicit private LAN IP, a trusted TLS certificate/key, and `--allow-lan`; create a separate API token and revoke it when finished. This has not been tested on Android hardware, and there is no native APK.
