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

作業中も会話を続けられます。送信・公開・ケイパビリティのインストール・他のアプリの操作は、Mac でも iPhone でも**必ず先に確認します**。作業フォルダの外での削除はそもそも実行されません。Arslan がそのパスを示すので、削除はあなた自身が行います。

## 1 分で始める

1. **[macOS 版 Arslan をダウンロード](https://github.com/mirzatghayrat/arslan/releases/latest/download/Arslan-macos-arm64.dmg)**（Apple Silicon、macOS 11+）— 署名・公証済み、自動アップデート。
2. **アプリケーション** にドラッグして開く。
3. 設定でモデルの API キーを貼り付ける — OpenAI、Anthropic、Gemini、DeepSeek、Qwen、Kimi、OpenRouter など — または **Ollama** でローカルモデルにつなぐ。

それだけです。アカウント登録も、Arslan のサーバーもありません。

## 0.1.66 の新機能 — サンドボックスが境界に、Claude Code の既定値、ツールの結果と画像はターンをまたいで残る

0.1.66 では Arslan の確認の仕方が変わります。コマンドにできることを macOS 自身が押さえているサンドボックスの中では、Arslan は Claude Code の既定値に従い、確認を減らします。長いコマンドは止められずにバックグラウンドで実行を続け、コマンドは開発サーバーを動かせます。作業フォルダ内のファイルへの書き込みは、元に戻す仕組みでカバーされる範囲ならカードを出しません。「フルアクセス」は、その「はい」で押さえきれないことだけを確認します。サンドボックスを出るときはコマンドごとに確認し、そのカードはまずコマンドが何をするかを示します。ツールは Claude Code と同じ形で呼び出され、ツールが返したものと貼り付けた画像は後のターンにも残ります。元に戻すは、既定ではそのターンが確実に書いたものだけを戻します。作業フォルダの外での削除は実行されず、そのステップが削除すべき各パスを示すので、削除はあなた自身が行います。カードは確認を求めたステップの位置で会話の中に表示され、カードを承認できるのは、その全体が表示される場所だけです。安全面の修正により、サーバーのシークレット、ゴミ箱、実行ごとの一時フォルダ、作業フォルダごとのダウンロードキャッシュは他のコマンドから遮られ、Arslan の SSH 鍵がディスクに書かれることはありません。記憶はひとつの保存先にまとまりました。まだ塞がっていない穴として、コマンドが動かしたまま残したプロセスはコマンドのチェックの後に動けること、サンドボックスの中のコマンドはローカルのプログラムが待ち受けている任意のポートに届くことがあります。[リリースノート全文 →](https://github.com/mirzatghayrat/arslan/releases/tag/v0.1.66)

最近のリリース：
- **[0.1.65](https://github.com/mirzatghayrat/arslan/releases/tag/v0.1.65)** — 0.1.64 に対するホットフィックス。プログラムに別のプログラムを実行させるオプションがもう一つコマンドとして読まれ、読み取れるランチャーの書き方が増えてその中の禁止リスト（**forbid**）のコマンドは拒否され、MCP サーバー、スキル、プラグインを追加してほしいという依頼はインストールカードへ導かれ、処理中の会話に向けて起動した定期タスクは次のチェックまで待ちます。
- **[0.1.64](https://github.com/mirzatghayrat/arslan/releases/tag/v0.1.64)** — 必要なときだけ確認する。「リスクがあるときだけ確認」が再び既定になり、会話ごとにモードを持ちます（プラン、毎回確認、リスクがあるときだけ確認、フルアクセス）。ターミナルコマンド、Python、Arslan がインストールした MCP サーバーは、既定ですべてを拒否するサンドボックスの中で動き、そのネットワークは Arslan 自身のプロキシだけです。定期タスクは再びコマンドを実行します（サンドボックスの中で）。サイドチャット、サブセッション、iPhone からのクイック質問、「定期タスク」ページが加わりました。Inbox と朝のブリーフは削除されました。ゴールモードは既定でオフの状態で入っています。

<div align="center">
  <img src="docs/assets/readme/devices.jpg" alt="Mac の Arslan がバックグラウンドで請求書を集めている様子と、承認待ちを表示する iPhone の Arslan" width="100%">
</div>

<p align="center"><sub>Mac：0.1.52 のローンチ映像より。UI はソースから再構成、シナリオは演出です。iPhone：実際の画面収録。 <a href="https://aralem.dev/arslan/#film">▶ システム全体を 60 秒で</a></sub></p>

## Arslan を選ぶ理由

| | |
|---|---|
| **ひとつのループ、すべての操作の前にゲート** | メッセージはネイティブなツール呼び出しループに入ります。モデルは提案するだけで、各シェルコマンドの実行前に、固定のポリシー関数（別のモデルではありません）が **run**・**ask**・**forbid** を答えます。結果は信頼できないデータとして包まれて戻るので、ウェブページに隠された指示は読まれるだけで、従われません。 |
| **話している間も作業は続く** | 長い作業はバックグラウンドジョブになり、そのターンは終わります。ジョブの結末は **done**・**partial**・**blocked**・**stopped** のいずれかで、黙って諦めることはありません。スケジュールは最短 15 分間隔（最大 10 件）で、Mac がスリープ中に逃した分は再実行しません。 |
| **状態はノッチに** | **Arslan Island** が今やっていることを示し、必要なときに尋ね、終わったら知らせます。メニューバー、プッシュトゥトーク、実行中のものを止める Stop ボタンも。 |
| **Hands — 勝手にではなく、尋ねてから** | Arslan Hands による Mac アプリ、Arslan 自身のブラウザ、ショートカット、AppleScript。パスワード欄には決して入力せず、キーチェーンアクセス、パスワードマネージャ、システム設定、macOS のセキュリティ確認、通知センター、そして自分自身には触れません。 |
| **ポケットの中の Mac** | Arslan for iPhone（App Store に近日公開）は**あなた自身のプライベート iCloud** を通じて Mac とエンドツーエンド暗号化で通信します。同じ承認カードが両方に表示され、先に答えた方が有効。0.1.66 以降、カードを承認できるのはその全体が表示される場所だけです。iPhone で承認できるのは、1 行がコマンド全体になっているコマンドのカードで、それ以外のカードは iPhone では表示のみです。応答のないカードは 30 分間待ち、時間切れは拒否ではありません（0.1.61 以降。それ以前のバージョンは 300 秒で拒否）。 |
| **ローカルファースト、自分のキーで** | 記憶は Mac の SQLite に保存され、モデル提供元に届くのはあなたが送ったターンだけ（あなたのキーで）。**Arslan はサーバーを運用していません。** 一度訂正すれば、そのやり方を覚えます。取り消しも可能です。 |
| <img src="docs/assets/icons/shield-check.svg" width="16"> **認証情報はあなたのもの** | Arslan があなたのアカウントの認証情報を取得したり注入したりすることはありません。認証が必要なコネクタ（App Store Connect など）は、隔離された認証情報ブローカーが安全性の審査を通るまで無効です。詳しくは [W11](docs/companion/W11-security-boundary.md)。サンドボックス外での実行を許可したコマンドは、あなた自身の権限で動きます。 |

## ひとつのターンを最初から最後まで

<div align="center">
  <img src="docs/assets/readme/loop.jpg" alt="ループ：メッセージ、ループ、ポリシー、サンドボックス、結果 — 各ステップにそれを担うファイル" width="100%">
</div>

| ステップ | 何が起きるか | 実装箇所 |
|---|---|---|
| **メッセージ** | ウインドウ、iPhone、音声から — ひとつの会話、ひとつのループ | `server/orchestrator/arslan.py`, `server/services/phone_bridge.py` |
| **ループ** | ネイティブなツール呼び出し。計画はホストが保持し、途中で切れた返答は推測せず続きを書く。モデル呼び出しは 1 回 75 秒まで | `server/orchestrator/tool_loop.py` |
| **ポリシー** | `run` · `ask` · `forbid`。コマンド文字列の純関数 | `server/services/terminal_policy.py`（コマンドの読み取りと基本ルールは Hermes Agent を元に調整、MIT） |
| **サンドボックス** | macOS seatbelt、0.1.64 から既定ですべてを拒否：コマンドが書けるのは作業フォルダ、一時フォルダ、その作業フォルダ自身のツール用キャッシュのみ。SSH 鍵、キーチェーン、他のアプリのデータ、ゴミ箱、Arslan のデータは閉じたまま。ネットワークには Arslan 自身のプロキシ経由でしか届かない。モデルのキーとサーバーのシークレットはコマンドに渡らない。上限（既定 2 分、最大 10 分）に達してもまだ実行中のコマンドはバックグラウンドに移る | `server/services/command_sandbox.py`, `sandbox_proxy.py`, `terminal_exec.py` |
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

この表は、コマンドの文字列だけで決まる判定です。0.1.64 以降、その後どうなるかは会話のモードで決まります。モードは入力欄の横で選びます：「プラン」「毎回確認」「リスクがあるときだけ確認」（既定）「フルアクセス」。「リスクがあるときだけ確認」では、**run** のコマンドはカードなしでサンドボックスの中で実行され、**ask** のコマンドはカードを出します。そのカードへの回答は今回かぎりです。Arslan が読めないという理由だけで **ask** になったコマンド（`curl … | sh`）は、サンドボックスの中でカードなしで実行され、0.1.66 以降は、あなたが承認したサイトにしか届きません。「毎回確認」は新しいコマンドのたびに先に確認します。サンドボックスがオフか起動できないとき、作業フォルダがホームフォルダのときは、「リスクがあるときだけ確認」は「毎回確認」に切り替わり、その理由を示します。元に戻すためのチェックポイントを Arslan が保存できないときは、コマンドはそのまま実行され、このフォルダーの変更は元に戻せないことをウィンドウが一度だけ知らせます。0.1.66 以降、作業フォルダの外での削除はそもそも実行されません。そのステップが削除すべき各パスを示すので、削除はあなた自身が行います。コマンドがサンドボックスの外に出るのは、そのカードであなたがクリックしたとき（そのコマンド一回かぎり）か、「フルアクセス」のときだけです。「フルアクセス」は、コマンドがどの「今回かぎり」のルールに該当してもそのカードに答えますが、それでも次のものは確認します：支払い、サンドボックスの外での `launchctl`、`open`、`at` と `batch`、crontab とログイン項目、AppleScript とショートカット、認証情報や設定のファイルへの書き込み、サンドボックスの外での、あとで実行されるファイルへの書き込みと Arslan が読めないコマンド、そして作業フォルダの中と確かめられない削除。**forbid** のコマンドは決して実行されません。Arslan に覚えさせた回答は 設定 › Arslan ができること › 記憶した回答 に一覧され、そこで一つずつ取り消せます。ゲートはミスや紛れ込んだ指示を防ぐもので、檻ではありません。サンドボックスの外に出したコマンドはあなたの権限で実行されます。[プロジェクトサイト](https://aralem.dev/arslan/#gate)で 64 個のコマンドを試せます。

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
- **Arslan for iPhone は App Store に近日公開。** Mac 側は 0.1.53 に入っています。
- **お金の使い方には既定の上限があるが、保証ではない。** 返信ごと、バックグラウンドタスクごとにモデル費用が $2 に達すると停止します（設定 › バックグラウンド）。計上されるのは価格が分かっているモデルだけです。プロバイダの請求画面でも上限を設定してください。
- **「リスクがあるときだけ確認」が再び既定です（0.1.64）。** コマンドは、ルールに該当しないかぎりカードなしで、既定ですべてを拒否するサンドボックスの中で実行されます。そのネットワークは Arslan 自身のプロキシだけです。このサンドボックスで動くのは Arslan がインストールした MCP サーバーだけで、手動で追加したものや Claude Code・Codex から取り込んだものはその外で動きます。定期タスク自身の実行は、このモードがカードなしで実行するコマンドだけを、サンドボックスの中で実行します。それ以外は拒否され、「定期タスク」ページのそのタスクの下に一覧されます。
- **一部のコマンドは、まだ別のプログラム自身のコマンドとして読まれます（0.1.65）。** パッケージランナー経由、またはコマンドを起動するプログラムのうち Arslan が一覧に載せていないもの経由で起動された禁止リスト（**forbid**）のコマンドは、カードなしで実行されることがあります。サンドボックスの中で、またそのカードであなたがクリックした後や「フルアクセス」のときはその外でも実行され、データを送信することもできます。0.1.66 で予定していた修正は行いません。サンドボックスの中では、そうしたコマンドにできることを macOS が押さえています。ただし送信するものは別です。詳細は [SECURITY.md](SECURITY.md) にあります。
- **コマンドが動かしたまま残したプロセスは、コマンドのチェックの後に動けます（0.1.66）。** たとえば、Claude Code のサンドボックスと同じく、作業フォルダ内のベアリポジトリに git フックを書き込めます。コマンドがプロセスを動かしたまま残したときは、Arslan がそのステップでそう示します。そこで git を使う前に、リポジトリのフックと設定を確認してください。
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
