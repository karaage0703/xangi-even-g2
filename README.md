# xangi for G2

日本語 | [English](README.en.md)

Even Realities G2から自分の [xangi](https://github.com/karaage0703/xangi) に話しかけられます。まず試すなら、G2標準の **Even AI** を使う方法が手軽です。

<img src="docs/images/xangi-even-g2-cover.png" width="640" alt="xangiの青いXロゴと、レンズに返事を表示するスマートグラスのイラスト">

## Even AIで話しかける

Even AIが文字起こしし、xangiにはテキストが届きます。スマホにはEven RealitiesアプリとTailscale、xangi側にはこの拡張のbridgeがあれば始められます。**専用Even HubアプリやローカルWhisperのインストールは不要です。**

1. [XANGI_SETUP](XANGI_SETUP.md) に沿って、xangi側でbridgeを起動します。
2. スマホを同じTailnetにつなぎ、Even Realitiesアプリの **Even AI → 設定 → エージェント設定 → カスタムエージェント** にURLとトークンを登録します。
3. G2で「Hey Even」と話しかけます。返事が遅いときは「さっきの返事」で取り出せます。

xangi Webの **拡張 → xangi-even-g2 → 開く** で応答する担当を選べます。担当にDiscordやSlackの作業チャンネルがあれば、会話はそこに作られます。区切りたいときは同じ設定画面の **新しい会話** を押します。次の質問から新しい会話が始まります。

## 専用Even Hubアプリで会話を開く

G2で既存のWeb・Discord・Slackの会話を一覧から開いたり、長い回答ができるまで画面で待ったりしたい場合は、専用アプリを使います。専用アプリで音声入力する場合は、ローカルWhisperなどbridge側の文字起こしを用意します。[専用アプリのセットアップ](docs/setup.md)と[使い方](docs/usage.md)を参照してください。

## ドキュメント

- [使い方・開発コマンド](docs/usage.md)
- [設計・データフロー](docs/design.md)
- [セットアップ・トラブルシュート](docs/setup.md)
- [Managed Extension の運用](XANGI_SETUP.md)
- [bridge・STT の単体運用](bridge/README.md)
- [AI向け操作スキル](skills/xs-xangi-even-g2/SKILL.md)

## ライセンス

[MIT](LICENSE)
