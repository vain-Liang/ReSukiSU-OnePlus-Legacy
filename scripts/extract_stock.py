"""Extract and verify the registered stock boot image from an official OTA."""
import argparse
import json
import pathlib
import shutil
import subprocess
import tempfile
import zipfile

from project import ROOT, PATCHES, device, run, sha256, save


def _verify_boot(candidate, profile):
    expected = profile["stock_boot_sha256"]
    expected_size = profile["stock_boot_size"]
    if not candidate.is_file():
        raise ValueError("OTA extractor did not produce boot.img")
    actual_size = candidate.stat().st_size
    actual_hash = sha256(candidate)
    if actual_size != expected_size:
        raise ValueError(
            f"Extracted boot size mismatch: expected {expected_size}, got {actual_size}"
        )
    if actual_hash != expected:
        raise ValueError("Extracted boot SHA-256 does not match registered firmware: " + actual_hash)


def extract(name, rom, source=None, dumper=None, source_url=None):
    profile = device(name)["firmware"][rom]
    expected = profile.get("stock_boot_sha256")
    if not expected or not profile.get("stock_boot_size"):
        raise ValueError("No verified stock boot registered for this model and OS")
    if source is None and source_url is None:
        source_url = profile.get("source_url")
    if bool(source) == bool(source_url):
        raise ValueError("Specify either --rom or --source-url (or use the registered OTA URL)")
    if dumper is None:
        raise ValueError("A pinned payload-dumper executable is required")
    dumper = dumper.resolve(strict=True)

    destination = ROOT / ".work" / "stock" / name / rom
    destination.mkdir(parents=True, exist_ok=True)
    result = destination / "boot.img"
    if result.exists():
        try:
            _verify_boot(result, profile)
        except ValueError:
            result.unlink()
        else:
            return result

    with tempfile.TemporaryDirectory(prefix="stock-ota-", dir=destination) as temporary:
        work = pathlib.Path(temporary)
        candidate = work / "boot.img"
        if source_url:
            if not source_url.startswith("https://"):
                raise ValueError("Official OTA source URL must use HTTPS")
            # payload-dumper-rust reads the ZIP/payload by HTTP range requests.
            run(dumper, source_url, "-i", "boot", "-o", work)
            produced = work / "boot.img"
            if produced != candidate and produced.is_file():
                shutil.copyfile(produced, candidate)
        else:
            source = pathlib.Path(source).resolve(strict=True)
            with zipfile.ZipFile(source, "r") as archive:
                boot = [entry for entry in archive.infolist()
                        if pathlib.PurePosixPath(entry.filename).name == "boot.img"]
                payload = [entry for entry in archive.infolist()
                           if pathlib.PurePosixPath(entry.filename).name == "payload.bin"]
                if len(boot) == 1:
                    with archive.open(boot[0], "r") as src, candidate.open("xb") as dst:
                        shutil.copyfileobj(src, dst)
                elif len(boot) > 1:
                    raise ValueError("Ambiguous ROM: more than one boot.img")
                elif len(payload) == 1:
                    run(dumper, source, "-i", "boot", "-o", work)
                    produced = work / "boot.img"
                    if produced.is_file() and produced != candidate:
                        shutil.copyfile(produced, candidate)
                else:
                    raise ValueError("ROM contains neither one boot.img nor one payload.bin")

        _verify_boot(candidate, profile)
        with candidate.open("rb") as src, result.open("xb") as dst:
            shutil.copyfileobj(src, dst)

    report = {
        "device": name,
        "os": rom,
        "firmware": profile["build_id"],
        "source": "official_ota_url" if source_url else "local_ota_zip",
        "source_url": source_url.split("?", 1)[0] if source_url else None,
        "stock_boot_size": result.stat().st_size,
        "stock_boot_sha256": sha256(result),
        "verified_against_device_profile": True,
    }
    save(destination / "extraction-report.json", report)
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--device", required=True, choices=list(PATCHES))
    parser.add_argument("--os", required=True, choices=("coloros", "oxygenos"))
    source = parser.add_mutually_exclusive_group(required=False)
    source.add_argument("--rom", type=pathlib.Path)
    source.add_argument("--source-url")
    parser.add_argument("--dumper", required=True, type=pathlib.Path)
    args = parser.parse_args()
    print(extract(args.device, args.os, args.rom, args.dumper, args.source_url))
