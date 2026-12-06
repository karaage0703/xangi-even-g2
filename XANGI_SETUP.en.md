# xangi Extension setup

Run the bridge as a xangi Managed Extension for built-in Even AI. Even AI transcribes speech on its own, so you can leave local Whisper uninstalled on the xangi host.

## Set up the Extension

1. On first setup, create the Python environment and configuration file in the repository's `bridge` directory. These commands are for Even AI.

   ```bash
   cd bridge
   uv venv --python 3.12
   cp .env.example .env
   ```

2. In `bridge/.env`, set a private random `EVEN_BRIDGE_TOKEN`. The example configuration starts the bridge on its own. The Managed Extension uses the parent xangi Web URL.
3. Return to the repository root and start the extension:

   ```bash
   xangi extension link ./xangi-extension.json
   xangi extension start xangi-even-g2
   xangi extension status xangi-even-g2
   xangi extension doctor xangi-even-g2
   ```

   Check for `ready: true` in `doctor`. The Even AI-only setup reports `stt.enabled: false`.

The bridge listens on an automatically assigned loopback port. The phone connects to the tailnet HTTPS URL below. If you used the older PM2 setup, stop it after confirming that the new URL works.

## Connect using a short HTTPS URL (recommended)

Connect your iPhone and the computer running xangi to the same Tailscale private network (tailnet). This setup allows access only from devices permitted by that network; it does not publish xangi on the internet. Keep Tailscale on while using G2. The G2 connection also requires your dedicated token.

### Set up the xangi computer

The commands below assume xangi runs locally at `http://127.0.0.1:18888`. If you use another port, replace `18888` throughout.

**If you already open xangi over HTTP from another device, this changes its address to HTTPS.** Update bookmarks, iPhone Shortcuts and integration URLs too. If Tailscale is already configured on this computer, check the migration notes below before running the commands.

```bash
tailscale serve --bg --https=18888 http://127.0.0.1:18888
tailscale serve --bg --https=18888 --set-path=/eveng2 http://127.0.0.1:18888/api/devices/xangi-even-g2
```

### Set up Even AI on your phone

In the Even Realities app **2.5.0 or later**, open **Even AI → Settings → Agent configuration → Custom agent**.

1. Enter `xangi` as the name and use a URL in this format. For Token, use `EVEN_BRIDGE_TOKEN` from `bridge/.env`. If you also set `DEVICE_BRIDGE_TOKEN`, it takes precedence.

   ```text
   https://<your-machine>.<your-tailnet>.ts.net:18888/eveng2/v1/chat/completions
   ```

2. Save it, select **My agents → xangi**, and ask a short question on G2.
3. In xangi Web, open **Extensions → xangi-even-g2 → Open** to select the responding agent. If the agent has a work channel, the conversation starts there.

[Even's Custom Agent Setup Guide](https://support.evenrealities.com/hc/en-us/articles/18505639031055-Custom-Agent-Setup-Guide)

### Connect the dedicated Even Hub app

Voice input in the dedicated app uses bridge-side transcription. To use local Whisper, run `uv sync --frozen` in the repository's `bridge` directory and set `EVEN_EXTENSION_STT_ENABLED=true` in `bridge/.env`. If the extension is running, apply the change with `xangi extension restart xangi-even-g2`.

Use the hostname printed by the commands above. In the companion app, save the following **Bridge URL** and your dedicated token:

```text
https://<your-machine>.<your-tailnet>.ts.net:18888/eveng2
```

Open xangi itself at the same URL without `/eveng2`. Use the hostname, not the `100.x.x.x` IP address, because the HTTPS certificate is issued for that hostname. Confirm that the G2 session list appears. Keep your token private.

If Whisper is already running and you are switching to Even AI only, set `EVEN_EXTENSION_STT_ENABLED=false` and restart the extension. An environment variable of the same name inherited from the parent takes precedence.

<details>
<summary>Migration notes for an existing Tailscale setup</summary>

Save and inspect `tailscale serve status --json` before changing an existing setup. If port 18888 has a `TCPForward` to `127.0.0.1:18888`, run `tailscale serve --tcp=18888 off` before the two setup commands above. Remote access is briefly unavailable during the switch. Local loopback HTTP remains unchanged.

If port 18888 belongs to another service or is publicly exposed using Tailscale Funnel, do not overwrite it with these commands. Review that configuration first. Tailscale cannot give different paths on the same port different public/private exposure scopes. Other ports do not need changes for this setup.

If you previously configured a separate G2 port or public G2 route, remove only that old route after confirming the new URL works. For an authentication check, G2 requests without a token should return HTTP 401. See [Tailscale Serve](https://tailscale.com/docs/features/tailscale-serve) for configuration details.

</details>

## Add or update the workspace skill

After initial setup or an Extension update, compare the bundled
`skills/xs-xangi-even-g2/SKILL.md` with the same-name skill in the workspace.

- Follow the workspace's existing layout, or propose `skills/xs-xangi-even-g2/` when none exists.
- Propose a change only for material API, operational, or failure-handling differences, and show the reason, target path, and summary first.
- Extension setup or update approval does not authorize workspace edits. Apply a minimal diff only after separate user approval.
- Keep the Extension source separate instead of cloning the entire repository directly under the workspace `skills/` directory.

## Updates

For a repository-managed Extension update, the manifest's `update.prepare`
runs `uv sync --frozen` against `bridge/uv.lock`. It installs the Whisper dependencies too. With `EVEN_EXTENSION_STT_ENABLED=false`, the Whisper process stays off. After updating, check the running status with `doctor`.

## Logs

Managed bridge/STT logs are stored under the workspace at `.xangi/logs/xangi-even-g2/bridge.log` and `stt.log`, each with a 5 MiB limit and three backups. They record audio receipt, transcription completion and HTTP response writes, without transcript text. A successful response write does not confirm display on G2.

Set the model with `EVEN_STT_MODEL` in `bridge/.env`. A variable inherited from the parent process takes precedence. Restart the Even G2 extension to apply a model change.
