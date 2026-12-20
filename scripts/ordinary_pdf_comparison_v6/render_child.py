"""Private V87 witness; launched only by the guarded, approved controller."""
import json
import os
from pathlib import Path
import socket
import sys

SOURCE = Path("/fixture")
PYTHON = Path("/runtime/python")
DEPS = Path("/runtime/deps")
OUTPUT_MAX = 144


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


def probe(mark, catalog):
    # Keep the historical V87 prelude. Stop after the rich fixture import.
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
    mark(76)
    try:
        from tests.test_comprehensive_report_package_v2 import _package as rich_package
    except Exception as exc:
        from runtime_receipt import import_ids
        return import_ids(exc, catalog)
    mark(96)
    check_fixture_origin("test_comprehensive_report_package_v2")
    if not callable(rich_package):
        raise ValueError("fixture-symbol")
    return b"imported"


def main():
    if len(sys.argv) != 2 or sys.argv[1] != "baseline":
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
            expected_native = native[sys.argv[1]]
            verify_native_maps(expected_native, complete=False)
            held = 72

            def mark(stage):
                nonlocal held
                held = stage

            with Path("/driver/import-sites.json").open("rb") as stream:
                raw = stream.read(2 * 1024 * 1024 + 1)
            if not 0 < len(raw) <= 2 * 1024 * 1024:
                raise ValueError("import-catalog-budget")
            catalog = json.loads(raw)
            payload = probe(mark, catalog)
            held = 73
            verify_native_maps(expected_native, complete=False)
            held = 74
            from runtime_receipt import checked_import_ids
            checked_import_ids(payload, catalog)
            if not 0 < len(payload) <= OUTPUT_MAX:
                raise ValueError("fixture-result-budget")
            private.write(payload)
            private.flush()
        except Exception:
            return held
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
