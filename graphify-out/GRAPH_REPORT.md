# Graph Report - lotolab  (2027-01-01)

## Corpus Check
- 14 files · ~10,185 words
- Verdict: corpus is large enough that graph structure adds value.

## Summary
- 131 nodes · 311 edges · 9 communities (6 shown, 3 thin omitted)
- Extraction: 99% EXTRACTED · 1% INFERRED · 0% AMBIGUOUS · INFERRED: 4 edges (avg confidence: 0.9)
- Token cost: 0 input · 0 output

## Community Hubs (Navigation)
- Store
- test_store.py
- store.py
- test_web.py
- LotoLab · Minhas apostas
- BodyLimit
- imports.py
- lotolab
- __main__.py

## God Nodes (most connected - your core abstractions)
1. `Store` - 32 edges
2. `parse()` - 14 edges
3. `prepare()` - 14 edges
4. `commit()` - 12 edges
5. `main()` - 11 edges
6. `create_app()` - 11 edges
7. `login()` - 11 edges
8. `canonical()` - 10 edges
9. `today()` - 9 edges
10. `add()` - 8 edges

## Surprising Connections (you probably didn't know these)
- `store()` --uses--> `Store`  [INFERRED]
  tests/test_imports.py → lotolab/store.py
- `store()` --uses--> `Store`  [INFERRED]
  tests/test_store.py → lotolab/store.py
- `test_config_required()` --calls--> `create_app()`  [EXTRACTED]
  tests/test_web.py → lotolab/web.py
- `test_secure_cookie_and_unknown_host()` --calls--> `create_app()`  [EXTRACTED]
  tests/test_web.py → lotolab/web.py
- `test_money_uses_exact_cents()` --calls--> `money()`  [EXTRACTED]
  tests/test_domain.py → lotolab/domain.py

## Import Cycles
- None detected.

## Communities (9 total, 3 thin omitted)

### Community 1 - "test_store.py"
Cohesion: 0.20
Nodes (15): backup(), restore(), add(), fixture, parametrize, store(), test_backup_restore_includes_receipts_and_rejects_overwrite(), test_budget_confirmation_serializes_concurrent_writers() (+7 more)

### Community 2 - "store.py"
Cohesion: 0.29
Nodes (11): canonical(), iso_date(), money(), month_key(), numbers(), reais(), today(), SQLite com transações de escrita serializadas e trilha de auditoria. (+3 more)

### Community 3 - "test_web.py"
Cohesion: 0.17
Nodes (17): client(), encoded(), login(), fixture, test_body_limit_applies_to_streamed_input(), test_caixa_query_failure_is_visible_and_preserves_results(), test_complete_flow_and_private_receipt(), test_config_required() (+9 more)

### Community 4 - "LotoLab · Minhas apostas"
Cohesion: 0.15
Nodes (12): Backup e restauração, Cadastro manual e revisões, Consulta direta à Caixa, Estrutura e decisões técnicas, Executar localmente, Fluxo de uso, Importação do histórico, LotoLab · Minhas apostas (+4 more)

### Community 6 - "imports.py"
Cohesion: 0.16
Nodes (27): br_date(), checked_number(), commit(), fetch_caixa(), get_preview(), parse(), parse_caixa(), plan() (+19 more)

### Community 8 - "__main__.py"
Cohesion: 0.33
Nodes (7): LotoLab — Minhas apostas., main(), Comandos de operação; não executam apostas., password_hash(), verify_password(), test_cli_import_defaults_to_preview_and_can_apply(), test_local_setup_creates_private_config_and_never_overwrites()

## Knowledge Gaps
- **11 isolated node(s):** `lotolab`, `Executar localmente`, `Regras financeiras`, `Resultados e conferência`, `Importação do histórico` (+6 more)
  These have ≤1 connection - possible missing edges or undocumented components. (Counts symbols only; 25 node(s) total have ≤1 connection when file, concept and rationale nodes are included.)
- **3 thin communities (<3 nodes) omitted from report** — run `graphify query` to explore isolated nodes.

## Suggested Questions
_Questions this graph is uniquely positioned to answer:_

- **Why does `Store` connect `Store` to `__main__.py`, `test_store.py`, `store.py`, `imports.py`?**
  _High betweenness centrality (0.291) - this node is a cross-community bridge._
- **Why does `create_app()` connect `store.py` to `__main__.py`, `Store`, `test_web.py`?**
  _High betweenness centrality (0.067) - this node is a cross-community bridge._
- **Why does `main()` connect `__main__.py` to `Store`, `test_store.py`, `imports.py`?**
  _High betweenness centrality (0.039) - this node is a cross-community bridge._
- **Are the 2 inferred relationships involving `Store` (e.g. with `store()` and `store()`) actually correct?**
  _`Store` has 2 INFERRED edges - model-reasoned connections that need verification._
- **What connects `lotolab`, `Executar localmente`, `Regras financeiras` to the rest of the system?**
  _11 weakly-connected nodes found - possible documentation gaps or missing edges._