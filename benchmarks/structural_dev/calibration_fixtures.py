"""Independent fixtures for the calibration benchmark.

Gold files are chosen from the source text. They are not taken from the
structural development catalog or from a previous report.
"""

from __future__ import annotations

from benchmarks.structural_dev.fixtures import _case


def build_catalog():
    readme = "# Notes\n\nA small local program.\n"
    return [
        {
            "id": "cal_ledger",
            "language": "python",
            "files": {
                "pyproject.toml": (
                    "[project]\nname = 'ledger'\n\n[project.scripts]\n"
                    "ledger = 'ledger.cli:main'\n"
                ),
                "ledger/__init__.py": "",
                "ledger/cli.py": "from ledger.order_service import submit_order\n\ndef main():\n    return submit_order({})\n",
                "ledger/order_service.py": "from ledger.store import persist\n\ndef submit_order(order):\n    return persist(order)\n",
                "ledger/store.py": "def persist(order):\n    return order\n",
                "ledger/models.py": "class Invoice:\n    pass\n",
                "migrations/0002_invoices.sql": "CREATE TABLE invoices (id INTEGER);\n",
                "README.md": "# Ledger\n\nRecords invoices after an order is submitted.\n",
            },
            "cases": [
                _case("cal_ledger_launch", "application_entry",
                      "Which file launches the program?", ["ledger/cli.py"], "high"),
                _case("cal_ledger_begin", "application_entry",
                      "Where does execution begin?", ["ledger/cli.py"], "high"),
                _case("cal_ledger_change", "entry_effect",
                      "If the startup file changes, what else must change?",
                      ["ledger/order_service.py"], "high"),
                _case("cal_ledger_main", "symbol_definition",
                      "Where is main defined?", ["ledger/cli.py"], "high"),
                _case("cal_ledger_after", "execution_flow",
                      "What happens after an order is submitted?",
                      ["ledger/order_service.py", "ledger/store.py"], "high"),
                _case("cal_ledger_trace", "execution_flow",
                      "Trace the call flow from submit_order into storage.",
                      ["ledger/order_service.py", "ledger/store.py"], "high"),
                _case("cal_ledger_persist", "general_retrieval",
                      "Which component persists the order?", ["ledger/store.py"], "high"),
                _case("cal_ledger_schema", "schema",
                      "Where is the invoices database schema defined?",
                      ["migrations/0002_invoices.sql"], "high"),
                _case("cal_ledger_model", "schema",
                      "Where is the Invoice model defined?", ["ledger/models.py"], "high"),
                _case("cal_ledger_overview", "overview",
                      "What does this repository do for the ledger?", ["README.md"], "high"),
            ],
        },
        {
            "id": "cal_tickets",
            "language": "python",
            "files": {
                "billing/record.py": "class TicketRecord:\n    pass\n",
                "support/record.py": "class TicketRecord:\n    pass\n",
                "tests/test_record.py": "class TicketRecord:\n    pass\n",
                "README.md": readme,
            },
            "cases": [
                _case("cal_ticket_both", "symbol_definition",
                      "Where is TicketRecord declared?",
                      ["billing/record.py", "support/record.py"], "low"),
                _case("cal_ticket_billing", "symbol_definition",
                      "Where is the billing TicketRecord definition?",
                      ["billing/record.py"], "high"),
                _case("cal_ticket_support", "schema",
                      "Where is the support TicketRecord model defined?",
                      ["support/record.py"], "high"),
            ],
        },
        {
            "id": "cal_panel",
            "language": "dart",
            "files": {
                "pubspec.yaml": "name: panel\n",
                "lib/main.dart": (
                    "import 'left.dart';\nimport 'right.dart';\n\n"
                    "void main() {\n  runApp(Panel());\n}\n"
                ),
                "lib/left.dart": "class Panel {}\n",
                "lib/right.dart": "class Panel {}\n",
                "README.md": readme,
            },
            "cases": [
                _case("cal_panel_begin", "application_entry",
                      "Where does execution begin for the panel application?",
                      ["lib/main.dart"], "high"),
                _case("cal_panel_effect", "entry_effect",
                      "What does the entry point import when Panel is declared twice?",
                      ["lib/left.dart", "lib/right.dart"], "low"),
                _case("cal_panel_symbol", "symbol_definition",
                      "Where is Panel defined?",
                      ["lib/left.dart", "lib/right.dart"], "low"),
            ],
        },
        {
            "id": "cal_counter",
            "language": "dart",
            "files": {
                "pubspec.yaml": "name: counter\n",
                "lib/main.dart": (
                    "import 'app.dart';\n\nvoid main() {\n  runApp(CounterApp());\n}\n"
                ),
                "lib/app.dart": "class CounterApp {}\n",
                "README.md": readme,
            },
            "cases": [
                _case("cal_counter_launch", "application_entry",
                      "Which file launches the counter program?", ["lib/main.dart"], "high"),
                _case("cal_counter_effect", "entry_effect",
                      "What does the counter entry point call?", ["lib/app.dart"], "high"),
            ],
        },
        {
            "id": "cal_courier",
            "language": "go",
            "files": {
                "go.mod": "module example.com/courier\n\ngo 1.22\n",
                "main.go": "package main\n\nfunc main() {\n\tprepare()\n}\n",
                "prepare.go": "package main\n\nfunc prepare() {\n}\n",
                "README.md": readme,
            },
            "cases": [
                _case("cal_courier_begin", "application_entry",
                      "Where does execution begin in the courier module?",
                      ["main.go"], "high"),
                _case("cal_courier_change", "entry_effect",
                      "If the startup file changes, what else must change for the courier?",
                      ["prepare.go"], "high"),
            ],
        },
        {
            "id": "cal_desk",
            "language": "rust",
            "files": {
                "Cargo.toml": "[package]\nname = 'desk'\nversion = '0.1.0'\nedition = '2021'\n",
                "src/main.rs": "fn main() {\n}\n",
                "src/lib.rs": "pub fn unused() {}\n",
                "README.md": readme,
            },
            "cases": [
                _case("cal_desk_launch", "application_entry",
                      "Which file launches the desk binary?", ["src/main.rs"], "high"),
                _case("cal_desk_main", "symbol_definition",
                      "Where is main defined in the desk binary?", ["src/main.rs"], "high"),
            ],
        },
        {
            "id": "cal_shelf",
            "language": "rust",
            "files": {
                "Cargo.toml": "[package]\nname = 'shelf'\nversion = '0.1.0'\nedition = '2021'\n",
                "src/lib.rs": "pub fn unused() {}\n",
                "README.md": readme,
            },
            "cases": [
                _case("cal_shelf_begin", "application_entry",
                      "Where does execution begin in this library crate?",
                      [], "not_high", "negative"),
            ],
        },
        {
            "id": "cal_kiosk",
            "language": "typescript",
            "files": {
                "package.json": '{"name":"kiosk","bin":{"kiosk":"./src/cli.ts"}}\n',
                "src/cli.ts": "export function main() {\n  return 0;\n}\n",
                "src/help.ts": "export function describe() {\n  return 'kiosk';\n}\n",
                "README.md": "# Kiosk\n\nThe package bin starts src/cli.ts.\n",
            },
            "cases": [
                _case("cal_kiosk_begin", "application_entry",
                      "Where does execution begin for the kiosk package?",
                      ["src/cli.ts"], "high"),
                _case("cal_kiosk_general", "general_retrieval",
                      "How does describe explain the kiosk command?",
                      ["src/help.ts"], "high"),
                _case("cal_kiosk_overview", "overview",
                      "What does this repository do for the kiosk?", ["README.md"], "high"),
            ],
        },
        {
            "id": "cal_absent",
            "language": "negative",
            "files": {
                "notes/readme.md": "# Workshop\n\nNo keys are stored here.\n",
            },
            "cases": [
                _case("cal_absent_key", "negative_or_unrecognized",
                      "Where is the private key for the workshop?",
                      [], "not_high", "negative"),
                _case("cal_absent_weather", "negative_or_unrecognized",
                      "What is the weather outside the workshop?",
                      [], "not_high", "negative"),
            ],
        },
    ]
