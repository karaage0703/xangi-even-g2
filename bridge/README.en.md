# xangi-even-g2 bridge

[Japanese README](README.md)

This directory contains the server side of `xangi for G2`.

- `even_g2_bridge.py`: HTTP bridge used by the Even Hub app
- `stt_server.py`: local Whisper STT server for G2 microphone PCM

The bridge talks to xangi. The STT server only transcribes audio.

## Python Environment

Python dependencies are managed with `uv`.

```bash
cd /path/to/xangi-even-g2/bridge
uv sync
```

`even_g2_bridge.py` uses only the Python standard library. `stt_server.py` uses `openai-whisper`, `torch`, and `numpy`.

## Configuration

```bash
cd /path/to/xangi-even-g2/bridge
cp .env.example .env
```

Edit `.env`:

```bash
EVEN_BRIDGE_HOST=0.0.0.0
EVEN_BRIDGE_PORT=8791
EVEN_BRIDGE_TOKEN=change-this-to-a-long-random-token
XANGI_BASE_URL=http://127.0.0.1:18888
EVEN_MAX_CHARS=400
EVEN_HISTORY_MESSAGE_MAX_CHARS=60000
EVEN_DISCORD_REPLY_TIMEOUT_SEC=1800
EVEN_DISCORD_REPLY_JOB_TTL_SEC=3600

EVEN_STT_HOST=127.0.0.1
EVEN_STT_PORT=8792
EVEN_STT_MODEL=medium
EVEN_STT_LANG=ja
```

Important values:

- `XANGI_BASE_URL`: xangi Web URL that provides `/api/chat`
- `EVEN_BRIDGE_TOKEN`: Bearer token expected from the G2 app
- `EVEN_BRIDGE_HOST`: use `0.0.0.0` for Tailscale direct HTTP; `127.0.0.1` is enough when publishing with Tailscale Serve
- `EVEN_MAX_CHARS`: character limit for replies displayed in Even AI
- `EVEN_HISTORY_MESSAGE_MAX_CHARS`: per-message limit sent to G2 history. The app performs pixel-based pagination
- `EVEN_DISCORD_REPLY_TIMEOUT_SEC`: Max seconds to wait while xangi remote input continues the selected Discord session. The HTTP request to G2 returns first, and completion is retrieved asynchronously.
- `EVEN_DISCORD_REPLY_JOB_TTL_SEC`: How long async Discord replies remain available for G2 app polling
- `EVEN_STT_MODEL`: `medium` is the recommended default for Japanese accuracy; use `base` if memory is tight

## Even AI Custom Agent

Connect your phone to the xangi tailnet, then open **Even AI → Settings → Agent configuration → Custom agent** in the Even Realities app.

- For URL, append `/v1/chat/completions` to the private bridge URL, for example `https://your-host.your-tailnet.ts.net:18888/eveng2/v1/chat/completions`.
- For Token, enter the bridge's existing token. The app uses it to check the model list and send messages.
- For a Managed Extension, open **Extensions → xangi-even-g2 → Open** in xangi Web and save your agent selection. If the selected agent has a Discord or Slack work channel, the first message starts a conversation there and later messages continue it. Selecting the xangi default or an agent without a work channel uses a Web conversation. Changing the agent or work channel starts a new conversation with the next message.
- Edit an agent's model, instructions, and workspace under **Settings → Agents** in xangi Web (`/settings#agents`).
- To start a fresh conversation with the same agent, say **“new conversation”** on G2 or select **新しい会話 (New conversation)** on the extension page. The next question starts a new Web conversation or a thread in the assigned work channel.
- In standalone mode, set `EVEN_AI_AGENT_ID` in the bridge's `.env`. Leave it blank to use the default agent. In managed mode, the selection saved in the web UI takes precedence.
- By default, the bridge waits up to 27 seconds. If G2 says the reply is still being prepared, wait a little and say **“previous answer”**. G2 fetches the reply to the last accepted message in that conversation. If it is still running, G2 shows the status without resubmitting the message.

If these two paths are free on xangi's private Tailnet HTTPS listener, Tailscale Serve can provide a shorter URL. Replace the example port `18888` with the appropriate ports for xangi Web and HTTPS Serve.

```bash
tailscale serve --bg --https=18888 --set-path=/v1/models http://127.0.0.1:18888/api/devices/xangi-even-g2/v1/models
tailscale serve --bg --https=18888 --set-path=/v1/chat/completions http://127.0.0.1:18888/api/devices/xangi-even-g2/v1/chat/completions
```

The resulting URL is, for example, `https://your-host.your-tailnet.ts.net:18888/v1/chat/completions`.

## Run Locally

Use two terminals.

Terminal 1:

```bash
cd /path/to/xangi-even-g2/bridge
set -a
. ./.env
set +a
uv run stt_server.py
```

Terminal 2:

```bash
cd /path/to/xangi-even-g2/bridge
set -a
. ./.env
set +a
uv run even_g2_bridge.py
```

Health checks:

```bash
curl http://127.0.0.1:8792/health
curl -H "Authorization: Bearer <token>" http://127.0.0.1:8791/health
```

## Run With PM2

```bash
cd /path/to/xangi-even-g2/bridge
set -a
. ./.env
set +a
pm2 start uv --name even-g2-stt -- run stt_server.py
pm2 start uv --name even-g2-bridge -- run even_g2_bridge.py
pm2 save
```

Useful commands:

```bash
pm2 list
pm2 logs even-g2-bridge --nostream --lines 80
pm2 logs even-g2-stt --nostream --lines 80
pm2 restart even-g2-bridge --update-env
pm2 restart even-g2-stt --update-env
```

Avoid broad `pkill -f` patterns. Use PM2 commands or a specific PID.

## Tailscale Direct HTTP

This is the simplest private setup.

```bash
tailscale ip -4
```

Use this app Bridge URL:

```text
http://<tailscale-ip>:8791
```

For direct HTTP, keep:

```bash
EVEN_BRIDGE_HOST=0.0.0.0
```

Then confirm from another tailnet device:

```bash
curl -H "Authorization: Bearer <token>" http://<tailscale-ip>:8791/health
```

## Tailscale Serve

Use this when you want a private tailnet HTTPS URL.

The bridge can listen on `127.0.0.1` or `0.0.0.0`.

```bash
tailscale serve --bg 8791
tailscale serve status
```

Use this app Bridge URL:

```text
https://<machine>.<tailnet>.ts.net
```

Tailscale Serve is private to your tailnet. It is different from Funnel, which publishes to the public internet.

## iPhone Companion Settings

Save these values on the Even Hub iPhone companion screen:

- `Bridge URL`: Tailscale direct HTTP URL or Tailscale Serve HTTPS URL
- `Token`: `EVEN_BRIDGE_TOKEN`

These saved values are used by the app.

Use `pack:configured` only when you want a private build with the same URL/token prefilled. It is not required for normal use.

```bash
cd /path/to/xangi-even-g2
BRIDGE_URL=http://<tailscale-ip>:8791 \
BRIDGE_TOKEN=<token> \
npm run pack:configured -- --output ./xangi-even-g2.ehpk
```
