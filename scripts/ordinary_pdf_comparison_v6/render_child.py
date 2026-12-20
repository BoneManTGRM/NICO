"""Private V87 witness; launched only by the guarded, approved controller."""
import json
import os
from pathlib import Path
import socket
import sys

SOURCE = Path("/fixture")
PYTHON = Path("/runtime/python")
DEPS = Path("/runtime/deps")
OUTPUT_MAX = 12 * 1024 * 1024


def require_isolation():
    exact = (
        sys.version_info[:3] == (3, 11, 18)
        and sys.flags.safe_path
        and sys.flags.no_site
        and sys.flags.no_user_site
        and sys.flags.dont_write_bytecode
        and not sys.flags.ignore_environment
        and not sys.flags.hash_randomization
        and os.environ.get("PYTHONHASHSEED") == "0"
        and not ({"PYTHONPATH", "PYTHONHOME", "LD_PRELOAD", "SOURCE_DATE_EPOCH"} & os.environ.keys())
        and os.environ.get("LD_LIBRARY_PATH") == "/runtime/python/lib"
        and os.getuid() == 65532
        and os.getgid() == 65532
        and Path("/proc/self/exe").resolve(strict=True).is_relative_to(PYTHON)
        and Path(sys.executable).resolve(strict=True) == Path("/proc/self/exe").resolve(strict=True)
        and {name for _, name in socket.if_nameindex()} == {"lo"}
        and SOURCE.is_dir()
        and not (SOURCE / ".git").exists()
        and bool(os.statvfs(SOURCE).f_flag & os.ST_RDONLY)
        and bool(os.statvfs(DEPS).f_flag & os.ST_RDONLY)
    )
    if not exact:
        raise ValueError("fixture-isolation")
    status = dict(line.split(":", 1) for line in Path("/proc/self/status")
                  .read_text(encoding="ascii").splitlines() if ":" in line)
    if (status.get("NoNewPrivs", "").strip() != "1" or any(
        int(status[name], 16) != 0
        for name in ("CapInh", "CapPrm", "CapEff", "CapBnd", "CapAmb")
    )):
        raise ValueError("fixture-privileges")
    # The parent verifies all mounts, immutable image, runtime tree, and dependency
    # bytes before start. No normal site processing, host checkout or .pth startup.
    stdlib = []
    for entry in sys.path:
        path = Path(entry)
        if not entry or not path.is_absolute() or not path.is_relative_to(PYTHON):
            raise ValueError("fixture-ambient-import")
        stdlib.append(entry)
    sys.path[:] = [*stdlib, str(DEPS), str(SOURCE)]


def mount_fixture_namespace():
    # All three controls have a tracked tests directory, not an __init__.py.
    # Resolve that one namespace through the already verified fixture bind.
    # Do not search dependency wheels for the fixture package.
    from importlib.machinery import PathFinder
    from importlib.util import module_from_spec

    root = SOURCE / "tests"
    if (root.resolve(strict=True) != root or not root.is_dir()
            or any(name == "tests" or name.startswith("tests.") for name in sys.modules)):
        raise ValueError("fixture-namespace-precondition")
    spec = PathFinder.find_spec("tests", [str(SOURCE)])
    if (spec is None or spec.loader is not None or spec.origin is not None
            or tuple(spec.submodule_search_locations or ()) != (str(root),)):
        raise ValueError("fixture-namespace-origin")
    # Freeze the already verified namespace to one mount, not an ambient
    # search path that may be recomputed by a namespace path object.
    spec.submodule_search_locations = [str(root)]
    package = module_from_spec(spec)
    if tuple(package.__path__) != (str(root),):
        raise ValueError("fixture-namespace-path")
    sys.modules["tests"] = package


def check_fixture_origin(name):
    module = sys.modules.get("tests." + name)
    expected = SOURCE / "tests" / (name + ".py")
    if (module is None or getattr(module, "__file__", None) != str(expected)
            or expected.resolve(strict=True) != expected):
        raise ValueError("fixture-module-origin")


def render(mode, mark, expected_native):
    # Keep this sequence aligned with the historical V87 worker. Rich/phase9
    # fixture definitions are imported for initialization, never rendered.
    import base64
    import copy
    import hashlib
    import html
    import io
    import re

    mark(75)
    from pypdf import PdfReader
    from reportlab.pdfbase.pdfmetrics import stringWidth

    mark(95)
    mount_fixture_namespace()
    try:
        mark(76)
        try:
            from tests.test_comprehensive_report_package_v2 import _package as rich_package
        except ModuleNotFoundError:
            raise  # preserve the existing dedicated hold
        except Exception as exc:
            from runtime_receipt import rich_import_hold
            mark(rich_import_hold(exc))
            raise
        mark(98)
        from runtime_receipt import verify_native_maps
        extension = "/runtime/python/lib/python3.11/lib-dynload/_sqlite3.cpython-311-x86_64-linux-gnu.so"
        loaded = verify_native_maps(expected_native, complete=False)
        if (getattr(sys.modules.get("_sqlite3"), "__file__", None) != extension
                or extension not in loaded or "/runtime/python/lib/libsqlite3.so.0" not in loaded):
            raise ValueError("sqlite-native-binding")
        mark(77)
        from tests.test_phase9_comprehensive_report_integration_v1 import _result as phase9_result
        mark(78)
        from tests.test_v2_premium_report_renderer import _package as small_package
    except ModuleNotFoundError:
        mark(97)
        raise
    mark(96)
    check_fixture_origin("test_comprehensive_report_package_v2")
    check_fixture_origin("test_phase9_comprehensive_report_integration_v1")
    check_fixture_origin("test_v2_premium_report_renderer")
    mark(79)
    from nico.phase17_canonical_artifact_rebuild_v1 import rebuild_client_artifacts
    from nico.phase9_comprehensive_report_integration_v1 import finalize_report_package
    from nico.comprehensive_spanish_client_surface_localization_v86 import (
        install_comprehensive_spanish_client_surface_localization_v86,
    )

    mark(80)
    install_comprehensive_spanish_client_surface_localization_v86()

    arm = sys.argv[1].partition(":")[2]
    if arm:
        mark(100)
        fixture = SOURCE / "tests" / "test_v2_premium_report_renderer.py"
        pin = ("01a06184979d8d1b506b1177675f603d25d9db7c4dc96c4003d1f14ab7ff77e8"
               if arm == "production-bound" else
               "2679cb30a0b792d6c6c5ee136ae9cdcae1639e10ee2b6cee2d6f4a695ea9c7f0")
        if hashlib.sha256(fixture.read_bytes()).hexdigest() != pin:
            raise ValueError("fixture-source")

    inputs = []

    def one(locale, stage):
        mark(stage)
        package = copy.deepcopy(small_package(locale))
        if arm:
            mark(100)
            payload = package["json"]
            record, = payload["scanner_execution_records"]
            revision = payload["identity"]["commit_sha"]
            if revision != "7" * 40 or record["scanner_name"] != "bandit":
                raise ValueError("scanner-binding")
            if arm == "production-bound":
                # Preserve the constructor's insertion order, including the
                # position of the one added key before artifact_hash.
                if "commit_sha" in record or "artifact_hash" not in record:
                    raise ValueError("fixture-shape")
                items = list(record.items())
                items.insert(list(record).index("artifact_hash"), ("commit_sha", revision))
                record.clear()
                record.update(items)
            elif record["commit_sha"] != revision:
                raise ValueError("scanner-binding")
            if arm == "historical":
                del record["commit_sha"]
            mark(stage)
        inputs.append(hashlib.sha256(json.dumps(
            package, allow_nan=False, separators=(",", ":")).encode()).hexdigest())
        report = rebuild_client_artifacts(package)
        mark(stage + 1)
        pdf = base64.b64decode(report["pdf_base64"], validate=True)
        if not 0 < len(pdf) <= 2 * 1024 * 1024:
            raise ValueError("fixture-pdf-budget")
        mark(stage + 2)
        reader = PdfReader(io.BytesIO(pdf))
        if not 0 < len(reader.pages) <= 40 or (locale == "en" and len(reader.pages) != 22):
            raise ValueError("fixture-page-count")
        mark(stage + 3)
        pages = [page.extract_text() or "" for page in reader.pages]
        if sum(map(len, pages)) > 1024 * 1024:
            raise ValueError("fixture-page-text-budget")
        return pdf, pages, reader, report

    pdf, pages, reader, report = one("en", 81)
    one("es-MX", 85)
    repeated, _, _, _ = one("en", 89)
    mark(93)
    if repeated != pdf:
        raise ValueError("fixture-english-not-repeatable")
    if inputs[0] != inputs[2]:
        raise ValueError("repeat-input")
    result = {"pdf_b64": base64.b64encode(pdf).decode("ascii"),
              "inputs": hashlib.sha256("".join(inputs).encode("ascii")).hexdigest()}
    if mode == "baseline":
        return result

    mark(94)
    from reduce_reports import capture_csv_binding, capture_state

    outlines = []
    def visit(items, depth=0):
        if depth > 12:
            raise ValueError("fixture-outline-depth")
        for item in items:
            if isinstance(item, list):
                visit(item, depth + 1)
            else:
                title, page = item.title, reader.get_destination_page_number(item)
                if (len(outlines) >= 500 or not isinstance(title, str)
                        or len(title) > 1024 or not 0 <= page < len(reader.pages)):
                    raise ValueError("fixture-outline-entry")
                outlines.append((depth, title, page))
    visit(reader.outline)
    streams = []
    total_size = 0
    for page in reader.pages:
        stream = page.get_contents()
        raw = b"" if stream is None else stream.get_data()
        total_size += len(raw)
        if total_size > 16 * 1024 * 1024:
            raise ValueError("fixture-decoded-stream-budget")
        streams.append(hashlib.sha256(raw).hexdigest())
    mark(101)
    result.update(capture_state(report))
    mark(102)
    binding = capture_csv_binding(report)
    binding["csv_b64"] = base64.b64encode(binding.pop("csv_bytes")).decode("ascii")
    result.update(binding, pages=pages, outlines=outlines, stream_hashes=streams)
    return result


def report_render(mode, mark, expected_native):
    """Defer only the receipt module in the sealed report-only process."""
    from hashlib import sha256
    from importlib.machinery import PathFinder, SourceFileLoader

    name = "nico.ordinary_workflow_receipt"
    source = SOURCE / "nico" / "ordinary_workflow_receipt.py"
    if not source.exists():
        return render(mode, mark, expected_native)
    mark(99)
    if (name in sys.modules or source.resolve(strict=True) != source
            or sha256(source.read_bytes()).hexdigest() !=
            "7722c7a59559e4204b17812fe03342e04518c4b83ae10983dc628781125d9f48"):
        raise ValueError("receipt-source")

    class ReceiptFinder:
        module = None
        failed = False

        def find_spec(self, fullname, path, target=None):
            if fullname != name:
                return None
            spec = PathFinder.find_spec(fullname, path)
            if (target is not None or self.module is not None or spec is None
                    or spec.origin != str(source) or type(spec.loader) is not SourceFileLoader):
                self.failed = True
                raise ImportError("receipt-origin")
            self.loader = spec.loader
            spec.loader = self
            return spec

        def create_module(self, spec):
            return self.loader.create_module(spec)

        def exec_module(self, module):
            self.failed = True
            self.module = module
            module.__spec__.loader = module.__loader__ = self.loader
            # This exact source has only static module bindings. Registration
            # scans probe all modules for unrelated names, even on a PDF path.
            names = frozenset(self.loader.get_code(name).co_names)
            finder = self

            class DeferredReceipt(type(sys)):
                def __getattribute__(self, key):
                    if key in names or key in ("__dict__", "__doc__"):
                        finder.failed = True
                        self.__class__ = type(sys)
                        finder.loader.exec_module(self)
                        finder.failed = False
                    return type(sys).__getattribute__(self, key)

            module.__class__ = DeferredReceipt
            self.failed = False

    finder = ReceiptFinder()
    sys.meta_path.insert(0, finder)
    try:
        result = render(mode, mark, expected_native)
    finally:
        sys.meta_path.remove(finder)
    mark(99)
    if (finder.failed or finder.module is None or sys.modules.get(name) is not finder.module
            or vars(sys.modules["nico"]).get("ordinary_workflow_receipt") is not finder.module):
        raise ValueError("receipt-binding")
    return result


def main():
    if len(sys.argv) != 2 or sys.argv[1] not in {
            phase + suffix for phase in ("baseline", "structural")
            for suffix in ("", ":bound", ":historical", ":production-bound")}:
        return 64
    # FD 1 is a private, bounded controller pipe, never the console. Isolate
    # candidate/import noise and never print exception details or artifact bytes.
    with os.fdopen(os.dup(1), "wb") as private:
        with open(os.devnull, "wb") as quiet:
            os.dup2(quiet.fileno(), 1)
            os.dup2(quiet.fileno(), 2)
        held = 70
        try:
            require_isolation()
            held = 71
            # Place the explicitly mounted reducer on the import path ahead of
            # dependencies; the immutable driver mount is verified by the parent.
            sys.path.insert(0, "/driver")
            from runtime_receipt import verify_native_maps
            with Path("/driver/runtime-native.json").open("rb") as input_file:
                native_raw = input_file.read(768 * 1024 + 1)
            if not 0 < len(native_raw) <= 768 * 1024:
                raise ValueError("native-manifest-budget")
            native = json.loads(native_raw)
            if type(native) is not dict or set(native) != {"baseline", "structural"}:
                raise ValueError("native-manifest-shape")
            mode = sys.argv[1].partition(":")[0]
            expected_native = native[mode]
            verify_native_maps(expected_native, complete=False)
            held = 72

            def mark(stage):
                nonlocal held
                held = stage

            result = report_render(mode, mark, expected_native)
            held = 73
            # Compare observed closures across all five processes in the controller.
            # Every loaded file must already have an independent image/archive pin.
            actual_native = verify_native_maps(expected_native, complete=False)
            result["native_set"] = __import__("hashlib").sha256(
                ("\n".join(actual_native)).encode("ascii")
            ).hexdigest()
            # Encode only verified objects, in the sealed manifest's fixed order.
            positions = {name: i for i, name in enumerate(sorted(expected_native))}
            result["native_indices"] = [positions[name] for name in actual_native]
            held = 74
            payload = json.dumps(result, ensure_ascii=True,
                                 separators=(",", ":"), allow_nan=False).encode("ascii")
            if not 0 < len(payload) <= OUTPUT_MAX:
                raise ValueError("fixture-result-budget")
            private.write(payload)
            private.flush()
        except Exception:
            return held
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
