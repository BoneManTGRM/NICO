"""Offline input-only verifier draft; never installs, imports a wheel, or renders."""
import csv
import base64
from hashlib import sha256
import io
from pathlib import Path
import stat
import zipfile

WHEELS = {
    "annotated_doc-0.0.7-py3-none-any.whl": "6bc31bbbec6dfaaedc1676dbc11dbda96fe22a2b5c400e9ebad113fec44a9dc6",
    "annotated_types-0.8.0-py3-none-any.whl": "f072f4d804ea359e4eaf198b1af7a8b0943881a87f31bb764f8bf219bb9419e0",
    "anyio-4.16.0-py3-none-any.whl": "c66ae634e0b8228396b801741beb3294326d4b6102f7bba4041c0dfb58c29026",
    "bandit-1.9.4-py3-none-any.whl": "f89ffa663767f5a0585ea075f01020207e966a9c0f2b9ef56a57c7963a3f6f8e",
    "boolean_py-5.0-py3-none-any.whl": "ef28a70bd43115208441b53a045d1549e2f0ec6e3d08a9d142cbc41c1938e8d9",
    "cachecontrol-0.15.0-py3-none-any.whl": "10b7ab4387355ad9361d5b89bc0f6758e48099017be173241c4e0f20d9e1dad2",
    "certifi-2026.11.20-py3-none-any.whl": "7422df25243767b9877031a2248cb14d09ddac9beee846f4cef3d5c9191d488f",
    "cffi-2.1.1-cp311-cp311-manylinux2014_x86_64.manylinux_2_17_x86_64.whl": "34e261f78cb6ceaaa36f42f2613f4380d94d9c759a9c73c769ee6e0247364632",
    "charset_normalizer-3.5.3-cp311-cp311-manylinux1_x86_64.manylinux_2_28_x86_64.manylinux_2_5_x86_64.whl": "2a6f937e0b70133d1f826d0a253331b6fe1a4c874808cc12e16f2fb8177042f4",
    "click-8.5.1-py3-none-any.whl": "8bb5376d2006950386f8c6427613334a2acadc5f559cb80e638d00b4df957e37",
    "cryptography-51.0.1-cp311-abi3-manylinux_2_34_x86_64.whl": "17805e0fa1d90997b0841d4091e7f96b333af9ad5807f6dfee3ea2e630f5ed54",
    "cyclonedx_python_lib-11.14.0-py3-none-any.whl": "c0ead422aba6888b749fa167e05fb08914d08eca54e68790099efd68637263f6",
    "defusedxml-0.7.1-py2.py3-none-any.whl": "a352e7e428770286cc899e2542b6cdaedb2b4953ff269a210103ec58f6198a61",
    "fastapi-0.162.0-py3-none-any.whl": "3785963de305dd09912426cb81f2d230fce98ab3521cdfe97265c8d14983128c",
    "filelock-4.7.0-py3-none-any.whl": "4683ff145006a0a568ae9ebcacedab5b7c36974ff1852beb8d24eb543b68769b",
    "greenlet-3.5.6-cp311-cp311-manylinux_2_24_x86_64.manylinux_2_28_x86_64.whl": "1c20ea32a73d17b9b60e3371240e17b0068120c98a5ec01a224a7dd8c89733ba",
    "h11-0.16.0-py3-none-any.whl": "63cf8bbe7522de3bf65932fda1d9c2772064ffb3dae62d55932da54b31cb6c86",
    "httpcore-1.0.9-py3-none-any.whl": "2d400746a40668fc9dec9810239072b40b4484b640a8c38fd654a024c7a1bf55",
    "httpx-0.28.1-py3-none-any.whl": "d909fcccc110f8c7faf814ca82a9a4d816bc5a6dbfea25d6591d6985b8ba59ad",
    "idna-3.20-py3-none-any.whl": "ab7ae7122974553370f0bdb919e1a960b2cd1bc1ef0276416d896db81c14582c",
    "iniconfig-2.3.1-py3-none-any.whl": "9121e2c1fdb355232495be3194c8dfe87ccc2d5dee45947b78e68f499790d7a7",
    "license_expression-30.4.4-py3-none-any.whl": "421788fdcadb41f049d2dc934ce666626265aeccefddd25e162a26f23bcbf8a4",
    "lizard-1.24.3-py2.py3-none-any.whl": "f7fccd909719170e323a240cc6927bfea65984d77a8f9c0e6405be582e9861db",
    "markdown_it_py-4.4.0-py3-none-any.whl": "54aabf22be5c222fb6267aa11bed4c616658c7cee1ba0dc9bd87a1e3258395ad",
    "mdurl-0.1.2-py3-none-any.whl": "84008a41e51615a49fc9966191ff91509e3c40b939176e643fd50a5c2196b8f8",
    "msgpack-1.2.4-cp311-cp311-manylinux2014_x86_64.manylinux_2_17_x86_64.manylinux_2_28_x86_64.whl": "a45ceb5f199d5e388f28b550ba881096a3740d4bda10e661d77f59d9a2e8187a",
    "opentelemetry_api-1.46.2-py3-none-any.whl": "fabde235081afc2c5a5203d5df75e15297720295c423a6258ac729b60d6ac15e",
    "packageurl_python-0.17.6-py3-none-any.whl": "31a85c2717bc41dd818f3c62908685ff9eebcb68588213745b14a6ee9e7df7c9",
    "packaging-26.4-py3-none-any.whl": "81383611a09c1bc0b08b76e0fd5829d7c6824c65b27a6aee339da133f4233ea2",
    "pathspec-1.1.1-py3-none-any.whl": "a00ce642f577bf7f473932318056212bc4f8bfdf53128c78bbd5af0b9b20b189",
    "pillow-13.0.0-cp311-cp311-manylinux_2_27_x86_64.manylinux_2_28_x86_64.whl": "a625df9a2a5597fa5e5266e01aefc82604bb85d291e3547981e863560d75da6c",
    "pip_api-0.0.35-py3-none-any.whl": "66990d0da25378555cbb538db79384bab92d4617c6350dfd7a2126ba2a3a9894",
    "pip_audit-2.10.1-py3-none-any.whl": "99ef3f600a317c1945f1e89e227ef26e1c2d618429b8bd3fa6f4f7c440c4611a",
    "pip_requirements_parser-32.0.1-py3-none-any.whl": "4659bc2a667783e7a15d190f6fccf8b2486685b6dba4c19c3876314769c57526",
    "pip-26.3.1-py3-none-any.whl": "5a08f47025d7d2502ca1434017098ba9ad26ab253cbfde8065aa4accc0d22afb",
    "platformdirs-4.16.0-py3-none-any.whl": "b1e850499b77dd0c1d949a34c72f54efa964c59e66eb94bcc9ea05ceeb33dc18",
    "playwright-1.61.0-py3-none-manylinux1_x86_64.whl": "54f3b39f6eab832e33458c1dd7da0b5682aedab3b09ae731b5c59fa12fd2024e",
    "pluggy-1.7.0-py3-none-any.whl": "7dd7b0d8832ba3cb632c306926ded123429211b83641b35dc5c41ad2d34f9bec",
    "psycopg_binary-3.3.10-cp311-cp311-manylinux2014_x86_64.manylinux_2_17_x86_64.whl": "5fdac5a2f25f9d9909a3056ef0e9c8fe42b6d56f718845cda225de2c1a9c4121",
    "psycopg-3.3.10-py3-none-any.whl": "a0c6910e905c0bf28ece8a5c6374ecacdb21c32938dc376090add4b59b433440",
    "py_serializable-2.2.0-py3-none-any.whl": "2cce775abc5aac12115f9ff572a145c7276d04a770090334bd4e51ed9c782415",
    "pycparser-3.12-py3-none-any.whl": "a076f3f489b39b43ed13563a1dafe42447445bec2e294154ec5c57fcdda4c85e",
    "pydantic_core-2.50.2-cp311-cp311-manylinux2014_x86_64.manylinux_2_17_x86_64.whl": "86e7abd24a67f61a4bfe8df059b67a2bdd8bf33705178e98463195d140bd3780",
    "pydantic-2.14.2-py3-none-any.whl": "7efbf7507b937931cd32a5755acb00ea1cf5ccb1d4e8067a5850d5069e382118",
    "pyee-13.0.1-py3-none-any.whl": "af2f8fede4171ef667dfded53f96e2ed0d6e6bd7ee3bb46437f77e3b57689228",
    "pygments-2.21.0-py3-none-any.whl": "2363c69b61c4a97c838da3b130dcd6468f4848992b21a82f2a63ec34377137d9",
    "pyjwt-2.15.1-py3-none-any.whl": "42d59d631f7768a1028a64c7ff581a9bf7519804daf91fc5b6c56e30eec5e193",
    "pyparsing-3.3.4-py3-none-any.whl": "908d480b884e4c8418067f47abf4c4a90ac920b2b4e9436d6ca18080337b2dac",
    "pypdf-7.2.0-py3-none-any.whl": "5edb9b033dd55cecead9303370e6854c1a3b979669bde1c46024cde0228405b1",
    "pytest-9.1.1-py3-none-any.whl": "37a86b45efb9a47a61a36449063e8e18d0cab3161329fc099eb21783169c4f0c",
    "python_multipart-0.0.32-py3-none-any.whl": "ff6d3f776f16878c894e52e107296ffc890e913c611b1a4ec6c44e2821fe2e23",
    "pyyaml-6.0.5-cp311-cp311-manylinux2014_x86_64.manylinux_2_17_x86_64.manylinux_2_28_x86_64.whl": "de71486f7196b2a0300b1df9688baefd98f4795ef18d9b67d0b284a62bec6fae",
    "reportlab-5.1.0-py3-none-any.whl": "59fdbaec5efe437095ad1d7292ec9a271c8ca2d3ec75e889c6e61400929b90df",
    "requests-2.34.2-py3-none-any.whl": "2a0d60c172f83ac6ab31e4554906c0f3b3588d37b5cb939b1c061f4907e278e0",
    "rich-15.0.0-py3-none-any.whl": "33bd4ef74232fb73fe9279a257718407f169c09b78a87ad3d296f548e27de0bb",
    "setuptools-84.2.1-py3-none-any.whl": "ca140b45d5325a9478f880e351484f62fef15f336462e449ca0c03c873d589c2",
    "sortedcontainers-2.4.0-py2.py3-none-any.whl": "a163dcaede0f1c021485e957a39245190e74249897e2ae4b2aa38595db237ee0",
    "starlette-1.11.2-py3-none-any.whl": "90b90d0111f9dee1411d613b4a57efb31e6cd8c3f506efddd5f7b15dd32e1aa1",
    "stevedore-5.10.0-py3-none-any.whl": "47c48dc09e75933106c1bba0a7690eef3b5acecdb807df6d47cc40b2532fa927",
    "tomli_w-1.2.0-py3-none-any.whl": "188306098d013b691fcadc011abd66727d3c414c571bb01b1a174ba8c983cf90",
    "tomli-2.5.0-cp311-cp311-manylinux2014_x86_64.manylinux_2_17_x86_64.manylinux_2_28_x86_64.whl": "d7e369fd63331746182360977b1892bfc215476a30d61612d732425311639f56",
    "typing_extensions-4.16.0-py3-none-any.whl": "481caa481374e813c1b176ada14e97f1f67a4539ce9cfeb3f350d78d6370c2e8",
    "typing_inspection-0.4.5-py3-none-any.whl": "bc210535442b39e1bf2805e0c7a17dfd6a4ace760c84c7f7d16245d23a6b1c39",
    "urllib3-2.8.1-py3-none-any.whl": "12e17a1ecf5a4b92c85b50e43c624b039033bf0ffadb98f77cd8e53fa57b0435",
    "uvicorn-0.54.0-py3-none-any.whl": "505bdb0f318731d45f1f712071fc781a8981f6847a31c902c9f5e652d4f67faf"
}
FONTS = ("Vera.ttf", "VeraBd.ttf", "VeraIt.ttf", "VeraBI.ttf")
REPORTLAB = "reportlab-5.1.0-py3-none-any.whl"

# Only frozen controls receive the archived public wheel set.
BACKPORT = "pillow-13.0.0-cp311-cp311-manylinux_2_41_x86_64.whl"
HISTORICAL = {k: v for k, v in WHEELS.items() if not k.startswith("pypdf-")}
HISTORICAL["pypdf-6.21.4-py3-none-any.whl"] = "33e4fb41ca352810eb4e9838aa0d82d6888a5f8bf682f43e99cce5faa666255c"
WHEELS = {k: v for k, v in WHEELS.items() if not k.startswith("pillow-")}
WHEELS[BACKPORT] = "6ecba8f6934c6e55d051a291d0de6ad3581ff77e5ea1df71438252471a818406"


def verify_archives(root):
    root = Path(root)
    if root.is_symlink() or not root.is_dir():
        raise ValueError("invalid-archive-directory")
    paths = {entry.name: entry for entry in root.iterdir()}
    if paths.keys() != WHEELS.keys():
        raise ValueError("wrong-archive-set")
    reportlab_bytes = None
    budget = 512 * 1024 * 1024
    for name, digest in WHEELS.items():
        path = paths[name]
        st = path.lstat()
        if not stat.S_ISREG(st.st_mode) or not 0 < st.st_size <= 64 * 1024 * 1024:
            raise ValueError("wrong-archive-type-or-size")
        budget -= st.st_size
        if budget < 0:
            raise ValueError("archive-budget")
        with path.open("rb") as stream:
            raw = stream.read(st.st_size + 1)
        if len(raw) != st.st_size or sha256(raw).hexdigest() != digest:
            raise ValueError("archive-fingerprint")
        if name == REPORTLAB:
            reportlab_bytes = raw
    return verify_reportlab_fonts(reportlab_bytes)

def verify_reportlab_fonts(raw):
    if raw is None or sha256(raw).hexdigest() != WHEELS[REPORTLAB]:
        raise ValueError("reportlab-unpinned")
    record = "reportlab-5.1.0.dist-info/RECORD"
    keys = {f"reportlab/fonts/{name}": name for name in FONTS}
    with zipfile.ZipFile(io.BytesIO(raw)) as wheel:
        entries = wheel.namelist()
        if len(entries) != len(set(entries)):
            raise ValueError("duplicate-wheel-entry")
        record_info = wheel.getinfo(record)
        if not 0 < record_info.file_size <= 4 * 1024 * 1024:
            raise ValueError("record-size")
        reader = csv.reader(io.StringIO(wheel.read(record_info).decode("utf-8")))
        records = {}
        for row in reader:
            if len(row) != 3 or row[0] in records:
                raise ValueError("record-shape")
            records[row[0]] = tuple(row[1:])
        pins = {}
        for archive_path, font in keys.items():
            info = wheel.getinfo(archive_path)
            if not 0 < info.file_size <= 1_000_000:
                raise ValueError("font-size")
            data = wheel.read(info)
            digest = sha256(data)
            encoded = base64.urlsafe_b64encode(digest.digest()).rstrip(b"=").decode("ascii")
            if records.get(archive_path) != ("sha256=" + encoded, str(len(data))):
                raise ValueError("font-record-mismatch")
            pins[font] = digest.hexdigest()
    return pins
