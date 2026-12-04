"""Compare two independently built kernel artifact directories."""
import argparse
import json
import pathlib
from project import save, sha256

ARTIFACTS = ("Image", "Module.symvers", "System.map", "kernel.config")
IDENTITY_FIELDS = ("device", "os", "firmware", "kernel_release", "kernel", "vendor",
                   "root_solution", "root_source", "sukisu_nova", "susfs",
                   "susfs_patch_sha256", "compat_patch_sha256", "vendor_patch_sha256",
                   "patch_sha256", "compiler", "compiler_lock", "linker", "linker_lock",
                   "native_features", "stock_protocol", "module_trust", "config_translations",
                   "stock_config_supplied", "stock_abi_header_sha256", "config_sha256")

def compare(first, second, report_path):
    a, b = first.resolve(), second.resolve()
    ma = json.loads((a / "build.json").read_text(encoding="utf-8"))
    mb = json.loads((b / "build.json").read_text(encoding="utf-8"))
    files = {}
    for name in ARTIFACTS:
        pa, pb = a / name, b / name
        ha, hb = sha256(pa), sha256(pb)
        files[name] = {"first_sha256": ha, "second_sha256": hb, "identical": ha == hb}
    metadata = {key: {"identical": ma.get(key) == mb.get(key)} for key in IDENTITY_FIELDS}
    failures = [name for name, value in files.items() if not value["identical"]]
    failures += ["metadata:" + key for key, value in metadata.items() if not value["identical"]]
    report = {"schema_version": 1, "passed": not failures, "files": files,
              "metadata": metadata, "failures": failures,
              "scope": "Exact byte-for-byte comparison of kernel outputs and pinned build identity; Actions run metadata is intentionally excluded."}
    save(report_path, report)
    print(json.dumps({"passed": report["passed"], "failures": failures}, indent=2))
    return report

if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--first", required=True, type=pathlib.Path)
    parser.add_argument("--second", required=True, type=pathlib.Path)
    parser.add_argument("--report", required=True, type=pathlib.Path)
    args = parser.parse_args()
    result = compare(args.first, args.second, args.report)
    raise SystemExit(0 if result["passed"] else 1)
