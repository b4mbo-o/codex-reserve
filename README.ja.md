# Codex Reserve

[English](README.md) | 日本語

Codex のクォータを最後まで使い切らず、安全に着地するために残しておくプラグインです。

Codex Reserve は、タスクの途中で Codex の利用上限を予期せず使い切ることを防ぎます。

利用率が設定したしきい値に達すると、Codex は新しい作業の開始を止め、継続用チェックポイントを保存し、次のセッションが再開できる状態でリポジトリを残します。

Codex Reserve は Codex CLI のライフサイクルフック・プラグインです。ラッパー、デーモン、別コマンドは不要で、インストール後も通常どおり `codex` を起動します。

## ステータス

Codex Reserve は構造化されたアカウント制限情報を読み取り、Codex が公開する有効な利用枠をすべて表示できます。

```text
Codex Reserve

5-hour
██████████████░░░░░░ 72%
reset          2h 14m

weekly
█████████████████░░░ 86%
reset          2d 14h

warning        80%
safe stop      90%
reserve        10%

status         WARNING
```

この表示を確認するには、Codex に `Show Codex Reserve status` と入力してください。Codex CLI 0.149.1 にはプラグイン独自のスラッシュコマンドを登録する仕組みがないため、架空の `/reserve` コマンドではなく、`UserPromptSubmit` で処理するプロンプトを使用しています。

## 仕組み

Codex Reserve は、Codex CLI 0.149.1 がサポートするプラグインおよびフック機構を使用します。

- `.codex-plugin/plugin.json` がプラグインマニフェストです。
- `hooks/hooks.json` はプラグインの標準フック設定として自動検出されます。
- `SessionStart`、`UserPromptSubmit`、`PreToolUse`、`PostToolUse`、`SubagentStart`、`SubagentStop`、`Stop`、`SessionEnd` でイベント駆動の確認を行います。
- セーフシャットダウン開始後は、`PreToolUse` でローカルツール呼び出しを拒否できます。
- フック出力を通じて、警告、シャットダウン、再開手順を developer context として注入します。

フックのペイロードにはアカウントのクォータ情報が含まれません。そのため、キャッシュが古くなったときだけ短時間の Codex app-server 接続を開き、構造化された JSON-RPC メソッド `account/rateLimits/read` を呼び出します。ターミナル出力は解析せず、Codex の認証情報を読み取ったりコピーしたりすることもありません。正規化した結果はデフォルトで 60 秒間キャッシュします。

現在のプロトコルから取得する情報は次のとおりです。

- primary／secondary 利用枠の使用率、期間、リセット時刻
- `rateLimitsByLimitId` による複数の制限バケット
- 個別支出上限の残量とリセット時刻
- `rateLimitReachedType` と `spendControlReached` による構造化された緊急シグナル

しきい値の判定には、有効なすべての利用枠のうち最大の使用率を使います。

```text
NORMAL -> WARNING -> SAFE_SHUTDOWN -> CHECKPOINTING -> STOPPED
                 structured exhausted-limit signal ---^
```

状態遷移はセッション内で冪等です。利用率のリセットは、新しい Codex セッションで通常どおり検出されます。

## インストール

必要条件：

- プラグインフックと `account/rateLimits/read` を備えた Codex CLI 0.149.1 または互換バージョン
- アカウントプランの制限を取得するため、Codex で ChatGPT 認証済みであること
- Unix では `python3`、Windows では `py -3` として利用できる Python 3.10 以降

現在の CLI には `codex plugin install <path>` はありません。サポートされるローカルインストール手順は、マーケットプレイスを追加してから、そのマーケットプレイスのプラグインを追加する方法です。

```bash
git clone <repository-url> codex-reserve
cd codex-reserve

codex plugin marketplace add .
codex plugin add codex-reserve@codex-reserve-local
```

新しいセッションを開始します。

```bash
codex
```

プラグインフックは意図的に信頼確認の対象になっています。Codex CLI で `/hooks` を開き、同梱されたコマンドを確認して信頼してください。信頼するまではフックがスキップされ、起動時に警告が表示されます。インストール済みプラグインは `/plugins` で確認できます。

このチェックアウトを直接インストールする場合は、次のコマンドを実行します。

```bash
codex plugin marketplace add /home/ubuntu/codex-reserve
codex plugin add codex-reserve@codex-reserve-local
```

## 設定

現在の Codex の `config.toml` マニフェスト API には、プラグイン固有のテーブルを追加する仕組みがありません。Codex Reserve は独自の TOML ファイルを使用し、次の順序で読み込みます。

1. `~/.codex/reserve/config.toml`
2. `<workspace>/.codex/reserve/config.toml`
3. `CODEX_RESERVE_CONFIG` で指定したファイル（設定されている場合）

後から読み込まれた設定が優先されます。[`config.example.toml`](plugins/codex-reserve/config.example.toml) を初期設定としてコピーしてください。

```toml
[reserve]
enabled = true
warning_percent = 80
safe_stop_percent = 90
# safe_stop_percent の代わりに reserve_percent = 10 も指定できます。
debug = false

[reserve.limits]
short_term = true
weekly = true
other = true
spend_control = true
disabled_limit_ids = []

[reserve.checkpoint]
enabled = true
resume = true

[reserve.behavior]
block_new_subagents = true
block_expensive_tools = true

[reserve.monitoring]
cache_seconds = 60
fetch_timeout_seconds = 10
```

`short_term` は primary 利用枠、`weekly` は secondary 利用枠を制御します。`other = false` にすると、`codex` 以外の制限バケットを無視します。特定のバケットを無効化するには、構造化された正確な制限 ID を `disabled_limit_ids` に追加します。

`safe_stop_percent` と `reserve_percent` は同じ設定を別の形で表したものです。

```text
safe_stop_percent = 100 - reserve_percent
```

両方を指定する場合は値が一致していなければなりません。しきい値が範囲外、`warning_percent >= safe_stop_percent`、2 つの表現が不一致、型が不正、または未知のキーがある場合は、明確なエラーを表示して設定を拒否します。

ソースチェックアウトから有効な設定を検証するには、次を実行します。

```bash
python3 -B plugins/codex-reserve/scripts/reserve.py validate-config --cwd .
```

## 警告モード

利用率が `warning_percent` 以上かつ `safe_stop_percent` 未満になると、Codex に助言用の developer context を注入します。現在の不可分な作業を終えること、作業ツリーの整合性を保つこと、重要なテストを早めに行うこと、不要な探索を避けること、再開可能な引き継ぎを準備することを促します。通常のツールは引き続き使用できます。

複数のフックが同時に境界を検出しても、警告はセッションごとに一度だけ注入されます。

## セーフシャットダウン

有効な利用枠のいずれかが `safe_stop_percent` に達するか、Codex が構造化された利用上限到達状態を報告すると、Codex Reserve は次を行います。

1. セッションをセーフシャットダウン状態へ移行する
2. 自動フォールバック・チェックポイントをアトミックに書き込む
3. 簡潔な安全着地手順を一度だけ注入する
4. 明らかに新しいローカル作業をブロックする
5. 必要最小限のリポジトリ確認とチェックポイント編集を許可する
6. 現在のターンを安全に終了し、セッションを停止済みにする

ポリシーは小さく、監査しやすい構成です。シャットダウン中は、既知の読み取り専用ローカル関数ツール、短い `git status`／`git diff`／`git rev-parse`／`git ls-files` コマンド、およびすべての対象が `.codex/reserve/checkpoint.md` である `apply_patch` のみを許可します。設定でブロックを無効化しない限り、新しいサブエージェント、任意のシェルコマンド、パッケージのインストール、無関係な編集、MCP 呼び出し、未知のローカルツールは拒否します。

Codex Reserve が Git のリセット、コミット、プッシュ、ユーザーファイルの削除、未コミット変更の破棄を自動的に行うことはありません。

## チェックポイントと再開

有効なチェックポイントは次の場所に保存されます。

```text
.codex/reserve/checkpoint.md
```

同じディレクトリに一時ファイルを書き、アトミックな rename で置き換えます。セッション単位の状態ロックにより同時フックの重複処理を防ぎ、ワークスペース単位のロックにより異なる Codex セッションからのチェックポイント書き込みを直列化します。古い有効チェックポイントがある場合は、新しいものを有効化する前に `.codex/reserve/history/` へ移動するため、有用な引き継ぎを無条件に上書きしません。新しいセッションの起動時は、有効なチェックポイントを即座に履歴へ移さず、そのまま再利用します。

自動フォールバックには次を記録します。

- 理由と観測した構造化利用率
- 復元できた最新のユーザー目標
- 現在の `git status` の項目
- 完了済みシェルツールのフックで観測したテスト／検証コマンド
- 正直な未完了作業と再開手順のひな型

ライフサイクルのメタデータだけでは、意味上どこまで完了したかを確実には推定できません。残りクォータに余裕があればチェックポイントを簡潔かつ具体的に改善するよう、セーフシャットダウン context が Codex に指示します。

次回の `SessionStart` では、`resume = true` の場合にチェックポイントのパスを注入し、最初からやり直さずリポジトリを確認して続行するよう Codex に伝えます。コマンドや破壊的操作を自動再実行することはありません。作業が実際に完了したら、チェックポイントを削除またはアーカイブしてください。

## 診断とトラブルシューティング

通常時の動作は静かです。1 回の起動だけデバッグ記録を有効にするには、次を実行します。

```bash
CODEX_RESERVE_DEBUG=1 codex
```

デバッグ JSONL は Codex のプラグインデータディレクトリに書き込まれます。記録するのはイベント、状態、実効使用率、キャッシュ使用の有無、診断メッセージです。認証情報や生のフックペイロードは記録しません。

ステータスに `usage unavailable` と表示される場合：

- `codex` が `PATH` 上にあることを確認する
- API キーのみのプロバイダーではなく、ChatGPT で Codex にサインインしていることを確認する
- 下記のステータスコマンドを実行し、秘密情報を含まない診断を確認する
- インストール済み Codex に `account/rateLimits/read` が引き続き存在することを確認する

```bash
python3 -B plugins/codex-reserve/scripts/reserve.py status --cwd .
```

フックが実行されない場合は `/hooks` を開き、現在のプラグインフック定義を信頼してください。フックの信頼情報はハッシュに対して記録されるため、プラグイン更新後は再度確認が必要です。

設定が不正な場合、そのフックでは監視をフェイルオープンし、Codex に設定エラーを表示します。報告された設定を修正または削除すれば、通常の Codex 作業は引き続き利用できます。

## v0.1 の制約

- app-server コマンドとプロトコルは 0.149.1 で利用できる最も信頼性の高い構造化 Codex インターフェースですが、CLI 上では現在も `app-server` が experimental と表示されます。将来のプロトコル変更でアダプターの更新が必要になる可能性があります。
- フックは現在のセッションの rate snapshot を直接受け取らないため、キャッシュが古い場合は短時間の app-server 読み取りを別途行います。デバウンスによりツール呼び出しごとのリクエストは避けています。
- Web Search などのホスト型ツールは `PreToolUse`／`PostToolUse` を通過しません。フックポリシーは安全策であり、完全な強制境界ではありません。
- Codex は構造化された利用上限到達データを公開しますが、モデルエラー専用のライフサイクルフックはありません。Reserve は `account/rateLimits/read` が到達状態を返したときに検出し、後続の stop／session 境界でチェックポイントを作成できますが、最後のモデルリクエストがすでに失敗した後の捕捉は保証できません。
- Codex CLI にはプラグイン独自のスラッシュコマンド登録がないため、ステータス表示には認識対象の自然言語プロンプトを使用します。
- Python はプラグインに同梱されません。Python 3.10 以降がない環境ではコマンドフックが失敗としてスキップされますが、Codex 自体は動作を継続します。
- 現在のプラグイン資料では Codex IDE 拡張機能はプラグイン非対応です。この実装は Codex CLI を対象としています。

## 開発

ランタイムおよびテスト用のサードパーティ依存関係はありません。

テストを実行します。

```bash
PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=plugins/codex-reserve/src \
  python3 -m unittest discover -s plugins/codex-reserve/tests -v
```

プラグインパッケージを検証します。

```bash
python3 /home/ubuntu/.codex/skills/.system/plugin-creator/scripts/validate_plugin.py \
  plugins/codex-reserve
```

Codex のモデルターンを開始せず、実際の構造化ステータスを読み取ります。

```bash
python3 -B plugins/codex-reserve/scripts/reserve.py status --cwd .
```

テストでは、しきい値境界、複数利用枠の最大値、無効化した利用枠とバケット、構造化緊急状態、API 欠落、不正な設定、警告／セーフポリシー、チェックポイントの保存と冪等性、再開時の注入、同時フックを確認します。

## アーキテクチャ

```text
codex-reserve/
├── .agents/plugins/marketplace.json
└── plugins/codex-reserve/
    ├── .codex-plugin/plugin.json
    ├── config.example.toml
    ├── hooks/hooks.json
    ├── scripts/reserve.py
    ├── src/codex_reserve/
    │   ├── codex_adapter.py   # app-server JSON-RPC とデバウンスキャッシュ
    │   ├── config.py          # レイヤー化された設定検証
    │   ├── state.py           # 明示的な状態機械
    │   ├── policy.py          # セーフシャットダウン時のツールポリシー
    │   ├── checkpoint.py      # アトミックなチェックポイントと履歴
    │   └── engine.py          # Codex フックアダプター
    └── tests/
```

状態、ポリシー、利用率の正規化、設定、チェックポイントのコアロジックはフック JSON から独立しています。将来 Codex API が変わっても、変更箇所をアダプターへ限定できます。

## 検証に使用した Codex 資料

- [Hooks](https://learn.chatgpt.com/docs/hooks)
- [Build plugins](https://learn.chatgpt.com/docs/build-plugins)
- [Codex App Server](https://learn.chatgpt.com/docs/app-server)
- [Use plugins](https://learn.chatgpt.com/docs/plugins)

この v0.1 実装は、インストール済みの `codex-cli 0.149.1` および対応する `openai/codex` ソースタグ `rust-v0.149.1` に対して検証しています。
