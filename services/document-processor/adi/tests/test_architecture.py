"""Architecture rules of ADI-01/02, enforced: dependency direction, lazy SDK imports, and an LLM that cannot be reached from any command."""
import ast
import subprocess
import sys
import unittest
from pathlib import Path

ADI = Path(__file__).resolve().parents[1]
SERVICE = ADI.parent
ENGINE_PACKAGES = {"excel_reconciliation"}                 # the only existing Globiq package ADI may depend on, read-only
LAZY_SDKS = {"twilio", "google"}                           # official SDKs: imported only inside the function that makes a real call


def adi_sources():
    return [p for p in ADI.rglob("*.py") if "tests" not in p.relative_to(ADI).parts and "__pycache__" not in p.parts]


def imports(tree, module_level):
    nodes = tree.body if module_level else [n for f in ast.walk(tree) if isinstance(f, (ast.FunctionDef, ast.AsyncFunctionDef)) for n in ast.walk(f)]
    for n in nodes:
        if isinstance(n, ast.Import):
            for a in n.names:
                yield a.name.split(".")[0]
        elif isinstance(n, ast.ImportFrom) and n.level == 0 and n.module:
            yield n.module.split(".")[0]


class DependencyDirectionTests(unittest.TestCase):
    def test_module_level_imports_are_standard_library_adi_or_the_excel_engine(self):
        allowed = set(sys.stdlib_module_names) | {"adi"} | ENGINE_PACKAGES
        bad = {}
        for p in adi_sources():
            for name in set(imports(ast.parse(p.read_text(encoding="utf-8")), True)) - allowed:
                bad.setdefault(str(p.relative_to(ADI)), []).append(name)
        self.assertEqual(bad, {})

    def test_sdks_are_imported_lazily_and_only_where_a_real_call_is_made(self):
        where = {}
        for p in adi_sources():
            for name in set(imports(ast.parse(p.read_text(encoding="utf-8")), False)) & LAZY_SDKS:
                where.setdefault(name, set()).add(p.name)
        self.assertEqual(where, {"twilio": {"providers.py"}, "google": {"llm.py"}})

    def test_nothing_outside_adi_imports_adi(self):
        offenders = []
        for p in SERVICE.rglob("*.py"):
            rel = p.relative_to(SERVICE)
            if rel.parts[0] in ("adi", "__pycache__") or "node_modules" in rel.parts:
                continue
            text = p.read_text(encoding="utf-8", errors="ignore")
            if "import adi" in text or "from adi" in text:
                offenders.append(str(rel))
        self.assertEqual(offenders, [])

    def test_importing_every_adi_module_loads_no_sdk_http_client_nlp_or_agent_code(self):
        code = ("import importlib, pkgutil, sys, adi\n"
                "for m in pkgutil.walk_packages(adi.__path__, 'adi.'):\n"
                "    if '.tests' not in m.name: importlib.import_module(m.name)\n"
                "bad = sorted(n for n in sys.modules if n.split('.')[0] in ('twilio', 'google', 'requests', 'urllib3', 'httpx', 'ragab_nlp', 'local_agent'))\n"
                "print(','.join(bad))\n")
        done = subprocess.run([sys.executable, "-B", "-c", code], cwd=str(SERVICE), capture_output=True, text=True, timeout=60)
        self.assertEqual(done.returncode, 0, done.stderr[-400:])
        self.assertEqual(done.stdout.strip(), "")


class NoLlmReachableTests(unittest.TestCase):
    def test_no_command_module_imports_the_llm_adapter(self):
        """The Gemini adapter exists for ADI-03. Nothing in the command line, the delivery flow or the reports may import it."""
        offenders = []
        for p in adi_sources():
            if p.name in ("llm.py", "__init__.py"):
                continue
            tree = ast.parse(p.read_text(encoding="utf-8"))
            for n in ast.walk(tree):
                if isinstance(n, ast.ImportFrom) and (n.module or "").split(".")[-1] == "llm" and n.level > 0:
                    offenders.append(p.name)
                if isinstance(n, ast.ImportFrom) and n.level > 0 and n.module is None and any(a.name == "llm" for a in n.names):
                    offenders.append(p.name)
        self.assertEqual(offenders, [])


if __name__ == "__main__":
    unittest.main()
