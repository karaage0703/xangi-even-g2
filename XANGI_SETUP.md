# xangi Extension セットアップ

標準Even AIからxangiを使うには、Managed Extensionとしてbridgeを起動します。文字起こしはEven AIが行うので、xangi側にWhisperをインストールする必要はありません。

## Extensionをセットアップする

1. 初回はリポジトリの `bridge` ディレクトリで、Python環境と設定ファイルを用意します。以下はEven AIだけを使う場合の手順です。

   ```bash
   cd bridge
   uv venv --python 3.12
   cp .env.example .env
   ```

2. `bridge/.env` の `EVEN_BRIDGE_TOKEN` に自分専用のランダムなトークンを設定します。設定例のままならbridgeだけが起動します。Managed Extensionは親のxangi Web URLを使います。
3. リポジトリのルートに戻り、拡張を登録して起動します。

   ```bash
   xangi extension link ./xangi-extension.json
   xangi extension start xangi-even-g2
   xangi extension status xangi-even-g2
   xangi extension doctor xangi-even-g2
   ```

   `doctor` で `ready: true` を確認します。Even AIのみなら `stt.enabled: false` と表示されます。

bridgeは自動割り当ての内部ポートで待ち受けます。スマホは下記のTailnet内HTTPS URLを使います。旧PM2版を利用していた場合は、新しいURLで接続を確認してから旧プロセスを停止してください。

## 短いHTTPS URLで接続する（推奨）

iPhoneとxangiを動かすパソコンを、同じTailscaleのプライベートネットワーク（Tailnet）に接続します。この方法では、そのネットワークで接続を許可された端末だけがアクセスできます。インターネット全体には公開しません。G2を使う間はiPhoneのTailscaleをONにしてください。G2の接続には専用トークンも必要です。

### xangiを動かすパソコンで設定する

次の例は、パソコン内でxangiが `http://127.0.0.1:18888` で動いている場合です。別のポートを使っている場合は、以下の `18888` をすべて置き換えてください。

**すでに別の端末からHTTPでxangiを開いている場合、この設定で接続先がHTTPSに変わります。** ブックマーク、iPhoneのショートカット、連携アプリのURLも変更してください。このパソコンでTailscaleの接続設定を済ませている場合は、先に下の「既存のTailscale設定から移行する場合」を確認してください。

```bash
tailscale serve --bg --https=18888 http://127.0.0.1:18888
tailscale serve --bg --https=18888 --set-path=/eveng2 http://127.0.0.1:18888/api/devices/xangi-even-g2
```

### スマホでEven AIを設定する

Even Realitiesアプリ **2.5.0以降**で **Even AI → 設定 → エージェント設定 → カスタムエージェント** を開きます。

1. 名前に `xangi`、URLに以下の形式を入力します。Tokenには `bridge/.env` の `EVEN_BRIDGE_TOKEN` を入力します。`DEVICE_BRIDGE_TOKEN` も設定している場合は、そちらが優先されます。

   ```text
   https://<自分のマシン>.<自分のTailnet>.ts.net:18888/eveng2/v1/chat/completions
   ```

2. 保存して **マイエージェント → xangi** を選び、G2で短い質問を試します。
3. xangi Webの **拡張 → xangi-even-g2 → 開く** で担当を選べます。担当に作業チャンネルが設定されている場合、会話はそこに作られます。

[Even公式のカスタムエージェント設定ガイド](https://support.evenrealities.com/hc/en-us/articles/18505639031055-Custom-Agent-Setup-Guide)

### 専用Even Hubアプリで接続する

専用アプリで音声入力するには、bridge側に文字起こしを用意します。ローカルWhisperを使う場合は、リポジトリの `bridge` ディレクトリで `uv sync --frozen` を実行し、`bridge/.env` の `EVEN_EXTENSION_STT_ENABLED` を `true` にします。起動済みの場合は `xangi extension restart xangi-even-g2` で反映します。

上のコマンドが表示したホスト名を使い、companionアプリの **Bridge URL** に次のURLを保存します。トークン欄には自分の専用トークンを設定します。

```text
https://<自分のマシン>.<自分のTailnet>.ts.net:18888/eveng2
```

xangiの画面を開くときは、末尾の `/eveng2` を除いたURLを使います。HTTPSの証明書はホスト名に対して発行されるため、`100.x.x.x` のIPアドレスではなく、このホスト名を使ってください。G2でセッション一覧が表示されれば接続できています。トークンは他人に共有しないでください。

すでにWhisperを起動していてEven AIだけに切り替える場合は、`EVEN_EXTENSION_STT_ENABLED=false` にして拡張を再起動します。親プロセスに同名の環境変数が設定されている場合は、そちらが優先されます。

<details>
<summary>既存のTailscale設定から移行する場合</summary>

変更前に `tailscale serve status --json` の結果を保存・確認します。18888番に `127.0.0.1:18888` への `TCPForward` がある場合は、`tailscale serve --tcp=18888 off` で停止してから上の2つの設定コマンドを実行します。切替中は別の端末から一時的に接続できなくなります。パソコン内部のloopback HTTP接続は変わりません。

18888番を別サービスが使っている場合や、Tailscale Funnelでインターネットに公開している場合は、この手順で上書きせず、既存設定を確認してください。同じポートの中で、URLのパスごとにインターネット公開とプライベート接続を分けることはできません。この設定のために他のポートを変更する必要はありません。

以前G2用に別ポートやインターネット公開の経路を設定した場合は、新URLで接続を確認した後、その古い経路だけを削除します。認証を確認する場合、G2にトークンなしでアクセスするとHTTP 401になります。設定の詳細は[Tailscale Serve](https://tailscale.com/docs/features/tailscale-serve)を参照してください。

</details>

## workspace skillを追加・更新する

初回setupまたはExtension更新後に、同梱skill
`skills/xs-xangi-even-g2/SKILL.md`とworkspace内の同名skillを比較します。

- workspaceの既存配置規則を優先し、規則がなければ`skills/xs-xangi-even-g2/`を提案します。
- API、運用手順、失敗時の扱いに実質差分がある場合だけ、理由・対象path・変更概要を提示します。
- Extensionのsetupや更新の許可はworkspace変更の許可を兼ねません。利用者の承認後にだけ最小差分を反映します。
- repository全体をworkspaceの`skills/`直下へcloneせず、Extension sourceとworkspace skillを分けて管理します。

## 更新

repository管理Extensionの更新では、manifestの`update.prepare`が
`bridge/uv.lock`どおりに`uv sync --frozen`を実行します。Whisperの依存パッケージもインストールされますが、`EVEN_EXTENSION_STT_ENABLED=false` ならWhisperのプロセスは起動しません。更新後は `doctor` で稼働状況を確認してください。

## ログ

Managed Extensionのbridge/STTログはworkspaceの`.xangi/logs/xangi-even-g2/bridge.log`と`stt.log`へ保存します。各5 MiB、過去3世代を保持します。音声受信・認識完了・HTTP応答書込を記録し、文字起こし本文は保存しません。HTTP応答書込はG2画面への表示成功を保証しません。

モデルは`bridge/.env`の`EVEN_STT_MODEL`で指定します。親プロセスの同名環境変数がある場合はそちらが優先されます。変更はEven G2拡張の再起動後に有効です。
