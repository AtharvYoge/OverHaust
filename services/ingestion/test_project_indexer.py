"""Tests for project/file ingestion and incremental indexing."""
import logging
import sys, os, tempfile, shutil, time
from pathlib import Path
sys.path.append(os.path.join(os.path.dirname(__file__), '..', '..'))

import pytest

from services.ingestion.project_indexer import (
    IndexFileLimitError,
    ProjectIndexer,
    PathSecurityError,
)


def make_tree(root: Path):
    (root / 'src').mkdir(parents=True)
    (root / 'node_modules' / 'junk').mkdir(parents=True)
    (root / 'node_modules' / 'junk' / 'index.js').write_text('function ignored() {}')
    (root / 'src' / 'app.ts').write_text(
        'import { render } from "react-dom";\n'
        'import { helper } from "./utils";\n'
        'export function main() { return 1; }\n'
        'export class App { start() {} }\n'
    )
    (root / 'src' / 'utils.ts').write_text(
        'export function helper(): number { return 42; }\n'
        'export interface Config { port: number }\n'
        'export type ID = string;\n'
    )
    (root / 'src' / 'server.py').write_text(
        'import os\nfrom fastapi import FastAPI\n\n'
        'def create_app():\n    return FastAPI()\n\n'
        'class Server:\n    pass\n'
    )
    (root / 'package.json').write_text('{"name":"demo","dependencies":{"react":"^18"}}')
    (root / 'README.md').write_text('# Demo project\nA test project.')
    (root / 'binary.bin').write_bytes(b'\x00\x01\x02')  # skipped: not allowed ext


def test_shebang_script_without_extension_is_indexed():
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        (root / "exe").mkdir()
        (root / "exe" / "jekyll").write_text("#!/usr/bin/env ruby\nputs 'hi'\n")
        (root / "README").write_text("plain text, no shebang\n")
        (root / "src").mkdir()
        (root / "src" / "app.rb").write_text("class App\nend\n")
        idx = ProjectIndexer().index_project(str(root), "proj-shebang")
        paths = {f.path for f in idx.files}
        assert "exe/jekyll" in paths
        assert "src/app.rb" in paths
        assert "README" not in paths


def test_index_basic_tree():
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        make_tree(root)
        idx = ProjectIndexer().index_project(str(root), 'proj-x')
        paths = {f.path for f in idx.files}
        assert 'src/app.ts' in paths
        assert 'src/utils.ts' in paths
        assert 'src/server.py' in paths
        assert 'package.json' in paths
        assert not any('node_modules' in p for p in paths), "node_modules must be skipped"
        assert not any(p.endswith('.bin') for p in paths)
        print(f"✓ indexed {len(idx.files)} files, {idx.total_tokens} tokens")


def test_symbol_extraction():
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        make_tree(root)
        idx = ProjectIndexer().index_project(str(root), 'proj-x')
        by_path = {f.path: f for f in idx.files}
        app = by_path['src/app.ts']
        names = {s.name: s.kind for s in app.symbols}
        assert names.get('main') == 'function'
        assert names.get('App') == 'class'
        utils = by_path['src/utils.ts']
        kinds = {s.name: s.kind for s in utils.symbols}
        assert kinds.get('helper') == 'function'
        assert kinds.get('Config') == 'interface'
        assert kinds.get('ID') == 'interface'  # type alias grouped with interface
        server = by_path['src/server.py']
        pynames = {s.name: s.kind for s in server.symbols}
        assert pynames.get('create_app') == 'function'
        assert pynames.get('Server') == 'class'
        assert set(utils.exports) == {'helper', 'Config', 'ID'}
        print(f"✓ symbols: {idx.stats['symbols']} total across {len(idx.files)} files")


def test_imports_and_dependencies():
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        make_tree(root)
        idx = ProjectIndexer().index_project(str(root), 'proj-x')
        deps = idx.dependencies
        assert 'react-dom' in deps['src/app.ts']
        assert './utils' in deps['src/app.ts']
        assert 'os' in deps['src/server.py']
        assert 'fastapi' in deps['src/server.py']
        print(f"✓ dependencies extracted for {len(deps)} files")


def test_config_detection():
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        make_tree(root)
        idx = ProjectIndexer().index_project(str(root), 'proj-x')
        pkg = next(f for f in idx.files if f.path == 'package.json')
        assert pkg.is_config
        assert len(pkg.symbols) == 0
        print("✓ config files detected, not symbol-parsed")


def test_path_security():
    idx = ProjectIndexer()
    try:
        idx.index_project('/nonexistent-path-xyz-123', 'ghost')
        raise AssertionError("should have raised")
    except PathSecurityError:
        print("✓ nonexistent path rejected")
    with tempfile.NamedTemporaryFile() as f:
        try:
            idx.index_project(f.name, 'file-root')
            raise AssertionError("file root should be rejected")
        except PathSecurityError:
            print("✓ file-as-root rejected")


def test_incremental_diff_and_apply():
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        make_tree(root)
        indexer = ProjectIndexer()
        idx1 = indexer.index_project(str(root), 'proj-x')

        # modify one file, add one, delete one, rename one
        time.sleep(0.01)
        (root / 'src' / 'utils.ts').write_text(
            'export function helper(): number { return 43; }\n'
            'export interface Config { port: number; host: string }\n'
            'export type ID = string;\n'
        )
        (root / 'src' / 'new_module.ts').write_text('export const x = 1;\n')
        (root / 'README.md').unlink()
        server_content = (root / 'src' / 'server.py').read_text()
        (root / 'src' / 'server.py').unlink()
        (root / 'src' / 'api_server.py').write_text(server_content)

        diff = indexer.diff_project(idx1)
        assert 'src/utils.ts' in diff['modified'], diff
        assert 'src/new_module.ts' in diff['added'], diff
        assert 'README.md' in diff['deleted'], diff
        assert ('src/server.py', 'src/api_server.py') in diff['renamed'], diff

        idx2 = indexer.apply_diff(idx1, diff)
        paths2 = {f.path for f in idx2.files}
        assert 'src/api_server.py' in paths2
        assert 'src/server.py' not in paths2
        assert 'src/new_module.ts' in paths2
        assert 'README.md' not in paths2
        # unchanged files reused (same object content hash preserved)
        app1 = next(f for f in idx1.files if f.path == 'src/app.ts')
        app2 = next(f for f in idx2.files if f.path == 'src/app.ts')
        assert app1.sha256 == app2.sha256
        # updated symbols re-extracted
        utils2 = next(f for f in idx2.files if f.path == 'src/utils.ts')
        assert 'host: string' not in str(utils2.symbols)  # sanity: re-parsed new content
        assert any(s.name == 'Config' for s in utils2.symbols)
        print(f"✓ incremental: mod={diff['modified']}, add={diff['added']}, "
              f"del={diff['deleted']}, ren={diff['renamed']}")
        print(f"  index updated: {len(idx1.files)} -> {len(idx2.files)} files")


def test_dart_symbol_extraction():
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        (root / "lib" / "services").mkdir(parents=True)
        (root / "lib" / "services" / "kitchen.dart").write_text(
            "class KitchenPrintService {\n"
            "  String buildKotText(String orderId) {\n"
            "    return orderId;\n"
            "  }\n"
            "}\n"
            "Future<void> addOrder(String id) async {}\n"
        )
        idx = ProjectIndexer().index_project(str(root), "dart-proj")
        f = next(x for x in idx.files if x.path == "lib/services/kitchen.dart")
        names = {s.name: (s.kind, s.exported) for s in f.symbols}
        assert "KitchenPrintService" in names
        assert names["KitchenPrintService"][1] is True
        assert "buildKotText" in names
        assert "addOrder" in names


def test_dart_private_helper_extraction():
    """Private helper: multiline signature, non-Future/void return, brace on a later line."""
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        (root / "lib").mkdir()
        (root / "lib" / "ticket_service.dart").write_text(
            "class TicketService {\n"
            "  bool _enqueuePrintForLatest({\n"
            "    required String id,\n"
            "    void Function()? onDone,\n"
            "  })\n"
            "  {\n"
            "    return id.isNotEmpty;\n"
            "  }\n"
            "}\n"
        )
        idx = ProjectIndexer().index_project(str(root), "dart-priv")
        f = next(x for x in idx.files if x.path.endswith("ticket_service.dart"))
        names = {s.name: s.kind for s in f.symbols}
        assert names.get("_enqueuePrintForLatest") == "function"


def _write_numbered_modules(root: Path, count: int) -> None:
    for i in range(count):
        (root / f"mod{i}.py").write_text(f"def f{i}():\n    return {i}\n")


def test_file_limit_warns_and_records_dropped(monkeypatch, caplog):
    monkeypatch.setenv("OVERHAUST_MAX_INDEX_FILES", "2")
    monkeypatch.setenv("OVERHAUST_INDEX_FILE_LIMIT", "warn")
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        _write_numbered_modules(root, 5)
        with caplog.at_level(logging.WARNING):
            idx = ProjectIndexer().index_project(str(root), "limit-warn")
        assert len(idx.files) == 2
        assert idx.stats["files_dropped"] == 3
        assert idx.stats["file_limit"] == 2
        assert "dropped 3" in caplog.text


def test_file_limit_error_reports_dropped_count(monkeypatch):
    monkeypatch.setenv("OVERHAUST_MAX_INDEX_FILES", "2")
    monkeypatch.setenv("OVERHAUST_INDEX_FILE_LIMIT", "error")
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        _write_numbered_modules(root, 4)
        with pytest.raises(IndexFileLimitError) as exc:
            ProjectIndexer().index_project(str(root), "limit-error")
        assert exc.value.limit == 2
        assert exc.value.indexed == 2
        assert exc.value.dropped == 2
        assert "dropped 2" in str(exc.value)


def _names(index, path):
    file_index = next(item for item in index.files if item.path == path)
    return {(symbol.name, symbol.kind) for symbol in file_index.symbols}


def test_typescript_constants_and_schema_declarations():
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        (root / "ledger").mkdir()
        (root / "ledger" / "forms.ts").write_text(
            "export function openGate() { return 1; }\n"
            "export class TideTable { read() { return 1; } }\n"
            "export const HarborDraftSchema = z\n"
            "  .strictObject({\n"
            "    berth: z.string(),\n"
            "  });\n"
            "export const MaxDraftMeters: number = 12;\n"
            "const inferredPierCount = 4;\n"
            "export const launchHarbor = createHarbor({\n"
            "  name: 'north',\n"
            "});\n"
            "export const pierMap: ReadonlyMap<string, number> = buildPierMap();\n"
        )
        idx = ProjectIndexer().index_project(str(root), "ledger")
        assert _names(idx, "ledger/forms.ts") == {
            ("openGate", "function"),
            ("TideTable", "class"),
            ("HarborDraftSchema", "const"),
            ("MaxDraftMeters", "const"),
            ("inferredPierCount", "const"),
            ("launchHarbor", "const"),
            ("pierMap", "const"),
        }


def test_java_and_csharp_declarations():
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        (root / "glow").mkdir()
        (root / "storage").mkdir()
        (root / "glow" / "Base.java").write_text(
            "package glow;\n"
            "public abstract class LumenApplication {\n"
            "    public LumenApplication(String room) {\n"
            "    }\n"
            "    public final List<Map<String, Integer>> brightness() {\n"
            "        return List.of();\n"
            "    }\n"
            "    protected void pulse()\n"
            "    {\n"
            "    }\n"
            "    static void dim() {\n"
            "    }\n"
            "}\n"
            "class Shade {\n"
            "    void lower() {\n"
            "    }\n"
            "}\n"
            "public interface PowerSwitch {\n"
            "    void toggle();\n"
            "}\n"
            "public enum Filament {\n"
            "    WARM\n"
            "}\n"
        )
        (root / "storage" / "Keeper.cs").write_text(
            "namespace Lantern.Storage;\n"
            "public sealed partial class VaultKeeper {\n"
            "    public VaultKeeper(string name) {}\n"
            "    public static async Task<List<string>> UnsealVaultAsync<T>() {\n"
            "        return new List<string>();\n"
            "    }\n"
            "    internal void Seal() {}\n"
            "}\n"
            "public interface IKeyRing {\n"
            "    void Rotate();\n"
            "}\n"
            "public record KeyCard(string Id);\n"
            "public readonly record struct WaxSeal(int Grams);\n"
        )
        idx = ProjectIndexer().index_project(str(root), "typed")
        assert _names(idx, "glow/Base.java") == {
            ("LumenApplication", "class"),
            ("LumenApplication", "function"),
            ("brightness", "function"),
            ("pulse", "function"),
            ("dim", "function"),
            ("Shade", "class"),
            ("lower", "function"),
            ("PowerSwitch", "interface"),
            ("toggle", "function"),
            ("Filament", "enum"),
        }
        assert _names(idx, "storage/Keeper.cs") == {
            ("VaultKeeper", "class"),
            ("VaultKeeper", "function"),
            ("UnsealVaultAsync", "function"),
            ("Seal", "function"),
            ("IKeyRing", "interface"),
            ("Rotate", "function"),
            ("KeyCard", "class"),
            ("WaxSeal", "struct"),
        }


def test_declaration_patterns_ignore_calls_comments_and_strings():
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        (root / "ledger").mkdir()
        (root / "glow").mkdir()
        (root / "storage").mkdir()
        (root / "ledger" / "noise.ts").write_text(
            "// export const GhostSchema = z.object({})\n"
            "/*\n"
            "export const BlockedSchema = z.object({})\n"
            "*/\n"
            "const label = \"export const PhantomSchema = 1\";\n"
            "import { createHarbor } from \"./forms\";\n"
            "const built = new TideTable();\n"
            "const called = openGate();\n"
            "const member = built.read();\n"
            "const reference = TideTable;\n"
        )
        (root / "glow" / "Noise.java").write_text(
            "package glow;\n"
            "// public class GhostLamp {}\n"
            "import glow.LumenApplication;\n"
            "public class Notes {\n"
            "    void demo() {\n"
            "        LumenApplication lamp = new LumenApplication(\"hall\");\n"
            "        lamp.dim();\n"
            "        String text = \"public class FakeLamp {}\";\n"
            "        Filament warm = Filament.WARM;\n"
            "    }\n"
            "}\n"
        )
        (root / "storage" / "Noise.cs").write_text(
            "// public class GhostVault {}\n"
            "using Lantern.Storage;\n"
            "public class Notes {\n"
            "    public void Demo() {\n"
            "        var card = new KeyCard(\"a\");\n"
            "        card.Rotate();\n"
            "        var text = \"public sealed class FakeVault {}\";\n"
            "        VaultKeeper vault = null;\n"
            "    }\n"
            "}\n"
        )
        idx = ProjectIndexer().index_project(str(root), "noise")
        assert _names(idx, "ledger/noise.ts") == {
            ("label", "const"),
            ("built", "const"),
            ("called", "const"),
            ("member", "const"),
            ("reference", "const"),
        }
        assert _names(idx, "glow/Noise.java") == {
            ("Notes", "class"),
            ("demo", "function"),
        }
        assert _names(idx, "storage/Noise.cs") == {
            ("Notes", "class"),
            ("Demo", "function"),
        }


def test_cjs_files_are_indexed_and_updated_incrementally():
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        (root / "runtime").mkdir()
        (root / "runtime" / "pier.cjs").write_text(
            "const { createHarbor } = require('./forms');\n"
            "const PierLimit = 3;\n"
            "function moorBarge() { return 1; }\n"
            "module.exports = { moorBarge };\n"
        )
        indexer = ProjectIndexer()
        first = indexer.index_project(str(root), "pier")
        assert "runtime/pier.cjs" in {item.path for item in first.files}
        assert _names(first, "runtime/pier.cjs") == {
            ("PierLimit", "const"),
            ("moorBarge", "function"),
        }
        (root / "runtime" / "winch.cjs").write_text(
            "function haulLine() { return 2; }\n"
        )
        diff = indexer.diff_project(first)
        assert diff["added"] == ["runtime/winch.cjs"]
        assert diff["modified"] == []
        second = indexer.apply_diff(first, diff)
        assert _names(second, "runtime/pier.cjs") == {
            ("PierLimit", "const"),
            ("moorBarge", "function"),
        }
        assert _names(second, "runtime/winch.cjs") == {("haulLine", "function")}


def test_comment_and_string_masking_keeps_declaration_lines():
    """Masking blanks comments and quotes without shifting later declarations."""
    from services.ingestion.project_indexer import (
        _extract_symbols,
        _mask_comments_and_strings,
    )

    text = (
        "// export class GhostEngine {}\n"
        "/*\n"
        "export class BlockedEngine {}\n"
        "*/\n"
        "const note = \"export class QuotedEngine {}\";\n"
        "\n"
        "export class HarborEngine {\n"
        "  dispatch() { return 1; }\n"
        "}\n"
    )
    masked = _mask_comments_and_strings(text)
    assert len(masked) == len(text)
    assert masked.count("\n") == text.count("\n")
    assert "GhostEngine" not in masked
    assert "BlockedEngine" not in masked
    assert "QuotedEngine" not in masked
    symbols = {symbol.name: symbol for symbol in _extract_symbols(text, "harbor/engine.ts")}
    assert "GhostEngine" not in symbols
    assert "BlockedEngine" not in symbols
    assert "QuotedEngine" not in symbols
    assert symbols["HarborEngine"].kind == "class"
    assert symbols["HarborEngine"].line == 7
    assert text.splitlines()[symbols["HarborEngine"].line - 1].find("HarborEngine") == (
        masked.splitlines()[symbols["HarborEngine"].line - 1].find("HarborEngine")
    )


if __name__ == "__main__":
    print("Running project ingestion tests...\n")
    test_index_basic_tree()
    test_symbol_extraction()
    test_imports_and_dependencies()
    test_config_detection()
    test_path_security()
    test_incremental_diff_and_apply()
    print("\n✓ All project ingestion tests passed!")
