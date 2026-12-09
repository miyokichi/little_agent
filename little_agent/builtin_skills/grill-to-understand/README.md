# grill-to-understand v0.1.0

既存Excel・文書の暗黙知を、資料の調査と専門家への質問によって復元するメタスキルです。実際の読解用スキルを別ディレクトリに生成します。

## 導入

1. `grill-to-understand/` フォルダ全体をエージェントのスキル検索先に置きます。Agent Skills形式を採用しています。配置先は各クライアントの設定に従ってください（例：プロジェクトの `.agents/skills/`、Claude Codeの `.claude/skills/`）。Little Agentでは既存のSkillライブラリが参照する場所を使ってください。
2. エージェントに対象ファイルを読めるローカルツールと、成果物を書ける作業先を用意してください。Excelの詳細解析にはopenpyxl等が有用ですが、このスキル自体は特定のPythonパッケージや外部APIに依存しません。
3. 起動時のプロンプト例：

> grill-to-understand を使って、添付Excelを徹底的に理解してください。自分で調べて解決できない不明点を一問ずつ私に質問し、確認した知識を蓄積してください。最終的に、同種資料を読み解くためのSkillと解説書を作成してください。

同一ファイルだけなら「この資料・版のみ対象」、複数の資料を扱うなら「同種資料にも適用できる範囲を確認」と追加します。途中で「ここまでで暫定スキルを出力して」「前回のセッションを再開して」と指示できます。

## 内容

- SKILL.md: メタスキル本体
- references/excel-inspection.md: Excel調査プロトコル
- references/knowledge-model.md: 知識・根拠・疑問のデータモデル
- references/interview-guide.md: 質問と深掘りの方法
- references/verification.md: 読解テスト・終了条件
- assets/reader-template.md: 生成する読解スキルの雛形

## 設計方針

- 原本を改変しない。
- 資料の目的・概念・手順を理解する。セルの総当たり質問ではない。
- 事実、専門家の回答、AIの推論を区別する。
- 知識に根拠、適用範囲、例外、更新履歴を持たせる。
- 検証が終わるまでは暫定成果物として扱う。

## 制限

これはプロンプトベースのスキルで、Excel抽出エンジンや独立したアプリではありません。ホストのファイル読取・書込機能、コンテキスト管理、LLMの指示遵守に依存します。各ホストでの実動作・実資料を使ったインタビューの検証は未実施です。

## 参考

- Agent Skills format: https://agentskills.io/specification
- Matt Pocock's grill-with-docs: https://github.com/mattpocock/skills/tree/main/skills/engineering/grill-with-docs

既存のインタビュー型スキルの発想を参考にした独立の実装です。
