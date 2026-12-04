"""Validate the complete OnePlus 9RT kernel build artifact set."""
import argparse
import json
import pathlib
import re
import sys
from project import save, sha256

REQUIRED_CONFIG = (
    "CONFIG_ARM64=y",
    "CONFIG_KSU=y",
    "CONFIG_KSU_FEATURE_ADBROOT=y",
    "CONFIG_KSU_SUSFS=y",
    "CONFIG_KSU_SUSFS_SUS_PATH=y",
    "CONFIG_KSU_SUSFS_SUS_MOUNT=y",
    "CONFIG_KSU_SUSFS_SUS_KSTAT=y",
    "CONFIG_KSU_SUSFS_SPOOF_UNAME=y",
    "CONFIG_KSU_SUSFS_ENABLE_LOG=y",
    "CONFIG_KSU_SUSFS_HIDE_KSU_SUSFS_SYMBOLS=y",
    "CONFIG_KSU_SUSFS_SPOOF_CMDLINE_OR_BOOTCONFIG=y",
    "CONFIG_KSU_SUSFS_OPEN_REDIRECT=y",
    "CONFIG_KSU_SUSFS_SUS_MAP=y",
    "CONFIG_KALLSYMS_ALL=y",
    "CONFIG_MODULES=y",
    "CONFIG_MODVERSIONS=y",
)
FORBIDDEN_CONFIG = (
    "CONFIG_KPM=y",
    "CONFIG_KSU_MANUAL_HOOK=y",
    "CONFIG_KSU_SUSFS_PRIORITY_UID_FILTER=y",
    "CONFIG_KSU_SUSFS_SELINUX_REGISTRATION=y",
)

def validate(directory):
    root = directory.resolve()
    failures, checks = [], []
    def check(name, condition, detail):
        checks.append({"name": name, "passed": bool(condition), "detail": detail})
        if not condition:
            failures.append(name)

    required_files = ("Image", "Module.symvers", "System.map", "kernel.config", "build.json")
    for name in required_files:
        path = root / name
        check("file:" + name, path.is_file() and path.stat().st_size > 0,
              "present and non-empty" if path.is_file() and path.stat().st_size > 0 else "missing or empty")
    if failures:
        report = {"schema_version": 1, "passed": False, "checks": checks, "failures": failures}
        save(root / "validation-report.json", report)
        return report

    manifest = json.loads((root / "build.json").read_text(encoding="utf-8"))
    config = (root / "kernel.config").read_text(encoding="utf-8").splitlines()
    config_set = set(config)
    check("config:required", all(x in config_set for x in REQUIRED_CONFIG),
          [x for x in REQUIRED_CONFIG if x not in config_set])
    check("config:forbidden", not any(x in config_set for x in FORBIDDEN_CONFIG),
          [x for x in FORBIDDEN_CONFIG if x in config_set])
    check("config:byte-identical", manifest.get("config_sha256") == sha256(root / "kernel.config"),
          "kernel.config SHA-256 matches build.json")
    check("manifest:compile-verified", manifest.get("compile_verified") is True,
          "compile_verified must be true")
    check("manifest:target", manifest.get("device") == "oneplus-9rt" and manifest.get("os") in ("coloros", "oxygenos"),
          {"device": manifest.get("device"), "os": manifest.get("os")})
    check("manifest:release", manifest.get("kernel_release") == "5.4.254-qgki-gac311b3399ae",
          manifest.get("kernel_release"))
    check("manifest:root", manifest.get("root_solution") == "SukiSU Nova"
          and (manifest.get("sukisu_nova") or {}).get("commit") == "f9aa2fec23c3f4a06a935f69dc04cb85b261e7f3",
          "pinned SukiSU Nova builtin commit")
    susfs = manifest.get("susfs") or {}
    check("manifest:susfs", susfs.get("version") == "v2.3.0"
          and susfs.get("core_commit") == "fc8563b31786129a516311656d15e079e2909f0d",
          susfs)
    compiler = manifest.get("compiler", "")
    lock = manifest.get("compiler_lock") or {}
    check("toolchain:clang", "clang version 11.0.2" in compiler
          and lock.get("commit") == "659f7cadd7ec920e470bffbb799b031d4344c8d9",
          "AOSP Clang 11.0.2 pinned source")
    check("hash:Image", manifest.get("image_sha256") == sha256(root / "Image"),
          "Image SHA-256 matches build.json")
    check("hash:kernel.config", manifest.get("config_sha256") == sha256(root / "kernel.config"),
          "kernel.config SHA-256 matches build.json")
    if manifest.get("module_symvers_sha256"):
        check("hash:Module.symvers", manifest["module_symvers_sha256"] == sha256(root / "Module.symvers"),
              "Module.symvers SHA-256 matches build.json")
    if manifest.get("system_map_sha256"):
        check("hash:System.map", manifest["system_map_sha256"] == sha256(root / "System.map"),
              "System.map SHA-256 matches build.json")

    image_size = (root / "Image").stat().st_size
    check("image:size", image_size > 1024 * 1024, str(image_size))
    symvers_lines = (root / "Module.symvers").read_text(encoding="utf-8", errors="strict").splitlines()
    parsed_symvers = []
    malformed = []
    for line in symvers_lines:
        fields = line.split()
        if len(fields) < 4 or not re.fullmatch(r"0x[0-9a-fA-F]{8}", fields[0]):
            malformed.append(line)
        else:
            parsed_symvers.append(fields[1])
    check("symvers:format", bool(parsed_symvers) and not malformed[:1],
          {"valid_rows": len(parsed_symvers), "malformed_rows": len(malformed)})
    check("symvers:volume", len(parsed_symvers) >= 1000, len(parsed_symvers))
    check("symvers:unique-symbols", len(parsed_symvers) == len(set(parsed_symvers)),
          "duplicate symbol rows: " + str(len(parsed_symvers) - len(set(parsed_symvers))))

    map_symbols = {}
    malformed_map = []
    for line in (root / "System.map").read_text(encoding="utf-8", errors="strict").splitlines():
        fields = line.split()
        if len(fields) != 3 or not re.fullmatch(r"[0-9a-fA-F]+", fields[0]) or len(fields[1]) != 1:
            malformed_map.append(line)
            continue
        map_symbols[fields[2]] = fields[0]
    susfs_symbols = [name for name in map_symbols if name.startswith("susfs_")]
    check("system-map:format", bool(map_symbols) and not malformed_map[:1],
          {"valid_rows": len(map_symbols), "malformed_rows": len(malformed_map)})
    check("system-map:core", "_text" in map_symbols and "__start___ksymtab" in map_symbols,
          "kernel text and export table anchors")
    check("system-map:susfs", len(susfs_symbols) >= 20, len(susfs_symbols))
    check("metadata:device-unverified", manifest.get("device_verified") is False,
          "must not claim on-device verification")

    report = {
        "schema_version": 1, "passed": not failures, "device": manifest.get("device"),
        "os": manifest.get("os"), "firmware": manifest.get("firmware"),
        "kernel_release": manifest.get("kernel_release"),
        "source_commit": (manifest.get("github_actions") or {}).get("commit"),
        "image_sha256": sha256(root / "Image"),
        "module_symvers_sha256": sha256(root / "Module.symvers"),
        "system_map_sha256": sha256(root / "System.map"),
        "kernel_config_sha256": sha256(root / "kernel.config"),
        "image_size": image_size, "module_symvers_rows": len(parsed_symvers),
        "system_map_symbols": len(map_symbols), "susfs_symbols": len(susfs_symbols),
        "abi_status": "pending_stock_boot", "reproducibility_status": "requires_independent_build_comparison",
        "checks": checks, "failures": failures,
    }
    save(root / "validation-report.json", report)
    print(json.dumps({"passed": report["passed"], "checks": len(checks), "failures": failures}, indent=2))
    return report

if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--built-dir", required=True, type=pathlib.Path)
    args = parser.parse_args()
    result = validate(args.built_dir)
    raise SystemExit(0 if result["passed"] else 1)
