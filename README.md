# Little Agent

Skill と Tool を LLM に与えて仕事を実行する、軽量な Agent Runtime です。

Runtime は**1本**で、その上に **Chat**（人と対話する）、**A2A**（外部システムから1件の仕事を受ける）、**MCP**（MCPホストからToolとして呼ばれる）という3つの入口が載ります。LLM・Tool Loop・Skill実行・Workspace・緊急停止・usage計測は、どの入口でも同じコードです。

```text
                         Agent Runtime
                （LLM / Tool Loop / Skill / Workspace
                  / MCP client / cancellation / usage）
                 /               |                \
              Chat              A2A               MCP
   little-agent chat   little-agent serve-a2a   little-agent serve-mcp
         │                       │                    │
 会話履歴あり／永続memory可   Taskごとに独立      呼び出しごとに独立
```

さらに Runtime 自身が **MCPクライアント**でもあり、`mcp.json` に書いたMCPサーバのTool・Resource・Promptをエージェントが使えます（[MCP](#mcpmodel-context-protocol)）。

構成は6つの領域に分かれます。

| 領域 | 場所 | 役割 |
| --- | --- | --- |
| **Core Runtime** | `little_agent/agent.py`, `factory.py` | 1回の実行。system prompt構築 → tool loop → 結果 |
| **Chat** | `little_agent/session.py`, `cli.py`, `commands.py` | 会話履歴を持ち、毎ターン Runtime に渡す |
| **A2A** | `little_agent/a2a/` | Agent Card・JSON-RPC・Task・workspace grant |
| **Memory** | `little_agent/memory/` | 永続memoryの抽象。Runtimeとは疎結合 |
| **Workspace** | `little_agent/tools/base.py`, `paths.py`, `a2a/grant.py` | 読み書きできる範囲の決定と検証 |
| **Skills** | `little_agent/skills/`（loader）, `little_agent/builtin_skills/`（実装） | Skill定義とSkill Tool。coreから分離 |
| **MCP** | `little_agent/mcp/` | MCPクライアント（外部サーバのTool/Resource/Prompt）と `serve-mcp` |

Runtime 自身は実行の間に何も持ち越しません。会話を続けたい側（Chat）が履歴を保持して渡し、独立させたい側（A2A）は何も渡しません。

## 実行環境

- OS: Windowsを主対象
- Python: 3.10以上
- Shell tool: PowerShell
- LLM: OpenAI互換 Chat Completions / Responses API
- HTTP client: Python標準ライブラリの `urllib`（OpenAI SDK不使用、A2Aサーバも `http.server`）
- APIキーがない場合: 簡易ローカルフォールバックで日時取得やディレクトリ一覧のみ試せます

### OpenAI互換API

`OPENAI_BASE_URL` と `OPENAI_API_KEY` を設定すると、OpenAI互換の `/chat/completions` APIに直接HTTPでアクセスします。

```text
OPENAI_API_KEY=sk-...
OPENAI_BASE_URL=https://api.openai.com/v1
LITTLE_AGENT_MODEL=gpt-4.1-mini
```

ローカル互換サーバ（LM Studio、LiteLLM proxy、OpenRouter など）も同じ設定で使えます。

```text
OPENAI_API_KEY=dummy
OPENAI_BASE_URL=http://localhost:1234/v1
LITTLE_AGENT_MODEL=local-model-name
```

注意: このAgentはTool実行のために `tools` / `tool_calls` を使います。互換API側がtool callingに対応していない場合、通常の返答はできてもTool実行は動かない可能性があります。

Responses APIを使う場合は `.env` に `LITTLE_AGENT_API_MODE=responses` を設定し、Agentを再起動してください。省略時は従来の `chat_completions` です。`/config` で使用中の `api_mode` を確認できます。

```text
OPENAI_API_KEY=dummy
OPENAI_BASE_URL=http://192.168.11.12:8080/v1
LITTLE_AGENT_MODEL=qwen3.8-flash-next
LITTLE_AGENT_API_MODE=responses
```

Responsesモードでは `/v1/responses` にアクセスします。回答・画像入力・複数の関数呼び出しに対応し、Tool結果を送信して最終回答まで処理を続けます。reasoningは回答として表示せず、同一実行内の後続リクエストに引き継ぎます。サーバー保存や `previous_response_id` に依存せず、`store=false` で必要な履歴を毎回送信します。サーバー側にも関数呼び出しへの対応が必要です。

CLI・GUIのチャットでは、ツール呼び出しに添えられた文章とツール実行の通知を、最終回答を待たずに表示します。CLIでは `[進捗]` が付き、GUIでは処理中の会話へ順次追加されます。どちらのAPIモードでも利用でき、エージェントの切り替え後やカスタムコマンドからの実行にも適用されます。

AIはチャット専用の `report_progress` ツールで途中報告だけを行い、その後の作業を続けることもできます。通常の文章だけの応答は最終回答または確認質問として終了します。報告にも `LITTLE_AGENT_MAX_TOOL_STEPS` の回数を使うため、長い作業では必要に応じて上限を増やしてください。reasoningは表示しません。文字単位のストリーミングではなく、各AI応答の受信後に途中報告を表示します。

## 起動モード

```powershell
little-agent chat                                   # 対話。永続memoryあり
little-agent chat --no-memory                       # 対話。永続memoryなし
little-agent gui                                    # Python/TkinterのChat UI
little-agent serve-a2a --agent observer --port 8801 # A2Aサーバとして公開
little-agent serve-mcp --agent observer             # MCPサーバ（stdio）として公開
```

引数なしの `little-agent` は `chat` として起動します（`python -m little_agent` / `python main.py` も同じ）。

| | 会話履歴 | 永続memory | 1回の実行の独立性 |
| --- | --- | --- | --- |
| `chat` | セッション中は保持 | `FileMemoryStore`（読み書きする） | 会話として連続 |
| `chat --no-memory` | セッション中は保持 | `NullMemoryStore`（一切触らない） | 会話として連続 |
| `serve-a2a` | 持たない | `NullMemoryStore`（一切触らない） | Taskごとに完全独立 |
| `serve-mcp` | 持たない | `NullMemoryStore`（一切触らない） | `tools/call` ごとに完全独立 |

`--no-memory` は「保存を我慢する」モードではありません。`NullMemoryStore` が入るため、memoryファイルは**開かれもせず**、`update_workspace_memory` / `update_global_memory` Tool はそもそも存在しません。A2Aサーバも同じで、誰かの永続memoryを読み書きすることはありません。

`chat` / `serve-a2a` 共通のオプション:

| オプション | 内容 |
| --- | --- |
| `--agent <name>` | 使うAgent Profile（省略時は `default`、chatでは対話選択） |
| `--readable-path <PATH>` | ワークスペース外で**読める**パスを追加（繰り返し可）。A2Aで参照用に渡せる範囲でもある |
| `--writable-path <PATH>` | ワークスペース外で**読み書きできる**パスを追加（繰り返し可）。A2Aで作業場所として渡せる範囲でもある |

`serve-a2a` のみ: `--host`、`--port`、`--auto-approve`、`--allow-any-path`。`serve-mcp` は `--auto-approve`、`--allow-any-path` を受け付けます。

## Agent execution

チャットの1ターン、A2Aの1タスク、MCP経由で受けた1件の依頼は、共通の `Agent.run()` で処理します。図の青い枠は、フックを登録したときにコールバックが呼ばれる位置です。

```mermaid
flowchart TD
    entry["Chat（CLI・GUI） / A2A / MCP"] --> start["Agent.run() · 停止状態をリセット"]
    start --> start_hook["run_start"]
    start_hook --> prepare["MCPツールの更新確認・Skill選択<br/>依頼、履歴、必要に応じてMemoryからメッセージを組み立てる"]
    prepare --> step{"次のステップに進める？"}
    step -->|進める| llm["LLMにメッセージとツール定義を送る"]
    step -->|停止要求・上限到達| result["RunResultを作成<br/>output_schema指定時はJSONを検証"]
    llm --> calls{"ツール呼び出しがある？"}
    llm -->|リクエスト失敗| result
    calls -->|ない・最終回答| result
    calls -->|ある| tools["呼び出しごとに before_tool → 結果の確定 → after_tool<br/>ツール結果をメッセージに追加"]
    tools -->|呼び出しの処理後| step
    tools -->|処理中に停止| result
    result -->|JSON検証に失敗| error["StructuredOutputError"]
    result -->|結果を作成できた| memory["最終回答に到達し、対応するMemoryがあれば実行後処理"]
    memory --> end_hook["run_end"]
    end_hook --> done["呼び出し元に結果を返す"]
    classDef hook fill:#dbeafe,stroke:#2563eb,color:#1e3a8a
    class start_hook,tools,end_hook hook
```

ツール呼び出しを含む応答が返ると、エージェントはその応答に含まれる呼び出しを順番に処理し、結果をまとめて次のLLMリクエストに渡します。ステップ上限はこのループでのLLM呼び出し回数に適用されます。同じ応答に複数のツール呼び出しがあっても1ステップです。ツール単位の処理は [実行フック](#実行フック) を参照してください。

```python
from little_agent.agent import Agent

result = agent.run(
    "このObservationを解釈してください",
    context={"observation": {...}, "world_state": {...}},
    output_schema={"type": "object", "required": ["state_deltas"]},  # 任意
    history=None,  # 任意。Chatだけが渡す
)
result.text  # 常に文字列
result.data  # output_schema を渡したときだけ、検証済みのJSON値
```

- **Runtime自身は状態を持ちません**: 実行中のmessage履歴（user → tool_call → tool_result → …）は実行内でのみ保持され、終了時に破棄されます。
- **継続は呼ぶ側の責任**: 会話を続けたいときは `history` に過去のやり取りを渡します。Runtimeはそれを**コピーして使い、書き換えず、実行後に忘れます**。A2Aは何も渡さないので、Task同士は構造的に混ざりません。
- **context は毎回外部から**: `context` はそのまま実行用プロンプトにJSONとして差し込まれ、永続化されません。
- **確認の一括承認も実行単位**: 確認が必要なToolを一度承認すると、その実行の残りは再確認なしで進みますが、次の実行では再び確認されます。

最大Toolステップ数は `LITTLE_AGENT_MAX_TOOL_STEPS`（既定 `5`）です。

### Structured Output

`output_schema`（JSON Schema相当）を渡すと、最終出力を machine-readable な形で要求できます。

```text
LLM final output
 ↓ JSON parse（壊れたJSONは修復せず拒否）
 ↓ schema validation（little_agent/schema.py の内蔵バリデータ）
 ↓ result.data / A2AではDataPart
```

- schemaはsystem promptにも提示しますが、**特定LLMのstructured-output機能には依存せず、必ずlittle_agent側で検証**します。
- パース失敗・検証失敗は `StructuredOutputError` になります（A2Aでは `failed` タスク）。曖昧な結果を推測して返すことはしません。
- schemaを渡さない通常実行は、従来どおりテキストを返します。

内蔵バリデータが扱うキーワード: `type`（単数/配列）、`enum`、`const`、`properties`、`required`、`additionalProperties`、`items`、`minItems`/`maxItems`、`minLength`/`maxLength`、`minimum`/`maximum`、`anyOf`/`oneOf`/`allOf`。未知のキーワードは無視します。

## Memory

Agent Core は永続memoryを直接知りません。`MemoryStore` を1つ持ち、そこに3つのことだけを聞きます。

```text
MemoryStore
├─ FileMemoryStore   … markdownファイルに保存する（chat 既定）
└─ NullMemoryStore   … 何も持たない（chat --no-memory / A2A）
```

| 呼び出し | 内容 |
| --- | --- |
| `sections()` | system promptに差し込む見出しと本文 |
| `tools()` | memoryを書き換えるTool |
| `learn()` | セッションを要約して恒久プロファイルに落とす |

`NullMemoryStore` はこの3つすべてに「無い」と答えるので、memory機能はコードから消えるのではなく**その実行に存在しなくなります**。

`FileMemoryStore` が扱うファイル:

| ファイル | 内容 | 誰が書くか |
| --- | --- | --- |
| `{workspace}/memory.md` | このワークスペース固有の記憶 | `update_workspace_memory` Tool / 人が直接編集 |
| `~/.little_agent/memory.md` | 全ワークスペース共通の記憶 | `update_global_memory` Tool / 人が直接編集 |
| `{workspace}/profile.md` | 会話から自動抽出したワークスペース像 | セッション終了時と `/remember` |
| `~/.little_agent/profile.md` | 会話から自動抽出したユーザー像 | セッション終了時と `/remember` |

前2つは「意図して書く」memory、後2つは auto-learning（reflection）が更新するプロファイルです。グローバル側のパスは `LITTLE_AGENT_GLOBAL_MEMORY_PATH` / `LITTLE_AGENT_GLOBAL_PROFILE_PATH`、auto-learningの有無は `LITTLE_AGENT_AUTO_LEARNING` で変えられます。

## Workspace

すべてのファイル操作は、明示的に許可された範囲の内側に制限されます。

```text
readable  = workspace + LITTLE_AGENT_READABLE_PATHS + LITTLE_AGENT_WRITABLE_PATHS
writable  = workspace + LITTLE_AGENT_WRITABLE_PATHS
```

- 区切りはWindowsなら `;`、それ以外は `:`。相対パスはワークスペース基準です。
- ディレクトリを指定すればその配下すべて、単一ファイルを指定すればそのファイルだけが対象になります。
- 到達できる範囲は、そのまま**A2Aで他エージェントに渡せる範囲**になります（[workspace / allowed_paths](#ワークの受け渡し先を指定するworkspace--allowed_paths)）。書けるパスは作業場所として、読めるパスは参照用として渡せます。
- 有効な範囲は system prompt にも出るので、モデルは自分がどこまで触れるかを知った上で動きます。

### ワークスペースの指示ファイル

作業ルールはワークスペース直下の `agent.md` に UTF-8 の Markdown で書けます。`AGENTS.md` も使えます。両方ある場合は `agent.md` を優先します。
Chat・A2A・MCP は実行ごとにそのワークスペースの指示を読み込みます。チャット中に編集した内容は次のターンから反映されます。

### 会話中のディレクトリ追加

CLI・GUIのどちらでも、起動し直さずに作業範囲を追加できます。

```text
/add_directory "D:\projects\追加の作業場所"
/add_directory --read-only "D:\reference\参考資料"
```

省略時は読み書き可能です。既存のディレクトリのみ追加でき、相対パスはworkspace基準、
`~` はホーム基準で解決します。空白・日本語・Windowsのバックスラッシュを含むパスに対応します。
実際のworkspaceやカレントディレクトリは変更しません。フォルダーを作成するコマンドではありません。
`/config` で現在の範囲を確認できます。

エージェントからは `add_directory(path, access="read"|"write")` Toolを使えます。
このToolは、一括承認済み・通常Toolの確認を無効化している場合も、追加ごとに人間に確認します。
人間が直接入力した `/add_directory` とGUIのフォルダー選択は、その明示操作で範囲を追加します。

追加はその会話の後続Toolに即時反映し、`/agent` 切り替え・`/clear` 後も維持します。
設定ファイルや環境変数は書き換えず、新しい会話・再起動・他の会話には引き継ぎません。
Agent Profileの `core_tools` 許可リストでは `add_directory` も制限できます。
A2A/MCPで実行される非対話タスクは、このToolで自分の権限を拡張できません。
委譲元のA2Aパス検査には追加分も反映しますが、委譲先の許可範囲は引き続き別途検査します。
外部MCPサーバの権限・起動設定や、PowerShell/Skillスクリプト自体のOS権限は変更しません。

## Tool仕様

Toolは `little_agent/tools` に実装します。各Toolは次の属性とメソッドを持ちます。

- `name`: Tool名
- `description`: LLMに渡す説明
- `parameters`: JSON Schema形式の引数定義
- `requires_confirmation`: 実行前確認が必要か
- `run(context, **kwargs)`: Tool実行本体

Core Tool:

| Tool | 内容 | 確認 |
| --- | --- | --- |
| `add_directory` | 対話中のアクセス可能ディレクトリを追加 | 毎回必要（通常の一括承認の対象外） |
| `list_dir` | ディレクトリ一覧 | 不要 |
| `read_file` | UTF-8テキストファイルを読む | 不要 |
| `write_file` | UTF-8テキストファイルを書く | 必要 |
| `append_to_file` | テキストファイルに追記 | 必要 |
| `move_file` / `delete_file` | ファイルの移動・削除 | 必要 |
| `search_files` | 文字列検索 | 不要 |
| `run_powershell` | PowerShellコマンドを実行 | 必要 |
| `fetch_url` | http(s) URLの取得 | 不要 |
| `delegate_task` | サブタスク1件をA2Aで別のエージェントに委譲 | 必要 |
| `delegate_tasks` | 独立した複数サブタスクをA2Aで**並列**委譲 | 必要 |

memory ONのchatではこれに `update_workspace_memory` / `update_global_memory` が加わります（MemoryStoreが供給するので、他のモードには存在しません）。

MCPサーバが設定されていれば、そのToolが `mcp__<server>__<tool>` として、Resourceを持つサーバがあれば `list_mcp_resources` / `read_mcp_resource` が加わります（[MCP](#mcpmodel-context-protocol)）。

どのCore Toolを使えるかは Agent Profile の `core_tools` で絞れます（`delegate_task` / `delegate_tasks` も対象）。

### PowerShell実行の安全仕様

`run_powershell` はワークスペースをカレントディレクトリとして実行し、`Remove-Item` / `rm` / `rmdir` / `del` / `Format-Volume` / `Stop-Computer` / `Restart-Computer` / `Set-ExecutionPolicy` などの破壊的トークンを簡易ガードでブロックします。完全なサンドボックスではありません。

## Skills

Skillは **`little_agent/builtin_skills/` に同梱**され、pipでコードと一緒にインストールされます。Skillは**workspaceのデータではなくRuntimeの資源**なので、作業ディレクトリをどこに向けてもSkillが消えることはありません。

Skill実装とCore Runtimeは分離されており、Skill Loader だけが両者をつなぎます。

```text
little_agent/
├─ agent.py
├─ ...
├─ skills/               # Skillの読み込み機構（core側）
│  ├─ loader.py
│  ├─ models.py
│  └─ script_tool.py
│
└─ builtin_skills/       # 同梱Skillの実装（データ側／パッケージに同梱）
   ├─ file-manager/
   ├─ python-coder/
   ├─ windows-operator/
   ├─ excel-file/
   ├─ ppt-file/
   └─ ...
```

- Core Runtime に個別Skillの依存を足すことはしません。Skillスクリプトも `little_agent` を import しません（依存は一方向）。
- 新しいSkillの追加はフォルダを足すだけで、coreの変更も登録作業も不要です。
- 外部リポジトリ化やgit submodule化はしていません。

### Skillライブラリの探索順序

```text
1. LITTLE_AGENT_SKILL_LIBRARY_DIR   … 明示指定。最優先
2. <workspace>/.agents/skills       … 共通のAgent Skills配置規約
3. <workspace>/skills               … 従来のプロジェクト内ライブラリ
4. little_agent/builtin_skills/      … 同梱のBuiltin Skills
```

- **1** は存在しないパスを指していても採用します（typoが黙って無視されず、空ライブラリとして表面化するため）。相対パスはworkspace基準です。
- **2・3** はプロジェクト固有のSkillライブラリを持ちたいときに使います。存在しなければ次へ進みます。
- **4** が既定です。`LITTLE_AGENT_WORKSPACE` を別ディレクトリに向けても、Builtin Skillsはそのまま使えます。

起動時にどこから読んだかを表示します。

```text
Skills: C:\Users\me\...\little_agent\builtin_skills (built-in)
Skills: D:\my-project\skills (workspace)
Skills: D:\shared\skill-library (configured)
```

括弧内は探索順序のどの段が採用されたかで、設定が効いているかを一目で確認できます。

**Skillが0件のときは黙って起動しません。** 探した場所・存在しなかったディレクトリ・プロファイルが要求したSkill名を挙げて警告します（`"skills": []` と明示したプロファイルは意図的な選択なので警告しません）。

### SKILL.md

[Agent Skills仕様](https://agentskills.io/specification) のYAML frontmatterと自由なMarkdown本文を読み込みます。
特定の見出し名や `tools.json` は必須ではありません。

```markdown
---
name: via-analysis
description: Viaの断面形状と計算モデルの適用可否を確認する。形状比較や抵抗計算の依頼で使用する。
license: MIT
compatibility: Requires Python 3.10 or later
metadata:
  version: "1.0"
---

# Viaの計算手順

1. 資料の断面形状を確認する。
2. [適用条件](references/model.md) を必要に応じて読む。
3. 不明な条件は人間に確認する。
```

`name` と `description` は必須です。`name` は親ディレクトリと一致する小文字・数字・ハイフンの
1〜64文字（連続ハイフン・先頭末尾ハイフンは禁止）、`description` は1〜1024文字です。
`license`、`compatibility`（1〜500文字）、文字列→文字列の `metadata`、
空白区切りの文字列 `allowed-tools`（実験的）も読み取ります。
`allowed-tools` は参照情報であり、Toolの実行権限や人間の確認を自動的に解除しません。
YAMLはPyYAMLの安全なローダーで解析し、複数行・引用符・コロンを含む値を扱います。
不正なYAMLや必須情報の欠落は警告してスキップし、名前などの形式上の違反は警告付きで読み込みます。

### 段階的な読み込み

[公式クライアント実装ガイド](https://agentskills.io/client-implementation/adding-skills-support) に沿い、
まずAgent Profileで利用可能なSkillの名前と説明を、現在の依頼・会話とともに選択用LLMへ渡します。
選択された最大3件だけの本文を実行時に展開します。APIキーが未設定の場合や選択に失敗した場合は、
依頼とcontextのキーワード照合で選びます。選択時のトークンもusageに記録します。
実行中のモデルにはSkillの名前・説明・場所の一覧も渡すため、必要に応じて別のSkillを追加で読み込めます。

1. モデルが必要なSkillを選び `read_skill(name="via-analysis")` を呼ぶと、本文全体と基準ディレクトリを返します。
2. 本文中の相対参照はSkillディレクトリ基準です。
   `read_skill(name="via-analysis", path="references/model.md")` で必要なテキスト資料だけを読めます。
   通常のworkspace外にあるインストール済みSkillも、Skill用の読み取り範囲内で参照できます。
3. `scripts/`、`references/`、`assets/` などのファイルは一覧だけを示し、内容は先読みしません。
   `scripts/` の実行は既存の実行Toolを使用し、引き続きホストの許可・確認に従います。
4. 明示指定や `read_skill` で活性化したSkillはChatSessionが名前を保持し、次の会話ターンでも許可されている本文を再注入します。
   独立したAgent実行やA2Aタスクには持ち越しません。`/clear` で活性化状態も消します。

人間は `$via-analysis` をメッセージに含めるか、`/skill via-analysis <依頼>` で明示的に活性化できます。
`/skills <name>` は内容の表示用です。Skillの本文、一覧、任意の `tools.json` はターン開始時に更新します。
`read_skill` が読めるのはプロファイルで選択されたSkillのファイルだけです。
パストラバーサルやSkill外に出るsymlinkは拒否し、書き込み権限は追加しません。
同名Skillの上書きはフォルダー単位で行い、下位のSkillから実行コードだけを混ぜません。

同梱Skillはハイフン区切りの標準名へ移行しています。既存プロファイルの `excel_file` などは
`excel-file` の別名として受け付けます。旧来の `# name` / `## Description` 形式も
警告付きで継続して読み込み、本文を省略しません。新規作成・移行時はfrontmatter形式を使用してください。
`/skills` で解析エラーや上書きの診断情報を確認できます。

### Skill Script Tool仕様

以下の `tools.json` とJSON入出力プロトコルはLittle Agent独自の任意拡張です。
標準形式のSkillにこのファイルやプロトコルを要求しません。

Skillは `tools.json` と `scripts/` を持つことで、coreに実装を追加せずにToolを提供できます。

```text
skills/<skill_name>/
  SKILL.md
  tools.json
  scripts/
    tool_script.py
```

スクリプトには標準入力で以下のJSONが渡されます。

```json
{
  "tool": "tool_name",
  "workspace": "C:/path/to/workspace",
  "readable_paths": ["C:/path/to/reference"],
  "writable_paths": ["C:/path/to/shared"],
  "arguments": {}
}
```

スクリプトは標準出力に以下のJSONを返します。画像をモデルに渡す場合は `images` にdata URIの配列を含めます（任意）。

```json
{
  "ok": true,
  "content": "result text",
  "images": ["data:image/png;base64,..."]
}
```

標準入出力は**両側ともUTF-8に固定**されるので、日本語を返すSkillもコンソールのコードページに影響されません。`scripts/` の外を指すスクリプトを書いたmanifestは読み込み時に拒否されます。

`skills/<skill_name>` フォルダをコピーするだけで、Skillの説明・Tool定義・実行ロジックをまとめて移動できます。

### 同梱Skill

| Skill | 内容 |
| --- | --- |
| `file-manager` | ファイル探索・読み書き・検索 |
| `python-coder` | Python実装・調査・実行確認 |
| `windows-operator` | Windows/PowerShell操作 |
| `excel-file` | `.xlsx` の読み取りと簡易作成（`read_excel` / `write_excel`） |
| `ppt-file` | `.pptx` のテキスト読み取りと簡易作成（`read_ppt` / `write_ppt`） |
| `grill-to-understand` | Excelや文書を調査し、専門家への質問から読解用Skillを作成 |
| `grill-to-understand-ppt` | PowerPointの構造・図表・論理を調査し、専門家への質問から読解用Skillを作成 |
| `workspace-harness` | 「1タスク=1フォルダ」のファイルシステム型タスクハーネス。人がエリアを統制し、AIはその中で作業する |
| `project-manager` | `data/projects.json` による依存関係付きプロジェクト/タスク管理。ローカルWebビューアで人も編集できる |
| `agent-manager` | Agent Profile（`agents/<name>/agent.json`）の作成・編集 |
| `skill-creator` | ポータブルSkillの作成、雛形生成、簡易検証（`create_skill` / `validate_skill`） |
| `datetime` | 現在日時・曜日・タイムゾーンの取得 |
| `git` | gitリポジトリの状態確認・差分・コミット |
| `screen-capture` | PC画面のスクリーンショット取得（Vision対応モデルへ画像を直接渡す） |
| `computer-use` | マウス/キーボードによるPC操作 |
| `outlook-email-extractor` | Outlookからのメール抽出 |

Officeファイル系は外部ライブラリなしでOffice Open XMLを扱います（`.xls` / `.ppt` は非対応、読み取りと簡易新規作成が中心）。`screen-capture` は `mss` + `Pillow`、`computer-use` は `pyautogui` が必要です。`project-manager` のビューアは `skills/project-manager/scripts/viewer.py` としてSkillフォルダ内に同梱されています（coreには入っていません）。

`project-manager` のビューアのポートは `LITTLE_AGENT_VIEWER_PORT`（既定 `8765`）で変えられます。`workspace-harness` は `tasks/`（`LITTLE_AGENT_TASKS_DIR`）と `shared/`（`LITTLE_AGENT_SHARED_DIR`）を使います。リポジトリにサンプルが入っています。これらはworkspace側に作られ、無ければ自動生成されます。

## Agent Profile

Agent Profile は「**そのエージェントが何のSkillとToolを使えるか**」を定義する能力contractです。Runtime側は profile を読むだけで、書き換えません。

```text
little_agent/builtin_skills/ # ライブラリ: 同梱スキルのマスター
agents/                     # 各エージェント（.gitignore 対象。運用側のデータ）
  observer/
    agent.json
  planner/
    agent.json
  evaluator/
    agent.json
    skills/                 # 任意: このエージェント専用のスキルフォルダ
```

`agent.json`（`null` / 省略は env・既定へフォールバック）:

```json
{
  "name": "observer",
  "description": "観測結果の解釈だけを行うエージェント",
  "model": null,
  "workspace": "../../projects/observations",
  "skill_dirs": ["skills", "../../shared/skills"],
  "skills": ["datetime", "file-manager"],
  "core_tools": ["read_file", "list_dir"],
  "max_tool_steps": null,
  "require_confirmation": null,
  "mcp_servers": ["filesystem"]
}
```

- `workspace` … ファイル操作やシェルの実行に使う作業ディレクトリ。省略時は `LITTLE_AGENT_WORKSPACE`。必要なディレクトリは起動時に作成します。A2A・MCPではここを作業先の既定に使い、承認されたタスク単位のworkspace指定を優先します。
- `skill_dirs` … `SKILL.md` を持つSkillフォルダが入った検索先の一覧。上から順に検索し、同名Skillは先に見つかったものを使います。指定するとこの一覧を使用し、`[]` を指定するとSkillの読み込みを無効にします。
- `skills` … Skill名の許可リスト。`skill_dirs` がある場合は、その検索先のSkillを絞り込みます。`skill_dirs` が省略された場合は従来どおり、`agents/<name>/skills/` を優先し、`skills` に指定した名前は共有ライブラリからも探します。両方を省略した場合はエージェント自身の `skills/` にあるSkillを使います。
- `core_tools` … Core Toolの許可リスト。省略で全Core Tool有効。`delegate_task` / `delegate_tasks` もこのリストで制御できるので、**委譲機能はRuntimeに常に存在し、使わせるかはProfileが決める**構成になります。
- `mcp_servers` … `mcp.json` で定義したMCPサーバのうち、このエージェントが使ってよいものの名前。**省略すると使いません**（MCPサーバはワークスペースの外に手が届くので、プロファイルごとに明示的にopt-inします）。
- `description` と有効なSkillは、A2A Agent Card の説明・`skills` としてそのまま公開されます。

組み込みの `default` エージェント（予約名。`library` / `none` / `-` も同義）はライブラリ全体＋全Core Tool＋`mcp.json` の全MCPサーバを意味します。何も指定しなければこれで動きます。

`workspace` と `skill_dirs` は絶対パス・`~`・相対パスを使用できます。相対パスは `agent.json` のあるフォルダが基準です。CLIの `/agent` やGUIで切り替えると、作業先とSkillが切り替わります。現在の指定は `/config` で確認できます。会話履歴とメモリストアはチャット内で共有され、ファイルメモリは起動時に選んだエージェントのworkspaceに保存されます。

エージェント名は `LITTLE_AGENT_AGENT` または `--agent <name>` で選びます。

## A2A（Agent2Agent）プロトコル

Little Agent の外部インタフェースは A2A です。Agent Card による発見と JSON-RPC 2.0 によるタスク実行という標準の手順に載っているため、**Little Agent 以外のA2A対応エージェントとも相互運用**できます。

| 対応範囲 | 内容 |
| --- | --- |
| プロトコル版 | `0.3.0`（`protocolVersion`） |
| Agent Card | `/.well-known/agent-card.json`（旧 `/.well-known/agent.json` も配信） |
| トランスポート | JSON-RPC 2.0 over HTTP（`preferredTransport: JSONRPC`） |
| メソッド | `message/send`、`tasks/get`、`tasks/cancel` |
| Part | `TextPart` と `DataPart`（入力・出力とも） |
| タスク状態 | `submitted` / `working` / `completed` / `canceled` / `failed` |
| 作業場所 | metadata で `workspace`（読み書き）/ `allowed_paths`（読み取りのみ）を要求可。サーバ側で権限種別ごとに検証 |
| 認可 | `LITTLE_AGENT_A2A_TOKEN` による Bearer トークン |
| 未対応 | `message/stream`（SSE）は `-32004 UnsupportedOperation`、`tasks/pushNotificationConfig/*` は `-32003 PushNotificationNotSupported` |

A2Aタスク1件が Agent 実行1回に対応します。タスクごとに新しいエージェントを構築し、履歴を渡さず、`NullMemoryStore` を与えるので、**タスク間でコンテキストも記憶も共有されません**。

SSEとpush通知はどちらも仕様上optionalで、Agent Cardで `false` と宣言しています。現在の設計では委譲が1回のブロッキングTool呼び出しなので、逐次出力の消費者がおらず、クライアントはタスクの間ずっと生きている前提です。非同期委譲を入れる段階になったら再検討します。

### サーバとして公開する

```powershell
little-agent serve-a2a --agent observer --port 8801
# または
python -m little_agent.a2a.serve --agent observer --port 8801
```

- サーバは既定で `127.0.0.1` のみにバインドします。`LITTLE_AGENT_A2A_TOKEN` を設定すると Bearer トークン必須になり、Agent Card の `securitySchemes` に公開されます（カード自体は発見のため公開のまま）。
- サーバ側には確認プロンプトを出せる人間がいないため、**確認が必要なToolは既定で拒否**します。許可するには `--auto-approve` または `LITTLE_AGENT_A2A_AUTO_APPROVE=true`。
- `tasks/cancel` はそのタスクの停止フラグを立て、Tool実行の合間でエージェントを中断させます（緊急停止ホットキーと同じ仕組み）。

### 構造化データの受け渡し

`message/send` の parts には TextPart と DataPart のどちらも渡せます。

**テキストだけ**:

```json
{"parts": [{"kind": "text", "text": "READMEを要約して"}]}
```

**構造化入力**: DataPart で `instruction` / `context` / `output_schema` を明示できます。

```json
{
  "parts": [
    {
      "kind": "data",
      "data": {
        "instruction": "このObservationを解釈してください",
        "context": {"observation": {}, "world_state": {}},
        "output_schema": {
          "type": "object",
          "properties": {
            "state_deltas": {"type": "array"},
            "confidence": {"type": "number"}
          },
          "required": ["state_deltas", "confidence"]
        }
      }
    }
  ]
}
```

- これらのキーを持たない DataPart は、そのまま `context` にマージされます（TextPart で指示、DataPart でデータ、という組み合わせが可能）。
- TextPart と DataPart の `instruction` が両方ある場合は連結されます。
- 指示が1つも無い場合は `-32005 ContentTypeNotSupported` になります。

**結果**: `output_schema` を指定した実行は、artifact が DataPart で返ります。指定しない実行は TextPart です。

```json
{"parts": [{"kind": "data", "data": {"state_deltas": [], "confidence": 0.91}}]}
```

Skill名を直接指定する独自パラメータはありません。能力の境界は Agent Profile で表現し、Profile内でのSkill自動選択に任せます。

### ワークの受け渡し先を指定する（workspace / allowed_paths）

「この案件フォルダで作業して」「共有ドライブのこの資料も見ていい」という**作業場所ごと**の受け渡しができます。`workspace` と `allowed_paths` はA2Aメッセージの metadata（`littleAgent/workspace` / `littleAgent/allowedPaths`）に載り、受け取った側は**自分の設定に照らして検査**してから、そのタスク専用の作業範囲として採用します。理解しない相手はmetadataを無視して自分のワークスペースで動くだけなので、相互運用性は壊れません。

**2つは権限が違います。**

| 項目 | 相手に与える権限 | 意味 |
| --- | --- | --- |
| `workspace` | **読み書き** | 相手がそのタスクで作業する場所。成果物はここに置く |
| `allowed_paths` | **読み取りのみ** | その外にある参照資料。渡した資料を相手に書き換えられることはない |

```jsonc
// delegate_task の引数
{
  "task": "reports/q3 の下書きを仕上げて 売上.xlsx の数字と突き合わせて",
  "agent": "office",
  "workspace": "reports/q3",                 // 作業場所（読み書き）。相対パスでよい
  "allowed_paths": ["D:\\shared\\売上.xlsx"]  // 参照だけ（読み取り専用）
}
```

- `workspace` を渡すと、相手はそのディレクトリを**そのタスクのワークスペース**として動きます（相対パスのTool引数もそこ基準）。ディレクトリが無ければ作成されます。省略すると相手自身のワークスペースのままです。
- `allowed_paths` はワークスペース**外**を読むための例外リストです。書き込みは通らないので、成果物は `workspace` の側に作らせます。渡さなければ相手側の設定のままで、上書きしません。
- 相手自身の `LITTLE_AGENT_WRITABLE_PATHS` は grant では変わりません。渡せるのは「どこで作業するか」と「何を参照してよいか」だけです。
- `delegate_tasks` でもサブタスクごとに同じ2つを指定できます（案件フォルダ別に並列で走らせられます）。
- タスクが終われば効力も終わります。1タスク＝1エージェントなので、他のタスクには漏れません。

**渡せる範囲**（同じ検査を、権限種別ごとに2回行います）:

| 渡すもの | 渡す側・受け取る側とも、この範囲に収まっていること |
| --- | --- |
| `workspace` | 自分の**書き込み可能**な範囲（ワークスペース＋`LITTLE_AGENT_WRITABLE_PATHS`） |
| `allowed_paths` | 自分の**読み取り可能**な範囲（上記＋`LITTLE_AGENT_READABLE_PATHS`） |

1. **渡す側** … 上の表に収まらないものは渡せません。委譲を経由して自分の権限を広げることはできません。読むだけのパスは参照用としては渡せますが、作業場所にはできません。
2. **受け取る側** … 受け取ったパスを、サーバ自身の設定（起動時の `--writable-path` / `--readable-path` を含む）に照らして同じように検査し、外れていれば `-32602 InvalidParams` で断ります。grantを一切受け付けない設定のサーバも同じくエラーを返します。

渡す側の検査に落ちたサブタスクは**送信前に**失敗し、受け取る側に断られたサブタスクも**相手が作業を始める前に**失敗します。どちらも理由（どのパスが、読み取り／書き込みどちらの許可範囲から外れたか）がそのままToolの結果に返ります。

ローカルプロファイルへの委譲では、自動起動する子サーバに親と同じワークスペースと許可パスを引き継ぐので、親が到達できる場所はそのまま渡せます。手動で起動するサーバは次のように許可範囲を決めます。

```powershell
# 案件フォルダを作業場所として渡せるようにする（読み書き）
little-agent serve-a2a --agent office --port 8801 --writable-path D:\projects
# 共有ドライブは参照だけ渡せるようにする（読み取り専用）
little-agent serve-a2a --agent office --port 8801 --readable-path D:\shared
# 信頼できる自分専用サーバなら、検査自体を外すこともできる（既定はオフ）
python -m little_agent.a2a.serve --port 8801 --allow-any-path
```

### クライアントとして委譲する（delegate_task / delegate_tasks）

Core Tool の `delegate_task`（1件）と `delegate_tasks`（複数を並列）がA2Aクライアントです。Agent Cardを取得し、`message/send` を送り、`tasks/get` で終了状態までポーリングして、artifact を親に返します。

`delegate_task` の引数:

| 引数 | 内容 |
| --- | --- |
| `task` | 相手エージェントへの完結した指示（コンテキストは共有されないので必要な情報を全部入れる） |
| `agent` | 任意。ローカルのプロファイル名、または設定済みリモートピア名。省略すると `default` |
| `agent_url` | 任意。A2Aエージェントのベースを直接指定（例 `http://127.0.0.1:8801/`）。`agent` より優先 |
| `background` | 任意。作業前に渡す前提・素材 |
| `workspace` | 任意。相手がこのタスクで作業する（読み書きする）ディレクトリ |
| `allowed_paths` | 任意。そのワークスペース外で相手が**読んで**よい参照ファイル・ディレクトリの配列 |

`delegate_tasks` は同じ形のオブジェクトの配列を取り、それぞれを独立したA2Aタスクとして同時に走らせます。

- 同時実行数の上限は `LITTLE_AGENT_MAX_PARALLEL_DELEGATIONS`（既定 `4`）。
- 結果は**依頼した順**に `[1/3] peer '...' — completed` の形で並び、先頭に完了/失敗の件数サマリが付きます。
- **部分失敗を許容**します。全滅したときだけTool全体がエラーになります。
- 依存関係のあるサブタスクを1回の `delegate_tasks` に入れてはいけません。その場合は `delegate_task` を順に呼びます。

委譲先の解決:

- **リモートピア** … `LITTLE_AGENT_A2A_PEERS`（`name=url,name2=url2` 形式）に登録したエージェント、または `agent_url` で直接指定したエージェント。相手はA2A準拠であれば実装は問いません。
- **ローカルプロファイル** … `agents/` のプロファイル名を渡すと、初回の委譲時にローカルのA2Aサーバを空きポートで自動起動し、以降のセッション中は再利用します（終了時に自動停止）。

委譲の深さは message の metadata（`littleAgent/delegationDepth`）で相手に伝わり、無限の連鎖を防ぎます。`LITTLE_AGENT_MAX_DELEGATION_DEPTH`（既定 `2`、`0` で委譲を無効化）で調整します。委譲待ちの間に緊急停止ホットキーを押すと、待機を打ち切って相手のタスクを `tasks/cancel` で取り消します。

## MCP（Model Context Protocol）

Little Agent は MCP の**クライアント**と**サーバ**の両方になれます。A2A と同じく標準ライブラリだけで実装しています（MCP SDK 不使用）。

| 対応範囲 | 内容 |
| --- | --- |
| プロトコル版 | `2025-06-18`（`2025-03-26` / `2024-11-05` のサーバとも接続可） |
| トランスポート | stdio（子プロセス）、Streamable HTTP（JSON応答 / SSE応答、`Mcp-Session-Id`） |
| クライアント機能 | Tools（ページング、text / image / resource / structuredContent / isError）、Resources（list / templates / read）、Prompts（list / get）、Roots（workspace と許可パスを返す）、ping、`notifications/tools/list_changed`、タイムアウト時の `notifications/cancelled` |
| 未対応 | Sampling、Elicitation（capabilityを宣言しないので、準拠サーバは要求してきません）、HTTPのGETによるサーバ発ストリーム、OAuth認可フロー（`headers` で静的トークンを渡す形のみ） |

### MCPサーバを使う（mcp.json）

`mcp.json` に MCP サーバを書くと、起動時に接続してそのToolをエージェントに渡します。書式は Claude Desktop / Claude Code / Cursor などと共通の `mcpServers` 形式なので、定義をそのまま持ってこられます。

```json
{
  "mcpServers": {
    "filesystem": {
      "command": "npx",
      "args": ["-y", "@modelcontextprotocol/server-filesystem", "D:\\projects"]
    },
    "issues": {
      "url": "https://mcp.example.com/mcp",
      "headers": {"Authorization": "Bearer ${ISSUES_TOKEN}"},
      "require_confirmation": false,
      "tools": ["search_issues", "get_issue"]
    }
  }
}
```

| キー | 内容 |
| --- | --- |
| `command` / `args` / `env` / `cwd` | stdioサーバ。子プロセスとして起動（`cwd` 既定はワークスペース）。`npx` などは PATH から解決（Windowsの `npx.cmd` も可） |
| `url` / `headers` | Streamable HTTPサーバ |
| `require_confirmation` | Tool実行前に確認するか（既定 `true`） |
| `tools` | 公開するTool名の許可リスト（省略で全部） |
| `disabled` | 定義を残したまま起動しない |
| `timeout` | 1リクエストの待ち時間（秒、既定 `60`） |

- `args` / `env` / `headers` / `url` / `cwd` の `${NAME}` は環境変数で置き換えます。秘密情報をファイルに書かずに済みます。
- 読む場所は `~/.little_agent/mcp.json`（`LITTLE_AGENT_GLOBAL_MCP_CONFIG`）→ `<workspace>/mcp.json`（`LITTLE_AGENT_MCP_CONFIG`）の順で、同じ名前はワークスペース側が勝ちます。
- 接続はプロセス内で共有されます。chat の各ターン、`/agent` の切り替え、A2Aの各Taskが同じ接続を使い、終了時に閉じます（stdioサーバは停止）。
- 起動に失敗したサーバは起動時に警告して除外し、エージェント自体はそのまま動きます。

エージェントから見ると:

- 各Toolは `mcp__<server>__<tool>` という名前のToolになります（説明の先頭に `[MCP <server>]`）。Tool名が衝突することはありません。
- Resourceを持つサーバがあると `list_mcp_resources`（一覧）と `read_mcp_resource`（URI指定で読む）が加わります。画像は Vision 対応モデルにそのまま渡ります。
- サーバが `initialize` で返した `instructions` は system prompt に入ります。
- サーバが `tools/list_changed` を通知すると、次の実行の前にTool一覧を取り直します。
- サーバから `roots/list` を聞かれると、ワークスペースと許可パスを `file://` URI で答えます。

**MCPサーバはワークスペースの外にあります。** サーバが何に触れるかはサーバ自身とその起動方法が決めることで、Little Agent のパス制限は及びません。そのため:

- MCP Tool は既定で**実行前に確認**します（`require_confirmation: false` で外せます）。A2A / `serve-mcp` では、確認が必要なToolは `--auto-approve` が無い限り拒否されます。
- 名前付きの Agent Profile は `mcp_servers` に書いたサーバしか使えません（`default` エージェントは全サーバ）。

chat では `/mcp` で状態を確認できます。

| コマンド | 動作 |
| --- | --- |
| `/mcp` | サーバ一覧（状態・トランスポート・Tool数・エラー） |
| `/mcp tools [server]` | MCP Tool の一覧 |
| `/mcp resources [server]` | Resource / Resource Template の一覧 |
| `/mcp prompts [server]` | Prompt の一覧と引数 |
| `/mcp prompt <server> <name> [key=value ...]` | MCP Prompt を取得して、その内容をエージェントに送る |
| `/mcp reconnect <server>` | サーバに接続し直す（失敗したサーバの再試行にも） |

### MCPサーバとして公開する（serve-mcp）

```powershell
little-agent serve-mcp --agent office
```

エージェント自身を stdio の MCP サーバとして公開します。Claude Desktop / Claude Code / IDE など任意の MCP ホストから、ほかのToolと同じように仕事を渡せます。

```json
{
  "mcpServers": {
    "office": {
      "command": "little-agent",
      "args": ["serve-mcp", "--agent", "office"],
      "env": {"LITTLE_AGENT_WORKSPACE": "D:\\work"}
    }
  }
}
```

公開されるToolは `run_task` の1つです。

| 引数 | 内容 |
| --- | --- |
| `instruction` | 必須。完結した指示 |
| `context` | 任意。この呼び出し用の構造化データ |
| `output_schema` | 任意。JSON Schema。指定すると検証済みJSONが `structuredContent` で返ります |
| `workspace` | 任意。この呼び出しで作業する（読み書きする）ディレクトリ |
| `allowed_paths` | 任意。ワークスペース外で**読んで**よいパスの配列 |

- A2Aと同じく、呼び出しごとに新しいエージェントを作り、履歴を渡さず、`NullMemoryStore` を与えます。呼び出し間でコンテキストも記憶も共有しません。
- `workspace` / `allowed_paths` は A2A の [workspace / allowed_paths](#ワークの受け渡し先を指定するworkspace--allowed_paths) と同じ検査（書き込み可能範囲／読み取り可能範囲）を通ります。外れていればTool エラーになります。
- 確認が必要なToolは既定で拒否します（`--auto-approve` / `LITTLE_AGENT_MCP_AUTO_APPROVE=true` で許可）。検査を外す `--allow-any-path` / `LITTLE_AGENT_MCP_ALLOW_ANY_PATH` もあります。
- `notifications/cancelled` を受けると、その呼び出しのエージェントを Tool 実行の合間で止めます。
- stdout はプロトコル専用です。Runtime が出すそのほかの表示はすべて stderr に回ります。

## セットアップ

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -e .[dev]
Copy-Item .env.example .env
```

設定は `.env`（または環境変数）で行います。項目の一覧と説明は `.env.example` を参照してください。

## Chat

```powershell
little-agent chat
little-agent chat --no-memory
```

`>` プロンプトで入力します。**会話は続きます**（前のターンの内容は次のターンでも参照できます）。一方で、Tool実行の途中経過は次のターンには持ち越しません — 残るのはユーザー発言とAgentの最終回答だけです。

### PythonのChat GUI

```powershell
little-agent gui
little-agent gui --agent office
little-agent gui --no-memory
little-agent gui --readable-path D:\reference --writable-path D:\outputs
```

標準ライブラリのTkinterを使うローカルのデスクトップアプリです。ブラウザやWebサーバは不要です。
CLIと同じ `.env`・Agent Profile・ChatSession・MCP・Memoryを使用します。
`LITTLE_AGENT_MEMORY_BACKEND=hindsight` もそのまま使えます。
GUI専用のPython依存パッケージはありません。WindowsではPythonのTcl/Tk機能、
Linuxでは `python3-tk` とデスクトップ環境が必要です。

- 「送信」またはCtrl+Enter（macOSではCommand+Enterも可）で送信、Enterで改行。
- 上部の選択欄でAgentを切り替え。「フォルダー追加」で作業範囲を追加できます。
- 「読み取り専用」を選んでから追加すると、参考資料のフォルダーとして登録します。
- Tool実行の承認はダイアログで行います。`/help` やカスタムスラッシュコマンドも入力できます。
- 「停止」は停止を要求し、次のTool実行前に止めます。実行中の外部Toolや通信を強制終了するものではありません。
- 「会話をクリア」は会話の表示と履歴を消します。追加したディレクトリと永続Memoryは維持します。
- 終了時は処理を止め、既存のMemory保存とMCP/A2Aの終了処理を行います。

LLM・MCP・Memoryの処理は専用スレッドで実行するため、待ち時間もウィンドウ操作が可能です。
画像Toolの出力はLLMへ従来どおり渡しますが、この簡易UIでは最終回答のテキストを表示します。

### スラッシュコマンド

`>` プロンプトで `/` から始まる入力は **スラッシュコマンド** として扱われます。

- `/` 始まり → コマンドとして解釈
- `//` 始まり → 先頭の `/` を1つ外した本文をそのままLLMへ送る（エスケープ）
- それ以外 → 通常どおり実行

ディスパッチ順序は「built-in → custom → どちらも無ければ `Unknown command`」です。未知コマンドはLLMに送られません。

| コマンド | エイリアス | 動作 |
| --- | --- | --- |
| `/help` | `/?` | 全コマンドを説明付きで一覧 |
| `/exit` | `/quit` | セッション終了（memory ONならここで auto-learning が走る） |
| `/skills` | | Skill一覧と読み込み診断（`/skills <name>` で詳細） |
| `/skill <name> [依頼]` | | 指定Skillを明示的に活性化して実行 |
| `/tools` | | 登録済みToolを一覧 |
| `/usage` | | 当セッションのtoken累計を表示 |
| `/config` | | model・workspace・memory状態などの設定を表示 |
| `/add_directory <path>` | | この会話の作業範囲を追加（`--read-only` で読み取り専用） |
| `/reload` | | `commands/*.md` を再読込 |
| `/clear` | | 会話をリセット（永続memoryは消しません） |
| `/memory` | | 永続memoryの内容を表示（OFFならその旨を表示） |
| `/remember` | | いまの会話から恒久memoryを抽出して保存 |
| `/agents` | | エージェントプロファイルを一覧（アクティブは `*`） |
| `/agent` | | アクティブなエージェントを表示 / `/agent <name>` で切替 |
| `/mcp` | | MCPサーバ・Tool・Resource・Promptの確認、Promptの実行（[詳細](#mcpサーバを使うmcpjson)） |

`/agent` で切り替えても**会話は続きます**。切り替わるのは能力（Skill/Tool）であって、話している相手の記憶ではありません。

`commands/<name>.md` を置くと `/name` で使えるユーザー定義コマンドになります。探索先はプロジェクト（`LITTLE_AGENT_COMMANDS_DIR`）とグローバル（`~/.little_agent/commands/`）で、名前が衝突した場合はプロジェクトが優先されます。

```markdown
---
description: 指定ファイルをレビューして改善点を優先度付きで挙げる
---
次のファイルを読んでコードレビューして。
対象: $ARGUMENTS
```

引数展開は `$ARGUMENTS`（全文字列）と `$1` `$2`（位置引数）。プレースホルダが1つも無く引数がある場合は本文末尾に追記されます。同梱の例: `commands/review.md`、`commands/plan.md`、`commands/commit.md`。

### 承認と緊急停止

- **実行内の一括承認**: 確認が必要なToolを最初に実行するとき一度だけ確認し、承認するとその実行の残りは再確認しません（PC操作中にカーソルを奪い合わないため）。
- `add_directory` Toolだけは、アクセス範囲を広げるため、常に追加ごとの確認が必要です。
- **緊急停止ホットキー**: エージェントが動作している間だけ有効なグローバルホットキー（既定 `Ctrl+Alt+Q`、`LITTLE_AGENT_STOP_HOTKEY`）。Tool実行の合間で中断します。`pynput` を使うため標準の依存に含まれます。
- `computer-use` 使用時は、マウスを画面の隅へ動かすと pyautogui の failsafe が即アボートします。

## ログとToken集計

`LITTLE_AGENT_ENABLE_LOGGING=true`（既定）でセッション単位のJSONLログを保存します。

```text
logs/
  conversations/<session_id>.jsonl   ユーザー入力、LLM応答、最終回答、LLMエラー
  tools/<session_id>.jsonl           Tool名、引数、実行結果、キャンセル、エラー
  usage/<session_id>.jsonl           LLM呼び出しごとのtoken使用量と累計
```

互換APIが `usage` を返さない場合は、文字数からの概算値を `estimated: true` として記録します。

## テスト

```powershell
python -m pytest -q
```

| ファイル | 対象 |
| --- | --- |
| `tests/test_core.py` | Agent loop、multi-step tool loop、実行の独立性、Structured Output |
| `tests/test_memory.py` | MemoryStore（File/Null）、ChatSessionの会話継続、auto-learning |
| `tests/test_launch.py` | 起動モードの引数解釈と、各モードが選ぶMemoryStore |
| `tests/test_skills.py` | 同梱Skillの読み込み、Skill Tool実行、Skill追加、ライブラリ探索順序、0件時の警告、core非依存の検証 |
| `tests/test_grant.py` | workspace / allowed_paths の表現と、読み書き権限ごとの2段階認可 |
| `tests/test_a2a.py` | A2Aサーバ/クライアント実HTTP、TextPart/DataPart、cancel、Task非共有、workspace受け渡し、委譲・並列委譲 |
| `tests/test_schema.py` | 内蔵JSON Schemaバリデータ |
| `tests/test_agents.py` | Agent Profile（Skill/Tool/委譲の制限、profile解決） |
| `tests/test_commands.py` | スラッシュコマンド |
| `tests/test_directories.py` | 会話中のパス追加、確認・拒否・読取専用、即時反映、会話分離、A2A委譲元の更新 |
| `tests/test_gui.py` | GUIワーカー、Hindsight、確認・停止・終了と実際のTkウィンドウ操作（LinuxでDISPLAYがない場合はウィンドウテストのみskip） |
| `tests/test_workspace_harness.py` | `workspace-harness` Skillのタスクフォルダ操作 |
| `tests/test_mcp.py` | mcp.json、MCPクライアント（stdio実プロセス / Streamable HTTPのJSON・SSE）、Tool/Resource/Prompt、Profile選択、`/mcp`、`serve-mcp`（実プロセスでのクライアント↔サーバ往復を含む） |

## 拡張方法

**Toolを追加する**: `little_agent/tools` にToolクラスを追加し、`name` / `description` / `parameters` / `requires_confirmation` / `run()` を実装して、`little_agent/tools/__init__.py` の `default_tools()` に登録します。

**Skillを追加する**: Skillライブラリに `<new_skill>/SKILL.md` を作り、必要なら `tools.json` と `scripts/` を足します。coreの変更は不要です。自分のプロジェクトだけで使うなら `<workspace>/skills/` に、同梱として配りたいなら `little_agent/builtin_skills/` に置きます。

**外部のToolをつなぐ**: MCPサーバなら `mcp.json` に書くだけです。coreもSkillも変更不要です。

**Memoryの保存先を変える**: `little_agent/memory/store.py` の `MemoryStore` プロトコル（`sections` / `tools` / `learn` / `describe`）を満たすクラスを作り、`build_agent(..., memory=...)` に渡します。Runtime側の変更は要りません。

### 実行フック

[Claude Codeのフック仕様](https://code.claude.com/docs/en/hooks) に沿ったJSON設定で、同期コマンドフックを登録できます。
たとえば以下を `.claude/settings.json` に保存し、`.env` の `LITTLE_AGENT_HOOK_SETTINGS=.claude/settings.json` で読み込むファイルを指定します。相対パスの基準は設定済みのworkspaceです。

```json
{
  "hooks": {
    "PreToolUse": [
      {
        "matcher": "delete_file",
        "hooks": [
          {
            "type": "command",
            "command": "python",
            "args": ["${CLAUDE_PROJECT_DIR}/.claude/hooks/check_delete.py"],
            "timeout": 10,
            "onFailure": "block"
          }
        ]
      }
    ]
  }
}
```

たとえば `check_delete.py` で標準入力を `json.load(sys.stdin)` で読み、禁止する場合は理由を標準エラーへ書いて `sys.exit(2)` で終了します。`matcher` にはlittle_agentのTool名を指定します。`*` と空文字は全件、`write_file|delete_file` は完全一致のいずれか、`^mcp__` は正規表現です。

| イベント | 発火条件と主な入力 | 出力の効果 |
| --- | --- | --- |
| `UserPromptSubmit` | Skill選択やLLM呼び出しの前。`prompt` | 終了コード `2` または `decision: "block"` で依頼を拒否。終了コード `0` のテキストや `additionalContext` をモデルへ渡せる |
| `PreToolUse` | Toolの実行前。`tool_name`、`tool_input`、`tool_use_id` | 終了コード `2` または `permissionDecision: "deny"` で拒否。`"ask"` で確認。`updatedInput` で引数を置き換え、Toolのスキーマと通常の権限を適用 |
| `PostToolUse` | Tool成功後。上記のTool入力と `tool_response`（結果テキスト） | `additionalContext` や `decision: "block"` の理由を結果とともにモデルへ渡す。`updatedToolOutput` はモデルへ返す結果を文字列で置き換える |
| `PostToolUseFailure` | 実行したToolの失敗後。Tool入力と `error`、`is_interrupt` | 理由や `additionalContext` をモデルへ渡す |
| `Stop` | モデルが最終回答を返したとき。`last_assistant_message`、`stop_hook_active` | 終了コード `2` または `decision: "block"` と理由で回答を見直す。再実行も通常のステップ上限内で行う |

共通入力は `hook_event_name`、`session_id`、`prompt_id`、`cwd`、`permission_mode`、`transcript_path` です。
`transcript_path` はlittle_agentの会話ログを指し、ログを無効にしている場合は `null` です。
JSONで返すときは終了コード `0` を使用し、`permissionDecision`、`updatedInput`、`updatedToolOutput`、`additionalContext` は `hookSpecificOutput` 内に `hookEventName` と一緒に指定します。 `continue: false` と `stopReason` で後続処理を止められます。Toolの前後では、現在のTool結果が確定したあとに停止します。

`permissionDecision: "allow"` を返しても、little_agentの既存のTool確認・アクセス制限が適用されます。
フック自身はホスト上でコマンドとして実行されるので、信頼できる設定ファイルを指定してください。`args` ありは実行ファイルを直接呼び、なしはシェルで実行します。`CLAUDE_PROJECT_DIR` は設定元のworkspaceを指します。委譲先が別のworkspaceで実行する場合も、フックスクリプトの参照先は切り替わりません。
複数のフックは設定順に実行し、拒否は許可や確認より優先します。失敗時に拒否したい場合は `onFailure: "block"` を指定します。JSONコマンドフックは `disableAllHooks: true` で無効化できます。

対応範囲は表の5イベントと同期の `command` ハンドラーです。Claude Code独自のセッションイベント、Skill内フック、`if` 権限ルール、非同期、HTTP、LLMハンドラーなどは対象外です。ファイルは起動時に明示指定し、インストール済みClaude Codeの設定を自動探索しません。

#### Pythonコールバック

従来の `LITTLE_AGENT_HOOK=module:function` と `Agent(..., hook=...)` も利用できます。

次の図は、エージェントがツール呼び出しを1件処理するときの流れです。フックで拒否した場合や、ユーザーが確認をキャンセルした場合も、結果は `after_tool` に渡ります。

```mermaid
flowchart TD
    call["ツール呼び出し1件"] --> before["before_tool"]
    before --> decision{"フックの戻り値"}
    decision -->|理由の文字列| blocked["スキップし、拒否理由を結果にする"]
    decision -->|None| lookup["ツールを検索し、必要ならユーザーに確認"]
    lookup -->|実行できる| execute["ツールを実行し、成功・エラーの結果を作る"]
    lookup -->|未登録・確認で拒否| skipped["未登録・キャンセルを結果にする"]
    blocked --> after["after_tool"]
    skipped --> after
    execute --> after
    after --> append["結果を会話メッセージに追加し、次の呼び出しへ"]
    classDef hook fill:#dbeafe,stroke:#2563eb,color:#1e3a8a
    class before,after hook
```

たとえば、ツールを1件使ってから回答する場合の順序は `run_start → before_tool → after_tool → run_end` です。ツールなしで回答すると `run_start → run_end` になります。

Skill選択より前に `run_start` が呼ばれます。実行中の `read_skill` にも `before_tool` と `after_tool` が適用されます。

#### 登録例

ファイル削除を実行前に止めるには、次の関数を `my_hooks.py` に保存します。

```python
def on_event(event, payload):
    if event == "before_tool" and payload["tool"] == "delete_file":
        return "このエージェントではファイル削除を許可していません。"
```

`.env` に `LITTLE_AGENT_HOOK=my_hooks:on_event` を設定し、`my_hooks.py` があるディレクトリで `python -m little_agent chat` を起動します。GUI やサーバーでも、同じ Python 環境からインポートできる関数を指定できます。組み込み利用では `Agent(..., hook=on_event)` または `build_agent(..., hook=on_event)` で直接渡せます。

| イベント | タイミング | payload の内容 |
| --- | --- | --- |
| `run_start` | 停止状態のリセット後、MCPの更新確認やプロンプトの組み立て前 | `instruction`（元の依頼文） |
| `before_tool` | ツールの検索・確認・実行前 | `tool`、`tool_call_id`、`arguments` |
| `after_tool` | 呼び出しの結果が確定した後、メッセージに追加する前 | 上記の3項目と `output`（モデルに渡す結果テキスト） |
| `run_end` | 結果の検証と対象のMemoryの実行後処理を経て、`RunResult` を返す直前 | `text`、`completed`（ツール呼び出しのないモデル応答に到達したか） |

フックは同期的に動作し、ツール引数はコピーで渡されます。フックが返した値を使うのは `before_tool` だけです。

- 緊急停止で処理に入る前にスキップされた呼び出しでは、ツール前後のフックもスキップされます。
- 停止、ステップ上限、LLMリクエストの失敗をテキストの結果として返す場合は、`run_end` に `completed=False` が渡ります。
- 構造化出力の検証や、`run_end` より前のフックで例外が発生すると、`run_end` に到達する前に実行が中断され、例外が呼び出し元へ伝わります。

## 現在の制限

- A2Aはブロッキング＋ポーリングのみ（`message/stream` のSSEとpush通知は意図的に未対応）
- タスクストアはインメモリ（プロセス再起動で消えます）
- PowerShell安全ガードは簡易的です
- Skillはメタデータからモデルが選択して `read_skill` で活性化します。実験的な `allowed-tools` の自動許可は行いません。
- Web検索Toolはありません（`fetch_url` によるURL取得のみ）
- Structured Output に失敗したときの自動リトライは行いません（そのまま失敗として返します）

### Hindsightによる知識・経験の記憶（任意）

既存のHindsightサーバーを起動し、`.env`で保存先を切り替えます。
little_agent側に追加のDBやSDKは不要です。既存のファイルメモリは移行・削除しません。

```dotenv
LITTLE_AGENT_MEMORY_BACKEND=hindsight
LITTLE_AGENT_HINDSIGHT_URL=http://127.0.0.1:8888
LITTLE_AGENT_HINDSIGHT_BANK_ID=little-agent
LITTLE_AGENT_HINDSIGHT_API_KEY=
LITTLE_AGENT_HINDSIGHT_TIMEOUT_SECONDS=30
LITTLE_AGENT_HINDSIGHT_MAX_TOKENS=1500
LITTLE_AGENT_AUTO_LEARNING=true
```

```bash
little-agent chat
```

URLはAPIサーバーのルートです（`/v1/default`は付けません）。認証が必要ならAPIキーを設定します。
Hindsight側のLLM・embedding等はサーバー側で設定してください。
この接続は標準HTTP APIの`POST /v1/default/banks/{bank_id}/memories/recall`と
`POST /v1/default/banks/{bank_id}/memories`を使います。

1. 各依頼の開始時、直近の会話とワークスペースを含めて自動検索し、結果をLLMへ渡します。
2. 作業中はLLMが`hindsight_recall`で追加検索できます。
3. 教示・訂正はLLMが`hindsight_retain`を呼びます。現在のユーザー発言の引用と、対象・条件を
   含めた解釈を保存します。引用は実際の発言と照合しますが、意味の正しさはLLMの判断です。
4. 正常に最終回答が返った時点で、ツール結果を含む振り返りをLLMに依頼します。
   回答待ち・作業未完了・再利用する経験なしの場合は保存しないよう指示します。
   完了判定もLLMに依存します。停止・ツール回数上限・LLMエラーでは自動振り返りしません。

知識と経験は同じbankです。`teaching` / `correction` / `experience`のタグとメタデータ、
本文の出典で区別します。別bankや承認台帳は作りません。複数ワークスペースで同じbankを
指定すると知識が共有されます。ワークスペースは文脈であり、アクセス分離の境界ではありません。

`/remember`または終了時にも振り返りできます。既に振り返った会話は同一プロセス内で重複処理しません。
同じ内容・文脈・種別の再送は同じdocument_idを使います。訂正は新しい根拠として追記し、
旧記憶を自動削除しません。矛盾時は適用条件・日付・出典を確認し、不明なら質問します。
Hindsightの抽出品質、検索への反映、訂正の優先は実サーバーで別途検証してください。

検索障害はLLMに明示して作業を継続し、保存障害はツールエラーまたは警告になります。
保存APIは同期処理で、タイムアウトは上記設定を使います。タイムアウト後もサーバー側で
処理が完了する場合があります。常駐の再送キューはありません。
`LITTLE_AGENT_AUTO_LEARNING=false`では④を停止しますが、①〜③は利用できます。
`--no-memory`、通常のA2A/MCPサーバー実行ではHindsightへの検索・保存を行いません。
通常のファイルメモリへ戻す場合は`LITTLE_AGENT_MEMORY_BACKEND=file`にします。

動作確認例（数値はテスト用）：

- 「表TのD列は実測直径、単位µm。0.20未満NG。設計値で代用しない。覚えて」
- 別のチャットで「表TのD列が0.19µm。判定して」→保存した根拠を検索しNGを回答するか確認。
- 「0.23は設計値しかない」→実測値を要求するか確認。
- 「訂正。製品Pでは下限0.22µm。他製品は未確認」→製品Pと他製品を混同しないか確認。
- サーバーを停止して依頼→記憶検索の障害と知識不足を区別するか確認。

自動テストは`python -m unittest discover -s tests`。
`test_hindsight.py`はローカルHTTPスタブとスクリプト化したLLMで4つの接続点・障害・重複・
メモリ無効化を検証します。実Hindsight/実LLMの知識獲得性能を証明するテストではありません。

## 作業の振り返りを LLM Wiki に登録する

作業エージェントの起動前にワークスペースの `.env` で `LITTLE_AGENT_WORK_REVIEW=true` を設定します。チャットを始めてからの原文とテキストのツール結果が振り返りの対象です。個別の作業が終わったら、CLIまたは同じチャットコマンドを使うGUIで実行します。

```text
/work-review
/work-review 表3の用語と例外
/work-review --show <振り返りID>
/work-review --retry <振り返りID>
```

`work-review` スキルは、用語、判断基準、手順、例外、訂正を、適用範囲と次に使える場面付きで抽出します。引用は元のログと照合し、資料はファイル名・版・セルやページ等の位置を記録します。原文や保留した項目はワークスペースの `.little_agent/work-review.sqlite3` に残り、`--show` から確認できます。振り返りのモデル入力では長いツール出力の抜粋を使用し、保存側にはツールから返ったテキストを保持します。

抽出の `run_end` Hook が先にローカルへ保存し、確定した候補と引用だけを、既存のA2A接続で `LLM_wiki` プロファイルへ送ります。ローカルのプロファイルまたは `LITTLE_AGENT_A2A_PEERS` で設定済みの同名の接続先を使用します。Wiki側は普段の登録手順でページを反映し、登録・既存と重複・保留の結果をA2Aの構造化応答として返します。同じ候補IDをページに残すことで、通信の結果が分からなかったときも `--retry` で照合できます。チャットはその結果を受け取ってコマンドを終了します。
