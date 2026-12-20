# RUDRA-AI

[Download the Windows, Android and Linux release candidate](https://github.com/aimasteryedu/Rudra/releases/tag/v1.0.0-rc.6)

| Platform | Getting started |
| --- | --- |
| Windows x64 | Run Rudra-AI-Setup-x64.exe. Setup installs prerequisites and builds the globe. Select Launch on the final page. |
| Android 8+ | Install the signed APK, enter your own HTTPS hub origin and tap Connect. Sign in on the hub page. The app stores the origin locally. |
| Linux VPS | Extract the tarball and run the native Linux setup below. The package includes a systemd unit and environment template. |

The Android app is a WebView client. For workspace ZIP uploads and downloads, use your browser. The release candidate has been checked for APK signature integrity and Windows and Linux server startup. Device testing is pending.

## Windows setup

Use Windows 11 x64 with App Installer (winget) and internet access. Setup checks Python, Git, Node.js, WebView2 and the Freefall core. It installs the app under `%LOCALAPPDATA%\Programs\RudraAI` and creates **RUDRA-AI Desktop** shortcuts. Allow time for the globe build. If installation fails, see `setup.log` in that folder. Close the app before upgrading or uninstalling. Windows Settings → Apps → Installed apps removes the app. User data and shared dependencies are kept.

## Team room

Open Team → Accounts. On Windows, enable local jobs, then use Open sign-in for an installed CLI. Complete authentication in the provider's window. On Linux, use the service account's terminal. Check availability with the provider before running unattended work. A detected executable indicates installation only.

| Worker | Sign-in on the worker host |
| --- | --- |
| Codex | Run `codex login` and choose ChatGPT |
| Claude Code | Run `claude auth login`. For Linux login mode set RUDRA_CLAUDE_LOGIN=1. A configured API key takes precedence. |
| Gemini CLI | Start `gemini` and choose Google sign-in |
| Antigravity CLI | Start `agy` and complete the Google sign-in flow |

Select the default for workspace tasks or override each role. Freefall desktop planning uses the separate Models settings. Desktop app sessions and browser cookies are never imported. Remote hubs require their own sign-in. Account terms and quotas apply.

Create a project or select an imported workspace. Click an agent on the globe to change its profile. Choose the selected agent, coding team or business team in the composer. The conversation shows project runs and handoffs, including the last five successful results as context for the next worker. Projects share the owner account. Dictation uses the browser speech service when available. Voice playback uses the device voice or an optional loopback OpenAI-compatible speech service configured in deploy/.env.example. For Kokoro, start a separate speech server supporting MP3 and configure its URL, voice and model.

### Optional private execution

Shared host is the default. For Linux containers install rootless Podman with cgroup v2 delegation and set RUDRA_AGENT_IMAGE to a trusted local image containing the selected CLI on PATH. The CLI must also be installed on the host. Each isolated run uses a temporary container with the selected CPU and memory limits, a persistent per-role home and the project mounted at /project. Set up CLI authentication in that home or supply a supported API key in the service environment. The container shares the project files. Use the Hub controls to stop jobs. Private containers require separate runtime configuration and have not been verified on a live VPS.

## Workspace editor and run controls

In Hub → Cloud Workspaces, select a project and open Workspace editor. List the files, select an existing UTF-8 text file up to 256 KB and click Open file. Save with Ctrl+S or Cmd+S. Each save checks the version you opened. If another device has saved changes, copy your draft before reopening the file. The editor locks while an agent is running.

Expand a queued or running task and choose Stop stage to interrupt it. Check the files before retrying because edits may already have been made. Pause the recurring schedule separately to prevent future runs.

## Scheduled teams

In Hub → Cloud Workspaces, import a project, choose a team and select Run once, Hourly, Daily or Weekly. Recurring jobs start immediately. Use the schedule list to pause, resume or delete future runs. A busy workspace skips the repeat. A failed stage blocks downstream stages of that run.

Choose Codex or Claude Code for each stage in Cloud Workspaces. Recurring jobs and retries retain the selections. Older runs default to Codex. Changing providers shares the workspace context and recent successful results with the selected provider.

To enable Claude Code, install its CLI for the Linux service account, set RUDRA_CLOUD_WORKER=1, RUDRA_CLAUDE_BIN and ANTHROPIC_API_KEY in the private service environment, then restart the service. Claude runs in bare print mode with file search, read and editing tools. Choose Codex for stages that need shell commands or test execution. Use trusted workspaces and a dedicated service account.

The Linux worker uses separate, sequential CLI invocations in the same project. Coding runs planning, implementation and review. Business runs analysis, preparation of local files and audit. Each stage receives the recent successful workspace results. Codex runs with workspace-write permissions. External delivery, CRM connections and live business transactions require separate integrations. Repeating work requires the configured hub and worker to stay online. Each stage can consume model quota.

## Clone

```sh
git clone https://github.com/aimasteryedu/Rudra.git
cd Rudra
```

For the Android release build on Linux, use JDK 17, Gradle 8.10.2, Android SDK platform 35 and Build Tools 35.0.0. Set ANDROID_HOME, RUDRA_KEYSTORE (a private PKCS12 path) and RUDRA_KEY_PASSWORD in the build environment. Run `gradle -p deploy/android release`. The signed APK is written to `deploy/android/build`.

RUDRA-AI combines the Freefall desktop engine, the Rudra EYE globe, and a shared workspace hub. A Windows or Mac desktop window and the mobile app can connect to the same VPS and show the same workspace queue, project files, and results.

## Shared workspaces

1. Open **Hub → Cloud Workspaces** in any connected client.
2. Import a public GitHub HTTPS URL, upload a project ZIP, or paste a JSON map of relative paths to text contents.
3. Select the workspace and choose **Run on VPS**. The Linux worker runs in that workspace even after the browser closes or the laptop goes offline.
4. Reopen the Hub from another device. Submit the next instruction in the same workspace to continue with the saved files and recent run results. **Download workspace ZIP** exports your current files.

The import accepts up to 8 MB of compressed data, 32 MB extracted, and 3,000 entries. Export supports up to 32 MB or 3,000 files and skips symlinks and Git metadata. GitHub import makes a working copy and does not push changes. SQLite stores runs on the VPS. Two independent workspaces can run concurrently by default. Set RUDRA_WORKSPACE_SLOTS to 1–8 in the hub environment to adjust capacity. Each workspace runs one stage at a time. In Hub, expand a failed or interrupted task and choose **Retry from this stage** after reviewing partial changes. The retry uses current files and queues the remaining stages while preserving the original attempt. When the worker restarts, an unfinished run is marked interrupted so a user can review its files and start a follow-up without replaying side effects. The hub resumes work from files and run history. A Windows or Mac window and a running desktop application stay on their original host.

## App clients

- **Windows** and **macOS** desktop window: run `python -m pip install -r requirements.txt`, then `python rudra_app.py --hub https://rudra.example.com`. Sign in using your hub access key. On Windows, the local `python rudra_app.py` entry point still provides the existing desktop automation and Rudra EYE installation.
- **iOS and Android**: open the VPS HTTPS URL and use Safari’s **Add to Home Screen** or Chrome’s **Install app**. Sign in with the same access key. The mobile build is a standalone PWA. Native Android and iOS shell source is in `deploy/mobile`.
- **Windows desktop worker**: in the Hub, generate a worker code and run `python rudra_agent_node.py --hub https://rudra.example.com --pair YOUR-CODE`. For desktop automation keep the Windows session and its Freefall brain running. Use **Cloud Workspaces** for projects that must continue when the PC is off.

## Native Linux VPS deployment

- Use a dedicated Linux VPS account (`rudra` in `deploy/rudra-ai.service`). Install Codex CLI on that VPS from the official distribution, and configure your OpenAI credentials or Codex CLI authentication for that service account. Use a host where Codex supports its `workspace-write` sandbox.
- Set up the app under `/opt/rudra-ai` with its Python virtual environment. The shell deployment entry point creates the config template on first use and installs the same systemd app on a configured host. The service persists state in `/var/lib/rudra-ai`.
- Configure `/etc/rudra-ai/rudra.env` with `RUDRA_PUBLIC_URL` (the exact HTTPS origin), `RUDRA_ADMIN_TOKEN` (generate via `python -c 'import secrets; print(secrets.token_urlsafe(32))'`), `RUDRA_CLOUD_WORKER=1`, and optionally `RUDRA_CODEX_BIN` and `OPENAI_API_KEY`. Give the desktop and mobile apps the same URL and owner access key.
- Reverse proxy that domain to `127.0.0.1:8780`. The included Caddyfile reads `RUDRA_DOMAIN` and defaults to the native hub upstream. Hub APIs require authentication and worker pairing tokens are scoped to claiming and reporting desktop jobs.
- Docker Compose is an alternative for the web hub and device queue. Its default image runs without the Codex coding worker. The native service is the target for workspace execution.
- The existing Rudra EYE engine remains a separate build. Keep its `rudra-eye` build tree alongside the app to use the existing local globe integration. A remotely hosted globe can be configured with `RUDRA_EYE_PUBLIC_URL` on the hub.

## FreeLLMAPI Router (AI Model Provider)
RUDRA-AI can use a local/self-hosted **FreeLLMAPI** instance (desktop app on `:31415`, or server on `:3001`) as its planner provider:
- Open **Models → FreeLLMAPI Router**.
- Click **Auto-Connect Local** (reads the local FreeLLMAPI unified key read-only from its own local DB) or paste the unified key from the FreeLLMAPI dashboard and click **Connect & Test**.
- The key is stored in RUDRA-AI's Windows DPAPI vault as `FREELLMAPI_API_KEY`; never written into `config.toml`.
- RUDRA-AI wires `config.toml`:
  ```toml
  [base_urls]
  openai-compatible = "http://127.0.0.1:31415/v1"

  [key_envs]
  openai-compatible = ["FREELLMAPI_API_KEY"]
  ```
- Choose **FreeLLMAPI Auto** (`openai-compatible:auto`) or **FreeLLMAPI Fusion** (`openai-compatible:fusion`), or pick any live model from the **Live Model Catalog → FreeLLMAPI** dropdown, then **Save & Restart**.
- FreeLLMAPI's own provider keys, quotas and fallback chain remain managed in FreeLLMAPI (dashboard/desktop tray).

## Custom Model Providers (OpenAI-Compatible & Anthropic-Compatible)
Use any self-hosted or third-party gateway that speaks the OpenAI Chat Completions API or the Anthropic Messages API:
- Open **Models → Custom Model Providers** and pick a protocol lane:
  - **OpenAI-Compatible** → provider `openai-compatible:<model>`, calls `{base_url}/chat/completions` with `Authorization: Bearer <key>`, discovers models from `{base_url}/models` (vLLM, LM Studio, Ollama, LiteLLM, hosted gateways).
  - **Anthropic-Compatible** → provider `anthropic:<model>`, calls `{base_url}/messages` with `x-api-key` + `anthropic-version: 2023-06-01`, discovers models from `{base_url}/models` (Claude proxies and gateways).
- Fill **Endpoint Base URL** (include `/v1`, e.g. `http://127.0.0.1:8000/v1`; a bare host automatically gets `/v1`), **Model ID**, optional **API Key**, then **Test & Fetch Models** → **Save Profile** or **Save & Activate**. Click a discovered model chip to fill the Model ID.
- Each saved profile gets its own encrypted vault slot (`RUDRA_CUSTOM_<ID>_API_KEY`). Keys are write-only to the UI/API, stored with Windows DPAPI when available (session-only otherwise), and never written into `config.toml` or `custom-providers.json`.
- Activating a profile writes only its vendor wiring into Freefall `config.toml`:
  ```toml
  # OpenAI-Compatible profile
  provider = "openai-compatible:<model>"
  [base_urls]
  openai-compatible = "http://127.0.0.1:8000/v1"
  [key_envs]
  openai-compatible = ["RUDRA_CUSTOM_<ID>_API_KEY"]

  # Anthropic-Compatible profile
  provider = "anthropic:<model>"
  [base_urls]
  anthropic = "https://my-claude-proxy.example/v1"
  [key_envs]
  anthropic = ["RUDRA_CUSTOM_<ID>_API_KEY"]
  ```
- **Restore Official** removes the custom base URL/key env wiring, returns that vendor to Freefall defaults and restores the previously active official provider (if one was set). Custom OpenAI profiles are not overwritten by FreeLLMAPI auto-wiring; activating FreeLLMAPI Auto cleanly switches away and restores official defaults.
- Endpoint URLs must be `https://`, or `http://` only on loopback (`localhost`, `127.0.0.1`, `::1`). For a trusted LAN endpoint over plain HTTP, launch RUDRA-AI with `FREEFALL_ALLOW_CLEARTEXT_BASE_URL=1`. URLs with embedded credentials are rejected.

### Gemini / Google Providers
Use Google's official Gemini API key (`GEMINI_API_KEY` → `gemini:` provider) or add a Google key inside your own FreeLLMAPI instance. RUDRA-AI only calls official provider APIs; it does **not** spoof Antigravity IDE, the Gemini app or AI Studio client identities, and does not bypass provider quotas or account controls.

## Install from a source checkout

Use Python 3.13 or 3.14. For a local Windows workstation, install Git, Node.js 24.15 or a newer 24.x release, and the Microsoft Edge WebView2 Runtime, then run `powershell -ExecutionPolicy Bypass -File deploy/install-windows.ps1` from the checkout. The script installs dependencies, checks the Freefall MSI checksum, builds Rudra EYE and creates a Start Menu shortcut.

On a Debian or Ubuntu VPS, run `sudo bash deploy/install-linux.sh`. On first run it creates the environment file described above. Set the HTTPS origin and access key, then rerun the script. Use Docker Compose if you only need the web hub and device queue.

On macOS, use the desktop client command above with your HTTPS hub. On Android and iOS, the installable web app uses the same hub and access key. See [native mobile build instructions](deploy/mobile/README.md) for hub-specific binaries.

## Optional local neural speech and coding quota recovery

Install Piper in a separate Python environment with `python -m pip install piper-tts==1.9.2`. Download a voice with `python -m piper.download_voices en_US-lessac-medium`. Keep the .onnx and .onnx.json files together. Review the voice license for your use. No model is bundled. Before starting the hub, set RUDRA_PIPER_BIN to the absolute path of the piper executable and RUDRA_PIPER_MODEL to the absolute .onnx path. Restart the hub and select Local neural voice in Team Room. Piper takes precedence over RUDRA_SPEECH_URL. The hub generates one WAV at a time with a 40 second timeout. This is sentence playback, not streaming.

RUDRA_QUOTA_BACKUP is off by default. Set it to one installed, authenticated CLI name (codex, gemini, claude or agy) to allow that provider to access the workspace, task and recent history and use its own account quota. For isolated roles the image also needs that CLI and its credentials. Only Planner, Developer and Reviewer switch after a nonzero exit with a recognized final quota diagnostic such as quota_exceeded. One backup attempt runs in the same workspace with the original machine limits. It receives a request to check partial edits first. External effects cannot be rolled back or deduplicated. Use for local coding only. The new assignment persists for manual retries. No subscription balance is transferred. Login errors, other failures and unrecognized messages require review.

## System orbit

Command Deck opens a live overview of the host's app inventory. Select the orbit to enter Team room. Drag to tilt and rotate, zoom with + and −, pause motion, or expand to fullscreen. Select an agent diamond to edit its profile. Search for an app to locate it and add its name to a task draft. This never launches software or submits a task automatically.

Windows reads Start menu names and installed program entries. Linux uses visible desktop launchers and macOS uses application bundles. A connected phone shows the hub's inventory. Portable and hidden applications may be missing. The authenticated inventory endpoint returns display names, sources and stable IDs, with a five-minute memory cache. Use Scan for a fresh inventory. Anyone with hub access can see these names.
