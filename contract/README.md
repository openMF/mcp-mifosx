# Shared contracts

- `fineract/write_contract.json` lists, for each write operation, the fields
Fineract's validators allow and require, and which ids are tenant data.
Every server's tests should load this file, so all servers are checked
against the same rules. The Python runner is `python/tests/test_fineract_contract.py`.
- `tool_descriptions.json` lists text that must not appear in any tool or parameter
description, such as test notes or orders aimed at the model. The runners are
`python/tests/test_tool_descriptions.py` and `go/tools/tool_descriptions_test.go`.
