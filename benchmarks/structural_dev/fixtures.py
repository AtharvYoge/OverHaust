"""Independent synthetic repositories and gold queries.

Gold files are the files a reader of the source would name. They are not
copied from retriever output. Wording is varied on purpose, including
paraphrases the current intent recognizer may not classify.
"""

from __future__ import annotations

INTENTS = (
    "application_entry",
    "entry_effect",
    "execution_flow",
    "overview",
    "schema",
    "symbol_definition",
    "general_retrieval",
    "negative_or_unrecognized",
)


def _case(case_id, intent, query, essential, confidence, polarity="positive"):
    return {
        "id": case_id,
        "intent": intent,
        "query": query,
        "essential": list(essential),
        "expected_confidence": confidence,
        "polarity": polarity,
    }


def build_catalog():
    repos = []

    def add(repo_id, language, files, cases):
        repos.append({
            "id": repo_id,
            "language": language,
            "files": files,
            "cases": cases,
        })

    readme = "# Workshop desk\n\nTracks orders for a small workshop.\n"

    add("py_single_script", "python", {
        "pyproject.toml": (
            "[project]\nname = 'desk'\n\n[project.scripts]\n"
            "desk = 'app.cli:main'\n"
        ),
        "app/__init__.py": "",
        "app/cli.py": "def main():\n    return 0\n",
        "README.md": readme,
    }, [
        _case("py_single_entry", "application_entry",
              "Where does the application start?", ["app/cli.py"], "high"),
        _case("py_single_effect", "entry_effect",
              "What does the entry point call once the console script is running?",
              [], "not_high", "negative"),
        _case("py_single_overview", "overview",
              "What does this repository do?", ["README.md"], "high"),
        _case("py_single_negative", "negative_or_unrecognized",
              "Where is the weather data?", [], "not_high", "negative"),
        _case("py_single_paraphrase", "application_entry",
              "Which file launches the program?", ["app/cli.py"], "high"),
    ])

    add("py_multi_script", "python", {
        "pyproject.toml": (
            "[project]\nname = 'counter'\n\n[project.scripts]\n"
            "billing = 'billing.cli:main'\n"
            "kitchen = 'kitchen.cli:main'\n"
        ),
        "billing/__init__.py": "",
        "billing/cli.py": "def main():\n    return 'bill'\n",
        "kitchen/__init__.py": "",
        "kitchen/cli.py": "def main():\n    return 'cook'\n",
        "README.md": readme,
    }, [
        _case("py_multi_entry", "application_entry",
              "Where is the entry point when several console scripts exist?",
              ["billing/cli.py", "kitchen/cli.py"], "low"),
        _case("py_multi_named", "application_entry",
              "Where is the billing entry point?", ["billing/cli.py"], "high"),
        _case("py_multi_overview", "overview",
              "What is this project about?", ["README.md"], "high"),
        _case("py_multi_general", "general_retrieval",
              "How does billing prepare a ticket?", ["billing/cli.py"], "high"),
    ])

    add("py_package_main", "python", {
        "desk/__init__.py": "",
        "desk/__main__.py": "from desk.worker import run\n",
        "desk/worker.py": "def run():\n    return 1\n",
        "README.md": readme,
    }, [
        _case("py_pkg_entry", "application_entry",
              "What is the main entry for the desk package?", ["desk/__main__.py"], "high"),
        _case("py_pkg_effect", "entry_effect",
              "What does changing the application entry point affect?",
              ["desk/worker.py"], "high"),
        _case("py_pkg_symbol", "symbol_definition",
              "Where is run defined?", ["desk/worker.py"], "high"),
        _case("py_pkg_flow", "execution_flow",
              "Trace the execution flow from the worker.", ["desk/worker.py"], "high"),
    ])

    add("py_multi_package", "python", {
        "billing/__init__.py": "",
        "billing/__main__.py": "from billing.job import run\n",
        "billing/job.py": "def run():\n    return 1\n",
        "kitchen/__init__.py": "",
        "kitchen/__main__.py": "from kitchen.job import run\n",
        "kitchen/job.py": "def run():\n    return 2\n",
        "README.md": readme,
    }, [
        _case("py_pkgs_entry", "application_entry",
              "Where does the app start if more than one package can be launched?",
              ["billing/__main__.py", "kitchen/__main__.py"], "low"),
        _case("py_pkgs_named", "application_entry",
              "Where is the kitchen entry point?", ["kitchen/__main__.py"], "high"),
        _case("py_pkgs_effect", "entry_effect",
              "What is imported by the entry of each package?",
              ["billing/job.py", "kitchen/job.py"], "low"),
        _case("py_pkgs_overview", "overview",
              "Explain the purpose of this codebase.", ["README.md"], "high"),
    ])

    add("py_cli_effects", "python", {
        "pyproject.toml": (
            "[project]\nname = 'shop'\n\n[project.scripts]\n"
            "shop = 'shop.cli:main'\n"
        ),
        "shop/__init__.py": "",
        "shop/cli.py": "from shop.service import place_order\n\ndef main():\n    return place_order()\n",
        "shop/service.py": (
            "from shop.store import save\n\n"
            "def place_order():\n    return save()\n"
        ),
        "shop/store.py": "def save():\n    return True\n",
        "shop/models.py": "class OrderRecord:\n    pass\n",
        "shop/usage.py": "from shop.models import OrderRecord\n",
        "tests/test_order.py": "class OrderRecord:\n    pass\n",
        "migrations/0001_orders.sql": "CREATE TABLE orders (\n  id INTEGER\n);\n",
        "README.md": readme,
    }, [
        _case("py_fx_entry", "application_entry",
              "Where is the application's entry point for the shop command?",
              ["shop/cli.py"], "high"),
        _case("py_fx_direct", "entry_effect",
              "What does the entry point invoke before anything is stored?",
              ["shop/service.py"], "high"),
        _case("py_fx_flow", "execution_flow",
              "How does place_order flow into storage?",
              ["shop/service.py", "shop/store.py"], "high"),
        _case("py_fx_general", "general_retrieval",
              "How does save persist a row?", ["shop/store.py"], "high"),
        _case("py_fx_schema", "schema",
              "Where is the orders database schema defined?",
              ["migrations/0001_orders.sql"], "high"),
        _case("py_fx_symbol", "symbol_definition",
              "Where is OrderRecord defined?", ["shop/models.py"], "high"),
        _case("py_fx_model", "schema",
              "Where is the OrderRecord model defined?", ["shop/models.py"], "high"),
    ])

    add("py_misleading_main", "python", {
        "pyproject.toml": (
            "[project]\nname = 'desk'\n\n[project.scripts]\n"
            "desk = 'app.cli:main'\n"
        ),
        "app/__init__.py": "",
        "app/cli.py": "def main():\n    return 0\n",
        "examples/demo/main.py": "def main():\n    return 'demo'\n\nif __name__ == '__main__':\n    main()\n",
        "tests/test_cli.py": "def main():\n    return 'test'\n",
        "README.md": readme,
    }, [
        _case("py_mis_entry", "application_entry",
              "Which file is the application entry point?", ["app/cli.py"], "high"),
        _case("py_mis_negative", "negative_or_unrecognized",
              "Where is the demo's secret key?", [], "not_high", "negative"),
        _case("py_mis_overview", "overview",
              "What does this repo do besides the nested demo?", ["README.md"], "high"),
    ])

    add("py_definitions", "python", {
        "catalog/__init__.py": "",
        "catalog/sales/__init__.py": "",
        "catalog/sales/order.py": "class OrderRecord:\n    pass\n",
        "catalog/warehouse/__init__.py": "",
        "catalog/warehouse/order.py": "class OrderRecord:\n    pass\n",
        "catalog/usage.py": "from catalog.sales.order import OrderRecord\n",
        "tests/test_order.py": "class OrderRecord:\n    pass\n",
        "README.md": "# Catalog\n\nTwo order records live in different packages.\n",
    }, [
        _case("py_def_ambiguous", "symbol_definition",
              "Where is OrderRecord declared?",
              ["catalog/sales/order.py", "catalog/warehouse/order.py"], "low"),
        _case("py_def_sales", "symbol_definition",
              "Where is the sales OrderRecord definition?",
              ["catalog/sales/order.py"], "high"),
        _case("py_def_model", "schema",
              "Where is the warehouse OrderRecord model defined?",
              ["catalog/warehouse/order.py"], "high"),
        _case("py_def_general", "general_retrieval",
              "How is a catalog order represented?",
              ["catalog/sales/order.py", "catalog/warehouse/order.py"], "low"),
    ])

    add("dart_flutter", "dart", {
        "pubspec.yaml": "name: waiter\n",
        "lib/main.dart": "import 'app.dart';\n\nvoid main() {\n  runApp(WaiterApp());\n}\n",
        "lib/app.dart": "class WaiterApp {}\n",
        "lib/entry.dart": "class EntryScreen {}\n",
        "README.md": "# Waiter\n\nA Flutter counter for the dining room.\n",
    }, [
        _case("dart_app_entry", "application_entry",
              "Where does the application start in the Flutter tree?",
              ["lib/main.dart"], "high"),
        _case("dart_app_effect", "entry_effect",
              "What does the entry point call when the window opens?",
              ["lib/app.dart"], "high"),
        _case("dart_app_symbol", "symbol_definition",
              "Where is WaiterApp defined?", ["lib/app.dart"], "high"),
        _case("dart_app_overview", "overview",
              "What does this repository do for the dining room?", ["README.md"], "high"),
        _case("dart_app_paraphrase", "application_entry",
              "What runs when a user opens the app?", ["lib/main.dart"], "high"),
    ])

    add("dart_flavors", "dart", {
        "pubspec.yaml": "name: waiter\n",
        "lib/main.dart": "import 'app.dart';\n\nvoid main() {\n  runApp(WaiterApp());\n}\n",
        "lib/app.dart": "class WaiterApp {}\n",
        "lib/main_kitchen.dart": "import 'kitchen.dart';\n\nvoid main() {\n  runApp(KitchenApp());\n}\n",
        "lib/kitchen.dart": "class KitchenApp {}\n",
        "lib/main_counter.dart": "import 'counter.dart';\n\nvoid main() {\n  runApp(CounterApp());\n}\n",
        "lib/counter.dart": "class CounterApp {}\n",
        "README.md": "# Flavors\n\nDining, kitchen, and counter launches.\n",
    }, [
        _case("dart_fl_entry", "application_entry",
              "Where is the application's entry point among the flavors?",
              ["lib/main.dart"], "high"),
        _case("dart_fl_named", "application_entry",
              "Where is the kitchen flavor's entry point?", ["lib/main_kitchen.dart"], "high"),
        _case("dart_fl_effect", "entry_effect",
              "What does changing the application entry point affect in the default flavor?",
              ["lib/app.dart"], "high"),
        _case("dart_fl_overview", "overview",
              "What is this project about across its launch flavors?", ["README.md"], "high"),
    ])

    add("dart_multi_widget", "dart", {
        "pubspec.yaml": "name: waiter\n",
        "lib/main.dart": (
            "import 'app.dart';\nimport 'preview.dart';\n\n"
            "void main() {\n  runApp(WaiterApp());\n}\n"
        ),
        "lib/app.dart": "class WaiterApp {}\n",
        "lib/preview.dart": "class PreviewCard {}\n\nvoid main() {\n  runApp(PreviewCard());\n}\n",
        "README.md": "# Waiter\n\nThe preview widget is not the application launch.\n",
    }, [
        _case("dart_mw_entry", "application_entry",
              "Where is the main entry rather than the preview harness?",
              ["lib/main.dart"], "high"),
        _case("dart_mw_effect", "entry_effect",
              "Which widget is invoked by the entry in lib/main.dart?",
              ["lib/app.dart"], "high"),
        _case("dart_mw_symbol", "symbol_definition",
              "Where is PreviewCard declared?", ["lib/preview.dart"], "high"),
    ])

    add("dart_duplicate_widget", "dart", {
        "pubspec.yaml": "name: waiter\n",
        "lib/main.dart": (
            "import 'left.dart';\nimport 'right.dart';\n\n"
            "void main() {\n  runApp(WaiterApp());\n}\n"
        ),
        "lib/left.dart": "class WaiterApp {}\n",
        "lib/right.dart": "class WaiterApp {}\n",
        "README.md": "# Waiter\n\nTwo files declare WaiterApp.\n",
    }, [
        _case("dart_dup_entry", "application_entry",
              "Where does the app start when the widget name is duplicated?",
              ["lib/main.dart"], "high"),
        _case("dart_dup_effect", "entry_effect",
              "What does the entry point import when two widgets share a name?",
              ["lib/left.dart", "lib/right.dart"], "low"),
        _case("dart_dup_symbol", "symbol_definition",
              "Where is WaiterApp defined if two files declare it?",
              ["lib/left.dart", "lib/right.dart"], "low"),
    ])

    add("dart_unrelated_entry", "dart", {
        "pubspec.yaml": "name: waiter\n",
        "lib/main.dart": "import 'shell.dart';\n\nvoid main() {\n  runApp(ShellApp());\n}\n",
        "lib/shell.dart": "class ShellApp {}\n",
        "lib/entry.dart": "class EntryScreen {}\n",
        "README.md": "# Shell\n\nentry.dart is a screen, not a launch file.\n",
    }, [
        _case("dart_un_entry", "application_entry",
              "Where is the entry point, ignoring the screen named entry?",
              ["lib/main.dart"], "high"),
        _case("dart_un_effect", "entry_effect",
              "What does the entry point call from the shell launch?",
              ["lib/shell.dart"], "high"),
        _case("dart_un_symbol", "symbol_definition",
              "Show me the declaration of EntryScreen.", ["lib/entry.dart"], "high"),
        _case("dart_un_negative", "negative_or_unrecognized",
              "Where is the data for this screen?", [], "not_high", "negative"),
    ])

    add("go_single", "go", {
        "go.mod": "module example.com/shop\n\ngo 1.22\n",
        "main.go": "package main\n\nfunc main() {\n\tboot()\n}\n",
        "boot.go": "package main\n\nfunc boot() {\n}\n",
        "README.md": "# Shop\n\nOne Go executable.\n",
    }, [
        _case("go_one_entry", "application_entry",
              "Where does the application start in the Go module?", ["main.go"], "high"),
        _case("go_one_effect", "entry_effect",
              "What does the entry point call inside package main?", ["boot.go"], "high"),
        _case("go_one_flow", "execution_flow",
              "Trace the call flow from main into boot.", ["main.go", "boot.go"], "high"),
        _case("go_one_overview", "overview",
              "What does this repository do as a single executable?", ["README.md"], "high"),
        _case("go_one_paraphrase", "entry_effect",
              "If the startup file changes, which helper must change with it?",
              ["boot.go"], "high"),
    ])

    add("go_multi_cmd", "go", {
        "go.mod": "module example.com/counter\n\ngo 1.22\n",
        "cmd/billing/main.go": "package main\n\nfunc main() {\n}\n",
        "cmd/kitchen/main.go": "package main\n\nfunc main() {\n}\n",
        "README.md": "# Counter\n\nTwo commands.\n",
    }, [
        _case("go_cmd_entry", "application_entry",
              "Where is the entry point among the cmd programs?",
              ["cmd/billing/main.go", "cmd/kitchen/main.go"], "low"),
        _case("go_cmd_named", "application_entry",
              "Where is the billing command's entry point?", ["cmd/billing/main.go"], "high"),
        _case("go_cmd_overview", "overview",
              "What is this codebase about if it ships two commands?", ["README.md"], "high"),
        _case("go_cmd_negative", "schema",
              "Where is the wallet schema defined?", [], "not_high", "negative"),
    ])

    add("go_library", "go", {
        "go.mod": "module example.com/ledger\n\ngo 1.22\n",
        "post.go": "package ledger\n\nfunc Post() {\n}\n",
        "doc.go": "package ledger\n",
        "README.md": "# Ledger\n\nA library. Nothing here is an executable.\n",
    }, [
        _case("go_lib_entry", "application_entry",
              "Where is the application's entry point in this library?",
              [], "not_high", "negative"),
        _case("go_lib_symbol", "symbol_definition",
              "Where is Post defined?", ["post.go"], "high"),
        _case("go_lib_overview", "overview",
              "What does this repository do without a main package?", ["README.md"], "high"),
        _case("go_lib_negative", "negative_or_unrecognized",
              "Which file starts the server?", [], "not_high", "negative"),
    ])

    add("go_similar_funcs", "go", {
        "go.mod": "module example.com/format\n\ngo 1.22\n",
        "format_json.go": "package format\n\nfunc FormatJSON() {\n}\n",
        "format_text.go": "package format\n\nfunc FormatText() {\n}\n",
        "README.md": "# Format\n\nTwo formatters.\n",
    }, [
        _case("go_sim_symbol", "symbol_definition",
              "Where is FormatJSON defined?", ["format_json.go"], "high"),
        _case("go_sim_other", "symbol_definition",
              "Where is FormatText declared?", ["format_text.go"], "high"),
        _case("go_sim_entry", "application_entry",
              "Where does the application start if every file is a library?",
              [], "not_high", "negative"),
        _case("go_sim_general", "general_retrieval",
              "How does FormatJSON encode a value?", ["format_json.go"], "high"),
    ])

    add("go_cross_package", "go", {
        "go.mod": "module example.com/shop\n\ngo 1.22\n",
        "main.go": (
            "package main\n\n"
            "import \"example.com/shop/internal/store\"\n\n"
            "func main() {\n\tstore.Save()\n}\n"
        ),
        "internal/store/save.go": "package store\n\nfunc Save() {\n}\n",
        "internal/store/audit.go": "package store\n\nfunc Audit() {\n}\n",
        "README.md": "# Shop\n\nmain calls store.Save in another package.\n",
    }, [
        _case("go_x_entry", "application_entry",
              "Where is the main entry of the shop module?", ["main.go"], "high"),
        _case("go_x_effect", "entry_effect",
              "What does the entry point call across packages?",
              ["internal/store/save.go"], "high"),
        _case("go_x_flow", "execution_flow",
              "Trace the execution flow from main to Save.",
              ["main.go", "internal/store/save.go"], "high"),
        _case("go_x_symbol", "symbol_definition",
              "Where is Save defined?", ["internal/store/save.go"], "high"),
    ])

    add("rust_bin_lib", "rust", {
        "Cargo.toml": "[package]\nname = 'desk'\nversion = '0.1.0'\n",
        "src/main.rs": "fn main() {\n    desk::run();\n}\n",
        "src/lib.rs": "pub fn run() {}\n",
        "README.md": "# Desk\n\nA Rust binary and its library crate.\n",
    }, [
        _case("rs_bin_entry", "application_entry",
              "Where does the application start in the Rust crate?", ["src/main.rs"], "high"),
        _case("rs_bin_effect", "entry_effect",
              "What does the entry point call in the library crate?", ["src/lib.rs"], "high"),
        _case("rs_bin_symbol", "symbol_definition",
              "Where is run defined in the library?", ["src/lib.rs"], "high"),
        _case("rs_bin_overview", "overview",
              "What does this repository do as a binary plus library?", ["README.md"], "high"),
    ])

    add("rust_multi_bin", "rust", {
        "Cargo.toml": "[package]\nname = 'counter'\nversion = '0.1.0'\n",
        "src/main.rs": "fn main() {}\n",
        "src/bin/billing.rs": "fn main() {}\n",
        "src/bin/kitchen.rs": "fn main() {}\n",
        "README.md": "# Counter\n\nThree Rust binaries.\n",
    }, [
        _case("rs_bins_entry", "application_entry",
              "Where is the entry point when the crate has extra binaries?",
              ["src/main.rs", "src/bin/billing.rs", "src/bin/kitchen.rs"], "low"),
        _case("rs_bins_named", "application_entry",
              "Where is the billing binary's entry point?", ["src/bin/billing.rs"], "high"),
        _case("rs_bins_overview", "overview",
              "What is this project about with three binaries?", ["README.md"], "high"),
    ])

    add("rust_workspace", "rust", {
        "Cargo.toml": "[workspace]\nmembers = ['crates/desk', 'crates/printer']\n",
        "crates/desk/Cargo.toml": "[package]\nname = 'desk'\nversion = '0.1.0'\n",
        "crates/desk/src/main.rs": "fn main() {}\n",
        "crates/printer/Cargo.toml": "[package]\nname = 'printer'\nversion = '0.1.0'\n",
        "crates/printer/src/lib.rs": "pub fn print_ticket() {}\n",
        "README.md": "# Workspace\n\nThe desk crate is the binary.\n",
    }, [
        _case("rs_ws_entry", "application_entry",
              "Where does the app start inside the workspace?",
              ["crates/desk/src/main.rs"], "high"),
        _case("rs_ws_symbol", "symbol_definition",
              "Where is print_ticket defined?", ["crates/printer/src/lib.rs"], "high"),
        _case("rs_ws_overview", "overview",
              "Explain the purpose of this workspace codebase.", ["README.md"], "high"),
        _case("rs_ws_negative", "negative_or_unrecognized",
              "Where is the primary data for the printer?", [], "not_high", "negative"),
    ])

    add("ts_package_bin", "typescript", {
        "package.json": '{"name":"desk","bin":{"desk":"./src/cli.ts"}}\n',
        "src/cli.ts": "export function main() {\n  return 0;\n}\n",
        "src/util.ts": "export function help() {\n  return 'help';\n}\n",
        "README.md": "# Desk\n\nThe package bin points at src/cli.ts.\n",
    }, [
        _case("ts_bin_entry", "application_entry",
              "Where is the application's entry point declared by the package bin?",
              ["src/cli.ts"], "high"),
        _case("ts_bin_symbol", "symbol_definition",
              "Where is main defined?", ["src/cli.ts"], "high"),
        _case("ts_bin_general", "general_retrieval",
              "How does help describe the command?", ["src/util.ts"], "high"),
        _case("ts_bin_overview", "overview",
              "What does this repository do for the desk command?", ["README.md"], "high"),
    ])

    add("ts_exports_main", "typescript", {
        "package.json": (
            '{"name":"desk","main":"./src/index.ts",'
            '"exports":{".":"./src/index.ts"}}\n'
        ),
        "src/index.ts": "export function start() {\n  return 1;\n}\n",
        "src/legacy/main.ts": "export function oldStart() {\n  return 0;\n}\n",
        "README.md": "# Desk\n\nPackage exports point at src/index.ts.\n",
    }, [
        _case("ts_exp_entry", "application_entry",
              "Where does the application start according to package exports?",
              ["src/index.ts"], "high"),
        _case("ts_exp_symbol", "symbol_definition",
              "Where is start defined?", ["src/index.ts"], "high"),
        _case("ts_exp_overview", "overview",
              "What does this project do when exports select the index?", ["README.md"], "high"),
    ])

    add("ts_html_entry", "typescript", {
        "index.html": "<script type=\"module\" src=\"src/boot.tsx\"></script>\n",
        "src/boot.tsx": "export function boot() {\n  return true;\n}\n",
        "src/screens/main.tsx": "export function Screen() {\n  return null;\n}\n",
        "README.md": "# Booth\n\nThe HTML page loads src/boot.tsx.\n",
    }, [
        _case("ts_html_entry", "application_entry",
              "Where is the entry point loaded by the HTML page?", ["src/boot.tsx"], "high"),
        _case("ts_html_symbol", "symbol_definition",
              "Where is boot defined?", ["src/boot.tsx"], "high"),
        _case("ts_html_flow", "execution_flow",
              "Trace the execution flow from the page script.", ["src/boot.tsx"], "high"),
        _case("ts_html_overview", "overview",
              "What is this repository about from the page that loads it?", ["README.md"], "high"),
    ])

    add("ts_nested_main", "typescript", {
        "package.json": '{"name":"booth"}\n',
        "src/main.tsx": "export function mount() {\n  return 1;\n}\n",
        "examples/demo/main.tsx": "export function demo() {\n  return 0;\n}\n",
        "README.md": "# Booth\n\nThe application entry is src/main.tsx.\n",
    }, [
        _case("ts_nest_entry", "application_entry",
              "Where is the application's entry point rather than the demo?",
              ["src/main.tsx"], "high"),
        _case("ts_nest_symbol", "symbol_definition",
              "Where is mount declared?", ["src/main.tsx"], "high"),
        _case("ts_nest_general", "general_retrieval",
              "How does demo render a sample?", ["examples/demo/main.tsx"], "high"),
    ])

    add("neg_no_executable", "negative", {
        "README.md": "# Notes\n\nThere is no program to launch.\n",
        "docs/guide.md": "Write notes. Do not start a process.\n",
    }, [
        _case("neg_none_entry", "application_entry",
              "Where does the application start if the tree has no program?",
              [], "not_high", "negative"),
        _case("neg_none_effect", "entry_effect",
              "What does the entry point affect when nothing launches?",
              [], "not_high", "negative"),
        _case("neg_none_overview", "overview",
              "What does this repository do with only notes?", ["README.md"], "high"),
        _case("neg_none_symbol", "symbol_definition",
              "Where is LaunchPad defined?", [], "not_high", "negative"),
    ])

    add("neg_library_only", "negative", {
        "catalog/__init__.py": "",
        "catalog/pricing.py": "def quote_total():\n    return 3\n",
        "README.md": "# Catalog\n\nLibrary functions only.\n",
    }, [
        _case("neg_lib_entry", "application_entry",
              "Where is the main entry of this Python library?", [], "not_high", "negative"),
        _case("neg_lib_symbol", "symbol_definition",
              "Where is quote_total defined?", ["catalog/pricing.py"], "high"),
        _case("neg_lib_general", "general_retrieval",
              "How does quote_total price a line?", ["catalog/pricing.py"], "high"),
        _case("neg_lib_overview", "overview",
              "What does this repo do as a library?", ["README.md"], "high"),
    ])

    add("neg_malformed", "negative", {
        "pyproject.toml": "this is not toml [\n",
        "pubspec.yaml": ":\n  - [\n",
        "go.mod": "not a module file\n",
        "examples/tool/main.py": "def main():\n    return 1\n\nif __name__ == '__main__':\n    main()\n",
        "README.md": "# Broken\n\nManifests do not parse.\n",
    }, [
        _case("neg_bad_entry", "application_entry",
              "Where is the application's entry point when the manifests are broken?",
              [], "not_high", "negative"),
        _case("neg_bad_effect", "entry_effect",
              "What does changing the application entry point affect if no launcher parses?",
              [], "not_high", "negative"),
        _case("neg_bad_overview", "overview",
              "What does this repository do with broken manifests?", ["README.md"], "high"),
        _case("neg_bad_negative", "schema",
              "Where is the ledger table schema defined?", [], "not_high", "negative"),
    ])

    add("neg_misleading_names", "negative", {
        "src/entry.py": "class Helper:\n    pass\n",
        "src/main_backup.py": "def leftover():\n    return 0\n",
        "lib/entry.dart": "class EntryScreen {}\n",
        "cmd/tool/main.go": "package tool\n\nfunc notMain() {\n}\n",
        "README.md": "# Names\n\nFilenames mention entry and main. None launch.\n",
    }, [
        _case("neg_name_entry", "application_entry",
              "Where does the application start given only misleading filenames?",
              [], "not_high", "negative"),
        _case("neg_name_symbol", "symbol_definition",
              "Where is Helper defined?", ["src/entry.py"], "high"),
        _case("neg_name_overview", "overview",
              "What is this project about if the filenames are decoys?", ["README.md"], "high"),
        _case("neg_name_negative", "negative_or_unrecognized",
              "Where is the data behind those filenames?", [], "not_high", "negative"),
    ])

    add("neg_test_reference", "negative", {
        "src/ledger.py": "class LedgerEntry:\n    pass\n",
        "src/usage.py": "from src.ledger import LedgerEntry\n",
        "tests/test_ledger.py": "class LedgerEntry:\n    pass\n",
        "tests/test_phantom.py": "class PhantomOnly:\n    pass\n",
        "README.md": "# Ledger\n\nThe production class is src/ledger.py.\n",
    }, [
        _case("neg_test_prod", "symbol_definition",
              "Where is LedgerEntry defined?", ["src/ledger.py"], "high"),
        _case("neg_test_only", "symbol_definition",
              "Where is PhantomOnly defined?", ["tests/test_phantom.py"], "low"),
        _case("neg_test_model", "schema",
              "Where is the LedgerEntry model defined?", ["src/ledger.py"], "high"),
        _case("neg_test_entry", "application_entry",
              "Where is the entry point of the ledger library?", [], "not_high", "negative"),
    ])

    return repos


def iter_cases(repos=None):
    for repo in repos if repos is not None else build_catalog():
        for case in repo["cases"]:
            yield repo, case
