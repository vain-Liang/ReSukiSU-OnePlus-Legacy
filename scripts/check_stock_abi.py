"""Run the pinned stock-boot export CRC check for a built kernel."""
import argparse
import hashlib
import json
import pathlib
import shutil
import subprocess
import sys
import tempfile
import urllib.parse
import urllib.request
import zipfile
from check_module_abi import compare
from project import ROOT, device, save, sha256
from kernel_release import validate_release

def download(url, destination, expected):
    parsed = urllib.parse.urlparse(url)
    if parsed.scheme != "https" or not parsed.netloc:
        raise ValueError("Stock boot URL must use HTTPS")
    digest = hashlib.sha256()
    with urllib.request.urlopen(url, timeout=120) as response, destination.open("wb") as out:
        while True:
            chunk = response.read(1024 * 1024)
            if not chunk:
                break
            digest.update(chunk)
            out.write(chunk)
    actual = digest.hexdigest()
    if destination.stat().st_size != 201326592:
        destination.unlink(missing_ok=True)
        raise ValueError("Downloaded stock boot size differs from the registered 201326592-byte image")
    if actual != expected:
        destination.unlink(missing_ok=True)
        raise ValueError("Downloaded stock boot SHA-256 does not match the registered firmware profile: " + actual)

def check(device_name, os_name, url, built):
    profile = device(device_name)["firmware"][os_name]
    built = built.resolve()
    manifest_path = built / "build.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    if manifest.get("device") != device_name or manifest.get("os") != os_name:
        raise ValueError("Built artifact target does not match stock ABI target")
    if not manifest.get("compile_verified"):
        raise ValueError("Kernel build is not marked compile_verified")
    validate_release(manifest, profile["kernel_release"], built / "kernel.config")
    if sha256(built / "Image") != manifest.get("image_sha256"):
        raise ValueError("Built Image hash does not match build metadata")

    lock = json.loads((ROOT / "tools.lock.json").read_text(encoding="utf-8"))["magiskboot"]
    with tempfile.TemporaryDirectory(prefix="stock-abi-") as temporary:
        work = pathlib.Path(temporary)
        stock = work / "boot.img"
        download(url, stock, profile["stock_boot_sha256"])
        apk = work / "magisk.apk"
        urllib.request.urlretrieve(lock["url"], apk)
        if sha256(apk) != lock["sha256"]:
            raise ValueError("Pinned Magisk APK checksum mismatch")
        with zipfile.ZipFile(apk) as archive:
            binary = work / "magiskboot"
            binary.write_bytes(archive.read(lock["member"]))
        binary.chmod(0o755)
        original = work / "original"
        original.mkdir()
        subprocess.run([str(binary), "unpack", "-h", str(stock)], cwd=original, check=True)
        stock_kernel = original / "kernel"
        if not stock_kernel.is_file() or stock_kernel.stat().st_size < 1024 * 1024:
            raise ValueError("magiskboot did not extract a valid stock kernel")
        stock_map = work / "stock.map"
        with stock_map.open("wb") as stream:
            subprocess.run([sys.executable, str(ROOT / "scripts/recover_symbols.py"),
                            str(stock_kernel)], stdout=stream, check=True)
        report_path = built / "abi-report.json"
        passed = compare(stock_kernel, stock_map, built, report_path)
        report = json.loads(report_path.read_text(encoding="utf-8"))
        report.update({"device": device_name, "os": os_name, "firmware": profile["build_id"],
                       "registered_stock_boot_sha256": profile["stock_boot_sha256"],
                       "stock_boot_sha256": sha256(stock), "stock_kernel_sha256": sha256(stock_kernel),
                       "stock_map_sha256": sha256(stock_map)})
        save(report_path, report)
        manifest.update({"stock_boot_sha256": sha256(stock), "export_crc_check": report,
                         "abi_compatible": bool(passed), "abi_verified": bool(passed)})
        save(manifest_path, manifest)
        validation_path = built / "validation-report.json"
        if validation_path.is_file():
            validation = json.loads(validation_path.read_text(encoding="utf-8"))
            validation["abi_status"] = "passed" if passed else "failed"
            validation["abi_report_sha256"] = sha256(report_path)
            validation["passed"] = bool(validation.get("passed")) and bool(passed)
            if not passed:
                validation.setdefault("failures", []).append("stock-export-abi")
            save(validation_path, validation)
        print(json.dumps({"passed": passed, "stock_exports": report["stock_exports"],
                          "built_exports": report["built_exports"], "missing": len(report["missing"]),
                          "mismatched": len(report["mismatch"])}, indent=2))
        return passed

if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--device", required=True)
    parser.add_argument("--os", required=True, choices=("coloros", "oxygenos"))
    parser.add_argument("--stock-boot-url", required=True)
    parser.add_argument("--built-dir", required=True, type=pathlib.Path)
    args = parser.parse_args()
    raise SystemExit(0 if check(args.device, args.os, args.stock_boot_url, args.built_dir) else 1)
