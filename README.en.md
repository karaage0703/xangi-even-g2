# xangi for G2

[日本語](README.md) | English

Speak to your own [xangi](https://github.com/karaage0703/xangi) from Even Realities G2. The built-in **Even AI** is the easiest way to get started.

<img src="docs/images/xangi-even-g2-cover.png" width="640" alt="The blue xangi X logo beside smart glasses showing a reply on the lens">

## Talk to xangi through Even AI

Even AI transcribes your speech and sends text to xangi. Use the Even Realities app and Tailscale on your phone, and run this extension's bridge on the xangi host. **This setup requires only the bridge on the host, so you can skip installing local Whisper and the dedicated Even Hub app.**

1. Follow [XANGI_SETUP](XANGI_SETUP.en.md) to start the bridge on the xangi host.
2. Connect your phone to the same tailnet. In the Even Realities app, register the URL and token under **Even AI → Settings → Agent configuration → Custom agent**.
3. Say “Hey Even” on G2. If the reply takes longer, say “previous answer” to retrieve it.

Choose the responding agent in xangi Web under **Extensions → xangi-even-g2 → Open**. If the selected agent has a Discord or Slack work channel, the conversation starts there. To start over, select **新しい会話 (New conversation)** on the extension page. Your next question starts the new conversation.

## Open conversations in the Even Hub app

Use the dedicated Even Hub app to browse existing Web, Discord, and Slack conversations on G2, or to wait for a long reply to appear in the open conversation. Voice input in this app uses bridge-side transcription, such as local Whisper. See the [app setup guide](docs/setup.en.md) and [usage guide](docs/usage.en.md).

## Documentation

- [Usage and development commands](docs/usage.en.md)
- [Design and data flow](docs/design.en.md)
- [Setup and troubleshooting](docs/setup.en.md)
- [Managed Extension operation](XANGI_SETUP.en.md)
- [Standalone bridge and STT operation](bridge/README.en.md)
- [AI operation skill](skills/xs-xangi-even-g2/SKILL.md)

## License

[MIT](LICENSE)
