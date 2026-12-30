<div align="center">

<a href="https://aralem.dev/arslan/">
  <img src="docs/assets/readme/banner.jpg" alt="Arslan — 仕事をこなし、動く前に聞く。Mac のノッチにある Arslan Island が、ファイル移動の承認を待っている。" width="100%">
</a>

<br/><br/>

**あなたの Mac に住み、iPhone からも指示できるオープンソースの AI エージェント。**<br/>
**ターミナルを使い、アプリを操作し、あなたが話している間も作業を続けます。**<br/>
**あなたの名前で動くことは、すべて*あなたの*クリックを待ちます。**

<br/>

[![Release](https://img.shields.io/github/v/release/mirzatghayrat/arslan?style=flat-square&color=34d399&label=release)](https://github.com/mirzatghayrat/arslan/releases/latest)
[![License](https://img.shields.io/badge/license-Apache--2.0-4c72e0?style=flat-square)](LICENSE)
[![Platform](https://img.shields.io/badge/macOS_11+-Apple_Silicon-111?style=flat-square)](README.md#status--honest-about-whats-proven)
[![PRs Welcome](https://img.shields.io/badge/PRs-welcome-2ea44f?style=flat-square)](CONTRIBUTING.md)

<br/>

<a href="https://github.com/mirzatghayrat/arslan/releases/latest/download/Arslan-macos-arm64.dmg"><img src="docs/assets/btn/ja-download.png" alt="macOS 版をダウンロード" height="28"></a>&nbsp;&nbsp;<a href="https://aralem.dev/arslan/"><img src="docs/assets/btn/ja-website.png" alt="ウェブサイト" height="28"></a>&nbsp;&nbsp;<a href="docs/QUICKSTART.md"><img src="docs/assets/btn/ja-quickstart.png" alt="クイックスタート" height="28"></a>&nbsp;&nbsp;<a href="SECURITY.md"><img src="docs/assets/btn/ja-security.png" alt="セキュリティ" height="28"></a>&nbsp;&nbsp;<a href="CONTRIBUTING.md"><img src="docs/assets/btn/ja-contributing.png" alt="コントリビュート" height="28"></a>

<a href="README.md"><a href="https://aralem.dev/arslan/docs/"><b>📖 技術ドキュメント</b></a> <sub>(英語 · 中国語)</sub>

<img src="docs/assets/btn/lang-en.png" alt="English" height="22"></a>&nbsp;<a href="README.zh-CN.md"><img src="docs/assets/btn/lang-zh.png" alt="简体中文" height="22"></a>&nbsp;<a href="README.de.md"><img src="docs/assets/btn/lang-de.png" alt="Deutsch" height="22"></a>&nbsp;<img src="docs/assets/btn/lang-ja-on.png" alt="日本語" height="22">&nbsp;<a href="README.es.md"><img src="docs/assets/btn/lang-es.png" alt="Español" height="22"></a>&nbsp;<a href="README.tr.md"><img src="docs/assets/btn/lang-tr.png" alt="Türkçe" height="22"></a>

</div>

---

<div align="center">
  <img src="docs/assets/readme/island.gif" alt="Arslan — 仕事をこなし、動く前に聞く。Mac のノッチにある Arslan Island が、ファイル移動の承認を待っている。" width="760">
  <br/>
  <sub>ノッチに表示されるバックグラウンドジョブ：作業し、ファイルを動かす前に<b>止まって確認</b>し、終わったら分かったことを知らせます。</sub>
</div>

## こんなふうに頼めます

> *“ダウンロードにある今年の請求書をひとつのフォルダにまとめて、抜けている月を教えて。”*<br/>
> *“ダウンロードに重複ファイルはいくつある？コピーはゴミ箱へ、いちばん新しいものは残して。”*<br/>
> *“sales_q3.csv をグラフ付きの 1 ページのレポートにして。”*<br/>
> *“メモに、この会議の 3 つのポイントを書いたメモを作って。”*<br/>
> *“毎朝 9 時にこのページを見て、価格が変わっていたら教えて。”*

作業中も会話を続けられます。送信・公開・ケイパビリティのインストール・他のアプリの操作は、Mac でも iPhone でも**必ず先に確認します**。

## 1 分で始める

1. **[macOS 版 Arslan をダウンロード](https://github.com/mirzatghayrat/arslan/releases/latest/download/Arslan-macos-arm64.dmg)**（Apple Silicon、macOS 11+）— 署名・公証済み、自動アップデート。
2. **アプリケーション** にドラッグして開く。
3. 設定でモデルの API キーを貼り付ける — OpenAI、Anthropic、Gemini、DeepSeek、Qwen、Kimi、OpenRouter など — または **Ollama** でローカルモデルにつなぐ。

それだけです。アカウント登録も、Arslan のサーバーもありません。

## 0.1.69 の新機能 — 時間のかかる作業は後ろで続き、一回だけのタスク、プロジェクトのファイル、知らないサイトの前の確認

30 秒経っても終わらないコマンドは、バックグラウンドで続くようになり、その間も Arslan は先へ進みます。ターンを停止すると、ポートで待ち受けているものを除き、そこで始めたコマンドも止まります。スケジュールタスクは、指定した時刻に一度だけ実行できます。単純なリマインダーは Mac の「リマインダー」アプリに入ります。プロジェクトは個々のファイルを持てます。そのプロジェクトの会話は、クラウドのモデルも含めて、あなたが選んだモデルでそれらを使い、ほかの会話は使いません。Arslan は PDF、Word、Excel、PowerPoint のファイルを自分で読みます。サンドボックス内のコマンドは、誰も名指ししていないサイトに届く前に、会話ごとに一度確認します。Arslan に覚えるよう頼んだことはすぐに有効になり、元に戻せます。ウィンドウにはアイコンの列と会話ごとのタブがあり、設定は一つのページになりました。注意点：0.1.69 が開いたデータベースは 0.1.68 以前では開けません（戻す可能性があるなら先にバックアップしてください）。最初の数日はサイトに関するカードが増えます。作業予算が Standard と Ample のときは、一つのターンが以前の最大 2 倍の token を使うことがあります。[リリースノート全文 →](https://github.com/mirzatghayrat/arslan/releases/tag/v0.1.69)

最近のリリース：
- **[0.1.68](https://github.com/mirzatghayrat/arslan/releases/tag/v0.1.68)** — Arslan が削除するものはゴミ箱へ。作業フォルダの外にあるものはすべて一枚のカードで確認。取り消しは戻せないものを知らせ、鍵や `.env` ファイルのコピーはそのために保存しない。「消去」は実行のツールとカードが述べた内容を取り除く。あなた自身の言葉で書かれたメモは期限切れにならない。確認を求めるカードは一つの形になり、「いいえ」が左。
- **[0.1.67](https://github.com/mirzatghayrat/arslan/releases/tag/v0.1.67)** — 静かになった会話：終わったターンは一行に。権限モードは三つ（プラン、リスクがあるときだけ確認、フルアクセス）。タスクごとのドル上限はなし。機微な記憶は一つのスイッチ。現行の Claude モデルは 1M のウィンドウを使う。コマンドは最長 1 時間実行できる。

<div align="center">
  <img src="docs/assets/readme/devices.jpg" alt="Mac の Arslan がバックグラウンドで請求書を集めている様子と、承認待ちを表示する iPhone の Arslan" width="100%">
</div>

<p align="center"><sub>Mac：0.1.52 のローンチ映像より。UI はソースから再構成、シナリオは演出です。iPhone：実際の画面収録。 <a href="https://aralem.dev/arslan/#film">▶ システム全体を 60 秒で</a></sub></p>

## Arslan を選ぶ理由

| | |
|---|---|
| **ひとつのループ、すべての操作の前にゲート** | メッセージはネイティブなツール呼び出しループに入ります。モデルは提案するだけで、各シェルコマンドの実行前に、固定のポリシー関数（別のモデルではありません）が **run**・**ask**・**forbid** を答えます。結果は信頼できないデータとして包まれて戻るので、ウェブページに隠された指示は読まれるだけで、従われません。 |
| **話している間も作業は続く** | 長い作業はチャットの中で続き、あなたかモデルが選べばバックグラウンドジョブとして動きます。ジョブの結末は **done**・**partial**・**blocked**・**stopped** のいずれかで、黙って諦めることはありません。スケジュールは最短 15 分間隔（最大 10 件）で、Mac がスリープ中に逃した分は再実行しません。一回だけのタスクは一度実行され、その時刻に Mac がスリープ中だった場合は遅れて実行されます。 |
| **状態はノッチに** | **Arslan Island** が今やっていることを示し、必要なときに尋ね、終わったら知らせます。メニューバー、プッシュトゥトーク、実行中のものを止める Stop ボタンも。 |
| **Hands — 勝手にではなく、尋ねてから** | Arslan Hands による Mac アプリ、Arslan 自身のブラウザ、ショートカット、AppleScript。パスワード欄には決して入力せず、キーチェーンアクセス、パスワードマネージャ、システム設定、macOS のセキュリティ確認、通知センター、そして自分自身には触れません。 |
| **ポケットの中の Mac** | [Arslan for iPhone](https://apps.apple.com/us/app/arslan-ai-agent-for-your-mac/id6819063473)（App Store で公開中）は**あなた自身のプライベート iCloud** を通じて Mac とエンドツーエンド暗号化で通信します。同じ承認カードが両方に表示され、先に答えた方が有効。iPhone からはどのカードも拒否できますが、0.1.66 以降、承認できるのは全体を表示できるコマンドだけです。応答のないカードは 30 分間待ち、時間切れは拒否ではありません（0.1.61 以降。それ以前のバージョンは 300 秒で拒否）。 |
| **ローカルファースト、自分のキーで** | 記憶は Mac の SQLite に保存され、モデル提供元に届くのはあなたが送ったターンだけ（あなたのキーで）。**Arslan はサーバーを運用していません。** 一度訂正すれば、そのやり方を覚えます。取り消しも可能です。 |
| <img src="docs/assets/icons/shield-check.svg" width="16"> **認証情報はあなたのもの** | Arslan があなたのアカウントの認証情報を取得したり注入したりすることはありません。認証が必要なコネクタ（App Store Connect など）は、隔離された認証情報ブローカーが安全性の審査を通るまで無効です。詳しくは [W11](docs/companion/W11-security-boundary.md)。サンドボックス外での実行を許可したコマンドは、あなた自身の権限で動きます。 |

## ひとつのターンを最初から最後まで

<div align="center">
  <img src="docs/assets/readme/loop.jpg" alt="ループ：メッセージ、ループ、ポリシー、サンドボックス、結果 — 各ステップにそれを担うファイル" width="100%">
</div>

| ステップ | 何が起きるか | 実装箇所 |
|---|---|---|
| **メッセージ** | ウインドウ、iPhone、音声から — ひとつの会話、ひとつのループ | `server/orchestrator/arslan.py`, `server/services/phone_bridge.py` |
| **ループ** | ネイティブなツール呼び出し。計画はホストが保持し、途中で切れた返答は推測せず続きを書く。応答が途絶えたモデル呼び出しは打ち切り、1 回は最長 10 分 | `server/orchestrator/tool_loop.py` |
| **ポリシー** | `run` · `ask` · `forbid`。コマンド文字列の純関数 | `server/services/terminal_policy.py`（コマンドの読み取りと基本ルールは Hermes Agent を元に調整、MIT） |
| **サンドボックス** | macOS seatbelt、0.1.64 から既定ですべてを拒否：コマンドが書けるのは作業フォルダ、そのコマンド自身の一時フォルダ、Arslan のツール用キャッシュのみ。SSH 鍵、キーチェーン、他のアプリのデータ、Arslan のデータは閉じたまま。ネットワークには Arslan 自身のプロキシ経由でしか届かない。モデルのキーはコマンドに渡らない。30 秒経っても終わらないコマンドはバックグラウンドで続き、Arslan が付けた時間制限（最長 1 時間）に達すると止まる | `server/services/command_sandbox.py`, `sandbox_proxy.py`, `terminal_exec.py` |
| **結果** | 信頼できないデータとして包み、確認してからあなたへ。実行していない作業の報告は決定的なガードが止める | `server/orchestrator/untrusted.py`, `promise_guard.py` |

## ゲート

<div align="center">
  <img src="docs/assets/readme/gate.jpg" alt="プロジェクトサイトのゲート：コマンドを入力すると Arslan の実際の判定が表示される — キーチェーンのパスワード読み出しは forbid" width="100%">
</div>

| 判定 | いつ | 例（すべて `terminal_policy.assess()` の実際の出力） |
|---|---|---|
| **run** | 読み取り、一覧、変換、ビルド、ページ取得、作業フォルダ内のファイルの変更 | `ls -la ~/Downloads` · `ffmpeg -i talk.mov talk.mp4` · `npm run build` · `curl -s https://example.com` · `rm -rf build/` |
| **ask** | あなたの名前で外部に作用する、作業フォルダの外やシステムに手を伸ばす、または Arslan が読めないコマンド | `git push --force` · `npm publish` · `mail -s …` · `scp … mac-mini:` · `osascript …` · `rm -rf ~/Documents/old` · `kill -9 4242` · `curl … \| sh` |
| **forbid** | どのモードでも不可。カードも出ません | `security find-generic-password … -w` · `cat ~/.arslan/secret_key` · `rm -rf ~` · `sudo …` · `shutdown` |

この表は、コマンドの文字列だけで決まる判定です。0.1.64 以降、その後どうなるかは会話のモードで決まります。モードは入力欄の横で選びます：「プラン」「リスクがあるときだけ確認」（既定）「フルアクセス」。「リスクがあるときだけ確認」では、**run** のコマンドはカードなしでサンドボックスの中で実行され、**ask** のコマンドはカードを出します。そのカードへの回答は今回かぎりです。Arslan が読めないという理由だけで **ask** になったコマンド（`curl … | sh`）は、サンドボックスの中でカードなしで実行され、届くのは、よく使われるダウンロード用ホスト（0.1.69 以降、GitHub や npm レジストリのようにアップロードを受け付けるサイトは含みません）、あなたが承認または名指ししたサイト、この Mac 自身だけです。0.1.69 以降は、サンドボックス内のほかのコマンドも、誰も名指ししていないサイトに届く前に会話ごとに一度確認します。作業フォルダの外に及ぶ削除コマンドは、0.1.66 以降は一切実行されません。手順に各パスが表示されるので、自分で削除するか、0.1.68 以降は Arslan の削除ツールに渡します。削除ツールは、Mac のウィンドウで一枚のカードを出した後、それらをゴミ箱に移します。「毎回確認」は新しいコマンドのたびに先に確認するモードで、0.1.67 以降は選べません（以前に選んだものは、変更するまで有効です）。サンドボックスがオフか起動できないとき、作業フォルダがホームフォルダのときは、「リスクがあるときだけ確認」は「毎回確認」に切り替わり、その理由を示します。元に戻すためのチェックポイントを Arslan が保存できないときは、コマンドはそのまま実行され、このフォルダーの変更は元に戻せないことをウィンドウが一度だけ知らせます。コマンドがサンドボックスの外に出るのは、そのカードであなたがクリックしたとき（そのコマンド一回かぎり）か、「フルアクセス」のときだけです。ただし「フルアクセス」でも、`launchctl`、`open`、`at`/`batch`、crontab とログイン項目、AppleScript とショートカット、認証情報や設定のファイル・あとで実行されるファイルへの書き込み、作業フォルダの中と確かめられない削除、ダウンロードしたものをすぐ実行するコマンド（`curl … | sh`。0.1.69 までは Arslan が読めないコマンドすべて）は確認します。0.1.69 より後は、サンドボックスの外で動くプログラムやスクリプトの中で行われることは、削除も含めて、確認しません。**forbid** のコマンドは決して実行されません。Arslan に覚えさせた回答は 設定 › 権限 › 記憶した回答 に一覧され、そこで一つずつ取り消せます。ゲートはミスや紛れ込んだ指示を防ぐもので、檻ではありません。サンドボックスの外に出したコマンドはあなたの権限で実行されます。[プロジェクトサイト](https://aralem.dev/arslan/#gate)で 64 個のコマンドを試せます。

## Hands、バックグラウンド作業、iPhone

<div align="center">
  <img src="docs/assets/readme/hands.jpg" alt="Hands：Arslan Hands による Mac アプリ、ブラウザ、ショートカット、AppleScript。見えて止められる。決して触れないアプリ" width="100%">
</div>

<div align="center">
  <img src="docs/assets/readme/iphone.jpg" alt="Mac と iPhone：プライベート iCloud 経由のエンドツーエンド暗号化（X25519、HKDF-SHA256、ChaCha20-Poly1305、Ed25519）、先に答えた方が有効、Island の表情" width="100%">
</div>

iPhone との接続に Arslan のサーバーや中継はありません。メッセージはあなたのプライベート iCloud データベース内の CloudKit ゾーンを通ります — X25519 鍵合意、HKDF-SHA256、ChaCha20-Poly1305、Ed25519 署名。配信済みのメッセージは削除され、残ったものは 7 日を過ぎると Arslan for Mac が削除します。Mac は起動中かつオンラインのとき、およそ 1 日 1 回確認します（オフラインの間は復帰後に）。

## プライバシー

<div align="center">
  <img src="docs/assets/readme/privacy.jpg" alt="誰が何を見るか：この Mac はすべて、モデル提供元は送ったターン、iCloud は暗号文とルーティング、Arslan のサーバーは何も（存在しないので）" width="100%">
</div>

## インストール

ソースから動かす場合（コントリビューター）：**[docs/QUICKSTART.md](docs/QUICKSTART.md)** を参照。

画像やスキャン PDF の文字認識、セキュリティの詳細、環境変数、データのバックアップは[英語版 README](README.md#install) をご覧ください（英語版が正です）。

## 現状 — 確かめたことだけ

- **Pre-v1。** 当面は Apple Silicon の macOS 11+ のみ。サンドボックスは macOS seatbelt です。他のプラットフォームでは生成された Python は拒否され、シェルコマンドは先に確認したうえで（会話が「フルアクセス」の場合を除く）サンドボックスなしで実行され、その旨が明示されます。
- **モデルのキーは自分で。** Arslan はあなたのアカウントで動き、費用はプロバイダから請求されます。ネイティブなツール呼び出しは OpenAI 互換、Anthropic、Gemini の経路で実装・プロトコル検証済みですが、すべてのモデルやエンドポイントを実地で認定したわけではありません。
- **Hands はまだ画面上の位置をクリックしたりドラッグしたりできません。**別のデスクトップのウインドウには一時的にそこへ移動して操作します（前面の借用がオンのとき）。アプリが前面に飛び出す約 50 ミリ秒の間に押したキーはそのアプリに入り、大きなウインドウ（メモが多いメモアプリなど）は読むのに 10〜20 秒かかります。
- **[Arslan for iPhone は App Store で公開中です。](https://apps.apple.com/us/app/arslan-ai-agent-for-your-mac/id6819063473)** Mac 側は 0.1.53 に入っています。
- **削除はゴミ箱へ。ただし `rm` は今も `rm` です（0.1.68）。** Arslan の削除ツールはファイルをゴミ箱に移し、ゴミ箱を空にすることはありません。作業フォルダの中で `rm` を実行するコマンドは今も完全に削除し、取り消しで戻るのはそのターンの保存に含まれるものだけです。0.1.69 が開いたデータベースは 0.1.68 以前では開けません。
- **ドル上限はない。** 返信ごと、バックグラウンドタスクごとに、トークン、モデルへのリクエスト回数、ツール呼び出し回数、時間のいずれかで停止し（設定 › バックグラウンド）、金額では停止しません。モデルの価格が分かっていれば費用を表示します。プロバイダの請求画面で上限を設定してください。
- **「リスクがあるときだけ確認」が再び既定です（0.1.64）。** コマンドは、ルールに該当しないかぎりカードなしで、既定ですべてを拒否するサンドボックスの中で実行されます。そのネットワークは Arslan 自身のプロキシだけです。このサンドボックスで動くのは Arslan がインストールした MCP サーバーだけで、手動で追加したものや Claude Code・Codex から取り込んだものはその外で動きます。定期タスク自身の実行は、このモードがカードなしで実行するコマンドだけを、サンドボックスの中で実行します。それ以外は拒否され、「定期タスク」ページのそのタスクの下に一覧されます。
- **一部のコマンドは、まだ別のプログラム自身のコマンドとして読まれます（0.1.65）。** パッケージランナー経由、またはコマンドを起動するプログラムのうち Arslan が一覧に載せていないもの経由で起動された禁止リスト（**forbid**）のコマンドは、カードなしで実行されることがあります。サンドボックスの中でも、会話がサンドボックスの外でコマンドを実行できる場合はその外でも実行され、データを送信することもできます。予定していた修正は行いません。詳細は [SECURITY.md](SECURITY.md) にあります。
- **プロジェクト自身のコードは確認なしで動きます（0.1.69）。** ターミナルと同じく、自ら持ち込んだサインイン情報や Arslan が見分けられないサインイン情報で、公開、プッシュ、ファイルの送信ができます。信頼できるプロジェクトだけを実行してください。
- v1 までに API、スキーマ、既定値は変わる可能性があります。

## コミュニティ

- バグやアイデアは [Issue へ](https://github.com/mirzatghayrat/arslan/issues)。
- 手伝ってくれる方は [CONTRIBUTING.md](CONTRIBUTING.md) から。
- プロジェクトサイトは [`docs/index.html`](docs/index.html)（GitHub Pages）。この README の画像はそのサイトのキャプチャです。

## ライセンス

Apache-2.0。[LICENSE](LICENSE) と [NOTICE](NOTICE) を参照。Hermes Agent（MIT）や agent-desktop（Apache-2.0、Arslan による 1 か所の変更を含むフォークからビルドして Arslan Hands に同梱）を含むサードパーティの表記は [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md) にあります。アイコン：[Lucide](https://lucide.dev)（ISC）。

---

<div align="center">
<sub>Arslan が気に入ったら、<a href="https://github.com/mirzatghayrat/arslan/stargazers"><img src="docs/assets/icons/star.svg" width="12" height="12"> が他の人に見つけてもらう助けになります</a>。</sub>
</div>
