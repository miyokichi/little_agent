# Little Agent の開発

- Chat・A2A・MCP で共通の動作を変更するときは、`little_agent/agent.py` の共有ランタイムを使う。
- コードを変更したら、リポジトリ直下で `python -m unittest discover -s tests` を実行する。
